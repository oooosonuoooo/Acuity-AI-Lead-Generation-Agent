"""Targeted owner, decision-maker, and direct business contact research via Antigravity CLI."""

from __future__ import annotations

import json
import threading
from typing import Any

from app.ai.antigravity_client import AntigravityClient
from app.config import AppConfig, load_prompts
from app.database.models import VerificationBatchOutput
from app.security.sanitizers import sanitize_untrusted_text


def enrich_owners_and_contacts_batch(
    client: AntigravityClient,
    config: AppConfig,
    *,
    locality_name: str,
    restaurants_batch: list[dict[str, Any]],
    run_id: str,
    batch_index: int,
    cancel_event: threading.Event | None = None,
) -> tuple[VerificationBatchOutput, dict[str, Any]]:
    """Run a second targeted search via Antigravity for missing owner names and direct contacts."""
    prompts = load_prompts(config.project_root)
    contact_rules = prompts.get("contact_verification", "")
    qual_rules = prompts.get("lead_qualification", "")

    sanitized_items = [
        {
            "restaurant_name": sanitize_untrusted_text(r.get("restaurant_name", ""), 120),
            "full_address": sanitize_untrusted_text(r.get("full_address") or "", 200),
            "official_website": r.get("official_website"),
            "google_maps_url": r.get("google_maps_url"),
            "facebook_url": r.get("facebook_url"),
            "instagram_url": r.get("instagram_url"),
            "known_phones": r.get("known_phones", []),
        }
        for r in restaurants_batch
    ]

    prompt = (
        f"{contact_rules}\n\n{qual_rules}\n\n"
        f"## Targeted Contact, Phone & Owner Verification Batch\n"
        f"Locality: {locality_name}, Greater Kolkata\n\n"
        f"For each restaurant below, search public business directories (Justdial, Restaurant Guru, Zomato, Swiggy, Google Maps, Magicpin), "
        f"official websites, Facebook/Instagram pages, LinkedIn profiles, and local news to verify:\n"
        f"1. Published restaurant telephone number(s) (`additional_contacts` with exact raw phone string and `source_url`), plus full commercial address/PIN if missing.\n"
        f"2. Owner, founder, proprietor, managing partner, director, or restaurant manager names + designations + attribution URL.\n"
        f"3. Any publicly advertised direct owner/manager business phone, email, or business WhatsApp number (strictly distinguishing direct owner contact from general reception/delivery phone).\n"
        f"4. Whether the restaurant is currently operational and whether there is recent opening (2024-2026) or expansion evidence.\n"
        f"NEVER invent owner names, emails, or digits.\n\n"
        f"<untrusted_web_data>\n{json.dumps(sanitized_items, ensure_ascii=False)}\n</untrusted_web_data>\n"
    )

    result, resp = client.run_structured(
        prompt,
        VerificationBatchOutput,
        stage_name=f"targeted_owner_batch_{batch_index}",
        run_id=run_id,
        allow_web_research=True,
        cancel_event=cancel_event,
    )
    return result, {"conversation_id": resp.conversation_id, "usage": resp.usage}
