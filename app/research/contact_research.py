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
        f"## Targeted Phone, Address & Owner Verification Batch\n"
        f"Locality: {locality_name}, Greater Kolkata\n\n"
        f"CRITICAL INSTRUCTION: Run targeted web searches (such as `\"<Restaurant Name>\" {locality_name} phone number` and `\"<Restaurant Name>\" {locality_name} owner founder`) "
        f"using `search_web` and `read_url` where accessible across Google Maps/Search, Justdial, Zomato, Swiggy, Magicpin, Restaurant Guru, Facebook, Instagram, and official sites.\n"
        f"For EVERY restaurant below:\n"
        f"1. Find its actual publicly published business telephone number(s) (`additional_contacts` with non-empty `raw_phone` exact string as published and `source_url` — NEVER create a contact entry with `raw_phone: null`).\n"
        f"2. Fill `full_address` and `pin_code` if currently missing.\n"
        f"3. Find publicly named owner, founder, proprietor, partner, director, or manager (`owners`) with supporting `source_url`.\n"
        f"4. Note recent opening (2024-2026) or multi-outlet expansion if evidenced.\n"
        f"NEVER fabricate or guess phone digits, emails, or owner names.\n\n"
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
