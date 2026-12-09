"""Tests for Excel export/validation, Gmail state machine, scheduler recovery, and web dashboard."""

from __future__ import annotations

import json
from datetime import datetime
from zoneinfo import ZoneInfo

import openpyxl

from app.database.repositories import AcuityRepository, new_id, now_ist_iso
from app.email.gmail_delivery import GmailDeliveryService, build_daily_report_email
from app.reports.excel_export import generate_daily_and_master_workbooks
from app.reports.validation import validate_workbook
from app.scheduler.jobs import JobCoordinator, single_instance_lock
from app.security.sanitizers import sanitize_excel_cell, sanitize_excel_phone
from app.web.routes import create_app

IST = ZoneInfo("Asia/Kolkata")


def _seed_synthetic_lead(db, run_id: str) -> str:
    now = now_ist_iso()
    rid = "RST_SYN_1"
    with db.transaction() as tx:
        tx.execute(
            """
            INSERT INTO restaurant_entities(
                restaurant_id, canonical_business_id, lead_id, area_id, locality_name,
                restaurant_name, normalized_name, business_category, cuisine,
                operational_status, full_address, normalized_address, pin_code,
                official_website, google_maps_url, qualification_status, verification_status,
                first_discovered_run_id, last_verified_at, created_at, updated_at
            ) VALUES (?, 'BIZ_SYN', 'ACU-00001', 'KOL-001', 'Sodepur',
                      '=CMD|calc', 'synthetic cafe', 'Cafe', 'Cafe, Bakery',
                      'OPERATIONAL', 'Station Road, Sodepur', 'station road sodepur', '700110',
                      'https://synthetic.example.com', 'https://maps.google.com/?q=sodepur',
                      'QUALIFIED', 'CORROBORATED', ?, ?, ?, ?)
            """,
            (rid, run_id, now, now, now),
        )
        tx.execute(
            """
            INSERT INTO business_owners(
                owner_id, restaurant_id, full_name, normalized_name, designation,
                direct_business_phone, normalized_direct_phone, verification_status,
                confidence, created_at, updated_at
            ) VALUES ('OWN_1', ?, 'Riya Das', 'riya das', 'Founder',
                      '+919830055555', '+919830055555', 'CORROBORATED', 0.9, ?, ?)
            """,
            (rid, now, now),
        )
        tx.execute(
            """
            INSERT INTO restaurant_contacts(
                contact_id, restaurant_id, owner_id, contact_purpose, is_direct_owner,
                raw_phone, normalized_phone, whatsapp_advertised, whatsapp_number,
                email_address, verification_status, source_url, last_checked_at,
                is_primary, suppressed, created_at, updated_at
            ) VALUES ('CNT_SYN_1', ?, 'OWN_1', 'direct_owner', 1,
                      '09830055555', '+919830055555', 1, '+919830055555',
                      'contact@synthetic.example.com', 'CORROBORATED', 'https://synthetic.example.com',
                      ?, 1, 0, ?, ?)
            """,
            (rid, now, now, now),
        )
        tx.execute(
            """
            INSERT INTO lead_scores(
                score_id, run_id, restaurant_id, owner_identity_pts, direct_owner_contact_pts,
                verified_restaurant_contact_pts, website_digital_opportunity_pts,
                erp_crm_pos_automation_pts, recent_opening_expansion_pts,
                other_growth_opportunities_pts, total_score, lead_priority, scored_at
            ) VALUES ('SCR_SYN_1', ?, ?, 15, 20, 10, 20, 15, 0, 10, 90, 'HOT', ?)
            """,
            (run_id, rid, now),
        )
        tx.execute(
            """
            INSERT INTO sales_messages(
                message_id, run_id, restaurant_id, whatsapp_draft, email_subject,
                email_body, cold_call_script, recommended_services_json,
                observed_opportunity, meeting_agenda, proposed_solution,
                followup_strategy, updated_at
            ) VALUES ('MSG_SYN_1', ?, ?, 'Hello Riya', 'Digital Menu Proposal',
                      'Dear Riya, Acuity Software Services Pvt. Ltd.', 'Hello Riya...',
                      '["Digital Menus"]', 'Online ordering gap', '20-min call', 'Digital menu',
                      'Day 1-3-7', ?)
            """,
            (run_id, rid, now),
        )
    return rid


def test_formula_injection_and_excel_generation_validation(isolated_env) -> None:
    cfg, db = isolated_env
    assert sanitize_excel_cell("=SUM(A1:A2)") == "'=SUM(A1:A2)"
    assert sanitize_excel_cell("+cmd|' /C calc'!A0") == "'+cmd|' /C calc'!A0"
    assert sanitize_excel_phone("+919830055555") == "+919830055555"

    repo = AcuityRepository(db)
    run = repo.create_run("2026-12-09", "KOL-001", "Sodepur")
    _seed_synthetic_lead(db, run["run_id"])
    repo.update_run(run["run_id"], status="COMPLETED", total_qualified_leads=1, hot_leads=1)

    daily_p, master_p = generate_daily_and_master_workbooks(cfg, db, run_id=run["run_id"])
    res_daily = validate_workbook(daily_p, expected_lead_count=1)
    res_master = validate_workbook(master_p, expected_lead_count=1)

    assert res_daily.valid, res_daily.errors
    assert res_master.valid, res_master.errors
    assert res_daily.sheet_count == 11

    wb = openpyxl.load_workbook(str(daily_p), data_only=False)
    ws = wb["RESTAURANT MASTER"]
    # Formula payload must be escaped with leading apostrophe
    assert str(ws["C2"].value).startswith("'=")
    # Phone stored strictly as text
    assert ws["I2"].data_type == "s"
    assert ws["I2"].number_format == "@"


def test_gmail_delivery_state_and_dedupe(isolated_env) -> None:
    cfg, db = isolated_env
    repo = AcuityRepository(db)
    run = repo.create_run("2026-12-09", "KOL-001", "Sodepur")
    _seed_synthetic_lead(db, run["run_id"])
    daily_p, _ = generate_daily_and_master_workbooks(cfg, db, run_id=run["run_id"])

    svc = GmailDeliveryService(cfg, db)
    # Missing OAuth credentials -> AUTH_REQUIRED (never claims success)
    res = svc.deliver_daily_report(run_id=run["run_id"], attachment_path=daily_p)
    assert res["delivery_state"] == "AUTH_REQUIRED"

    # Simulate DELIVERED record -> prevents duplicate send
    with db.transaction() as tx:
        tx.execute(
            "UPDATE email_delivery SET delivery_state = 'DELIVERED', gmail_message_id = 'gm_abc' WHERE run_id = ?",
            (run["run_id"],),
        )
    res2 = svc.deliver_daily_report(run_id=run["run_id"], attachment_path=daily_p)
    assert res2["delivery_state"] == "DELIVERED"
    assert res2["already_delivered"] is True

    subj, body, msg = build_daily_report_email(
        run=run,
        opp_counts={"website": 1, "erp_crm_pos": 1, "ai": 1},
        recipient="sales@acuitysoftwareservices.com",
        attachment_path=daily_p,
    )
    assert "Sodepur" in subj
    assert "Acuity Software Services Pvt. Ltd." in body
    assert len(list(msg.iter_attachments())) == 1


def test_scheduler_locking_and_missed_run_detection(isolated_env) -> None:
    cfg, db = isolated_env
    coord = JobCoordinator(cfg, db)

    with single_instance_lock(coord.job_lock_path, blocking=False) as got1:
        assert got1 is True
        with single_instance_lock(coord.job_lock_path, blocking=False) as got2:
            assert got2 is False

    # Past 09:00 IST on same day without canonical run -> catchup triggered
    late_morning = datetime(2026, 12, 9, 10, 30, tzinfo=IST)
    missed = coord.check_missed_daily_run(now_dt=late_morning)
    assert missed is not None
    assert missed["action"] == "catchup"
    assert missed["locality"] == "Sodepur"

    # Interrupted run -> resume action
    repo = AcuityRepository(db)
    run = repo.create_run("2026-12-09", "KOL-001", "Sodepur")
    repo.update_run(run["run_id"], status="PAUSED")
    resumed = coord.check_missed_daily_run(now_dt=late_morning)
    assert resumed is not None
    assert resumed["action"] == "resume"
    assert resumed["run_id"] == run["run_id"]


def test_web_dashboard_auth_csrf_routes_and_suppression(isolated_env) -> None:
    cfg, db = isolated_env
    repo = AcuityRepository(db)
    run = repo.create_run("2026-12-09", "KOL-001", "Sodepur")
    rid = _seed_synthetic_lead(db, run["run_id"])

    app = create_app(cfg, db)
    client = app.test_client()

    # Unauthenticated redirect to /login
    r_unauth = client.get("/")
    assert r_unauth.status_code == 302
    assert "/login" in r_unauth.location

    # Fetch login CSRF token & reject invalid password
    login_page = client.get("/login").get_data(as_text=True)
    import re

    m = re.search(r'name="csrf_token"\s+value="([^"]+)"', login_page)
    assert m
    csrf = m.group(1)

    bad = client.post("/login", data={"csrf_token": csrf, "username": "admin", "password": "wrong"})
    assert bad.status_code == 401

    ok_login = client.post(
        "/login",
        data={"csrf_token": csrf, "username": "admin", "password": "TestPass123!"},
        follow_redirects=True,
    )
    assert ok_login.status_code == 200
    assert "Executive Overview" in ok_login.get_data(as_text=True)

    # All navigation pages respond 200
    for route in (
        "/",
        "/leads/today",
        "/leads",
        "/contacts",
        "/leads/hot",
        "/audits",
        "/opportunities",
        "/competitors",
        "/pitches",
        "/coverage",
        "/reports",
        "/email",
        "/jobs",
        "/activity",
        "/health",
        "/settings",
        f"/leads/{rid}",
    ):
        resp = client.get(route)
        assert resp.status_code == 200, f"Route {route} failed with {resp.status_code}"

    # Verify CSRF blocks POST without token
    detail_html = client.get(f"/leads/{rid}").get_data(as_text=True)
    m2 = re.search(r'name="csrf_token"\s+value="([^"]+)"', detail_html)
    assert m2
    session_csrf = m2.group(1)
    assert "https://wa.me/919830055555" in detail_html

    no_csrf = client.post(f"/leads/{rid}/suppress", data={"contact_value": "+919830055555"})
    assert no_csrf.status_code == 403

    # Suppressing contact disables wa.me compose link!
    sup_resp = client.post(
        f"/leads/{rid}/suppress",
        data={"csrf_token": session_csrf, "contact_value": "+919830055555", "contact_type": "phone"},
        follow_redirects=True,
    )
    assert sup_resp.status_code == 200
    after_html = sup_resp.get_data(as_text=True)
    assert "https://wa.me/919830055555" not in after_html
    assert "SUPPRESSED" in after_html
