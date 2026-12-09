"""Public-source restaurant discovery via OpenStreetMap Overpass and Antigravity web research."""

from __future__ import annotations

import json
import threading
from typing import Any

import requests

from app.ai.antigravity_client import AntigravityClient
from app.config import AppConfig, load_prompts
from app.database.models import ContactInput, DiscoveredRestaurant, DiscoveryBatchOutput, EvidenceInput
from app.leads.normalization import normalize_name
from app.security.sanitizers import sanitize_untrusted_text


def discover_via_osm(
    locality_name: str,
    user_agent: str,
    timeout: int = 12,
    radius_meters: int = 2500,
) -> list[DiscoveredRestaurant]:
    """Query permitted OpenStreetMap Nominatim + Overpass API mirrors for restaurants in locality."""
    session = requests.Session()
    session.headers.update({"User-Agent": user_agent})

    lat = lon = None
    for q in (
        f"{locality_name}, West Bengal, India",
        f"{locality_name}, Kolkata, West Bengal, India",
    ):
        try:
            nom = session.get(
                "https://nominatim.openstreetmap.org/search",
                params={"q": q, "format": "json", "limit": 1},
                timeout=timeout,
            )
            if nom.status_code == 200:
                places = nom.json()
                if places:
                    lat = float(places[0]["lat"])
                    lon = float(places[0]["lon"])
                    break
        except Exception:
            continue
    if lat is None or lon is None:
        return []

    overpass_query = f"""
    [out:json][timeout:18];
    (
      node["amenity"~"restaurant|cafe|fast_food|bakery|bar|pub|food_court|ice_cream"](around:{radius_meters},{lat},{lon});
      way["amenity"~"restaurant|cafe|fast_food|bakery|bar|pub|food_court|ice_cream"](around:{radius_meters},{lat},{lon});
    );
    out center tags;
    """
    elements: list[dict[str, Any]] = []
    for ov_url in (
        "https://overpass-api.de/api/interpreter",
        "https://overpass.kumi.systems/api/interpreter",
        "https://overpass.private.coffee/api/interpreter",
    ):
        try:
            ov = session.post(
                ov_url,
                data={"data": overpass_query},
                timeout=max(timeout, 20),
            )
            if ov.status_code == 200:
                elements = ov.json().get("elements", [])
                break
        except Exception:
            continue
    if not elements:
        return []

    results: list[DiscoveredRestaurant] = []
    seen_names: set[str] = set()
    for el in elements:
        tags = el.get("tags") or {}
        name = (tags.get("name") or "").strip()
        if not name:
            continue
        norm = normalize_name(name)
        if norm in seen_names:
            continue
        seen_names.add(norm)

        osm_type = el.get("type", "node")
        osm_id = el.get("id")
        osm_url = f"https://www.openstreetmap.org/{osm_type}/{osm_id}"
        addr_parts = [
            tags.get("addr:housenumber"),
            tags.get("addr:street"),
            tags.get("addr:suburb") or tags.get("addr:neighbourhood") or locality_name,
            tags.get("addr:city") or "Kolkata",
            tags.get("addr:postcode"),
        ]
        full_addr = ", ".join(p.strip() for p in addr_parts if p and str(p).strip())
        phone = tags.get("phone") or tags.get("contact:phone") or tags.get("contact:mobile")
        website = tags.get("website") or tags.get("contact:website")
        email = tags.get("email") or tags.get("contact:email")

        contacts: list[ContactInput] = []
        if phone:
            contacts.append(
                ContactInput(
                    raw_phone=str(phone),
                    contact_purpose="general_business",
                    is_direct_owner=False,
                    email_address=str(email) if email else None,
                    source_url=osm_url,
                    attribution_note="Published in OpenStreetMap POI tags",
                )
            )
        evidence = [
            EvidenceInput(
                field_being_verified="business_identity",
                observed_value=f"{name} ({tags.get('amenity', 'restaurant')})",
                original_source_url=osm_url,
                source_type="openstreetmap",
                short_observation="OpenStreetMap restaurant POI record",
                verification_status="SINGLE_PUBLIC_SOURCE",
                attribution_confidence=0.8,
            )
        ]
        results.append(
            DiscoveredRestaurant(
                restaurant_name=name,
                business_category=str(tags.get("amenity", "restaurant")).replace("_", " ").title(),
                cuisine=tags.get("cuisine"),
                full_address=full_addr or locality_name,
                locality=locality_name,
                pin_code=tags.get("addr:postcode"),
                official_website=website,
                contacts=contacts,
                evidence=evidence,
            )
        )
    return results


def discover_via_antigravity(
    client: AntigravityClient,
    config: AppConfig,
    *,
    locality_info: dict[str, Any],
    existing_names: list[str],
    run_id: str,
    pass_number: int = 1,
    cancel_event: threading.Event | None = None,
) -> tuple[DiscoveryBatchOutput, dict[str, Any]]:
    """Run Antigravity CLI web discovery for restaurants in the target locality."""
    prompts = load_prompts(config.project_root)
    research_rules = prompts.get("restaurant_research", "")
    verification_rules = prompts.get("contact_verification", "")

    loc_name = locality_info["name"]
    alt_names = locality_info.get("alternative_names") or []
    pin_codes = locality_info.get("pin_codes") or []
    zone = locality_info.get("zone") or "Greater Kolkata"

    exclude_hint = ""
    if existing_names:
        safe_names = [sanitize_untrusted_text(n, 80) for n in existing_names[:45]]
        exclude_hint = (
            "Already discovered restaurants in this locality (DO NOT omit them if you can enrich missing phones/owners, "
            "or focus on discovering NEW ones not in this list): "
            + ", ".join(safe_names)
        )

    focus_instruction = (
        f"Conduct comprehensive web discovery across major roads, station roads, markets, commercial complexes, "
        f"and food hubs in {loc_name} (aliases: {', '.join(alt_names)}; PINs: {', '.join(pin_codes)}; zone: {zone}). "
        f"Search Google Maps/Business listings, Zomato, Swiggy, Justdial, Tripadvisor, Restaurant Guru, Facebook, Instagram, and local news. "
        f"For EVERY restaurant, actively search and include its full commercial street address (`full_address`), PIN code (`pin_code`), "
        f"published business telephone number(s) in `contacts` (exact string as published + `source_url`), Google rating/review count, "
        f"any publicly named owner/founder/manager, and official website or Zomato/Swiggy/Justdial/Maps URL. "
        f"Target 25-30 genuine currently operating restaurants/cafes/bakeries/biryani outlets/cloud kitchens in {loc_name}."
        if pass_number == 1
        else f"Conduct a SECOND broader discovery pass across side streets, residential-commercial lanes, cafes, dessert parlours, bakeries, biryani/Chinese corners, cloud kitchens, and recently opened eateries in {loc_name} ({', '.join(pin_codes)}) to discover additional genuine restaurants NOT listed in existing_names. Include full street addresses, published phone numbers in `contacts`, and public source URLs for every business."
    )

    prompt = (
        f"{research_rules}\n\n{verification_rules}\n\n"
        f"## Current Task\n"
        f"Target Locality: {loc_name}\n"
        f"Pass: {pass_number}\n"
        f"{focus_instruction}\n\n"
        f"{exclude_hint}\n\n"
        f"Return strictly structured JSON matching the schema. Only include businesses physically located in {loc_name} "
        f"that are NOT permanently closed and have factual public source URLs."
    )

    result, resp = client.run_structured(
        prompt,
        DiscoveryBatchOutput,
        stage_name=f"discovery_pass_{pass_number}",
        run_id=run_id,
        allow_web_research=True,
        cancel_event=cancel_event,
    )
    meta = {
        "conversation_id": resp.conversation_id,
        "duration_seconds": resp.duration_seconds,
        "usage": resp.usage,
    }
    return result, meta
