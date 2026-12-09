"""Historical and intra-run deduplication engine with fuzzy review flagging."""

from __future__ import annotations

from dataclasses import dataclass
from difflib import SequenceMatcher
from typing import Any

from app.database.repositories import DatabaseManager
from app.leads.normalization import (
    is_official_website,
    normalize_address,
    normalize_domain,
    normalize_name,
    normalize_phone,
)


@dataclass
class DedupeMatch:
    status: str  # NEW, EXACT_DUPLICATE, FUZZY_REVIEW
    matched_restaurant_id: str | None = None
    matched_name: str | None = None
    match_reason: str = ""
    similarity_score: float = 0.0


def _similarity(a: str, b: str) -> float:
    if not a or not b:
        return 0.0
    return SequenceMatcher(None, a, b).ratio()


class DeduplicationEngine:
    """Compare candidate restaurants against all historical entities in SQLite."""

    def __init__(self, db: DatabaseManager) -> None:
        self.db = db

    def check_candidate(
        self,
        *,
        name: str,
        locality: str,
        address: str | None = None,
        pin_code: str | None = None,
        phones: list[str] | None = None,
        official_website: str | None = None,
        google_maps_url: str | None = None,
        zomato_url: str | None = None,
        swiggy_url: str | None = None,
        legal_name: str | None = None,
        brand_name: str | None = None,
    ) -> DedupeMatch:
        norm_name = normalize_name(name)
        norm_legal = normalize_name(legal_name)
        norm_brand = normalize_name(brand_name)
        norm_addr = normalize_address(address)
        domain = normalize_domain(official_website) if is_official_website(official_website) else ""
        norm_phones = {p for p in (normalize_phone(x) for x in (phones or [])) if p}

        conn = self.db.connect()
        try:
            # 1. Exact listing URL match (Google Maps / Zomato / Swiggy)
            for col, val in (
                ("google_maps_url", google_maps_url),
                ("zomato_url", zomato_url),
                ("swiggy_url", swiggy_url),
            ):
                if val:
                    row = conn.execute(
                        f"SELECT restaurant_id, restaurant_name FROM restaurant_entities WHERE {col} = ? LIMIT 1",
                        (val.strip(),),
                    ).fetchone()
                    if row:
                        return DedupeMatch(
                            status="EXACT_DUPLICATE",
                            matched_restaurant_id=row["restaurant_id"],
                            matched_name=row["restaurant_name"],
                            match_reason=f"matching_{col}",
                            similarity_score=1.0,
                        )

            # 2. Exact phone match — guard against merging unrelated brands that share a reception/corporate line
            if norm_phones:
                placeholders = ",".join("?" for _ in norm_phones)
                rows = conn.execute(
                    f"""
                    SELECT r.restaurant_id, r.restaurant_name, r.normalized_name, r.normalized_address,
                           r.locality_name, rc.is_direct_owner
                    FROM restaurant_contacts rc
                    JOIN restaurant_entities r ON r.restaurant_id = rc.restaurant_id
                    WHERE rc.normalized_phone IN ({placeholders})
                    """,
                    list(norm_phones),
                ).fetchall()
                for row in rows:
                    name_sim = _similarity(norm_name, row["normalized_name"])
                    same_locality = normalize_name(locality) == normalize_name(row["locality_name"])
                    # Same restaurant if name matches reasonably OR same locality & close address
                    if name_sim >= 0.72 or (same_locality and norm_addr and _similarity(norm_addr, row["normalized_address"] or "") >= 0.75):
                        return DedupeMatch(
                            status="EXACT_DUPLICATE",
                            matched_restaurant_id=row["restaurant_id"],
                            matched_name=row["restaurant_name"],
                            match_reason="matching_phone_and_identity",
                            similarity_score=max(0.85, name_sim),
                        )

            # 3. Official website domain match (same locality / similar name)
            if domain:
                rows = conn.execute(
                    "SELECT restaurant_id, restaurant_name, normalized_name, locality_name FROM restaurant_entities WHERE website_domain = ?",
                    (domain,),
                ).fetchall()
                for row in rows:
                    same_locality = normalize_name(locality) == normalize_name(row["locality_name"])
                    name_sim = _similarity(norm_name, row["normalized_name"])
                    if same_locality and name_sim >= 0.75:
                        return DedupeMatch(
                            status="EXACT_DUPLICATE",
                            matched_restaurant_id=row["restaurant_id"],
                            matched_name=row["restaurant_name"],
                            match_reason="matching_domain_and_locality",
                            similarity_score=max(0.85, name_sim),
                        )

            # 4. Exact normalized name + locality / address or alias match
            candidates_to_check = [norm_name] + [x for x in (norm_legal, norm_brand) if x and x != norm_name]
            existing_rows = conn.execute(
                """
                SELECT r.restaurant_id, r.restaurant_name, r.normalized_name, r.normalized_address,
                       r.locality_name, r.pin_code
                FROM restaurant_entities r
                WHERE LOWER(r.locality_name) = LOWER(?) OR (r.pin_code IS NOT NULL AND r.pin_code = ?)
                """,
                (locality, pin_code or ""),
            ).fetchall()

            best_fuzzy: DedupeMatch | None = None
            for row in existing_rows:
                row_norm = row["normalized_name"]
                best_sim = max(_similarity(c, row_norm) for c in candidates_to_check if c)
                addr_sim = _similarity(norm_addr, row["normalized_address"] or "") if norm_addr and row["normalized_address"] else 0.0

                if best_sim >= 0.93 and (addr_sim >= 0.60 or not norm_addr or not row["normalized_address"]):
                    return DedupeMatch(
                        status="EXACT_DUPLICATE",
                        matched_restaurant_id=row["restaurant_id"],
                        matched_name=row["restaurant_name"],
                        match_reason="exact_normalized_name_locality",
                        similarity_score=best_sim,
                    )
                if best_sim >= 0.78 or (best_sim >= 0.65 and addr_sim >= 0.80):
                    if not best_fuzzy or best_sim > best_fuzzy.similarity_score:
                        best_fuzzy = DedupeMatch(
                            status="FUZZY_REVIEW",
                            matched_restaurant_id=row["restaurant_id"],
                            matched_name=row["restaurant_name"],
                            match_reason=f"fuzzy_name_similarity_{best_sim:.2f}",
                            similarity_score=best_sim,
                        )

            # Check aliases table too
            alias_rows = conn.execute(
                """
                SELECT r.restaurant_id, r.restaurant_name, r.locality_name
                FROM restaurant_aliases a
                JOIN restaurant_entities r ON r.restaurant_id = a.restaurant_id
                WHERE a.normalized_alias = ? AND LOWER(r.locality_name) = LOWER(?)
                LIMIT 1
                """,
                (norm_name, locality),
            ).fetchall()
            if alias_rows:
                row = alias_rows[0]
                return DedupeMatch(
                    status="EXACT_DUPLICATE",
                    matched_restaurant_id=row["restaurant_id"],
                    matched_name=row["restaurant_name"],
                    match_reason="matching_brand_alias",
                    similarity_score=0.98,
                )

            if best_fuzzy:
                return best_fuzzy
            return DedupeMatch(status="NEW")
        finally:
            conn.close()
