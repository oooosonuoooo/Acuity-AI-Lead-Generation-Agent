"""Deterministic normalization utilities for names, addresses, phones, and domains."""

from __future__ import annotations

import re
from urllib.parse import urlparse

_AGGREGATOR_HOSTS = {
    "zomato.com",
    "swiggy.com",
    "justdial.com",
    "tripadvisor.com",
    "tripadvisor.in",
    "restaurantguru.com",
    "facebook.com",
    "m.facebook.com",
    "instagram.com",
    "linkedin.com",
    "youtube.com",
    "google.com",
    "maps.google.com",
    "goo.gl",
    "maps.app.goo.gl",
    "magicpin.in",
    "eazydiner.com",
    "dineout.co.in",
    "sulekha.com",
    "indiamart.com",
    "vertexaisearch.cloud.google.com",
}


def normalize_name(name: str | None) -> str:
    if not name:
        return ""
    text = name.lower().strip()
    text = text.replace("&", " and ")
    text = re.sub(r"\b(pvt|private|ltd|limited|llp|inc|the)\b", " ", text)
    text = re.sub(r"[^a-z0-9\s]", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def normalize_address(address: str | None) -> str:
    if not address:
        return ""
    text = address.lower().strip()
    replacements = {
        r"\brd\b": "road",
        r"\bst\b": "street",
        r"\bave\b": "avenue",
        r"\bln\b": "lane",
        r"\bopp\b": "opposite",
        r"\bnr\b": "near",
        r"\bkol\b": "kolkata",
    }
    for pat, rep in replacements.items():
        text = re.sub(pat, rep, text)
    text = re.sub(r"[^a-z0-9\s]", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def normalize_domain(url: str | None) -> str:
    if not url:
        return ""
    candidate = url.strip()
    if "://" not in candidate:
        candidate = "https://" + candidate
    try:
        parsed = urlparse(candidate)
    except ValueError:
        return ""
    host = (parsed.hostname or "").lower().strip()
    if host.startswith("www."):
        host = host[4:]
    return host


def is_official_website(url: str | None) -> bool:
    host = normalize_domain(url)
    if not host or "." not in host:
        return False
    for agg in _AGGREGATOR_HOSTS:
        if host == agg or host.endswith("." + agg):
            return False
    return True


def normalize_phone(raw_phone: str | None) -> str | None:
    """Normalize an Indian or Kolkata restaurant phone number without guessing missing digits."""
    if not raw_phone:
        return None
    raw = str(raw_phone).strip()
    if not raw:
        return None
    # Reject obviously masked/placeholder or all-identical-digit numbers like 9999999999
    if re.search(r"[xX*]{3,}", raw):
        return None

    has_plus = raw.startswith("+")
    digits = re.sub(r"\D", "", raw)
    if not digits or len(set(digits[-10:])) <= 2:
        return None

    # Toll-free Indian numbers
    if len(digits) in (10, 11) and (digits.startswith("1800") or digits.startswith("1860")):
        return digits

    # +91 / 91 prefix with 10 digits
    if len(digits) == 12 and digits.startswith("91"):
        return "+91" + digits[2:]

    # Leading 0 + 10 digits (mobile 098... or Kolkata STD 033...)
    if len(digits) == 11 and digits.startswith("0"):
        return "+91" + digits[1:]

    # 10 digits Indian mobile (starts 6-9) or Kolkata STD without 0 (33 + 8 digits)
    if len(digits) == 10 and (digits[0] in "6789" or digits.startswith("33")):
        return "+91" + digits

    # 8-digit Kolkata landline without STD code: preserve as +9133 only if not truncated?
    # Better: never infer area code unless unambiguous; keep digits if 8-13 digits with '+' if explicitly present
    if 8 <= len(digits) <= 13:
        return ("+" + digits) if has_plus else digits
    return None


def extract_phones_from_text(text: str) -> list[str]:
    """Extract plausible published Indian telephone numbers from HTML/text."""
    if not text:
        return []
    matches = re.findall(
        r"(?:\+91[\s\-]?)?(?:0?33[\s\-]?\d{4}[\s\-]?\d{4}|0?[6-9]\d{4}[\s\-]?\d{5}|1800[\s\-]?\d{3,4}[\s\-]?\d{3,4})",
        text,
    )
    seen: list[str] = []
    for m in matches:
        norm = normalize_phone(m)
        if norm and norm not in seen:
            seen.append(norm)
    return seen


def matches_locality(
    address: str | None,
    candidate_locality: str | None,
    pin_code: str | None,
    target_locality: str,
    alt_names: list[str] | None = None,
    target_pins: list[str] | None = None,
) -> bool:
    """Verify whether a restaurant candidate belongs inside the target locality."""
    norm_target = normalize_name(target_locality)
    cand_loc_norm = normalize_name(candidate_locality)
    addr_norm = normalize_address(address)

    names_to_match = [norm_target] + [normalize_name(a) for a in (alt_names or []) if a]
    names_to_match = [n for n in names_to_match if n]

    if pin_code and target_pins and str(pin_code).strip() in {str(p).strip() for p in target_pins}:
        return True
    if any(n and (n == cand_loc_norm or n in cand_loc_norm or n in addr_norm) for n in names_to_match):
        return True
    # Check if pin code appears inside address
    if target_pins and address:
        for pin in target_pins:
            if str(pin) in address:
                return True
    return False
