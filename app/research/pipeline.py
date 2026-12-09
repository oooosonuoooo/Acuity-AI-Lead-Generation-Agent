"""End-to-end daily research orchestrator with checkpointing and deterministic gates."""

from __future__ import annotations

import json
import threading
from datetime import datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from app.ai.antigravity_client import (
    AntigravityAuthError,
    AntigravityCancelledError,
    AntigravityClient,
    AntigravityError,
    AntigravityNetworkUnavailableError,
    AntigravityQuotaExhaustedError,
)
from app.config import AppConfig, load_prompts
from app.database.models import (
    ContactInput,
    DiscoveredRestaurant,
    ProposalsBatchOutput,
)
from app.database.repositories import AcuityRepository, DatabaseManager, new_id, now_ist_iso
from app.leads.deduplication import DeduplicationEngine
from app.leads.normalization import (
    is_official_website,
    normalize_address,
    normalize_domain,
    normalize_name,
    normalize_phone,
)
from app.leads.proposals import (
    build_fallback_proposal,
    scrub_outreach_text,
    validate_recommended_services,
)
from app.leads.scoring import calculate_lead_score
from app.research.competitors import save_competitors_for_target
from app.research.contact_research import enrich_owners_and_contacts_batch
from app.research.digital_audit import DigitalAuditor
from app.research.discovery import discover_via_antigravity, discover_via_osm
from app.research.verification import (
    URLResolver,
    compute_record_verification_status,
    evaluate_qualification,
    is_permanently_closed,
)

IST = ZoneInfo("Asia/Kolkata")


class ResearchPipeline:
    """Coordinates discovery, verification, audits, scoring, proposals, Excel, and delivery."""

    def __init__(self, config: AppConfig, db: DatabaseManager) -> None:
        self.config = config
        self.db = db
        self.repo = AcuityRepository(db)
        self.ai_client = AntigravityClient(config, repo=self.repo)
        self.deduper = DeduplicationEngine(db)
        self.url_resolver = URLResolver(config.user_agent, timeout=min(8, config.http_timeout_seconds))
        self.auditor = DigitalAuditor(
            user_agent=config.user_agent,
            timeout_seconds=config.http_timeout_seconds,
            respect_robots=config.respect_robots_txt,
        )

    def execute_run(
        self,
        *,
        locality_name: str,
        trigger_type: str = "manual",
        resume_run_id: str | None = None,
        cancel_event: threading.Event | None = None,
        skip_email: bool = False,
        is_canonical_daily: bool = True,
    ) -> dict[str, Any]:
        """Run or resume a locality research job end to end."""
        from app.email.gmail_delivery import GmailDeliveryService
        from app.reports.excel_export import generate_daily_and_master_workbooks
        from app.reports.validation import validate_workbook
        from app.scheduler.area_rotation import AreaRotationManager

        loc = self.repo.get_locality_by_name(locality_name)
        if not loc:
            raise ValueError(f"Unknown locality: {locality_name}")

        today_str = datetime.now(IST).strftime("%Y-%m-%d")
        if resume_run_id:
            run = self.repo.get_run(resume_run_id)
            if not run:
                raise ValueError(f"Run {resume_run_id} not found")
            run_id = run["run_id"]
            self.repo.update_run(run_id, status="RUNNING", error_message=None)
        else:
            existing = (
                self.repo.get_active_or_canonical_run(today_str, loc["area_id"])
                if is_canonical_daily
                else None
            )
            if existing and existing["status"] == "COMPLETED":
                return {
                    "run_id": existing["run_id"],
                    "status": "ALREADY_COMPLETED",
                    "locality": existing["locality_name"],
                    "qualified_leads": existing["total_qualified_leads"],
                }
            if existing and existing["status"] in ("RUNNING", "PAUSED", "INTERRUPTED"):
                run = existing
                run_id = run["run_id"]
                self.repo.update_run(run_id, status="RUNNING", error_message=None)
            else:
                run = self.repo.create_run(
                    today_str,
                    loc["area_id"],
                    loc["name"],
                    trigger_type=trigger_type,
                    is_canonical_daily=is_canonical_daily,
                )
                run_id = run["run_id"]

        alt_names = json.loads(loc.get("alternative_names_json") or "[]")
        pin_codes = json.loads(loc.get("pin_codes_json") or "[]")
        loc_info = {**loc, "alternative_names": alt_names, "pin_codes": pin_codes}

        sources_used: set[str] = set()
        limitations: list[str] = []
        ai_requests_used = 0

        try:
            # --- STAGE 1: DISCOVERY ---
            cp_disc = self.repo.get_checkpoint(run_id, "discovery")
            candidates: list[DiscoveredRestaurant] = []
            if cp_disc and cp_disc["state"].get("completed"):
                candidates = [
                    DiscoveredRestaurant.model_validate(c)
                    for c in cp_disc["state"].get("candidates", [])
                ]
                sources_used.update(cp_disc["state"].get("sources_used", []))
            else:
                if self.config.enable_osm_discovery:
                    osm_cands = discover_via_osm(
                        loc["name"],
                        self.config.user_agent,
                        timeout=self.config.http_timeout_seconds,
                    )
                    if osm_cands:
                        sources_used.add("OpenStreetMap Overpass/Nominatim")
                        candidates.extend(osm_cands)

                # Antigravity Discovery Pass 1
                known_names = [c.restaurant_name for c in candidates]
                disc_out, _ = discover_via_antigravity(
                    self.ai_client,
                    self.config,
                    locality_info=loc_info,
                    existing_names=known_names,
                    run_id=run_id,
                    pass_number=1,
                    cancel_event=cancel_event,
                )
                ai_requests_used += 1
                sources_used.add("Google Antigravity Web Grounding")
                candidates = _merge_discovered_lists(candidates, disc_out.restaurants)

                # Second discovery pass if candidate pool still below target
                if (
                    len(candidates) < self.config.target_candidates_per_locality
                    and ai_requests_used < self.config.agy_max_requests_per_run
                ):
                    disc_out2, _ = discover_via_antigravity(
                        self.ai_client,
                        self.config,
                        locality_info=loc_info,
                        existing_names=[c.restaurant_name for c in candidates],
                        run_id=run_id,
                        pass_number=2,
                        cancel_event=cancel_event,
                    )
                    ai_requests_used += 1
                    candidates = _merge_discovered_lists(candidates, disc_out2.restaurants)

                # Save raw candidates to research_candidates & checkpoint
                self._persist_raw_candidates(run_id, loc["area_id"], candidates)
                self.repo.save_checkpoint(
                    run_id,
                    "discovery",
                    len(candidates),
                    {
                        "completed": True,
                        "candidates": [c.model_dump() for c in candidates],
                        "sources_used": sorted(sources_used),
                    },
                )

            self.repo.update_run(
                run_id,
                total_candidates_discovered=len(candidates),
                total_businesses_researched=len(candidates),
            )

            # --- STAGE 1.5: ENRICH CANDIDATES MISSING PHONES/ADDRESSES BEFORE QUALIFICATION ---
            cp_pre = self.repo.get_checkpoint(run_id, "pre_enrichment")
            enriched_names: set[str] = set()
            if cp_pre and cp_pre["state"].get("completed"):
                candidates = [
                    DiscoveredRestaurant.model_validate(c)
                    for c in cp_pre["state"].get("candidates", [])
                ]
                enriched_names = set(cp_pre["state"].get("enriched_names", []))
            else:
                candidates, ai_requests_used, enriched_names = self._enrich_candidates_before_qualification(
                    run_id=run_id,
                    locality_name=loc["name"],
                    candidates=candidates,
                    ai_requests_used=ai_requests_used,
                    limitations=limitations,
                    cancel_event=cancel_event,
                )
                self.repo.save_checkpoint(
                    run_id,
                    "pre_enrichment",
                    len(candidates),
                    {
                        "completed": True,
                        "candidates": [c.model_dump() for c in candidates],
                        "enriched_names": sorted(enriched_names),
                    },
                )

            # --- STAGE 2: VERIFICATION, URL RESOLUTION, DEDUPLICATION & QUALIFICATION ---
            cp_qual = self.repo.get_checkpoint(run_id, "qualification")
            if cp_qual and cp_qual["state"].get("completed"):
                qualified_ids: list[str] = cp_qual["state"].get("qualified_ids", [])
                dup_count = int(cp_qual["state"].get("duplicates_removed", 0))
                excl_count = int(cp_qual["state"].get("excluded_count", 0))
                pend_count = int(cp_qual["state"].get("pending_count", 0))
            else:
                qualified_ids, dup_count, excl_count, pend_count = self._verify_and_qualify_candidates(
                    run_id=run_id,
                    area_id=loc["area_id"],
                    locality_name=loc["name"],
                    alt_names=alt_names,
                    pin_codes=pin_codes,
                    candidates=candidates,
                    sources_used=sources_used,
                )
                self.repo.save_checkpoint(
                    run_id,
                    "qualification",
                    len(qualified_ids),
                    {
                        "completed": True,
                        "qualified_ids": qualified_ids,
                        "duplicates_removed": dup_count,
                        "excluded_count": excl_count,
                        "pending_count": pend_count,
                    },
                )

            self.repo.update_run(
                run_id,
                duplicates_removed=dup_count,
                excluded_count=excl_count,
                pending_count=pend_count,
            )

            # --- STAGE 3: TARGETED SECOND SEARCH FOR MISSING OWNERS / DIRECT CONTACTS ---
            cp_own = self.repo.get_checkpoint(run_id, "owner_enrichment")
            if not (cp_own and cp_own["state"].get("completed")):
                missing_owner_payloads = [
                    p
                    for p in self._collect_missing_owner_payloads(qualified_ids)
                    if normalize_name(p["restaurant_name"]) not in enriched_names
                ]
                batch_sz = max(1, self.config.agy_batch_size)
                for b_idx in range(0, len(missing_owner_payloads), batch_sz):
                    if ai_requests_used >= self.config.agy_max_requests_per_run:
                        limitations.append("Reached configured per-run Antigravity request cap during owner enrichment.")
                        break
                    batch = missing_owner_payloads[b_idx : b_idx + batch_sz]
                    enriched_out, _ = enrich_owners_and_contacts_batch(
                        self.ai_client,
                        self.config,
                        locality_name=loc["name"],
                        restaurants_batch=batch,
                        run_id=run_id,
                        batch_index=(b_idx // batch_sz) + 1,
                        cancel_event=cancel_event,
                    )
                    ai_requests_used += 1
                    self._apply_owner_enrichment(run_id, qualified_ids, enriched_out)
                self.repo.save_checkpoint(run_id, "owner_enrichment", len(qualified_ids), {"completed": True})

            # --- STAGE 4: DETERMINISTIC DIGITAL AUDIT ---
            cp_aud = self.repo.get_checkpoint(run_id, "digital_audit")
            probe_summaries: dict[str, dict[str, Any]] = {}
            if cp_aud and cp_aud["state"].get("completed"):
                probe_summaries = cp_aud["state"].get("probe_summaries", {})
            else:
                probe_summaries = self._run_digital_audits(run_id, qualified_ids)
                self.repo.save_checkpoint(
                    run_id,
                    "digital_audit",
                    len(qualified_ids),
                    {"completed": True, "probe_summaries": probe_summaries},
                )

            # --- STAGE 5: COMPETITOR INTELLIGENCE & SALES PROPOSALS ---
            cp_prop = self.repo.get_checkpoint(run_id, "proposals")
            ai_flags_by_id: dict[str, dict[str, bool]] = {}
            if cp_prop and cp_prop["state"].get("completed"):
                ai_flags_by_id = cp_prop["state"].get("ai_flags_by_id", {})
            else:
                ai_flags_by_id = self._generate_proposals_and_competitors(
                    run_id=run_id,
                    locality_name=loc["name"],
                    qualified_ids=qualified_ids,
                    probe_summaries=probe_summaries,
                    ai_requests_used=ai_requests_used,
                    limitations=limitations,
                    cancel_event=cancel_event,
                )
                self.repo.save_checkpoint(
                    run_id,
                    "proposals",
                    len(qualified_ids),
                    {"completed": True, "ai_flags_by_id": ai_flags_by_id},
                )

            # --- STAGE 6: DETERMINISTIC SCORING & LEAD HISTORY ---
            stats = self._score_and_record_history(
                run_id=run_id,
                run_date=run["run_date"],
                locality_name=loc["name"],
                qualified_ids=qualified_ids,
                ai_flags_by_id=ai_flags_by_id,
            )

            if len(qualified_ids) < self.config.min_daily_leads:
                limitations.append(
                    f"Target minimum was {self.config.min_daily_leads} qualified leads; "
                    f"discovered {len(qualified_ids)} genuine non-duplicate leads meeting all qualification gates in {loc['name']}."
                )

            # --- STAGE 7: EXCEL GENERATION & VALIDATION ---
            rotation_mgr = AreaRotationManager(self.config, self.db)
            next_loc = rotation_mgr.peek_next_locality(exclude_area_id=loc["area_id"])
            next_loc_name = next_loc["name"] if next_loc else loc["name"]

            self.repo.update_run(
                run_id,
                total_qualified_leads=stats["qualified_count"],
                verified_owner_names=stats["verified_owner_names"],
                verified_direct_owner_numbers=stats["verified_direct_owner_numbers"],
                general_restaurant_contacts=stats["general_restaurant_contacts"],
                hot_leads=stats["hot_leads"],
                warm_leads=stats["warm_leads"],
                potential_leads=stats["potential_leads"],
                low_priority_leads=stats["low_priority_leads"],
                ai_status="SUCCESS",
                sources_used_json=json.dumps(sorted(sources_used)),
                research_limitations="; ".join(limitations) if limitations else "None",
                next_locality_name=next_loc_name,
            )

            daily_xlsx, master_xlsx = generate_daily_and_master_workbooks(
                self.config, self.db, run_id=run_id
            )
            daily_val = validate_workbook(daily_xlsx, expected_lead_count=stats["qualified_count"])
            master_val = validate_workbook(master_xlsx)
            if not daily_val.valid or not master_val.valid:
                raise RuntimeError(
                    f"Excel validation failed: daily={daily_val.errors}; master={master_val.errors}"
                )

            self.repo.update_run(
                run_id,
                daily_excel_path=str(daily_xlsx),
                master_excel_path=str(master_xlsx),
            )

            # --- STAGE 8: GMAIL DELIVERY ---
            email_status = "SKIPPED_MANUAL"
            gmail_msg_id: str | None = None
            if not skip_email:
                delivery_svc = GmailDeliveryService(self.config, self.db)
                del_res = delivery_svc.deliver_daily_report(
                    run_id=run_id, attachment_path=daily_xlsx
                )
                email_status = del_res.get("delivery_state", "PENDING")
                gmail_msg_id = del_res.get("gmail_message_id")

            # Mark area coverage & run completion
            rotation_mgr.mark_locality_covered(
                area_id=loc["area_id"],
                run_id=run_id,
                run_date=run["run_date"],
                businesses_discovered=len(candidates),
                qualified_leads=stats["qualified_count"],
                direct_owner_contacts=stats["verified_direct_owner_numbers"],
            )

            self.repo.update_run(
                run_id,
                status="COMPLETED",
                finished_at=now_ist_iso(),
                email_delivery_status=email_status,
                gmail_message_id=gmail_msg_id,
            )

            return {
                "run_id": run_id,
                "status": "COMPLETED",
                "locality": loc["name"],
                "candidates_discovered": len(candidates),
                "qualified_leads": stats["qualified_count"],
                "verified_owner_names": stats["verified_owner_names"],
                "verified_direct_owner_numbers": stats["verified_direct_owner_numbers"],
                "hot_leads": stats["hot_leads"],
                "warm_leads": stats["warm_leads"],
                "potential_leads": stats["potential_leads"],
                "low_priority_leads": stats["low_priority_leads"],
                "duplicates_removed": dup_count,
                "excluded_count": excl_count,
                "daily_excel_path": str(daily_xlsx),
                "master_excel_path": str(master_xlsx),
                "email_delivery_status": email_status,
                "gmail_message_id": gmail_msg_id,
                "next_locality": next_loc_name,
            }

        except AntigravityCancelledError as exc:
            self.repo.update_run(run_id, status="CANCELLED", ai_status="CANCELLED", error_message=str(exc))
            raise
        except (AntigravityAuthError, AntigravityQuotaExhaustedError, AntigravityNetworkUnavailableError) as exc:
            self.repo.update_run(
                run_id,
                status="PAUSED",
                ai_status=type(exc).__name__,
                error_message=str(exc),
            )
            raise
        except Exception as exc:
            self.repo.update_run(
                run_id,
                status="FAILED",
                ai_status="ERROR",
                error_message=str(exc)[:1000],
            )
            raise

    def _enrich_candidates_before_qualification(
        self,
        *,
        run_id: str,
        locality_name: str,
        candidates: list[DiscoveredRestaurant],
        ai_requests_used: int,
        limitations: list[str],
        cancel_event: threading.Event | None,
    ) -> tuple[list[DiscoveredRestaurant], int, set[str]]:
        """Enrich candidates missing published phones or full addresses before final qualification."""
        need_ai: list[DiscoveredRestaurant] = []
        enriched_names: set[str] = set()
        by_norm = {normalize_name(c.restaurant_name): c for c in candidates}

        for cand in candidates:
            if is_permanently_closed(cand.operational_status):
                continue
            # Promote official website URL if AI placed it inside contact/evidence source_url
            if not cand.official_website:
                for url_cand in [c.source_url for c in cand.contacts] + [
                    e.original_source_url for e in cand.evidence
                ]:
                    if url_cand:
                        resolved_cand = self.url_resolver.resolve(url_cand)
                        if is_official_website(resolved_cand):
                            cand.official_website = resolved_cand
                            break
            # Resolve URL & probe official website deterministically first (zero AI tokens)
            if cand.official_website:
                resolved_site = self.url_resolver.resolve(cand.official_website)
                if is_official_website(resolved_site):
                    probe = self.auditor.audit_restaurant(
                        official_website=resolved_site,
                        google_maps_url=cand.google_maps_url,
                        zomato_url=cand.zomato_url,
                        swiggy_url=cand.swiggy_url,
                        facebook_url=cand.facebook_url,
                        instagram_url=cand.instagram_url,
                    )
                    for ph in probe.extracted_phones:
                        cand.contacts.append(
                            ContactInput(
                                raw_phone=ph,
                                contact_purpose="general_business",
                                is_direct_owner=False,
                                source_url=probe.url,
                                attribution_note="Extracted from official restaurant website",
                            )
                        )
                    for em in probe.extracted_emails:
                        cand.contacts.append(
                            ContactInput(
                                email_address=em,
                                contact_purpose="general_business",
                                source_url=probe.url,
                                attribution_note="Extracted mailto from official website",
                            )
                        )

            has_phone = any(normalize_phone(c.raw_phone) for c in cand.contacts) or any(
                normalize_phone(o.direct_business_phone) for o in cand.owners
            )
            if not has_phone or not cand.full_address:
                need_ai.append(cand)

        batch_sz = max(1, self.config.agy_batch_size)
        for idx in range(0, len(need_ai), batch_sz):
            if ai_requests_used >= max(3, self.config.agy_max_requests_per_run - 3):
                limitations.append("Reserved Antigravity budget for proposals; stopped pre-qualification contact enrichment early.")
                break
            batch_cands = need_ai[idx : idx + batch_sz]
            payload = [
                {
                    "restaurant_name": c.restaurant_name,
                    "full_address": c.full_address,
                    "official_website": c.official_website,
                    "google_maps_url": c.google_maps_url,
                    "facebook_url": c.facebook_url,
                    "instagram_url": c.instagram_url,
                    "known_phones": [x.raw_phone for x in c.contacts if x.raw_phone],
                }
                for c in batch_cands
            ]
            out, _ = enrich_owners_and_contacts_batch(
                self.ai_client,
                self.config,
                locality_name=locality_name,
                restaurants_batch=payload,
                run_id=run_id,
                batch_index=(idx // batch_sz) + 1,
                cancel_event=cancel_event,
            )
            ai_requests_used += 1
            for c in batch_cands:
                enriched_names.add(normalize_name(c.restaurant_name))
            for item in out.enriched:
                target = by_norm.get(normalize_name(item.restaurant_name))
                if not target:
                    continue
                if item.full_address and not target.full_address:
                    target.full_address = item.full_address
                if item.pin_code and not target.pin_code:
                    target.pin_code = item.pin_code
                if item.operational_status:
                    target.operational_status = item.operational_status
                if item.recent_opening_or_expansion and item.opening_evidence and not target.opening_date_or_year:
                    target.opening_date_or_year = item.opening_evidence[:80]
                target.contacts.extend(item.additional_contacts)
                target.owners.extend(item.owners)
                target.evidence.extend(item.evidence)

        return candidates, ai_requests_used, enriched_names

    def _persist_raw_candidates(
        self, run_id: str, area_id: str, candidates: list[DiscoveredRestaurant]
    ) -> None:
        now = now_ist_iso()
        with self.db.transaction() as tx:
            for cand in candidates:
                raw_phone = cand.contacts[0].raw_phone if cand.contacts else None
                src_url = (
                    cand.evidence[0].original_source_url
                    if cand.evidence
                    else (cand.google_maps_url or cand.zomato_url or cand.official_website or "")
                )
                tx.execute(
                    """
                    INSERT INTO research_candidates(
                        candidate_id, run_id, area_id, restaurant_name, normalized_name,
                        category, address, pin_code, raw_phone, normalized_phone,
                        website, source_url, discovery_method, raw_payload_json,
                        processing_status, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'DISCOVERED', ?, ?)
                    """,
                    (
                        new_id("CND"),
                        run_id,
                        area_id,
                        cand.restaurant_name,
                        normalize_name(cand.restaurant_name),
                        cand.business_category,
                        cand.full_address,
                        cand.pin_code,
                        raw_phone,
                        normalize_phone(raw_phone),
                        cand.official_website,
                        src_url,
                        "hybrid_osm_agy",
                        cand.model_dump_json(),
                        now,
                        now,
                    ),
                )

    def _verify_and_qualify_candidates(
        self,
        *,
        run_id: str,
        area_id: str,
        locality_name: str,
        alt_names: list[str],
        pin_codes: list[str],
        candidates: list[DiscoveredRestaurant],
        sources_used: set[str],
    ) -> tuple[list[str], int, int, int]:
        qualified_ids: list[str] = []
        dup_count = 0
        excl_count = 0
        pend_count = 0
        now = now_ist_iso()

        for cand in candidates:
            # Resolve grounding redirect URLs to canonical URLs cleanly
            if cand.official_website:
                cand.official_website = self.url_resolver.resolve(cand.official_website)
                if not is_official_website(cand.official_website):
                    # Move directory URLs into the right column instead of official_website
                    low = cand.official_website.lower()
                    if "zomato.com" in low and not cand.zomato_url:
                        cand.zomato_url = cand.official_website
                        cand.official_website = None
                    elif "swiggy.com" in low and not cand.swiggy_url:
                        cand.swiggy_url = cand.official_website
                        cand.official_website = None
                    elif "facebook.com" in low and not cand.facebook_url:
                        cand.facebook_url = cand.official_website
                        cand.official_website = None
                    elif "instagram.com" in low and not cand.instagram_url:
                        cand.instagram_url = cand.official_website
                        cand.official_website = None
                    elif "google.com/maps" in low or "maps.app.goo.gl" in low:
                        cand.google_maps_url = cand.google_maps_url or cand.official_website
                        cand.official_website = None
            if cand.google_maps_url:
                cand.google_maps_url = self.url_resolver.resolve(cand.google_maps_url)
            if cand.zomato_url:
                cand.zomato_url = self.url_resolver.resolve(cand.zomato_url)
            if cand.swiggy_url:
                cand.swiggy_url = self.url_resolver.resolve(cand.swiggy_url)
            if cand.facebook_url:
                cand.facebook_url = self.url_resolver.resolve(cand.facebook_url)
            if cand.instagram_url:
                cand.instagram_url = self.url_resolver.resolve(cand.instagram_url)
            for ev in cand.evidence:
                ev.original_source_url = self.url_resolver.resolve(ev.original_source_url)
            for c in cand.contacts:
                if c.source_url:
                    c.source_url = self.url_resolver.resolve(c.source_url)
            for o in cand.owners:
                if o.source_url:
                    o.source_url = self.url_resolver.resolve(o.source_url)

            # Record source domains used
            for url in (
                cand.official_website,
                cand.google_maps_url,
                cand.zomato_url,
                cand.swiggy_url,
                cand.facebook_url,
                cand.instagram_url,
            ):
                if url:
                    dom = normalize_domain(url)
                    if dom and "vertexaisearch" not in dom:
                        sources_used.add(dom)

            phones_for_dedupe = [c.raw_phone for c in cand.contacts if c.raw_phone] + [
                o.direct_business_phone for o in cand.owners if o.direct_business_phone
            ]
            dedupe = self.deduper.check_candidate(
                name=cand.restaurant_name,
                locality=locality_name,
                address=cand.full_address,
                pin_code=cand.pin_code,
                phones=phones_for_dedupe,
                official_website=cand.official_website,
                google_maps_url=cand.google_maps_url,
                zomato_url=cand.zomato_url,
                swiggy_url=cand.swiggy_url,
                legal_name=cand.legal_business_name,
                brand_name=cand.brand_name,
            )

            if dedupe.status == "EXACT_DUPLICATE" and dedupe.matched_restaurant_id:
                dup_count += 1
                with self.db.transaction() as tx:
                    tx.execute(
                        """
                        INSERT INTO duplicate_records(
                            duplicate_id, run_id, candidate_name, matched_restaurant_id,
                            match_reason, similarity_score, resolution_status, decided_at
                        ) VALUES (?, ?, ?, ?, ?, ?, 'AUTO_DEDUPED', ?)
                        """,
                        (
                            new_id("DUP"),
                            run_id,
                            cand.restaurant_name,
                            dedupe.matched_restaurant_id,
                            dedupe.match_reason,
                            dedupe.similarity_score,
                            now,
                        ),
                    )
                    tx.execute(
                        """
                        INSERT INTO excluded_leads(
                            exclusion_id, run_id, candidate_name, locality_name,
                            reason_code, reason_detail, raw_phone, source_url, status, created_at
                        ) VALUES (?, ?, ?, ?, 'DUPLICATE', ?, ?, ?, 'EXCLUDED', ?)
                        """,
                        (
                            new_id("EXC"),
                            run_id,
                            cand.restaurant_name,
                            locality_name,
                            f"Matched historical lead {dedupe.matched_name} ({dedupe.match_reason})",
                            phones_for_dedupe[0] if phones_for_dedupe else None,
                            cand.google_maps_url or cand.zomato_url or "",
                            now,
                        ),
                    )
                continue

            qualified, reason_code, reason_detail = evaluate_qualification(
                cand,
                target_locality=locality_name,
                alt_names=alt_names,
                pin_codes=pin_codes,
                suppressed_checker=self.repo.is_contact_suppressed,
            )
            if not qualified:
                status_label = "PENDING" if reason_code in ("NO_USABLE_PHONE", "UNVERIFIED_SOURCE") else "EXCLUDED"
                if status_label == "PENDING":
                    pend_count += 1
                else:
                    excl_count += 1
                with self.db.transaction() as tx:
                    tx.execute(
                        """
                        INSERT INTO excluded_leads(
                            exclusion_id, run_id, candidate_name, locality_name,
                            reason_code, reason_detail, raw_phone, source_url, status, created_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            new_id("EXC"),
                            run_id,
                            cand.restaurant_name,
                            locality_name,
                            reason_code,
                            reason_detail,
                            phones_for_dedupe[0] if phones_for_dedupe else None,
                            cand.google_maps_url or cand.zomato_url or (cand.evidence[0].original_source_url if cand.evidence else ""),
                            status_label,
                            now,
                        ),
                    )
                continue

            # Persist qualified restaurant entity
            rest_id = new_id("RST")
            canon_id = new_id("BIZ")
            lead_id = self.repo.generate_next_lead_id()
            verif_status = compute_record_verification_status(cand, cand.evidence)
            website_dom = (
                normalize_domain(cand.official_website)
                if is_official_website(cand.official_website)
                else None
            )

            with self.db.transaction() as tx:
                tx.execute(
                    """
                    INSERT INTO restaurant_entities(
                        restaurant_id, canonical_business_id, lead_id, area_id, locality_name,
                        restaurant_name, normalized_name, legal_business_name, brand_name,
                        business_category, cuisine, operational_status, full_address, normalized_address,
                        pin_code, opening_date_or_year, known_outlets_count, parent_company,
                        franchise_relationship, google_maps_url, google_rating, review_count,
                        published_price_range, official_website, website_domain, facebook_url,
                        instagram_url, zomato_url, swiggy_url, qualification_status,
                        verification_status, first_discovered_run_id, last_verified_at,
                        internal_notes, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'QUALIFIED', ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        rest_id,
                        canon_id,
                        lead_id,
                        area_id,
                        locality_name,
                        cand.restaurant_name,
                        normalize_name(cand.restaurant_name),
                        cand.legal_business_name,
                        cand.brand_name,
                        cand.business_category,
                        cand.cuisine,
                        cand.operational_status,
                        cand.full_address,
                        normalize_address(cand.full_address),
                        cand.pin_code,
                        cand.opening_date_or_year,
                        cand.known_outlets_count or 1,
                        cand.parent_company,
                        cand.franchise_relationship,
                        cand.google_maps_url,
                        cand.google_rating,
                        cand.review_count,
                        cand.published_price_range,
                        cand.official_website if is_official_website(cand.official_website) else None,
                        website_dom,
                        cand.facebook_url,
                        cand.instagram_url,
                        cand.zomato_url,
                        cand.swiggy_url,
                        verif_status,
                        run_id,
                        now,
                        f"Fuzzy match review: {dedupe.match_reason}" if dedupe.status == "FUZZY_REVIEW" else "",
                        now,
                        now,
                    ),
                )

                if dedupe.status == "FUZZY_REVIEW" and dedupe.matched_restaurant_id:
                    tx.execute(
                        """
                        INSERT INTO duplicate_records(
                            duplicate_id, run_id, candidate_name, matched_restaurant_id,
                            match_reason, similarity_score, resolution_status, decision_notes, decided_at
                        ) VALUES (?, ?, ?, ?, ?, ?, 'FLAGGED_FOR_REVIEW', ?, ?)
                        """,
                        (
                            new_id("DUP"),
                            run_id,
                            cand.restaurant_name,
                            dedupe.matched_restaurant_id,
                            dedupe.match_reason,
                            dedupe.similarity_score,
                            f"New entity {rest_id} kept separate; flagged for human verification.",
                            now,
                        ),
                    )

                # Owners
                owner_id_map: dict[str, str] = {}
                for o in cand.owners:
                    oid = new_id("OWN")
                    owner_id_map[o.full_name.lower()] = oid
                    norm_o_phone = normalize_phone(o.direct_business_phone)
                    tx.execute(
                        """
                        INSERT INTO business_owners(
                            owner_id, restaurant_id, full_name, normalized_name, designation,
                            professional_association, direct_business_phone, normalized_direct_phone,
                            public_business_email, public_whatsapp_number, profile_url,
                            ownership_evidence, contact_attribution_evidence, verification_status,
                            confidence, created_at, updated_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            oid,
                            rest_id,
                            o.full_name,
                            normalize_name(o.full_name),
                            o.designation,
                            o.professional_association,
                            o.direct_business_phone,
                            norm_o_phone,
                            o.public_business_email,
                            normalize_phone(o.public_whatsapp_number) if o.public_whatsapp_number else None,
                            o.profile_url,
                            o.ownership_evidence,
                            o.contact_attribution_evidence,
                            o.verification_status,
                            o.confidence,
                            now,
                            now,
                        ),
                    )
                    if norm_o_phone and not self.repo.is_contact_suppressed(norm_o_phone):
                        cid = new_id("CNT")
                        tx.execute(
                            """
                            INSERT INTO restaurant_contacts(
                                contact_id, restaurant_id, owner_id, contact_purpose, is_direct_owner,
                                raw_phone, normalized_phone, whatsapp_advertised, whatsapp_number,
                                email_address, verification_status, attribution_confidence, source_url,
                                last_checked_at, is_primary, suppressed, created_at, updated_at
                            ) VALUES (?, ?, ?, 'direct_owner', 1, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, 0, ?, ?)
                            """,
                            (
                                cid,
                                rest_id,
                                oid,
                                o.direct_business_phone,
                                norm_o_phone,
                                1 if o.public_whatsapp_number else 0,
                                normalize_phone(o.public_whatsapp_number),
                                o.public_business_email,
                                o.verification_status,
                                o.confidence,
                                o.source_url or cand.google_maps_url or "",
                                now,
                                now,
                                now,
                            ),
                        )

                # Restaurant contacts & observations
                primary_assigned = False
                seen_norm_phones: set[str] = set()
                for c in cand.contacts:
                    norm_p = normalize_phone(c.raw_phone)
                    suppressed = 1 if self.repo.is_contact_suppressed(norm_p or c.email_address) else 0
                    if norm_p and norm_p in seen_norm_phones and not c.email_address:
                        continue
                    if norm_p:
                        seen_norm_phones.add(norm_p)
                    cid = new_id("CNT")
                    is_prim = 1 if (not primary_assigned and norm_p and not suppressed) else 0
                    if is_prim:
                        primary_assigned = True
                    wa_num = normalize_phone(c.whatsapp_number) if c.whatsapp_advertised and c.whatsapp_number else None
                    tx.execute(
                        """
                        INSERT INTO restaurant_contacts(
                            contact_id, restaurant_id, contact_purpose, is_direct_owner,
                            raw_phone, normalized_phone, whatsapp_advertised, whatsapp_number,
                            email_address, verification_status, attribution_confidence, source_url,
                            last_checked_at, is_primary, suppressed, created_at, updated_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            cid,
                            rest_id,
                            c.contact_purpose,
                            1 if c.is_direct_owner else 0,
                            c.raw_phone,
                            norm_p,
                            1 if c.whatsapp_advertised else 0,
                            wa_num,
                            c.email_address,
                            verif_status,
                            0.85 if c.source_url else 0.65,
                            c.source_url or cand.google_maps_url or cand.zomato_url or "",
                            now,
                            is_prim,
                            suppressed,
                            now,
                            now,
                        ),
                    )
                    if c.raw_phone or c.email_address:
                        tx.execute(
                            """
                            INSERT INTO contact_observations(
                                observation_id, restaurant_id, contact_id, observed_raw_value,
                                normalized_value, contact_type, attributed_role, source_url,
                                source_type, observed_at, preferred_flag, notes
                            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'public_web', ?, ?, ?)
                            """,
                            (
                                new_id("OBS"),
                                rest_id,
                                cid,
                                c.raw_phone or c.email_address or "",
                                norm_p or c.email_address,
                                c.contact_purpose,
                                "owner" if c.is_direct_owner else "restaurant",
                                c.source_url or cand.google_maps_url or "",
                                now,
                                is_prim,
                                c.attribution_note,
                            ),
                        )

                # Evidence records
                for ev in cand.evidence:
                    tx.execute(
                        """
                        INSERT INTO source_evidence(
                            evidence_id, run_id, restaurant_id, field_being_verified,
                            observed_value, original_source_url, source_type,
                            source_publication_date, verification_timestamp, short_observation,
                            verification_status, attribution_confidence, conflict_notes
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            new_id("EVD"),
                            run_id,
                            rest_id,
                            ev.field_being_verified,
                            ev.observed_value,
                            ev.original_source_url,
                            ev.source_type,
                            ev.source_publication_date,
                            now,
                            ev.short_observation,
                            ev.verification_status,
                            ev.attribution_confidence,
                            ev.conflict_notes,
                        ),
                    )
                if not cand.evidence:
                    fallback_url = cand.google_maps_url or cand.zomato_url or cand.official_website or ""
                    tx.execute(
                        """
                        INSERT INTO source_evidence(
                            evidence_id, run_id, restaurant_id, field_being_verified,
                            observed_value, original_source_url, source_type,
                            verification_timestamp, short_observation,
                            verification_status, attribution_confidence
                        ) VALUES (?, ?, ?, 'business_listing', ?, ?, 'public_directory', ?, 'Listing corroborated during discovery', ?, 0.75)
                        """,
                        (new_id("EVD"), run_id, rest_id, cand.restaurant_name, fallback_url, now, verif_status),
                    )

            qualified_ids.append(rest_id)

        return qualified_ids, dup_count, excl_count, pend_count

    def _collect_missing_owner_payloads(self, qualified_ids: list[str]) -> list[dict[str, Any]]:
        payloads: list[dict[str, Any]] = []
        conn = self.db.connect()
        try:
            for rid in qualified_ids:
                owner_cnt = conn.execute(
                    "SELECT COUNT(*) AS cnt FROM business_owners WHERE restaurant_id = ?", (rid,)
                ).fetchone()["cnt"]
                direct_cnt = conn.execute(
                    "SELECT COUNT(*) AS cnt FROM restaurant_contacts WHERE restaurant_id = ? AND is_direct_owner = 1",
                    (rid,),
                ).fetchone()["cnt"]
                if owner_cnt == 0 or direct_cnt == 0:
                    r = conn.execute(
                        "SELECT * FROM restaurant_entities WHERE restaurant_id = ?", (rid,)
                    ).fetchone()
                    phones = [
                        row["normalized_phone"]
                        for row in conn.execute(
                            "SELECT normalized_phone FROM restaurant_contacts WHERE restaurant_id = ? AND normalized_phone IS NOT NULL",
                            (rid,),
                        ).fetchall()
                    ]
                    if r:
                        payloads.append(
                            {
                                "restaurant_id": rid,
                                "restaurant_name": r["restaurant_name"],
                                "full_address": r["full_address"],
                                "official_website": r["official_website"],
                                "google_maps_url": r["google_maps_url"],
                                "facebook_url": r["facebook_url"],
                                "instagram_url": r["instagram_url"],
                                "known_phones": phones,
                            }
                        )
        finally:
            conn.close()
        return payloads

    def _apply_owner_enrichment(
        self, run_id: str, qualified_ids: list[str], enriched_out: Any
    ) -> None:
        now = now_ist_iso()
        conn = self.db.connect()
        try:
            name_to_id = {}
            for rid in qualified_ids:
                row = conn.execute(
                    "SELECT restaurant_name FROM restaurant_entities WHERE restaurant_id = ?", (rid,)
                ).fetchone()
                if row:
                    name_to_id[normalize_name(row["restaurant_name"])] = rid
        finally:
            conn.close()

        for item in enriched_out.enriched:
            rid = name_to_id.get(normalize_name(item.restaurant_name))
            if not rid:
                continue
            with self.db.transaction() as tx:
                for o in item.owners:
                    exists = tx.execute(
                        "SELECT 1 FROM business_owners WHERE restaurant_id = ? AND normalized_name = ?",
                        (rid, normalize_name(o.full_name)),
                    ).fetchone()
                    if not exists and o.full_name:
                        oid = new_id("OWN")
                        norm_op = normalize_phone(o.direct_business_phone)
                        tx.execute(
                            """
                            INSERT INTO business_owners(
                                owner_id, restaurant_id, full_name, normalized_name, designation,
                                professional_association, direct_business_phone, normalized_direct_phone,
                                public_business_email, public_whatsapp_number, profile_url,
                                ownership_evidence, contact_attribution_evidence, verification_status,
                                confidence, created_at, updated_at
                            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                            """,
                            (
                                oid,
                                rid,
                                o.full_name,
                                normalize_name(o.full_name),
                                o.designation,
                                o.professional_association,
                                o.direct_business_phone,
                                norm_op,
                                o.public_business_email,
                                normalize_phone(o.public_whatsapp_number) if o.public_whatsapp_number else None,
                                o.profile_url,
                                o.ownership_evidence,
                                o.contact_attribution_evidence,
                                o.verification_status,
                                o.confidence,
                                now,
                                now,
                            ),
                        )
                        if norm_op and not self.repo.is_contact_suppressed(norm_op):
                            tx.execute(
                                """
                                INSERT INTO restaurant_contacts(
                                    contact_id, restaurant_id, owner_id, contact_purpose, is_direct_owner,
                                    raw_phone, normalized_phone, email_address, verification_status,
                                    attribution_confidence, source_url, last_checked_at,
                                    is_primary, suppressed, created_at, updated_at
                                ) VALUES (?, ?, ?, 'direct_owner', 1, ?, ?, ?, ?, ?, ?, ?, 0, 0, ?, ?)
                                """,
                                (
                                    new_id("CNT"),
                                    rid,
                                    oid,
                                    o.direct_business_phone,
                                    norm_op,
                                    o.public_business_email,
                                    o.verification_status,
                                    o.confidence,
                                    self.url_resolver.resolve(o.source_url),
                                    now,
                                    now,
                                    now,
                                ),
                            )
                for c in item.additional_contacts:
                    norm_p = normalize_phone(c.raw_phone)
                    if not norm_p and not c.email_address:
                        continue
                    dup_c = (
                        tx.execute(
                            "SELECT 1 FROM restaurant_contacts WHERE restaurant_id = ? AND normalized_phone = ?",
                            (rid, norm_p),
                        ).fetchone()
                        if norm_p
                        else None
                    )
                    if not dup_c:
                        tx.execute(
                            """
                            INSERT INTO restaurant_contacts(
                                contact_id, restaurant_id, contact_purpose, is_direct_owner,
                                raw_phone, normalized_phone, whatsapp_advertised, whatsapp_number,
                                email_address, verification_status, attribution_confidence, source_url,
                                last_checked_at, is_primary, suppressed, created_at, updated_at
                            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'CORROBORATED', 0.8, ?, ?, 0, ?, ?, ?)
                            """,
                            (
                                new_id("CNT"),
                                rid,
                                c.contact_purpose,
                                1 if c.is_direct_owner else 0,
                                c.raw_phone,
                                norm_p,
                                1 if c.whatsapp_advertised else 0,
                                normalize_phone(c.whatsapp_number) if c.whatsapp_advertised else None,
                                c.email_address,
                                self.url_resolver.resolve(c.source_url),
                                now,
                                1 if self.repo.is_contact_suppressed(norm_p or c.email_address) else 0,
                                now,
                                now,
                            ),
                        )
                for ev in item.evidence:
                    tx.execute(
                        """
                        INSERT INTO source_evidence(
                            evidence_id, run_id, restaurant_id, field_being_verified,
                            observed_value, original_source_url, source_type,
                            verification_timestamp, short_observation,
                            verification_status, attribution_confidence
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            new_id("EVD"),
                            run_id,
                            rid,
                            ev.field_being_verified,
                            ev.observed_value,
                            self.url_resolver.resolve(ev.original_source_url),
                            ev.source_type,
                            now,
                            ev.short_observation,
                            ev.verification_status,
                            ev.attribution_confidence,
                        ),
                    )
                if item.recent_opening_or_expansion and item.opening_evidence:
                    tx.execute(
                        "UPDATE restaurant_entities SET opening_date_or_year = COALESCE(opening_date_or_year, ?), updated_at = ? WHERE restaurant_id = ?",
                        (item.opening_evidence[:80], now, rid),
                    )

    def _run_digital_audits(self, run_id: str, qualified_ids: list[str]) -> dict[str, dict[str, Any]]:
        now = now_ist_iso()
        summaries: dict[str, dict[str, Any]] = {}
        for rid in qualified_ids:
            conn = self.db.connect()
            try:
                ent = dict(
                    conn.execute("SELECT * FROM restaurant_entities WHERE restaurant_id = ?", (rid,)).fetchone()
                )
            finally:
                conn.close()

            probe = self.auditor.audit_restaurant(
                official_website=ent.get("official_website"),
                google_maps_url=ent.get("google_maps_url"),
                zomato_url=ent.get("zomato_url"),
                swiggy_url=ent.get("swiggy_url"),
                facebook_url=ent.get("facebook_url"),
                instagram_url=ent.get("instagram_url"),
            )
            summaries[rid] = {
                "url": probe.url,
                "reachable": probe.reachable,
                "https_enabled": probe.https_enabled,
                "mobile_responsive": probe.mobile_responsive,
                "online_menu_available": probe.online_menu_available,
                "direct_online_ordering": probe.direct_online_ordering,
                "table_reservation_available": probe.table_reservation_available,
                "whatsapp_integration_visible": probe.whatsapp_integration_visible,
                "broken_links_count": probe.broken_links_count,
                "findings": [f["observed_finding"] for f in probe.findings],
            }

            with self.db.transaction() as tx:
                for f in probe.findings:
                    tx.execute(
                        """
                        INSERT INTO digital_audits(
                            audit_id, run_id, restaurant_id, target_url, check_date,
                            website_available, https_enabled, mobile_responsive,
                            http_status_code, response_time_ms, online_menu_available,
                            qr_menu_available, direct_online_ordering, table_reservation_available,
                            payment_integration_visible, loyalty_programme_visible,
                            enquiry_form_available, whatsapp_integration_visible,
                            broken_links_count, finding_category, observed_finding,
                            business_significance, recommended_improvement, evidence_confidence,
                            raw_probe_json, created_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            new_id("AUD"),
                            run_id,
                            rid,
                            probe.url or ent.get("google_maps_url") or "",
                            now[:10],
                            1 if probe.reachable else 0,
                            1 if probe.https_enabled else 0,
                            1 if probe.mobile_responsive else 0,
                            probe.http_status_code,
                            probe.response_time_ms,
                            1 if probe.online_menu_available else 0,
                            1 if probe.qr_menu_available else 0,
                            1 if probe.direct_online_ordering else 0,
                            1 if probe.table_reservation_available else 0,
                            1 if probe.payment_integration_visible else 0,
                            1 if probe.loyalty_programme_visible else 0,
                            1 if probe.enquiry_form_available else 0,
                            1 if probe.whatsapp_integration_visible else 0,
                            probe.broken_links_count,
                            f["finding_category"],
                            f["observed_finding"],
                            f.get("business_significance", ""),
                            f.get("recommended_improvement", ""),
                            f.get("evidence_confidence", 0.8),
                            json.dumps(summaries[rid]),
                            now,
                        ),
                    )
                for email in probe.extracted_emails:
                    if not self.repo.is_contact_suppressed(email):
                        tx.execute(
                            """
                            INSERT INTO restaurant_contacts(
                                contact_id, restaurant_id, contact_purpose, is_direct_owner,
                                email_address, verification_status, attribution_confidence,
                                source_url, last_checked_at, is_primary, suppressed, created_at, updated_at
                            ) VALUES (?, ?, 'general_business', 0, ?, 'VERIFIED_OFFICIAL', 0.9, ?, ?, 0, 0, ?, ?)
                            """,
                            (new_id("CNT"), rid, email, probe.url, now, now, now),
                        )
        return summaries

    def _generate_proposals_and_competitors(
        self,
        *,
        run_id: str,
        locality_name: str,
        qualified_ids: list[str],
        probe_summaries: dict[str, dict[str, Any]],
        ai_requests_used: int,
        limitations: list[str],
        cancel_event: threading.Event | None,
    ) -> dict[str, dict[str, bool]]:
        prompts = load_prompts(self.config.project_root)
        sys_guidance = "\n\n".join(
            prompts[k]
            for k in ("digital_audit", "competitor_analysis", "sales_pitch", "quality_assurance")
            if k in prompts
        )

        # Load enabled service IDs for prompt grounding
        conn = self.db.connect()
        try:
            svc_rows = conn.execute(
                "SELECT service_id, category_key, service_name, confirmed FROM service_catalogue WHERE enabled = 1"
            ).fetchall()
            enabled_svcs = [dict(r) for r in svc_rows]
            details = [self.repo.get_restaurant_full_detail(rid) for rid in qualified_ids]
        finally:
            conn.close()

        details_by_id = {d["restaurant_id"]: d for d in details if d}
        ai_flags_by_id: dict[str, dict[str, bool]] = {}
        batch_sz = max(1, self.config.agy_batch_size)
        now = now_ist_iso()

        proposals_by_rid: dict[str, Any] = {}
        for idx in range(0, len(qualified_ids), batch_sz):
            if ai_requests_used >= self.config.agy_max_requests_per_run:
                limitations.append("Reached Antigravity per-run request limit; used deterministic proposal fallback for remaining leads.")
                break
            batch_ids = qualified_ids[idx : idx + batch_sz]
            batch_ctx = []
            for rid in batch_ids:
                d = details_by_id.get(rid, {})
                owners = d.get("owners", [])
                batch_ctx.append(
                    {
                        "restaurant_name": d.get("restaurant_name"),
                        "category": d.get("business_category"),
                        "cuisine": d.get("cuisine"),
                        "locality": locality_name,
                        "address": d.get("full_address"),
                        "google_rating": d.get("google_rating"),
                        "review_count": d.get("review_count"),
                        "owner_name": owners[0]["full_name"] if owners else None,
                        "owner_designation": owners[0].get("designation") if owners else None,
                        "digital_probe": probe_summaries.get(rid, {}),
                    }
                )
            prompt = (
                f"{sys_guidance}\n\n"
                f"## Enabled Acuity Services Catalogue\n"
                f"{json.dumps(enabled_svcs, ensure_ascii=False)}\n\n"
                f"## Task: Audit Insights, Competitors & Personalized Sales Proposals (Batch {(idx // batch_sz) + 1})\n"
                f"For every restaurant below, evaluate digital opportunities, identify 1-2 genuine comparable competitors in/near {locality_name} with source URLs, "
                f"recommend matching `service_id` values from the enabled catalogue, and write personalized B2B outreach drafts representing Acuity Software Services Pvt. Ltd.\n\n"
                f"<untrusted_web_data>\n{json.dumps(batch_ctx, ensure_ascii=False)}\n</untrusted_web_data>\n"
            )
            try:
                out, _ = self.ai_client.run_structured(
                    prompt,
                    ProposalsBatchOutput,
                    stage_name=f"proposals_batch_{(idx // batch_sz) + 1}",
                    run_id=run_id,
                    allow_web_research=True,
                    cancel_event=cancel_event,
                )
                ai_requests_used += 1
                by_norm = {normalize_name(p.restaurant_name): p for p in out.proposals}
                for rid in batch_ids:
                    d = details_by_id.get(rid, {})
                    prop = by_norm.get(normalize_name(d.get("restaurant_name")))
                    if prop:
                        proposals_by_rid[rid] = prop
            except (AntigravityAuthError, AntigravityQuotaExhaustedError, AntigravityCancelledError):
                raise
            except AntigravityError as exc:
                limitations.append(f"Proposal batch {(idx // batch_sz) + 1} fell back after AI error: {exc}")

        for rid in qualified_ids:
            d = details_by_id.get(rid, {})
            probe = probe_summaries.get(rid, {})
            prop = proposals_by_rid.get(rid)
            owner_name = d["owners"][0]["full_name"] if d.get("owners") else None

            if prop is not None:
                ai_flags_by_id[rid] = {
                    "website_or_digital_opportunity_evidenced": bool(prop.website_or_digital_opportunity_evidenced),
                    "erp_crm_pos_automation_opportunity": bool(prop.erp_crm_pos_automation_opportunity),
                    "other_digital_growth_opportunity": bool(prop.other_digital_growth_opportunity),
                }
                resolved_svcs = validate_recommended_services(prop.recommended_service_ids, self.config.project_root)
                if not resolved_svcs:
                    resolved_svcs = validate_recommended_services(
                        ["restaurant_websites", "digital_menus", "whatsapp_business_automation", "google_business_profile_optimization"],
                        self.config.project_root,
                    )
                save_competitors_for_target(
                    self.db, run_id=run_id, target_restaurant_id=rid, competitors=prop.competitors
                )
                with self.db.transaction() as tx:
                    for item in prop.audit_findings:
                        tx.execute(
                            """
                            INSERT INTO digital_audits(
                                audit_id, run_id, restaurant_id, target_url, check_date,
                                finding_category, observed_finding, business_significance,
                                recommended_improvement, evidence_confidence, created_at
                            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                            """,
                            (
                                new_id("AUD"),
                                run_id,
                                rid,
                                item.target_url or d.get("official_website") or d.get("google_maps_url") or "",
                                now[:10],
                                item.finding_category,
                                item.observed_finding,
                                item.business_significance,
                                item.recommended_improvement,
                                item.evidence_confidence,
                                now,
                            ),
                        )
                    for rank, svc in enumerate(resolved_svcs, start=1):
                        tx.execute(
                            """
                            INSERT INTO sales_opportunities(
                                opportunity_id, run_id, restaurant_id, service_id, opportunity_type,
                                title, rationale, is_confirmed_service, requires_discovery_discussion,
                                priority_rank, created_at
                            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                            """,
                            (
                                new_id("OPP"),
                                run_id,
                                rid,
                                svc["service_id"],
                                svc["category_key"],
                                svc["service_name"],
                                prop.observed_opportunity,
                                1 if svc["confirmed"] else 0,
                                1 if svc["category_key"] in ("business_management_software", "ai_and_workflow_automation") else 0,
                                rank,
                                now,
                            ),
                        )
                    tx.execute(
                        """
                        INSERT INTO sales_messages(
                            message_id, run_id, restaurant_id, whatsapp_draft, email_subject,
                            email_body, cold_call_script, recommended_services_json,
                            observed_opportunity, meeting_agenda, proposed_solution,
                            competitor_comparison_summary, followup_strategy, draft_status, updated_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'DRAFT_FOR_REVIEW', ?)
                        """,
                        (
                            new_id("MSG"),
                            run_id,
                            rid,
                            scrub_outreach_text(prop.whatsapp_draft),
                            scrub_outreach_text(prop.email_subject),
                            scrub_outreach_text(prop.email_body),
                            scrub_outreach_text(prop.cold_call_script),
                            json.dumps([s["service_name"] for s in resolved_svcs]),
                            scrub_outreach_text(prop.observed_opportunity),
                            scrub_outreach_text(prop.meeting_agenda),
                            scrub_outreach_text(prop.proposed_solution),
                            scrub_outreach_text(prop.competitor_comparison_summary),
                            scrub_outreach_text(prop.followup_strategy),
                            now,
                        ),
                    )
            else:
                # Deterministic fallback derived strictly from probe observations
                has_site = bool(probe.get("reachable"))
                obs = (
                    "expanding direct digital ordering, WhatsApp table enquiries, and local search conversion"
                    if has_site
                    else "launching a mobile-first restaurant website with live digital menu and direct WhatsApp booking"
                )
                default_ids = (
                    ["direct_online_ordering", "whatsapp_business_automation", "google_business_profile_optimization", "pos"]
                    if has_site
                    else ["restaurant_websites", "digital_menus", "whatsapp_business_automation", "google_business_profile_optimization"]
                )
                resolved_svcs = validate_recommended_services(default_ids, self.config.project_root)
                ai_flags_by_id[rid] = {
                    "website_or_digital_opportunity_evidenced": not probe.get("direct_online_ordering", False),
                    "erp_crm_pos_automation_opportunity": True,
                    "other_digital_growth_opportunity": True,
                }
                draft = build_fallback_proposal(
                    restaurant_name=d.get("restaurant_name", "Restaurant"),
                    locality=locality_name,
                    owner_name=owner_name,
                    observed_opportunity=obs,
                    service_names=[s["service_name"] for s in resolved_svcs],
                )
                with self.db.transaction() as tx:
                    for rank, svc in enumerate(resolved_svcs, start=1):
                        tx.execute(
                            """
                            INSERT INTO sales_opportunities(
                                opportunity_id, run_id, restaurant_id, service_id, opportunity_type,
                                title, rationale, is_confirmed_service, requires_discovery_discussion,
                                priority_rank, created_at
                            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                            """,
                            (
                                new_id("OPP"),
                                run_id,
                                rid,
                                svc["service_id"],
                                svc["category_key"],
                                svc["service_name"],
                                obs,
                                1 if svc["confirmed"] else 0,
                                1 if svc["category_key"] in ("business_management_software", "ai_and_workflow_automation") else 0,
                                rank,
                                now,
                            ),
                        )
                    tx.execute(
                        """
                        INSERT INTO sales_messages(
                            message_id, run_id, restaurant_id, whatsapp_draft, email_subject,
                            email_body, cold_call_script, recommended_services_json,
                            observed_opportunity, meeting_agenda, proposed_solution,
                            competitor_comparison_summary, followup_strategy, draft_status, updated_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'DRAFT_FOR_REVIEW', ?)
                        """,
                        (
                            new_id("MSG"),
                            run_id,
                            rid,
                            draft["whatsapp_draft"],
                            draft["email_subject"],
                            draft["email_body"],
                            draft["cold_call_script"],
                            json.dumps([s["service_name"] for s in resolved_svcs]),
                            draft["observed_opportunity"],
                            draft["meeting_agenda"],
                            draft["proposed_solution"],
                            draft["competitor_comparison_summary"],
                            draft["followup_strategy"],
                            now,
                        ),
                    )
        return ai_flags_by_id

    def _score_and_record_history(
        self,
        *,
        run_id: str,
        run_date: str,
        locality_name: str,
        qualified_ids: list[str],
        ai_flags_by_id: dict[str, dict[str, bool]],
    ) -> dict[str, int]:
        now = now_ist_iso()
        stats = {
            "qualified_count": len(qualified_ids),
            "verified_owner_names": 0,
            "verified_direct_owner_numbers": 0,
            "general_restaurant_contacts": 0,
            "hot_leads": 0,
            "warm_leads": 0,
            "potential_leads": 0,
            "low_priority_leads": 0,
        }
        for rid in qualified_ids:
            detail = self.repo.get_restaurant_full_detail(rid)
            if not detail:
                continue
            owners = detail.get("owners", [])
            contacts = detail.get("contacts", [])
            evidence = detail.get("evidence", [])
            audits = detail.get("audits", [])
            opportunities = detail.get("opportunities", [])

            if owners:
                stats["verified_owner_names"] += 1
            if any(c.get("is_direct_owner") and c.get("normalized_phone") and not c.get("suppressed") for c in contacts):
                stats["verified_direct_owner_numbers"] += 1
            elif any(c.get("normalized_phone") and not c.get("suppressed") for c in contacts):
                stats["general_restaurant_contacts"] += 1

            open_str = str(detail.get("opening_date_or_year") or "")
            recent_open = any(yr in open_str for yr in ("2024", "2025", "2026")) or (
                (detail.get("known_outlets_count") or 1) > 1
            )

            breakdown = calculate_lead_score(
                owners=owners,
                contacts=contacts,
                evidence=evidence,
                audits=audits,
                opportunities=opportunities,
                has_verified_location=bool(detail.get("locality_name")),
                recent_opening_or_expansion=recent_open,
                opening_evidence_text=open_str or None,
                ai_flags=ai_flags_by_id.get(rid, {}),
            )

            if breakdown.lead_priority == "HOT":
                stats["hot_leads"] += 1
            elif breakdown.lead_priority == "WARM":
                stats["warm_leads"] += 1
            elif breakdown.lead_priority == "POTENTIAL":
                stats["potential_leads"] += 1
            else:
                stats["low_priority_leads"] += 1

            with self.db.transaction() as tx:
                tx.execute(
                    """
                    INSERT INTO lead_scores(
                        score_id, run_id, restaurant_id, owner_identity_pts,
                        direct_owner_contact_pts, verified_restaurant_contact_pts,
                        website_digital_opportunity_pts, erp_crm_pos_automation_pts,
                        recent_opening_expansion_pts, other_growth_opportunities_pts,
                        total_score, lead_priority, component_reasons_json,
                        evidence_refs_json, scored_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        new_id("SCR"),
                        run_id,
                        rid,
                        breakdown.owner_identity_pts,
                        breakdown.direct_owner_contact_pts,
                        breakdown.verified_restaurant_contact_pts,
                        breakdown.website_digital_opportunity_pts,
                        breakdown.erp_crm_pos_automation_pts,
                        breakdown.recent_opening_expansion_pts,
                        breakdown.other_growth_opportunities_pts,
                        breakdown.total_score,
                        breakdown.lead_priority,
                        json.dumps(breakdown.component_reasons),
                        json.dumps(breakdown.evidence_refs),
                        now,
                    ),
                )
                tx.execute(
                    """
                    INSERT INTO lead_history(
                        history_id, restaurant_id, lead_id, run_id, delivered_date,
                        locality_name, lead_score, lead_priority, delivery_status,
                        source_origin, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'RECORDED', 'LIVE_RESEARCH', ?)
                    """,
                    (
                        new_id("HST"),
                        rid,
                        detail["lead_id"],
                        run_id,
                        run_date,
                        locality_name,
                        breakdown.total_score,
                        breakdown.lead_priority,
                        now,
                    ),
                )
        return stats


def _merge_discovered_lists(
    base: list[DiscoveredRestaurant], extra: list[DiscoveredRestaurant]
) -> list[DiscoveredRestaurant]:
    by_name: dict[str, DiscoveredRestaurant] = {
        normalize_name(item.restaurant_name): item for item in base
    }
    for item in extra:
        key = normalize_name(item.restaurant_name)
        if not key:
            continue
        if key not in by_name:
            by_name[key] = item
        else:
            existing = by_name[key]
            # Merge missing fields without discarding OSM/initial facts
            existing.full_address = existing.full_address or item.full_address
            existing.pin_code = existing.pin_code or item.pin_code
            existing.cuisine = existing.cuisine or item.cuisine
            existing.official_website = existing.official_website or item.official_website
            existing.google_maps_url = existing.google_maps_url or item.google_maps_url
            existing.google_rating = existing.google_rating or item.google_rating
            existing.review_count = existing.review_count or item.review_count
            existing.zomato_url = existing.zomato_url or item.zomato_url
            existing.swiggy_url = existing.swiggy_url or item.swiggy_url
            existing.facebook_url = existing.facebook_url or item.facebook_url
            existing.instagram_url = existing.instagram_url or item.instagram_url
            existing.opening_date_or_year = existing.opening_date_or_year or item.opening_date_or_year
            seen_phones = {normalize_phone(c.raw_phone) for c in existing.contacts if c.raw_phone}
            for c in item.contacts:
                np = normalize_phone(c.raw_phone)
                if np not in seen_phones or c.email_address:
                    existing.contacts.append(c)
                    if np:
                        seen_phones.add(np)
            seen_owners = {normalize_name(o.full_name) for o in existing.owners}
            for o in item.owners:
                if normalize_name(o.full_name) not in seen_owners:
                    existing.owners.append(o)
                    seen_owners.add(normalize_name(o.full_name))
            existing.evidence.extend(item.evidence)
    return list(by_name.values())
