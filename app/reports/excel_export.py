"""11-worksheet branded Excel workbook generator and historical importer."""

from __future__ import annotations

import json
import os
import re
import tempfile
from datetime import datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import openpyxl
from openpyxl.chart import BarChart, Reference
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

from app.config import AppConfig
from app.database.repositories import AcuityRepository, DatabaseManager, new_id, now_ist_iso
from app.leads.deduplication import DeduplicationEngine
from app.leads.normalization import normalize_address, normalize_domain, normalize_name, normalize_phone
from app.security.sanitizers import sanitize_excel_cell, sanitize_excel_phone

IST = ZoneInfo("Asia/Kolkata")

SHEET_NAMES = [
    "DAILY DASHBOARD",
    "RESTAURANT MASTER",
    "OWNER AND CONTACT DIRECTORY",
    "DIGITAL AUDIT",
    "SALES OPPORTUNITIES",
    "PERSONALIZED SALES PITCHES",
    "COMPETITOR ANALYSIS",
    "SOURCES AND VERIFICATION",
    "AREA COVERAGE HISTORY",
    "LEAD HISTORY",
    "EXCLUDED AND PENDING LEADS",
]

NAVY_HEADER_FILL = PatternFill(start_color="0F172A", end_color="0F172A", fill_type="solid")
SUBHEADER_FILL = PatternFill(start_color="1E293B", end_color="1E293B", fill_type="solid")
ALT_ROW_FILL = PatternFill(start_color="F8FAFC", end_color="F8FAFC", fill_type="solid")
WHITE_FILL = PatternFill(start_color="FFFFFF", end_color="FFFFFF", fill_type="solid")

PRIORITY_FILLS = {
    "HOT": PatternFill(start_color="DCFCE7", end_color="DCFCE7", fill_type="solid"),
    "WARM": PatternFill(start_color="FEF9C3", end_color="FEF9C3", fill_type="solid"),
    "POTENTIAL": PatternFill(start_color="FFEDD5", end_color="FFEDD5", fill_type="solid"),
    "LOW PRIORITY": PatternFill(start_color="F1F5F9", end_color="F1F5F9", fill_type="solid"),
}
PRIORITY_FONTS = {
    "HOT": Font(name="Calibri", size=10, bold=True, color="166534"),
    "WARM": Font(name="Calibri", size=10, bold=True, color="854D0E"),
    "POTENTIAL": Font(name="Calibri", size=10, bold=True, color="9A3412"),
    "LOW PRIORITY": Font(name="Calibri", size=10, bold=True, color="334155"),
}

HEADER_FONT = Font(name="Calibri", size=10, bold=True, color="FFFFFF")
TITLE_FONT = Font(name="Calibri", size=14, bold=True, color="FFFFFF")
BODY_FONT = Font(name="Calibri", size=10, color="0F172A")
LINK_FONT = Font(name="Calibri", size=10, color="2563EB", underline="single")
THIN_BORDER = Border(
    left=Side(style="thin", color="CBD5E1"),
    right=Side(style="thin", color="CBD5E1"),
    top=Side(style="thin", color="CBD5E1"),
    bottom=Side(style="thin", color="CBD5E1"),
)

RESTAURANT_MASTER_HEADERS = [
    "Lead ID",
    "Collection Date",
    "Restaurant Name",
    "Legal Business Name",
    "Restaurant Category",
    "Cuisine",
    "Owner Name",
    "Designation",
    "Direct Owner Business Phone",
    "Restaurant Phone",
    "Additional Business Phones",
    "Public Business WhatsApp",
    "Email Address",
    "Website",
    "Full Address",
    "Locality",
    "PIN Code",
    "Google Maps URL",
    "Rating",
    "Review Count",
    "Instagram",
    "Facebook",
    "Zomato",
    "Swiggy",
    "Operational Status",
    "Website Status",
    "Digital Audit Findings",
    "Potential Business Requirements",
    "Recommended Services",
    "Lead Score",
    "Lead Priority",
    "Verification Status",
    "Source URLs",
    "Last Verified Date",
    "Sales Follow-up Status",
    "Notes",
]

PHONE_HEADER_KEYWORDS = ("phone", "whatsapp", "published value")


def _safe_filename_locality(locality: str) -> str:
    return re.sub(r"[^A-Za-z0-9]+", "_", locality.strip()).strip("_") or "Kolkata"


def _is_url(value: Any) -> bool:
    if not isinstance(value, str):
        return False
    low = value.strip().lower()
    return low.startswith("http://") or low.startswith("https://")


def _write_table_sheet(
    ws: openpyxl.worksheet.worksheet.Worksheet,
    headers: list[str],
    rows: list[list[Any]],
    *,
    priority_col_idx: int | None = None,
    phone_col_indices: set[int] | None = None,
) -> None:
    phone_cols = phone_col_indices or {
        idx + 1 for idx, h in enumerate(headers) if any(k in h.lower() for k in PHONE_HEADER_KEYWORDS)
    }

    ws.append(headers)
    for col_idx in range(1, len(headers) + 1):
        cell = ws.cell(row=1, column=col_idx)
        cell.fill = NAVY_HEADER_FILL
        cell.font = HEADER_FONT
        cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        cell.border = THIN_BORDER
    ws.row_dimensions[1].height = 28

    for r_offset, raw_row in enumerate(rows, start=2):
        fill = ALT_ROW_FILL if r_offset % 2 == 1 else WHITE_FILL
        priority_val = (
            str(raw_row[priority_col_idx - 1]).upper()
            if priority_col_idx and priority_col_idx <= len(raw_row)
            else ""
        )
        for c_idx, val in enumerate(raw_row, start=1):
            cell = ws.cell(row=r_offset, column=c_idx)
            if c_idx in phone_cols:
                safe_phone = sanitize_excel_phone(None if val is None else str(val))
                cell.value = safe_phone
                cell.data_type = "s"
                cell.number_format = "@"
            else:
                safe_val = sanitize_excel_cell(val)
                cell.value = safe_val
                if _is_url(safe_val):
                    cell.hyperlink = str(safe_val)
                    cell.font = LINK_FONT
                else:
                    cell.font = BODY_FONT
            if priority_col_idx and c_idx == priority_col_idx and priority_val in PRIORITY_FILLS:
                cell.fill = PRIORITY_FILLS[priority_val]
                cell.font = PRIORITY_FONTS[priority_val]
            else:
                cell.fill = fill
            cell.alignment = Alignment(vertical="top", wrap_text=True)
            cell.border = THIN_BORDER
        ws.row_dimensions[r_offset].height = 24

    ws.freeze_panes = "A2"
    last_col = get_column_letter(len(headers))
    last_row = max(1, len(rows) + 1)
    ws.auto_filter.ref = f"A1:{last_col}{last_row}"

    # Set readable column widths
    for c_idx, h in enumerate(headers, start=1):
        max_len = len(h) + 4
        for r in rows[:80]:
            if c_idx - 1 < len(r) and r[c_idx - 1] is not None:
                line_len = max((len(part) for part in str(r[c_idx - 1]).splitlines()), default=0)
                max_len = max(max_len, min(line_len + 3, 48))
        ws.column_dimensions[get_column_letter(c_idx)].width = max(13, min(max_len, 48))


def _build_dashboard_sheet(
    ws: openpyxl.worksheet.worksheet.Worksheet,
    *,
    summary: dict[str, Any],
    opportunity_counts: dict[str, int],
) -> None:
    ws.merge_cells("A1:D1")
    ws["A1"] = "Acuity Software Services Pvt. Ltd. — Daily Restaurant Lead Intelligence"
    ws["A1"].fill = NAVY_HEADER_FILL
    ws["A1"].font = TITLE_FONT
    ws["A1"].alignment = Alignment(horizontal="left", vertical="center", indent=1)
    ws.row_dimensions[1].height = 34

    ws.merge_cells("A2:D2")
    ws["A2"] = f"Report Scope: {summary['scope_label']} | Generated: {summary['generated_at']}"
    ws["A2"].fill = SUBHEADER_FILL
    ws["A2"].font = HEADER_FONT
    ws["A2"].alignment = Alignment(horizontal="left", vertical="center", indent=1)
    ws.row_dimensions[2].height = 22

    metrics_rows = [
        ("Research Date", summary["research_date"]),
        ("Selected Locality", summary["selected_locality"]),
        ("Total Businesses Researched", summary["total_businesses_researched"]),
        ("Total Restaurants Discovered", summary["total_restaurants_discovered"]),
        ("Total Qualified Leads", summary["total_qualified_leads"]),
        ("Verified Owner Identities", summary["verified_owner_identities"]),
        ("Verified Direct Owner Business Numbers", summary["verified_direct_owner_numbers"]),
        ("General Restaurant Contacts", summary["general_restaurant_contacts"]),
        ("HOT Leads (80-100)", summary["hot_leads"]),
        ("WARM Leads (60-79)", summary["warm_leads"]),
        ("POTENTIAL Leads (40-59)", summary["potential_leads"]),
        ("LOW PRIORITY Leads (0-39)", summary["low_priority_leads"]),
        ("Website Opportunities", summary["website_opportunities"]),
        ("ERP Opportunities", summary["erp_opportunities"]),
        ("CRM Opportunities", summary["crm_opportunities"]),
        ("POS Opportunities", summary["pos_opportunities"]),
        ("AI Automation Opportunities", summary["ai_automation_opportunities"]),
        ("Duplicates Excluded", summary["duplicates_excluded"]),
        ("Research Limitations", summary["research_limitations"]),
        ("Email Delivery Status", summary["email_delivery_status"]),
    ]

    ws.append(["KPI Metric", "Value", "Notes / Context", ""])
    for col in range(1, 4):
        c = ws.cell(row=3, column=col)
        c.fill = NAVY_HEADER_FILL
        c.font = HEADER_FONT
        c.border = THIN_BORDER

    for idx, (label, val) in enumerate(metrics_rows, start=4):
        c1 = ws.cell(row=idx, column=1, value=sanitize_excel_cell(label))
        c2 = ws.cell(row=idx, column=2, value=sanitize_excel_cell(val))
        c3 = ws.cell(row=idx, column=3, value="Acuity Verified Metric")
        fill = ALT_ROW_FILL if idx % 2 == 0 else WHITE_FILL
        for c in (c1, c2, c3):
            c.fill = fill
            c.font = BODY_FONT
            c.border = THIN_BORDER
            c.alignment = Alignment(vertical="center", wrap_text=True)
        c1.font = Font(name="Calibri", size=10, bold=True, color="0F172A")

    # Priority distribution helper table for Chart 1
    ws["F3"] = "Priority Tier"
    ws["G3"] = "Lead Count"
    for col in (6, 7):
        ws.cell(row=3, column=col).fill = NAVY_HEADER_FILL
        ws.cell(row=3, column=col).font = HEADER_FONT

    tier_rows = [
        ("HOT", summary["hot_leads"]),
        ("WARM", summary["warm_leads"]),
        ("POTENTIAL", summary["potential_leads"]),
        ("LOW PRIORITY", summary["low_priority_leads"]),
    ]
    for offset, (tier, cnt) in enumerate(tier_rows, start=4):
        ws.cell(row=offset, column=6, value=tier).border = THIN_BORDER
        ws.cell(row=offset, column=7, value=cnt).border = THIN_BORDER

    chart1 = BarChart()
    chart1.type = "col"
    chart1.title = "Lead Priority Distribution"
    chart1.y_axis.title = "Leads"
    chart1.x_axis.title = "Tier"
    data_ref = Reference(ws, min_col=7, min_row=3, max_row=7)
    cats_ref = Reference(ws, min_col=6, min_row=4, max_row=7)
    chart1.add_data(data_ref, titles_from_data=True)
    chart1.set_categories(cats_ref)
    chart1.legend = None
    chart1.height = 8
    chart1.width = 13
    ws.add_chart(chart1, "F9")

    # Opportunity distribution helper table for Chart 2
    ws["I3"] = "Service Category"
    ws["J3"] = "Opportunities"
    for col in (9, 10):
        ws.cell(row=3, column=col).fill = NAVY_HEADER_FILL
        ws.cell(row=3, column=col).font = HEADER_FONT
    opp_rows = [
        ("Website & App", opportunity_counts.get("website", 0)),
        ("ERP / POS / CRM", opportunity_counts.get("erp_crm_pos", 0)),
        ("AI Automation", opportunity_counts.get("ai", 0)),
        ("Marketing & SEO", opportunity_counts.get("marketing", 0)),
    ]
    for offset, (lbl, cnt) in enumerate(opp_rows, start=4):
        ws.cell(row=offset, column=9, value=lbl).border = THIN_BORDER
        ws.cell(row=offset, column=10, value=cnt).border = THIN_BORDER

    chart2 = BarChart()
    chart2.type = "col"
    chart2.title = "Service Opportunity Distribution"
    chart2.y_axis.title = "Count"
    data_ref2 = Reference(ws, min_col=10, min_row=3, max_row=7)
    cats_ref2 = Reference(ws, min_col=9, min_row=4, max_row=7)
    chart2.add_data(data_ref2, titles_from_data=True)
    chart2.set_categories(cats_ref2)
    chart2.legend = None
    chart2.height = 8
    chart2.width = 13
    ws.add_chart(chart2, "F25")

    ws.column_dimensions["A"].width = 36
    ws.column_dimensions["B"].width = 28
    ws.column_dimensions["C"].width = 34
    ws.column_dimensions["F"].width = 16
    ws.column_dimensions["G"].width = 13
    ws.column_dimensions["I"].width = 18
    ws.column_dimensions["J"].width = 14
    ws.freeze_panes = "A4"


def build_workbook(
    config: AppConfig,
    db: DatabaseManager,
    *,
    output_path: Path,
    run_id: str | None = None,
) -> Path:
    """Build an 11-sheet Excel workbook atomically for either a single run or master view."""
    repo = AcuityRepository(db)
    conn = db.connect()
    try:
        run_info = repo.get_run(run_id) if run_id else None
        leads = repo.list_qualified_leads(run_id=run_id, limit=5000)
        rest_ids = [l["restaurant_id"] for l in leads]

        master_rows: list[list[Any]] = []
        directory_rows: list[list[Any]] = []
        audit_rows: list[list[Any]] = []
        opp_rows: list[list[Any]] = []
        pitch_rows: list[list[Any]] = []
        comp_rows: list[list[Any]] = []
        evidence_rows: list[list[Any]] = []

        opp_counter = {"website": 0, "erp": 0, "crm": 0, "pos": 0, "ai": 0, "marketing": 0}
        direct_owner_cnt = 0
        general_contact_cnt = 0
        owner_identities_cnt = 0
        prio_cnt = {"HOT": 0, "WARM": 0, "POTENTIAL": 0, "LOW PRIORITY": 0}

        for lead in leads:
            rid = lead["restaurant_id"]
            detail = repo.get_restaurant_full_detail(rid)
            if not detail:
                continue

            owners = detail.get("owners", [])
            contacts = detail.get("contacts", [])
            audits = detail.get("audits", [])
            opps = detail.get("opportunities", [])
            evidences = detail.get("evidence", [])
            msg = detail.get("sales_message")
            score = detail.get("score") or {}
            comps = detail.get("competitors", [])

            if owners:
                owner_identities_cnt += 1
            prio = score.get("lead_priority", "LOW PRIORITY")
            prio_cnt[prio] = prio_cnt.get(prio, 0) + 1

            direct_phones = [
                c["normalized_phone"]
                for c in contacts
                if c.get("is_direct_owner") and c.get("normalized_phone") and not c.get("suppressed")
            ]
            general_phones = [
                c["normalized_phone"]
                for c in contacts
                if not c.get("is_direct_owner") and c.get("normalized_phone") and not c.get("suppressed")
            ]
            if direct_phones:
                direct_owner_cnt += 1
            elif general_phones:
                general_contact_cnt += 1

            wa_phones = [
                c["whatsapp_number"]
                for c in contacts
                if c.get("whatsapp_advertised") and c.get("whatsapp_number") and not c.get("suppressed")
            ]
            emails = [c["email_address"] for c in contacts if c.get("email_address") and not c.get("suppressed")]

            primary_rest_phone = general_phones[0] if general_phones else (direct_phones[0] if direct_phones else "")
            add_phones = ", ".join((general_phones[1:] if general_phones else []) + direct_phones[1:])

            site_reachable = any(a.get("website_available") == 1 for a in audits)
            website_status = (
                "REACHABLE"
                if site_reachable
                else ("NO_WEBSITE" if not detail.get("official_website") else "ISSUE_OR_UNREACHABLE")
            )
            audit_summary = "; ".join(a["observed_finding"] for a in audits[:3])
            req_summary = "; ".join(f"{o['title']}" for o in opps[:5])
            rec_svcs = (
                ", ".join(json.loads(msg.get("recommended_services_json") or "[]"))
                if msg
                else ", ".join(o["title"] for o in opps[:4])
            )
            src_urls = "; ".join(
                dict.fromkeys(
                    e["original_source_url"] for e in evidences if e.get("original_source_url")
                )
            )

            master_rows.append(
                [
                    detail.get("lead_id"),
                    (detail.get("created_at") or "")[:10],
                    detail.get("restaurant_name"),
                    detail.get("legal_business_name") or "",
                    detail.get("business_category"),
                    detail.get("cuisine") or "",
                    owners[0]["full_name"] if owners else "",
                    owners[0].get("designation", "") if owners else "",
                    direct_phones[0] if direct_phones else "",
                    primary_rest_phone,
                    add_phones,
                    wa_phones[0] if wa_phones else "",
                    emails[0] if emails else "",
                    detail.get("official_website") or "",
                    detail.get("full_address") or "",
                    detail.get("locality_name"),
                    detail.get("pin_code") or "",
                    detail.get("google_maps_url") or "",
                    detail.get("google_rating"),
                    detail.get("review_count"),
                    detail.get("instagram_url") or "",
                    detail.get("facebook_url") or "",
                    detail.get("zomato_url") or "",
                    detail.get("swiggy_url") or "",
                    detail.get("operational_status"),
                    website_status,
                    audit_summary,
                    req_summary,
                    rec_svcs,
                    score.get("total_score", 0),
                    prio,
                    detail.get("verification_status"),
                    src_urls,
                    (detail.get("last_verified_at") or "")[:10],
                    detail.get("sales_followup_status"),
                    detail.get("internal_notes") or "",
                ]
            )

            owner_lookup = {o["owner_id"]: o for o in owners}
            for c in contacts:
                owner_obj = owner_lookup.get(c.get("owner_id") or "")
                directory_rows.append(
                    [
                        rid,
                        detail.get("lead_id"),
                        detail.get("restaurant_name"),
                        owner_obj["full_name"] if owner_obj else detail.get("restaurant_name"),
                        owner_obj.get("designation", "Owner") if owner_obj else c.get("contact_purpose"),
                        "Direct Owner" if c.get("is_direct_owner") else c.get("contact_purpose"),
                        c.get("normalized_phone") or "",
                        c.get("raw_phone") or "",
                        c.get("email_address") or "",
                        owner_obj.get("contact_attribution_evidence", "") if owner_obj else "Published business contact",
                        c.get("source_url") or "",
                        (c.get("last_checked_at") or "")[:10],
                        c.get("attribution_confidence"),
                        "YES" if c.get("suppressed") else "NO",
                    ]
                )

            for a in audits:
                audit_rows.append(
                    [
                        rid,
                        detail.get("lead_id"),
                        detail.get("restaurant_name"),
                        a.get("target_url") or "",
                        a.get("check_date") or "",
                        a.get("website_available"),
                        a.get("https_enabled"),
                        a.get("mobile_responsive"),
                        a.get("http_status_code"),
                        a.get("response_time_ms"),
                        a.get("online_menu_available"),
                        a.get("qr_menu_available"),
                        a.get("direct_online_ordering"),
                        a.get("table_reservation_available"),
                        a.get("payment_integration_visible"),
                        a.get("loyalty_programme_visible"),
                        a.get("enquiry_form_available"),
                        a.get("whatsapp_integration_visible"),
                        a.get("broken_links_count"),
                        a.get("finding_category"),
                        a.get("observed_finding"),
                        a.get("business_significance") or "",
                        a.get("recommended_improvement") or "",
                        a.get("evidence_confidence"),
                    ]
                )

            for o in opps:
                sid = (o.get("service_id") or "").lower()
                otype = (o.get("opportunity_type") or "").lower()
                if "website" in otype or "menu" in sid or "order" in sid:
                    opp_counter["website"] += 1
                if "erp" in sid:
                    opp_counter["erp"] += 1
                if "crm" in sid or "loyalty" in sid:
                    opp_counter["crm"] += 1
                if "pos" in sid or "billing" in sid:
                    opp_counter["pos"] += 1
                if "ai" in otype or "whatsapp" in sid or "automation" in sid:
                    opp_counter["ai"] += 1
                if "marketing" in otype or "seo" in sid:
                    opp_counter["marketing"] += 1

                opp_rows.append(
                    [
                        o.get("opportunity_id"),
                        rid,
                        detail.get("lead_id"),
                        detail.get("restaurant_name"),
                        o.get("opportunity_type"),
                        o.get("title"),
                        "CONFIRMED" if o.get("is_confirmed_service") else "REQUIRES_APPROVAL",
                        "YES" if o.get("requires_discovery_discussion") else "NO",
                        o.get("priority_rank"),
                        o.get("rationale"),
                    ]
                )

            if msg:
                pitch_rows.append(
                    [
                        rid,
                        detail.get("lead_id"),
                        detail.get("restaurant_name"),
                        detail.get("locality_name"),
                        owners[0]["full_name"] if owners else "",
                        score.get("total_score", 0),
                        prio,
                        msg.get("email_subject"),
                        msg.get("email_body"),
                        msg.get("whatsapp_draft"),
                        msg.get("cold_call_script"),
                        msg.get("observed_opportunity"),
                        msg.get("proposed_solution"),
                        msg.get("meeting_agenda"),
                        msg.get("competitor_comparison_summary") or "",
                        msg.get("followup_strategy"),
                        msg.get("draft_status"),
                    ]
                )

            for comp in comps:
                comp_rows.append(
                    [
                        rid,
                        detail.get("restaurant_name"),
                        comp.get("competitor_name"),
                        comp.get("competitor_locality"),
                        detail.get("business_category"),
                        detail.get("cuisine") or "",
                        detail.get("published_price_range") or "",
                        comp.get("competitor_website") or "",
                        comp.get("competitor_rating"),
                        comp.get("dimension"),
                        comp.get("target_observation"),
                        comp.get("competitor_observation"),
                        comp.get("opportunity_gap") or "",
                        comp.get("target_source_url") or "",
                        comp.get("competitor_source_url") or "",
                    ]
                )

            for ev in evidences:
                evidence_rows.append(
                    [
                        ev.get("evidence_id"),
                        ev.get("run_id") or "",
                        rid,
                        detail.get("lead_id"),
                        detail.get("restaurant_name"),
                        ev.get("field_being_verified"),
                        ev.get("observed_value"),
                        ev.get("original_source_url"),
                        ev.get("source_type"),
                        ev.get("source_publication_date") or "",
                        ev.get("verification_timestamp"),
                        ev.get("short_observation") or "",
                        ev.get("verification_status"),
                        ev.get("attribution_confidence"),
                        ev.get("conflict_notes") or "",
                    ]
                )

        # Area coverage history
        cov_rows = [
            [
                r["area_id"],
                r["name"],
                r["zone"],
                r["rotation_position"],
                r["rotation_cycle"],
                r["coverage_status"],
                r["previous_research_dates_json"],
                r["total_businesses_discovered"],
                r["total_qualified_leads"],
                r["direct_owner_contacts"],
                r["last_completed_run_id"] or "",
                (r["last_completed_at"] or "")[:10],
                "YES" if r["revisit_required"] else "NO",
            ]
            for r in repo.list_localities_with_coverage()
        ]

        # Lead history
        hist_query = (
            """
            SELECT lh.*, r.restaurant_name
            FROM lead_history lh
            JOIN restaurant_entities r ON r.restaurant_id = lh.restaurant_id
            """
            + (" WHERE lh.run_id = ?" if run_id else "")
            + " ORDER BY lh.created_at DESC LIMIT 10000"
        )
        hist_rows = [
            [
                r["history_id"],
                r["lead_id"],
                r["restaurant_id"],
                r["restaurant_name"],
                r["run_id"],
                r["delivered_date"],
                r["locality_name"],
                r["lead_score"],
                r["lead_priority"],
                r["delivery_status"],
                r["source_origin"],
            ]
            for r in conn.execute(hist_query, (run_id,) if run_id else ()).fetchall()
        ]

        # Excluded & Pending leads
        exc_query = (
            "SELECT * FROM excluded_leads"
            + (" WHERE run_id = ?" if run_id else "")
            + " ORDER BY created_at DESC LIMIT 10000"
        )
        exc_rows = [
            [
                r["exclusion_id"],
                r["run_id"],
                r["candidate_name"],
                r["locality_name"],
                r["status"],
                r["reason_code"],
                r["reason_detail"],
                r["raw_phone"] or "",
                r["source_url"] or "",
                r["created_at"],
            ]
            for r in conn.execute(exc_query, (run_id,) if run_id else ()).fetchall()
        ]

        dups_excluded = (
            int(run_info["duplicates_removed"])
            if run_info
            else conn.execute("SELECT COUNT(*) AS c FROM duplicate_records").fetchone()["c"]
        )
        total_researched = (
            int(run_info["total_businesses_researched"])
            if run_info
            else len(leads) + dups_excluded + len(exc_rows)
        )
        total_discovered = (
            int(run_info["total_candidates_discovered"])
            if run_info
            else total_researched
        )
        email_del_row = (
            conn.execute("SELECT delivery_state FROM email_delivery WHERE run_id = ?", (run_id,)).fetchone()
            if run_id
            else conn.execute("SELECT delivery_state FROM email_delivery ORDER BY updated_at DESC LIMIT 1").fetchone()
        )
    finally:
        conn.close()

    summary = {
        "scope_label": f"Daily Run ({run_info['locality_name']})" if run_info else "Greater Kolkata Master Workbook",
        "generated_at": now_ist_iso(),
        "research_date": run_info["run_date"] if run_info else datetime.now(IST).strftime("%Y-%m-%d"),
        "selected_locality": run_info["locality_name"] if run_info else "All Covered Localities",
        "total_businesses_researched": total_researched,
        "total_restaurants_discovered": total_discovered,
        "total_qualified_leads": len(leads),
        "verified_owner_identities": owner_identities_cnt,
        "verified_direct_owner_numbers": direct_owner_cnt,
        "general_restaurant_contacts": general_contact_cnt,
        "hot_leads": prio_cnt["HOT"],
        "warm_leads": prio_cnt["WARM"],
        "potential_leads": prio_cnt["POTENTIAL"],
        "low_priority_leads": prio_cnt["LOW PRIORITY"],
        "website_opportunities": opp_counter["website"],
        "erp_opportunities": opp_counter["erp"],
        "crm_opportunities": opp_counter["crm"],
        "pos_opportunities": opp_counter["pos"],
        "ai_automation_opportunities": opp_counter["ai"],
        "duplicates_excluded": dups_excluded,
        "research_limitations": (run_info.get("research_limitations") if run_info else "Cumulative Master Export") or "None",
        "email_delivery_status": email_del_row["delivery_state"] if email_del_row else "PENDING",
    }

    wb = openpyxl.Workbook()
    ws0 = wb.active
    ws0.title = SHEET_NAMES[0]
    _build_dashboard_sheet(
        ws0,
        summary=summary,
        opportunity_counts={
            "website": opp_counter["website"],
            "erp_crm_pos": opp_counter["erp"] + opp_counter["crm"] + opp_counter["pos"],
            "ai": opp_counter["ai"],
            "marketing": opp_counter["marketing"],
        },
    )

    sheet_specs: list[tuple[str, list[str], list[list[Any]], int | None]] = [
        (SHEET_NAMES[1], RESTAURANT_MASTER_HEADERS, master_rows, 31),
        (
            SHEET_NAMES[2],
            [
                "Restaurant ID",
                "Lead ID",
                "Restaurant Name",
                "Contact Person",
                "Role / Designation",
                "Contact Type",
                "Normalized Phone Number",
                "Exact Published Value",
                "Email Address",
                "Ownership Attribution",
                "Source URLs",
                "Verification Date",
                "Confidence",
                "Suppressed",
            ],
            directory_rows,
            None,
        ),
        (
            SHEET_NAMES[3],
            [
                "Restaurant ID",
                "Lead ID",
                "Restaurant Name",
                "Target URL",
                "Check Date",
                "Website Available",
                "HTTPS",
                "Mobile Responsive",
                "HTTP Status",
                "Response Time (ms)",
                "Online Menu",
                "QR Menu",
                "Direct Ordering",
                "Table Reservation",
                "Payment Integration",
                "Loyalty",
                "Enquiry Form",
                "WhatsApp Integration",
                "Broken Links",
                "Finding Category",
                "Observed Finding",
                "Business Significance",
                "Recommended Improvement",
                "Confidence",
            ],
            audit_rows,
            None,
        ),
        (
            SHEET_NAMES[4],
            [
                "Opportunity ID",
                "Restaurant ID",
                "Lead ID",
                "Restaurant Name",
                "Category",
                "Service Name",
                "Catalogue Status",
                "Requires Discovery Discussion",
                "Priority Rank",
                "Rationale",
            ],
            opp_rows,
            None,
        ),
        (
            SHEET_NAMES[5],
            [
                "Restaurant ID",
                "Lead ID",
                "Restaurant Name",
                "Locality",
                "Owner Name",
                "Lead Score",
                "Lead Priority",
                "Email Subject",
                "Email Body",
                "WhatsApp Draft",
                "Cold-Calling Script",
                "Observed Opportunity",
                "Proposed Solution",
                "Meeting Agenda",
                "Competitor Summary",
                "Follow-up Strategy",
                "Draft Status",
            ],
            pitch_rows,
            7,
        ),
        (
            SHEET_NAMES[6],
            [
                "Target Restaurant ID",
                "Target Restaurant",
                "Competitor Name",
                "Competitor Locality",
                "Category",
                "Cuisine",
                "Price Range",
                "Competitor Website",
                "Competitor Rating",
                "Dimension",
                "Target Observation",
                "Competitor Observation",
                "Opportunity Gap",
                "Target Source URL",
                "Competitor Source URL",
            ],
            comp_rows,
            None,
        ),
        (
            SHEET_NAMES[7],
            [
                "Evidence ID",
                "Run ID",
                "Restaurant ID",
                "Lead ID",
                "Restaurant Name",
                "Field Verified",
                "Observed Value",
                "Original Source URL",
                "Source Type",
                "Publication Date",
                "Verification Timestamp",
                "Short Observation",
                "Verification Status",
                "Attribution Confidence",
                "Conflict Notes",
            ],
            evidence_rows,
            None,
        ),
        (
            SHEET_NAMES[8],
            [
                "Area ID",
                "Locality Name",
                "Zone",
                "Rotation Position",
                "Rotation Cycle",
                "Coverage Status",
                "Previous Research Dates",
                "Total Businesses Discovered",
                "Total Qualified Leads",
                "Direct Owner Contacts",
                "Last Completed Run",
                "Last Completed Date",
                "Revisit Required",
            ],
            cov_rows,
            None,
        ),
        (
            SHEET_NAMES[9],
            [
                "History ID",
                "Lead ID",
                "Restaurant ID",
                "Restaurant Name",
                "Run ID",
                "Delivered Date",
                "Locality",
                "Lead Score",
                "Lead Priority",
                "Delivery Status",
                "Source Origin",
            ],
            hist_rows,
            9,
        ),
        (
            SHEET_NAMES[10],
            [
                "Exclusion ID",
                "Run ID",
                "Candidate Name",
                "Locality",
                "Status",
                "Reason Code",
                "Reason Detail",
                "Raw Phone",
                "Source URL",
                "Recorded At",
            ],
            exc_rows,
            None,
        ),
    ]

    for title, headers, rows, prio_col in sheet_specs:
        ws = wb.create_sheet(title=title)
        _write_table_sheet(ws, headers, rows, priority_col_idx=prio_col)

    output_path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=".tmp_", suffix=".xlsx", dir=str(output_path.parent))
    os.close(fd)
    tmp_path = Path(tmp_name)
    try:
        wb.save(str(tmp_path))
        os.replace(str(tmp_path), str(output_path))
    finally:
        if tmp_path.exists():
            tmp_path.unlink(missing_ok=True)
    return output_path


def generate_daily_and_master_workbooks(
    config: AppConfig, db: DatabaseManager, *, run_id: str
) -> tuple[Path, Path]:
    repo = AcuityRepository(db)
    run = repo.get_run(run_id)
    if not run:
        raise ValueError(f"Run {run_id} not found")
    loc_slug = _safe_filename_locality(run["locality_name"])
    daily_name = f"Acuity_Restaurant_Leads_{run['run_date']}_{loc_slug}.xlsx"
    daily_path = config.reports_daily_dir / daily_name
    master_path = config.reports_master_dir / "Acuity_Kolkata_Restaurant_Master.xlsx"

    build_workbook(config, db, output_path=daily_path, run_id=run_id)
    build_workbook(config, db, output_path=master_path, run_id=None)
    return daily_path, master_path


def import_historical_excel(db: DatabaseManager, workbook_path: Path) -> dict[str, int]:
    """Import previously authorized Acuity Excel reports into SQLite with deduplication."""
    wb = openpyxl.load_workbook(str(workbook_path), data_only=True)
    sheet_name = "RESTAURANT MASTER" if "RESTAURANT MASTER" in wb.sheetnames else wb.sheetnames[0]
    ws = wb[sheet_name]
    rows = list(ws.iter_rows(values_only=True))
    if len(rows) < 2:
        return {"imported": 0, "skipped_duplicates": 0}

    headers = [str(h).strip().lower() if h is not None else "" for h in rows[0]]
    col_map = {h: idx for idx, h in enumerate(headers)}
    deduper = DeduplicationEngine(db)
    repo = AcuityRepository(db)
    now = now_ist_iso()
    imported = 0
    skipped = 0

    def get_col(row: tuple[Any, ...], *names: str) -> str:
        for n in names:
            idx = col_map.get(n.lower())
            if idx is not None and idx < len(row) and row[idx] is not None:
                return str(row[idx]).strip()
        return ""

    for row in rows[1:]:
        name = get_col(row, "restaurant name")
        locality = get_col(row, "locality")
        if not name or not locality:
            continue
        phone = get_col(row, "restaurant phone", "direct owner business phone")
        website = get_col(row, "website")
        addr = get_col(row, "full address")
        pin = get_col(row, "pin code")
        maps_url = get_col(row, "google maps url")

        dedupe = deduper.check_candidate(
            name=name,
            locality=locality,
            address=addr,
            pin_code=pin,
            phones=[phone] if phone else [],
            official_website=website,
            google_maps_url=maps_url,
        )
        if dedupe.status == "EXACT_DUPLICATE":
            skipped += 1
            continue

        loc = repo.get_locality_by_name(locality)
        rest_id = new_id("RST")
        lead_id = get_col(row, "lead id") or repo.generate_next_lead_id()
        norm_phone = normalize_phone(phone)

        with db.transaction() as tx:
            existing_lid = tx.execute(
                "SELECT 1 FROM restaurant_entities WHERE lead_id = ?", (lead_id,)
            ).fetchone()
            if existing_lid:
                lead_id = repo.generate_next_lead_id()
            tx.execute(
                """
                INSERT INTO restaurant_entities(
                    restaurant_id, canonical_business_id, lead_id, area_id, locality_name,
                    restaurant_name, normalized_name, legal_business_name, business_category,
                    cuisine, operational_status, full_address, normalized_address, pin_code,
                    google_maps_url, official_website, website_domain, qualification_status,
                    verification_status, last_verified_at, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'OPERATIONAL', ?, ?, ?, ?, ?, ?, 'QUALIFIED', 'HISTORICAL', ?, ?, ?)
                """,
                (
                    rest_id,
                    new_id("BIZ"),
                    lead_id,
                    loc["area_id"] if loc else None,
                    loc["name"] if loc else locality,
                    name,
                    normalize_name(name),
                    get_col(row, "legal business name"),
                    get_col(row, "restaurant category") or "Restaurant",
                    get_col(row, "cuisine"),
                    addr,
                    normalize_address(addr),
                    pin,
                    maps_url,
                    website,
                    normalize_domain(website),
                    now,
                    now,
                    now,
                ),
            )
            if norm_phone:
                tx.execute(
                    """
                    INSERT INTO restaurant_contacts(
                        contact_id, restaurant_id, contact_purpose, is_direct_owner,
                        raw_phone, normalized_phone, verification_status, source_url,
                        last_checked_at, is_primary, suppressed, created_at, updated_at
                    ) VALUES (?, ?, 'general_business', 0, ?, ?, 'HISTORICAL', ?, ?, 1, 0, ?, ?)
                    """,
                    (new_id("CNT"), rest_id, phone, norm_phone, maps_url or website, now, now, now),
                )
        imported += 1
    return {"imported": imported, "skipped_duplicates": skipped}
