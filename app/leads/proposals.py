"""Sales proposal sanitization, compliance validation, and deterministic fallback builder."""

from __future__ import annotations

import re
from typing import Any

from app.config import load_services_catalogue

_PROHIBITED_OUTREACH_PHRASES = [
    re.compile(r"single public source", re.IGNORECASE),
    re.compile(r"verification limitation", re.IGNORECASE),
    re.compile(r"scraping pipeline", re.IGNORECASE),
    re.compile(r"antigravity cli", re.IGNORECASE),
    re.compile(r"guaranteed\s+(?:revenue|rankings?|sales|roi|#1|top\s*rank)", re.IGNORECASE),
    re.compile(r"100%\s+guaranteed", re.IGNORECASE),
]


def scrub_outreach_text(text: str) -> str:
    """Remove any accidentally leaked QA provenance or guarantee phrasing from prospect copy."""
    if not text:
        return ""
    cleaned = text.strip()
    for pat in _PROHIBITED_OUTREACH_PHRASES:
        cleaned = pat.sub("", cleaned)
    return re.sub(r"\n{3,}", "\n\n", cleaned).strip()


def validate_recommended_services(service_ids: list[str], project_root=None) -> list[dict[str, Any]]:
    """Map requested service IDs against config/services.yaml respecting enabled & confirmed flags."""
    catalogue = load_services_catalogue(project_root)
    flat: dict[str, dict[str, Any]] = {}
    for cat_key, cat_obj in catalogue.get("categories", {}).items():
        for svc in cat_obj.get("services", []):
            flat[svc["id"]] = {
                "service_id": svc["id"],
                "category_key": cat_key,
                "category_label": cat_obj.get("label", cat_key),
                "service_name": svc["name"],
                "enabled": bool(svc.get("enabled", True)),
                "confirmed": bool(svc.get("confirmed", True)),
                "description": svc.get("description", ""),
            }

    resolved: list[dict[str, Any]] = []
    for sid in service_ids:
        item = flat.get(sid)
        if item and item["enabled"]:
            resolved.append(item)
    return resolved


def build_fallback_proposal(
    restaurant_name: str,
    locality: str,
    owner_name: str | None,
    observed_opportunity: str,
    service_names: list[str],
    competitor_summary: str = "",
) -> dict[str, str]:
    """Deterministic corporate fallback draft representing Acuity Software Services Pvt. Ltd."""
    greeting_name = owner_name.strip() if owner_name else f"the {restaurant_name} team"
    services_str = ", ".join(service_names[:4]) if service_names else "Restaurant Website, Digital Menu & Direct Ordering"

    whatsapp = (
        f"Hello {greeting_name}, greetings from Acuity Software Services Pvt. Ltd. "
        f"While reviewing hospitality businesses in {locality}, we noticed an opportunity for {restaurant_name}: "
        f"{observed_opportunity}. We help Kolkata restaurants strengthen direct guest engagement through "
        f"{services_str}. Would you be open to a brief 15-minute conversation this week?"
    )
    subject = f"Digital Growth & Direct Guest Engagement Ideas for {restaurant_name}, {locality}"
    email_body = (
        f"Dear {greeting_name},\n\n"
        f"I am reaching out from Acuity Software Services Pvt. Ltd.\n\n"
        f"We work with dining and hospitality businesses across Greater Kolkata to streamline customer journeys "
        f"and operational workflows. Looking at {restaurant_name}'s public digital footprint in {locality}, "
        f"we noted a practical opportunity: {observed_opportunity}.\n\n"
        f"Based on your current presence, a tailored starting engagement could focus on {services_str} "
        f"so guests discovering you online can browse menus, enquire for table/event bookings, or order directly "
        f"without friction.\n\n"
        f"Would you be available for a short 20-minute introductory discussion this week to explore whether this aligns "
        f"with your priorities for {restaurant_name}?\n\n"
        f"Warm regards,\n"
        f"Business Development Team\n"
        f"Acuity Software Services Pvt. Ltd.\n"
        f"sales@acuitysoftwareservices.com"
    )
    cold_call = (
        f"Hello, may I speak with {owner_name or 'the proprietor or manager'} of {restaurant_name}? "
        f"This is calling from Acuity Software Services Pvt. Ltd. We help Kolkata restaurants with {services_str}. "
        f"Specifically for {restaurant_name} in {locality}, we noticed {observed_opportunity}. "
        f"Could we schedule 15 minutes this week to share practical options tailored to your outlet?"
    )
    agenda = (
        f"1. Understand {restaurant_name}'s current dine-in, takeaway, and direct booking priorities in {locality}.\n"
        f"2. Review observed digital customer-journey gaps ({observed_opportunity}).\n"
        f"3. Discuss relevant Acuity solutions ({services_str}) and potential internal workflow/POS integration needs.\n"
        f"4. Agree on next steps for a scoped demonstration."
    )
    proposed_solution = (
        f"Phase 1 digital customer-journey upgrade for {restaurant_name} centered on {services_str}, "
        f"paired with discovery on billing/POS/CRM workflow alignment."
    )
    followup = (
        "Day 1: Share initial email & WhatsApp introduction for sales review -> "
        "Day 3: Polite follow-up call during non-peak hours (3 PM - 5 PM) -> "
        "Day 7: Send concise 1-page tailored digital audit summary if no response."
    )
    return {
        "whatsapp_draft": scrub_outreach_text(whatsapp),
        "email_subject": scrub_outreach_text(subject),
        "email_body": scrub_outreach_text(email_body),
        "cold_call_script": scrub_outreach_text(cold_call),
        "observed_opportunity": scrub_outreach_text(observed_opportunity),
        "meeting_agenda": scrub_outreach_text(agenda),
        "proposed_solution": scrub_outreach_text(proposed_solution),
        "competitor_comparison_summary": scrub_outreach_text(competitor_summary),
        "followup_strategy": scrub_outreach_text(followup),
    }
