"""Deterministic 100-point lead scoring engine for Acuity AI."""

from __future__ import annotations

from typing import Any

from app.database.models import LeadPriority, ScoreBreakdown

VALID_EVIDENCE_STATUSES = {
    "VERIFIED_OFFICIAL",
    "CORROBORATED",
    "SINGLE_PUBLIC_SOURCE",
    "CONFLICTING_INFORMATION",
}


def classify_priority(score: int) -> LeadPriority:
    if score >= 80:
        return "HOT"
    if score >= 60:
        return "WARM"
    if score >= 40:
        return "POTENTIAL"
    return "LOW PRIORITY"


def calculate_lead_score(
    *,
    owners: list[dict[str, Any]],
    contacts: list[dict[str, Any]],
    evidence: list[dict[str, Any]],
    audits: list[dict[str, Any]],
    opportunities: list[dict[str, Any]],
    has_verified_location: bool,
    recent_opening_or_expansion: bool = False,
    opening_evidence_text: str | None = None,
    ai_flags: dict[str, bool] | None = None,
) -> ScoreBreakdown:
    """Deterministically score a qualified restaurant out of 100 using exact rubric weights.

    Weights:
    - Verified owner or decision-maker identity: 15
    - Published direct decision-maker business contact: 20
    - Verified restaurant contact and operating location: 10
    - Evidenced website or digital customer journey opportunity: 20
    - Potential ERP, CRM, POS or automation requirement: 15
    - Recent opening or expansion evidence: 10
    - Other meaningful digital growth opportunities: 10
    """
    ai_flags = ai_flags or {}
    reasons: dict[str, str] = {}
    evidence_refs: list[str] = []

    for ev in evidence:
        url = ev.get("original_source_url")
        if url and url not in evidence_refs:
            evidence_refs.append(url)

    # 1. Verified owner / decision-maker identity (15 pts)
    verified_owners = [
        o
        for o in owners
        if o.get("full_name")
        and o.get("verification_status", "SINGLE_PUBLIC_SOURCE") in VALID_EVIDENCE_STATUSES
    ]
    owner_pts = 15 if verified_owners else 0
    if verified_owners:
        names = ", ".join(o["full_name"] for o in verified_owners[:2])
        reasons["owner_identity"] = f"Identified decision-maker(s): {names}"
    else:
        reasons["owner_identity"] = "No verified owner/decision-maker identity published yet"

    # 2. Published direct decision-maker business contact (20 pts)
    direct_contacts = [
        c
        for c in contacts
        if not c.get("suppressed")
        and c.get("is_direct_owner")
        and (c.get("normalized_phone") or c.get("email_address") or c.get("whatsapp_number"))
    ]
    has_owner_direct_field = any(
        o.get("direct_business_phone") or o.get("public_business_email")
        for o in verified_owners
    )
    direct_pts = 20 if (direct_contacts or has_owner_direct_field) else 0
    if direct_pts:
        reasons["direct_owner_contact"] = "Direct decision-maker contact published with attribution"
    else:
        reasons["direct_owner_contact"] = "Only general/reception restaurant contact available"

    # 3. Verified restaurant contact and operating location (10 pts)
    usable_contacts = [
        c
        for c in contacts
        if not c.get("suppressed") and c.get("normalized_phone")
    ]
    rest_contact_pts = 10 if (usable_contacts and has_verified_location) else 0
    if rest_contact_pts:
        reasons["verified_restaurant_contact"] = "Verified telephone and operating location within target locality"
    else:
        reasons["verified_restaurant_contact"] = "Missing verified telephone or confirmed locality"

    # 4. Evidenced website or digital customer journey opportunity (20 pts)
    digital_issues = [
        a
        for a in audits
        if a.get("finding_category") in ("OBSERVED_ISSUE", "COMPARATIVE_GAP", "POTENTIAL_OPPORTUNITY")
        and (
            not a.get("website_available")
            or not a.get("https_enabled")
            or a.get("mobile_responsive") == 0
            or a.get("direct_online_ordering") == 0
            or a.get("table_reservation_available") == 0
            or a.get("online_menu_available") == 0
            or (a.get("broken_links_count") or 0) > 0
            or "website" in (a.get("observed_finding") or "").lower()
            or "menu" in (a.get("observed_finding") or "").lower()
            or "order" in (a.get("observed_finding") or "").lower()
        )
    ]
    website_opps = [
        opp
        for opp in opportunities
        if opp.get("opportunity_type") in ("website_and_app_development", "website", "digital_journey")
    ]
    website_pts = (
        20
        if (digital_issues or website_opps or ai_flags.get("website_or_digital_opportunity_evidenced"))
        else 0
    )
    if website_pts:
        reasons["website_digital_opportunity"] = (
            digital_issues[0]["observed_finding"][:140]
            if digital_issues
            else "Evidenced digital customer journey gap (website/menu/direct ordering)"
        )
    else:
        reasons["website_digital_opportunity"] = "No digital customer journey gap evidenced"

    # 5. Potential ERP, CRM, POS or automation requirement (15 pts)
    erp_opps = [
        opp
        for opp in opportunities
        if opp.get("opportunity_type")
        in ("business_management_software", "ai_and_workflow_automation", "erp_crm_pos", "automation")
    ]
    erp_pts = (
        15
        if (erp_opps or ai_flags.get("erp_crm_pos_automation_opportunity"))
        else 0
    )
    if erp_pts:
        reasons["erp_crm_pos_automation"] = (
            erp_opps[0]["title"]
            if erp_opps
            else "Potential ERP/CRM/POS or WhatsApp workflow automation opportunity for discovery"
        )
    else:
        reasons["erp_crm_pos_automation"] = "No ERP/CRM/POS/automation requirement flagged"

    # 6. Recent opening or expansion evidence (10 pts)
    expansion_pts = 10 if recent_opening_or_expansion else 0
    if expansion_pts:
        reasons["recent_opening_expansion"] = opening_evidence_text or "Recent opening or multi-outlet expansion evidenced"
    else:
        reasons["recent_opening_expansion"] = "No recent opening or expansion evidence"

    # 7. Other meaningful digital growth opportunities (10 pts)
    growth_opps = [
        opp
        for opp in opportunities
        if opp.get("opportunity_type")
        in ("digital_marketing_and_design", "seo", "local_seo", "social_media", "growth")
    ]
    growth_pts = (
        10
        if (growth_opps or ai_flags.get("other_digital_growth_opportunity"))
        else 0
    )
    if growth_pts:
        reasons["other_growth_opportunities"] = (
            growth_opps[0]["title"]
            if growth_opps
            else "Local SEO, Google Business Profile, review management, or social growth opportunity"
        )
    else:
        reasons["other_growth_opportunities"] = "No secondary digital growth opportunity flagged"

    total = (
        owner_pts
        + direct_pts
        + rest_contact_pts
        + website_pts
        + erp_pts
        + expansion_pts
        + growth_pts
    )
    priority = classify_priority(total)
    return ScoreBreakdown(
        owner_identity_pts=owner_pts,
        direct_owner_contact_pts=direct_pts,
        verified_restaurant_contact_pts=rest_contact_pts,
        website_digital_opportunity_pts=website_pts,
        erp_crm_pos_automation_pts=erp_pts,
        recent_opening_expansion_pts=expansion_pts,
        other_growth_opportunities_pts=growth_pts,
        total_score=total,
        lead_priority=priority,
        component_reasons=reasons,
        evidence_refs=evidence_refs,
    )
