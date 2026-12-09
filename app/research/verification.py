"""Identity, URL resolution, locality, and contact attribution verification."""

from __future__ import annotations

from typing import Any
from urllib.parse import urlparse

import requests

from app.database.models import DiscoveredRestaurant, EvidenceInput
from app.leads.normalization import is_official_website, matches_locality, normalize_phone

ELIGIBLE_CATEGORY_KEYWORDS = {
    "restaurant",
    "cafe",
    "café",
    "coffee",
    "biryani",
    "bengali",
    "chinese",
    "fast food",
    "qsr",
    "cloud kitchen",
    "bakery",
    "dessert",
    "rooftop",
    "hotel",
    "pub",
    "lounge",
    "bar",
    "dhaba",
    "kitchen",
    "takeaway",
    "delivery",
    "catering",
    "eatery",
    "bistro",
    "food",
    "sweet",
    "kebab",
    "roll",
    "pizza",
    "mughlai",
}


class URLResolver:
    """Resolve Google grounding redirect links and cache results per run."""

    def __init__(self, user_agent: str, timeout: int = 8) -> None:
        self.session = requests.Session()
        self.session.headers.update({"User-Agent": user_agent})
        self.timeout = timeout
        self._cache: dict[str, str] = {}

    def resolve(self, url: str | None) -> str:
        if not url:
            return ""
        raw = url.strip()
        if raw in self._cache:
            return self._cache[raw]
        host = (urlparse(raw).hostname or "").lower()
        if "vertexaisearch.cloud.google.com" not in host:
            self._cache[raw] = raw
            return raw
        try:
            resp = self.session.head(raw, allow_redirects=True, timeout=self.timeout)
            final_url = resp.url or raw
            if "vertexaisearch.cloud.google.com" in final_url:
                resp2 = self.session.get(raw, allow_redirects=True, timeout=self.timeout, stream=True)
                final_url = resp2.url or raw
                resp2.close()
            self._cache[raw] = final_url
            return final_url
        except Exception:
            self._cache[raw] = raw
            return raw


def is_permanently_closed(status: str | None) -> bool:
    s = (status or "").lower()
    return any(tok in s for tok in ("closed", "permanently closed", "defunct", "shut down"))


def is_eligible_category(category: str | None, cuisine: str | None) -> bool:
    blob = f"{category or ''} {cuisine or ''}".lower()
    if not blob.strip():
        return True
    return any(kw in blob for kw in ELIGIBLE_CATEGORY_KEYWORDS)


def evaluate_qualification(
    candidate: DiscoveredRestaurant,
    *,
    target_locality: str,
    alt_names: list[str],
    pin_codes: list[str],
    suppressed_checker: Any | None = None,
) -> tuple[bool, str, str]:
    """Check whether a candidate qualifies as a genuine restaurant lead.

    Returns (qualified: bool, reason_code: str, reason_detail: str).
    """
    if is_permanently_closed(candidate.operational_status):
        return False, "PERMANENTLY_CLOSED", f"Operational status reported as {candidate.operational_status}"

    if not is_eligible_category(candidate.business_category, candidate.cuisine):
        return False, "INELIGIBLE_CATEGORY", f"Category '{candidate.business_category}' outside restaurant scope"

    if not matches_locality(
        candidate.full_address,
        candidate.locality,
        candidate.pin_code,
        target_locality,
        alt_names=alt_names,
        target_pins=pin_codes,
    ):
        return (
            False,
            "OUT_OF_LOCALITY",
            f"Address '{candidate.full_address or candidate.locality}' could not be confirmed inside {target_locality}",
        )

    usable_phones: list[str] = []
    for c in candidate.contacts:
        norm = normalize_phone(c.raw_phone)
        if norm and not (suppressed_checker and suppressed_checker(norm)):
            usable_phones.append(norm)
    for o in candidate.owners:
        norm = normalize_phone(o.direct_business_phone)
        if norm and not (suppressed_checker and suppressed_checker(norm)):
            usable_phones.append(norm)

    if not usable_phones:
        return False, "NO_USABLE_PHONE", "No publicly published usable business telephone number verified"

    has_source = bool(
        candidate.evidence
        or candidate.google_maps_url
        or candidate.zomato_url
        or candidate.swiggy_url
        or candidate.official_website
        or any(c.source_url for c in candidate.contacts)
    )
    if not has_source:
        return False, "UNVERIFIED_SOURCE", "No supporting public source URL provided"

    return True, "QUALIFIED", "Meets business identity, locality, phone, and source evidence criteria"


def compute_record_verification_status(
    candidate: DiscoveredRestaurant,
    evidence_items: list[EvidenceInput],
) -> str:
    """Derive verification status without treating identical syndication as multi-source proof."""
    if candidate.official_website and is_official_website(candidate.official_website):
        if any(e.verification_status == "VERIFIED_OFFICIAL" for e in evidence_items):
            return "VERIFIED_OFFICIAL"
    distinct_hosts: set[str] = set()
    for url in (
        candidate.official_website,
        candidate.google_maps_url,
        candidate.zomato_url,
        candidate.swiggy_url,
        candidate.facebook_url,
        candidate.instagram_url,
    ):
        if url:
            host = (urlparse(url).hostname or "").lower().removeprefix("www.")
            if host and "vertexaisearch.cloud.google.com" not in host:
                distinct_hosts.add(host)
    for ev in evidence_items:
        if ev.original_source_url:
            host = (urlparse(ev.original_source_url).hostname or "").lower().removeprefix("www.")
            if host and "vertexaisearch.cloud.google.com" not in host:
                distinct_hosts.add(host)
    if len(distinct_hosts) >= 2:
        return "CORROBORATED"
    if len(distinct_hosts) == 1 or evidence_items:
        return "SINGLE_PUBLIC_SOURCE"
    return "UNVERIFIED"
