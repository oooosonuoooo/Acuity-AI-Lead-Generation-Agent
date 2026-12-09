"""Competitor intelligence persistence keeping non-locality peers isolated from daily lead counts."""

from __future__ import annotations

from typing import Any

from app.database.models import CompetitorItem
from app.database.repositories import DatabaseManager, new_id, now_ist_iso
from app.leads.normalization import normalize_name


def save_competitors_for_target(
    db: DatabaseManager,
    *,
    run_id: str,
    target_restaurant_id: str,
    competitors: list[CompetitorItem],
) -> int:
    """Persist comparable competitors and target-vs-competitor comparison records."""
    if not competitors:
        return 0
    now = now_ist_iso()
    saved = 0
    with db.transaction() as tx:
        for comp in competitors[:3]:
            if not comp.competitor_name or not comp.source_url:
                continue
            norm = normalize_name(comp.competitor_name)
            existing = tx.execute(
                "SELECT competitor_id FROM competitor_entities WHERE normalized_name = ? AND LOWER(locality_name) = LOWER(?) LIMIT 1",
                (norm, comp.locality_name),
            ).fetchone()
            if existing:
                comp_id = existing["competitor_id"]
                tx.execute(
                    """
                    UPDATE competitor_entities SET
                        official_website = COALESCE(?, official_website),
                        google_maps_url = COALESCE(?, google_maps_url),
                        google_rating = COALESCE(?, google_rating),
                        review_count = COALESCE(?, review_count),
                        source_url = COALESCE(?, source_url),
                        updated_at = ?
                    WHERE competitor_id = ?
                    """,
                    (
                        comp.official_website,
                        comp.google_maps_url,
                        comp.google_rating,
                        comp.review_count,
                        comp.source_url,
                        now,
                        comp_id,
                    ),
                )
            else:
                comp_id = new_id("CMP")
                # Check if competitor already exists as a historical qualified restaurant entity
                hist = tx.execute(
                    "SELECT restaurant_id FROM restaurant_entities WHERE normalized_name = ? AND LOWER(locality_name) = LOWER(?) LIMIT 1",
                    (norm, comp.locality_name),
                ).fetchone()
                tx.execute(
                    """
                    INSERT INTO competitor_entities(
                        competitor_id, restaurant_name, normalized_name, locality_name,
                        category, cuisine, price_range, official_website, google_maps_url,
                        google_rating, review_count, promoted_restaurant_id, source_url,
                        created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        comp_id,
                        comp.competitor_name,
                        norm,
                        comp.locality_name,
                        comp.category,
                        comp.cuisine,
                        comp.price_range,
                        comp.official_website,
                        comp.google_maps_url,
                        comp.google_rating,
                        comp.review_count,
                        hist["restaurant_id"] if hist else None,
                        comp.source_url,
                        now,
                        now,
                    ),
                )

            rel_exists = tx.execute(
                "SELECT 1 FROM competitor_relationships WHERE target_restaurant_id = ? AND competitor_id = ?",
                (target_restaurant_id, comp_id),
            ).fetchone()
            if not rel_exists:
                tx.execute(
                    """
                    INSERT INTO competitor_relationships(
                        relationship_id, target_restaurant_id, competitor_id, match_basis, created_at
                    ) VALUES (?, ?, ?, ?, ?)
                    """,
                    (
                        new_id("CREL"),
                        target_restaurant_id,
                        comp_id,
                        f"locality={comp.locality_name}; cuisine={comp.cuisine or 'similar'}",
                        now,
                    ),
                )

            tx.execute(
                """
                INSERT INTO competitor_comparisons(
                    comparison_id, run_id, target_restaurant_id, competitor_id,
                    dimension, target_observation, competitor_observation,
                    target_source_url, competitor_source_url, opportunity_gap, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    new_id("CCMP"),
                    run_id,
                    target_restaurant_id,
                    comp_id,
                    comp.dimension_summary,
                    comp.target_observation,
                    comp.competitor_observation,
                    None,
                    comp.source_url,
                    comp.opportunity_gap,
                    now,
                ),
            )
            saved += 1
    return saved
