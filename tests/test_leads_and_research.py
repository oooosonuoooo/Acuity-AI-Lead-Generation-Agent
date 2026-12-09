"""Tests for normalization, deduplication, locality rotation, scoring, and outreach validation."""

from __future__ import annotations

from app.database.models import CompetitorItem, ContactInput, DiscoveredRestaurant, EvidenceInput
from app.database.repositories import AcuityRepository, new_id, now_ist_iso
from app.leads.deduplication import DeduplicationEngine
from app.leads.normalization import matches_locality, normalize_phone
from app.leads.proposals import scrub_outreach_text
from app.leads.scoring import calculate_lead_score
from app.research.competitors import save_competitors_for_target
from app.research.verification import evaluate_qualification
from app.scheduler.area_rotation import AreaRotationManager


def test_phone_normalization_rules() -> None:
    assert normalize_phone("+91 98300 12345") == "+919830012345"
    assert normalize_phone("09830012345") == "+919830012345"
    assert normalize_phone("(033) 2565-4321") == "+913325654321"
    assert normalize_phone("1800-123-4567") == "18001234567"
    assert normalize_phone("98XXXXXX10") is None
    assert normalize_phone("123") is None


def test_qualification_gates() -> None:
    good = DiscoveredRestaurant(
        restaurant_name="Synthetic Sodepur Kitchen",
        business_category="Family Restaurant",
        full_address="BT Road, Sodepur, Kolkata 700110",
        locality="Sodepur",
        pin_code="700110",
        contacts=[ContactInput(raw_phone="09830099887", source_url="https://example.com")],
        evidence=[
            EvidenceInput(
                field_being_verified="identity",
                observed_value="Synthetic Sodepur Kitchen",
                original_source_url="https://example.com",
            )
        ],
    )
    ok, code, _ = evaluate_qualification(
        good, target_locality="Sodepur", alt_names=["Sodpur"], pin_codes=["700110", "700114"]
    )
    assert ok and code == "QUALIFIED"

    closed = good.model_copy(update={"operational_status": "Permanently Closed"})
    ok2, code2, _ = evaluate_qualification(
        closed, target_locality="Sodepur", alt_names=[], pin_codes=["700110"]
    )
    assert not ok2 and code2 == "PERMANENTLY_CLOSED"

    no_phone = good.model_copy(update={"contacts": []})
    ok3, code3, _ = evaluate_qualification(
        no_phone, target_locality="Sodepur", alt_names=[], pin_codes=["700110"]
    )
    assert not ok3 and code3 == "NO_USABLE_PHONE"

    outside = good.model_copy(update={"full_address": "Park Street, Kolkata 700016", "locality": "Park Street", "pin_code": "700016"})
    ok4, code4, _ = evaluate_qualification(
        outside, target_locality="Sodepur", alt_names=["Sodpur"], pin_codes=["700110"]
    )
    assert not ok4 and code4 == "OUT_OF_LOCALITY"


def test_deterministic_scoring_weights() -> None:
    b = calculate_lead_score(
        owners=[{"full_name": "Arjun Sen", "verification_status": "CORROBORATED", "direct_business_phone": "+919830011111"}],
        contacts=[{"is_direct_owner": 1, "normalized_phone": "+919830011111", "suppressed": 0}],
        evidence=[{"original_source_url": "https://example.com"}],
        audits=[{"finding_category": "OBSERVED_ISSUE", "observed_finding": "No website", "website_available": 0}],
        opportunities=[
            {"opportunity_type": "business_management_software", "title": "POS"},
            {"opportunity_type": "digital_marketing_and_design", "title": "GBP Optimization"},
        ],
        has_verified_location=True,
        recent_opening_or_expansion=True,
        opening_evidence_text="Opened 2025",
    )
    assert b.owner_identity_pts == 15
    assert b.direct_owner_contact_pts == 20
    assert b.verified_restaurant_contact_pts == 10
    assert b.website_digital_opportunity_pts == 20
    assert b.erp_crm_pos_automation_pts == 15
    assert b.recent_opening_expansion_pts == 10
    assert b.other_growth_opportunities_pts == 10
    assert b.total_score == 100
    assert b.lead_priority == "HOT"

    # Minimal restaurant without owner, direct contact, or expansion -> 40-59 POTENTIAL or LOW
    b2 = calculate_lead_score(
        owners=[],
        contacts=[{"is_direct_owner": 0, "normalized_phone": "+913325651111", "suppressed": 0}],
        evidence=[],
        audits=[{"finding_category": "OBSERVED_ISSUE", "observed_finding": "Missing digital menu", "website_available": 0}],
        opportunities=[],
        has_verified_location=True,
        recent_opening_or_expansion=False,
    )
    assert b2.total_score == 30
    assert b2.lead_priority == "LOW PRIORITY"


def test_deduplication_and_competitor_isolation(isolated_env) -> None:
    cfg, db = isolated_env
    repo = AcuityRepository(db)
    run = repo.create_run("2026-12-09", "KOL-001", "Sodepur")
    now = now_ist_iso()

    # Insert one synthetic entity
    with db.transaction() as tx:
        tx.execute(
            """
            INSERT INTO restaurant_entities(
                restaurant_id, canonical_business_id, lead_id, area_id, locality_name,
                restaurant_name, normalized_name, business_category, full_address,
                normalized_address, pin_code, website_domain, qualification_status,
                first_discovered_run_id, created_at, updated_at
            ) VALUES ('RST_TEST_1', 'BIZ_1', 'ACU-00001', 'KOL-001', 'Sodepur',
                      'Synthetic Spice Garden', 'synthetic spice garden', 'Restaurant',
                      '12 BT Road Sodepur', '12 bt road sodepur', '700110', 'spicegarden.test',
                      'QUALIFIED', ?, ?, ?)
            """,
            (run["run_id"], now, now),
        )
        tx.execute(
            """
            INSERT INTO restaurant_contacts(
                contact_id, restaurant_id, contact_purpose, is_direct_owner,
                raw_phone, normalized_phone, is_primary, suppressed, created_at, updated_at
            ) VALUES ('CNT_1', 'RST_TEST_1', 'general_business', 0, '09830000001', '+919830000001', 1, 0, ?, ?)
            """,
            (now, now),
        )

    deduper = DeduplicationEngine(db)
    # Exact phone + matching name -> duplicate
    m1 = deduper.check_candidate(
        name="Synthetic Spice Garden", locality="Sodepur", phones=["+91 98300 00001"]
    )
    assert m1.status == "EXACT_DUPLICATE"

    # Unrelated business sharing corporate reception phone -> NOT auto-merged
    m2 = deduper.check_candidate(
        name="Completely Different Sweet Shop",
        locality="Sodepur",
        address="99 Station Road",
        phones=["+919830000001"],
    )
    assert m2.status == "NEW"

    # Save out-of-locality competitor -> must NOT increase qualified restaurant count
    save_competitors_for_target(
        db,
        run_id=run["run_id"],
        target_restaurant_id="RST_TEST_1",
        competitors=[
            CompetitorItem(
                competitor_name="Synthetic Peer Panihati",
                locality_name="Panihati",
                source_url="https://example.com/comp",
                dimension_summary="Online Ordering",
                target_observation="No direct ordering",
                competitor_observation="Has web menu",
                opportunity_gap="Add online ordering",
            )
        ],
    )
    assert len(repo.list_qualified_leads()) == 1


def test_locality_rotation_starts_sodepur_and_advances(isolated_env) -> None:
    cfg, db = isolated_env
    rot = AreaRotationManager(cfg, db)
    first = rot.select_next_locality()
    assert first["name"] == "Sodepur"

    rot.mark_locality_covered(
        area_id=first["area_id"],
        run_id="RUN_TEST_1",
        run_date="2026-12-09",
        businesses_discovered=25,
        qualified_leads=20,
        direct_owner_contacts=5,
    )
    second = rot.select_next_locality()
    assert second["name"] == "Panihati"


def test_outreach_scrubbing() -> None:
    dirty = "Single public source shows missing menu. Guaranteed revenue 100% guaranteed via Antigravity CLI!"
    cleaned = scrub_outreach_text(dirty)
    assert "single public source" not in cleaned.lower()
    assert "guaranteed revenue" not in cleaned.lower()
    assert "antigravity cli" not in cleaned.lower()
