"""Flask routes, authentication, CSRF protection, and administrative controls."""

from __future__ import annotations

import csv
import io
import json
import secrets
import shutil
import socket
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import quote
from zoneinfo import ZoneInfo

from flask import (
    Flask,
    abort,
    flash,
    redirect,
    render_template,
    request,
    send_file,
    session,
    url_for,
)

from app.ai.antigravity_client import AntigravityClient
from app.config import (
    AppConfig,
    load_services_catalogue,
    save_services_catalogue,
)
from app.database.repositories import AcuityRepository, DatabaseManager, now_ist_iso
from app.email.gmail_delivery import GmailDeliveryService
from app.leads.proposals import scrub_outreach_text
from app.reports.excel_export import (
    build_workbook,
    generate_daily_and_master_workbooks,
    import_historical_excel,
)
from app.scheduler.area_rotation import AreaRotationManager
from app.scheduler.jobs import JobCoordinator
from app.security.auth import (
    RateLimiter,
    generate_csrf_token,
    hash_password,
    is_lan_or_loopback,
    verify_csrf_token,
    verify_password,
)
from app.security.sanitizers import safe_resolve_within

IST = ZoneInfo("Asia/Kolkata")


def _safe_http_url(url: str | None) -> str:
    if not url:
        return ""
    u = url.strip()
    if u.lower().startswith("http://") or u.lower().startswith("https://"):
        return u
    return ""


def _detect_lan_ip() -> str:
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("8.8.8.8", 80))
            return s.getsockname()[0]
    except Exception:
        return "127.0.0.1"


def create_app(config: AppConfig, db: DatabaseManager) -> Flask:
    template_dir = Path(__file__).resolve().parent / "templates"
    static_dir = Path(__file__).resolve().parent / "static"
    app = Flask(__name__, template_folder=str(template_dir), static_folder=str(static_dir))

    repo = AcuityRepository(db)
    db_secret = repo.get_setting("session_secret")
    secret_key = config.session_secret or db_secret
    if not secret_key:
        secret_key = secrets.token_hex(32)
        repo.set_setting("session_secret", secret_key)

    app.secret_key = secret_key
    app.config.update(
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax",
        PERMANENT_SESSION_LIFETIME=timedelta(minutes=config.session_timeout_minutes),
        MAX_CONTENT_LENGTH=16 * 1024 * 1024,
    )

    login_limiter = RateLimiter(max_requests=10, window_seconds=300)
    action_limiter = RateLimiter(max_requests=config.rate_limit_per_minute, window_seconds=60)
    coordinator = JobCoordinator(config, db)

    @app.context_processor
    def inject_globals() -> dict[str, Any]:
        if "csrf_token" not in session:
            session["csrf_token"] = generate_csrf_token()
        return {
            "csrf_token": session["csrf_token"],
            "company_name": config.company_name,
            "current_path": request.path,
            "job_running": coordinator.is_job_running(),
            "scheduler_paused": coordinator.is_paused(),
        }

    @app.before_request
    def security_guard() -> Any:
        # Allow Flask test client synthetic address cleanly alongside loopback/LAN
        remote_ip = request.remote_addr or "127.0.0.1"
        if remote_ip not in ("127.0.0.1", "::1") and not is_lan_or_loopback(remote_ip):
            abort(403, "Access restricted to local network.")

        if request.endpoint in ("login", "static"):
            return None

        if not session.get("authenticated"):
            return redirect(url_for("login", next=request.path))

        if request.method in ("POST", "PUT", "DELETE"):
            if not action_limiter.allow(remote_ip):
                abort(429, "Rate limit exceeded.")
            submitted_csrf = request.form.get("csrf_token") or request.headers.get("X-CSRF-Token")
            if not verify_csrf_token(session.get("csrf_token"), submitted_csrf):
                abort(403, "CSRF validation failed.")
        return None

    def _get_admin_credentials() -> tuple[str, str]:
        username = repo.get_setting("admin_username") or config.admin_username or "admin"
        pw_hash = repo.get_setting("admin_password_hash") or config.admin_password_hash
        return username, pw_hash

    @app.route("/login", methods=["GET", "POST"])
    def login() -> Any:
        if request.method == "POST":
            remote_ip = request.remote_addr or "127.0.0.1"
            if not login_limiter.allow(remote_ip):
                flash("Too many login attempts. Please wait 5 minutes.", "err")
                return render_template("login.html"), 429

            submitted_csrf = request.form.get("csrf_token")
            if not verify_csrf_token(session.get("csrf_token"), submitted_csrf):
                abort(403, "Invalid CSRF token.")

            user_in = (request.form.get("username") or "").strip()
            pw_in = request.form.get("password") or ""
            expected_user, stored_hash = _get_admin_credentials()

            if not stored_hash:
                flash(
                    "Admin password not initialized yet. Run `install.sh` or `python -m app.main set-password`.",
                    "err",
                )
                return render_template("login.html"), 503

            if user_in == expected_user and verify_password(pw_in, stored_hash):
                login_limiter.reset(remote_ip)
                session.clear()
                session["authenticated"] = True
                session["username"] = user_in
                session["csrf_token"] = generate_csrf_token()
                session.permanent = True
                return redirect(url_for("overview"))

            flash("Invalid username or password.", "err")
            return render_template("login.html"), 401
        return render_template("login.html")

    @app.route("/logout", methods=["POST"])
    def logout() -> Any:
        session.clear()
        return redirect(url_for("login"))

    @app.route("/")
    def overview() -> Any:
        metrics = repo.get_dashboard_metrics()
        rotation = AreaRotationManager(config, db)
        next_loc = rotation.peek_next_locality()
        target_min = int(repo.get_setting("min_daily_leads", str(config.min_daily_leads)))
        ai_ok, ai_msg = AntigravityClient(config).validate_executable()
        sched_next = repo.get_setting("scheduler_next_run", "09:00 Asia/Kolkata")
        sched_state = "PAUSED" if coordinator.is_paused() else repo.get_setting("scheduler_state", "READY")

        opps = metrics.get("opportunities_by_type", {})
        opp_chart = [
            {"label": "Website & App", "value": opps.get("website_and_app_development", 0), "color": "#2563EB"},
            {"label": "ERP / POS / CRM", "value": opps.get("business_management_software", 0), "color": "#06B6D4"},
            {"label": "AI & WhatsApp", "value": opps.get("ai_and_workflow_automation", 0), "color": "#16A34A"},
            {"label": "Marketing & SEO", "value": opps.get("digital_marketing_and_design", 0), "color": "#F59E0B"},
        ]
        prio_chart = [
            {"label": "HOT (80-100)", "value": metrics["hot_leads"], "color": "#16A34A"},
            {"label": "WARM (60-79)", "value": metrics["warm_leads"], "color": "#F59E0B"},
            {"label": "POTENTIAL (40-59)", "value": metrics["potential_leads"], "color": "#EA580C"},
            {"label": "LOW PRIORITY", "value": metrics["low_priority_leads"], "color": "#64748B"},
        ]
        trend_chart = [
            {"label": f"{t['run_date']} ({t['locality_name']})", "value": t["total_qualified_leads"], "color": "#2563EB"}
            for t in metrics.get("daily_trends", [])[-10:]
        ]
        owner_rate_chart = [
            {"label": "Verified Owner Identities", "value": metrics["verified_owners"], "color": "#16A34A"},
            {"label": "Direct Owner Numbers", "value": metrics["direct_owner_numbers"], "color": "#06B6D4"},
            {"label": "Total Qualified Leads", "value": metrics["total_leads"], "color": "#2563EB"},
            {"label": "Excluded / Pending", "value": metrics["excluded_total"], "color": "#DC2626"},
        ]

        return render_template(
            "overview.html",
            page_title="Executive Overview",
            metrics=metrics,
            next_loc=next_loc,
            target_min=target_min,
            ai_ok=ai_ok,
            ai_msg=ai_msg,
            sched_next=sched_next,
            sched_state=sched_state,
            opp_chart_json=json.dumps(opp_chart),
            prio_chart_json=json.dumps(prio_chart),
            trend_chart_json=json.dumps(trend_chart),
            owner_chart_json=json.dumps(owner_rate_chart),
        )

    def _render_leads_page(title: str, *, today_only: bool = False, hot_only: bool = False) -> Any:
        q = (request.args.get("q") or "").strip()
        locality = (request.args.get("locality") or "").strip() or None
        priority = "HOT" if hot_only else ((request.args.get("priority") or "").strip() or None)
        category = (request.args.get("category") or "").strip() or None
        owner_filter = request.args.get("owner_verified")
        owner_bool = True if owner_filter == "yes" else (False if owner_filter == "no" else None)
        page = max(1, int(request.args.get("page") or 1))
        per_page = 50
        offset = (page - 1) * per_page

        run_id = None
        if today_only:
            today_str = datetime.now(IST).strftime("%Y-%m-%d")
            conn = db.connect()
            try:
                r = conn.execute(
                    "SELECT run_id FROM daily_runs WHERE run_date = ? ORDER BY created_at DESC LIMIT 1",
                    (today_str,),
                ).fetchone()
                run_id = r["run_id"] if r else "__NONE__"
            finally:
                conn.close()

        leads = (
            []
            if run_id == "__NONE__"
            else repo.list_qualified_leads(
                run_id=run_id,
                locality=locality,
                priority=priority,
                category=category,
                search=q or None,
                owner_verified=owner_bool,
                limit=per_page,
                offset=offset,
            )
        )
        localities = repo.list_localities_with_coverage()
        return render_template(
            "leads.html",
            page_title=title,
            leads=leads,
            localities=localities,
            filters={
                "q": q,
                "locality": locality or "",
                "priority": priority or "",
                "category": category or "",
                "owner_verified": owner_filter or "",
            },
            page=page,
            today_only=today_only,
            hot_only=hot_only,
        )

    @app.route("/leads/today")
    def leads_today() -> Any:
        return _render_leads_page("Today's Leads", today_only=True)

    @app.route("/leads")
    def leads_all() -> Any:
        return _render_leads_page("All Restaurant Leads")

    @app.route("/leads/hot")
    def leads_hot() -> Any:
        return _render_leads_page("HOT Priority Leads", hot_only=True)

    @app.route("/leads/export-selected", methods=["POST"])
    def export_selected_leads() -> Any:
        selected_ids = request.form.getlist("restaurant_ids")
        all_leads = repo.list_qualified_leads(limit=5000)
        if selected_ids:
            id_set = set(selected_ids)
            all_leads = [l for l in all_leads if l["restaurant_id"] in id_set]

        buf = io.StringIO()
        writer = csv.writer(buf)
        writer.writerow(["Lead ID", "Restaurant", "Locality", "Category", "Owner", "Phone", "Score", "Priority", "Follow-up"])
        for l in all_leads:
            writer.writerow([
                l.get("lead_id"),
                l.get("restaurant_name"),
                l.get("locality_name"),
                l.get("business_category"),
                l.get("owner_name") or "",
                l.get("direct_owner_phone") or l.get("primary_phone") or "",
                l.get("total_score"),
                l.get("lead_priority"),
                l.get("sales_followup_status"),
            ])
        mem = io.BytesIO(buf.getvalue().encode("utf-8-sig"))
        mem.seek(0)
        return send_file(mem, mimetype="text/csv", as_attachment=True, download_name="acuity_selected_leads.csv")

    @app.route("/leads/<restaurant_id>")
    def lead_detail(restaurant_id: str) -> Any:
        detail = repo.get_restaurant_full_detail(restaurant_id)
        if not detail:
            abort(404)

        # Safe compose URLs only for unsuppressed public channels
        contacts = detail.get("contacts", [])
        active_email = next((c["email_address"] for c in contacts if c.get("email_address") and not c.get("suppressed")), "")
        active_wa = next(
            (c["whatsapp_number"] for c in contacts if c.get("whatsapp_advertised") and c.get("whatsapp_number") and not c.get("suppressed")),
            "",
        )
        msg = detail.get("sales_message") or {}
        wa_link = ""
        if active_wa and msg.get("whatsapp_draft"):
            digits = "".join(ch for ch in active_wa if ch.isdigit())
            if digits:
                wa_link = f"https://wa.me/{digits}?text={quote(msg['whatsapp_draft'])}"

        mailto_link = ""
        if active_email and msg.get("email_subject"):
            mailto_link = f"mailto:{quote(active_email)}?subject={quote(msg['email_subject'])}&body={quote(msg.get('email_body', ''))}"

        return render_template(
            "lead_detail.html",
            page_title=f"Lead: {detail['restaurant_name']}",
            d=detail,
            safe_website=_safe_http_url(detail.get("official_website")),
            safe_maps=_safe_http_url(detail.get("google_maps_url")),
            wa_link=wa_link,
            mailto_link=mailto_link,
            active_email=active_email,
            active_wa=active_wa,
        )

    @app.route("/leads/<restaurant_id>/followup", methods=["POST"])
    def update_lead_followup(restaurant_id: str) -> Any:
        status = (request.form.get("sales_followup_status") or "NEW").strip()
        assigned_to = (request.form.get("assigned_to") or "").strip()
        notes = (request.form.get("internal_notes") or "").strip()
        reviewed = 1 if request.form.get("reviewed_by_sales") == "1" else 0
        with db.transaction() as tx:
            tx.execute(
                """
                UPDATE restaurant_entities
                SET sales_followup_status = ?, assigned_to = ?, internal_notes = ?,
                    reviewed_by_sales = CASE WHEN ? = 1 THEN 1 ELSE reviewed_by_sales END,
                    updated_at = ?
                WHERE restaurant_id = ?
                """,
                (status, assigned_to, notes, reviewed, now_ist_iso(), restaurant_id),
            )
        flash("Lead follow-up & notes saved.", "ok")
        return redirect(url_for("lead_detail", restaurant_id=restaurant_id))

    @app.route("/leads/<restaurant_id>/draft", methods=["POST"])
    def update_sales_draft(restaurant_id: str) -> Any:
        email_subject = scrub_outreach_text(request.form.get("email_subject") or "")
        email_body = scrub_outreach_text(request.form.get("email_body") or "")
        whatsapp_draft = scrub_outreach_text(request.form.get("whatsapp_draft") or "")
        cold_call_script = scrub_outreach_text(request.form.get("cold_call_script") or "")
        with db.transaction() as tx:
            tx.execute(
                """
                UPDATE sales_messages
                SET email_subject = ?, email_body = ?, whatsapp_draft = ?, cold_call_script = ?,
                    edited_by_user = 1, updated_at = ?
                WHERE restaurant_id = ?
                """,
                (email_subject, email_body, whatsapp_draft, cold_call_script, now_ist_iso(), restaurant_id),
            )
        flash("Sales draft updated (remains draft for sales review).", "ok")
        return redirect(url_for("lead_detail", restaurant_id=restaurant_id))

    @app.route("/leads/<restaurant_id>/suppress", methods=["POST"])
    def suppress_lead_contact(restaurant_id: str) -> Any:
        val = (request.form.get("contact_value") or "").strip()
        ctype = (request.form.get("contact_type") or "phone").strip()
        reason = (request.form.get("reason") or "Requested suppression").strip()
        if val:
            repo.suppress_contact(
                restaurant_id, val, ctype, reason, suppressed_by=session.get("username", "admin")
            )
            flash(f"Suppressed contact '{val}' and disabled outreach compose links.", "ok")
        return redirect(url_for("lead_detail", restaurant_id=restaurant_id))

    @app.route("/leads/<restaurant_id>/download")
    def download_single_lead_brief(restaurant_id: str) -> Any:
        detail = repo.get_restaurant_full_detail(restaurant_id)
        if not detail:
            abort(404)
        payload = json.dumps(detail, indent=2, default=str).encode("utf-8")
        return send_file(
            io.BytesIO(payload),
            mimetype="application/json",
            as_attachment=True,
            download_name=f"{detail.get('lead_id') or restaurant_id}_brief.json",
        )

    @app.route("/contacts")
    def contacts_directory() -> Any:
        conn = db.connect()
        try:
            rows = [
                dict(r)
                for r in conn.execute(
                    """
                    SELECT rc.*, r.restaurant_name, r.lead_id, r.locality_name, bo.full_name AS owner_name
                    FROM restaurant_contacts rc
                    JOIN restaurant_entities r ON r.restaurant_id = rc.restaurant_id
                    LEFT JOIN business_owners bo ON bo.owner_id = rc.owner_id
                    ORDER BY rc.suppressed ASC, rc.is_direct_owner DESC, rc.updated_at DESC
                    LIMIT 500
                    """
                ).fetchall()
            ]
        finally:
            conn.close()
        return render_template("sections.html", page_title="Owner & Contact Directory", section="contacts", rows=rows)

    @app.route("/audits")
    def audits_view() -> Any:
        conn = db.connect()
        try:
            rows = [
                dict(r)
                for r in conn.execute(
                    """
                    SELECT da.*, r.restaurant_name, r.lead_id, r.locality_name
                    FROM digital_audits da
                    JOIN restaurant_entities r ON r.restaurant_id = da.restaurant_id
                    ORDER BY da.created_at DESC LIMIT 500
                    """
                ).fetchall()
            ]
        finally:
            conn.close()
        return render_template("sections.html", page_title="Digital Audits", section="audits", rows=rows)

    @app.route("/opportunities")
    def opportunities_view() -> Any:
        conn = db.connect()
        try:
            rows = [
                dict(r)
                for r in conn.execute(
                    """
                    SELECT so.*, r.restaurant_name, r.lead_id, r.locality_name
                    FROM sales_opportunities so
                    JOIN restaurant_entities r ON r.restaurant_id = so.restaurant_id
                    ORDER BY so.created_at DESC LIMIT 500
                    """
                ).fetchall()
            ]
        finally:
            conn.close()
        return render_template("sections.html", page_title="Sales Opportunities", section="opportunities", rows=rows)

    @app.route("/competitors")
    def competitors_view() -> Any:
        conn = db.connect()
        try:
            rows = [
                dict(r)
                for r in conn.execute(
                    """
                    SELECT cc.*, r.restaurant_name AS target_name, r.locality_name AS target_locality,
                           ce.restaurant_name AS competitor_name, ce.locality_name AS competitor_locality,
                           ce.google_rating, ce.official_website
                    FROM competitor_comparisons cc
                    JOIN restaurant_entities r ON r.restaurant_id = cc.target_restaurant_id
                    JOIN competitor_entities ce ON ce.competitor_id = cc.competitor_id
                    ORDER BY cc.created_at DESC LIMIT 300
                    """
                ).fetchall()
            ]
        finally:
            conn.close()
        return render_template("sections.html", page_title="Competitor Intelligence", section="competitors", rows=rows)

    @app.route("/pitches")
    def pitches_view() -> Any:
        conn = db.connect()
        try:
            rows = [
                dict(r)
                for r in conn.execute(
                    """
                    SELECT sm.*, r.restaurant_name, r.lead_id, r.locality_name
                    FROM sales_messages sm
                    JOIN restaurant_entities r ON r.restaurant_id = sm.restaurant_id
                    ORDER BY sm.updated_at DESC LIMIT 300
                    """
                ).fetchall()
            ]
        finally:
            conn.close()
        return render_template("sections.html", page_title="Sales Pitch Generator", section="pitches", rows=rows)

    @app.route("/coverage", methods=["GET", "POST"])
    def coverage_view() -> Any:
        if request.method == "POST":
            area_id = (request.form.get("area_id") or "").strip()
            pos = int(request.form.get("rotation_position") or 1)
            if area_id:
                AreaRotationManager(config, db).update_rotation_position(area_id, pos)
                flash(f"Updated rotation position for {area_id}.", "ok")
            return redirect(url_for("coverage_view"))

        rows = repo.list_localities_with_coverage()
        return render_template("sections.html", page_title="Area Coverage & Rotation", section="coverage", rows=rows)

    @app.route("/reports", methods=["GET", "POST"])
    def reports_view() -> Any:
        if request.method == "POST":
            action = request.form.get("action")
            if action == "regenerate":
                run_id = request.form.get("run_id") or ""
                if run_id:
                    daily_p, master_p = generate_daily_and_master_workbooks(config, db, run_id=run_id)
                    repo.update_run(run_id, daily_excel_path=str(daily_p), master_excel_path=str(master_p))
                    flash(f"Regenerated Excel workbooks for {run_id}.", "ok")
            elif action == "import_excel":
                f = request.files.get("excel_file")
                if f and f.filename and f.filename.lower().endswith(".xlsx"):
                    tmp = config.sandbox_dir / f"import_{secrets.token_hex(4)}.xlsx"
                    f.save(str(tmp))
                    try:
                        res = import_historical_excel(db, tmp)
                        flash(f"Imported {res['imported']} historical leads ({res['skipped_duplicates']} duplicates skipped).", "ok")
                    finally:
                        tmp.unlink(missing_ok=True)
                else:
                    flash("Please upload a valid .xlsx workbook.", "err")
            return redirect(url_for("reports_view"))

        daily_files = sorted(config.reports_daily_dir.glob("*.xlsx"), reverse=True)
        master_file = config.reports_master_dir / "Acuity_Kolkata_Restaurant_Master.xlsx"
        conn = db.connect()
        try:
            runs = [
                dict(r)
                for r in conn.execute("SELECT run_id, run_date, locality_name, status FROM daily_runs ORDER BY created_at DESC LIMIT 30").fetchall()
            ]
        finally:
            conn.close()
        return render_template(
            "operations.html",
            page_title="Excel Reports",
            section="reports",
            daily_files=[p.name for p in daily_files],
            master_exists=master_file.exists(),
            master_name=master_file.name,
            runs=runs,
        )

    @app.route("/reports/download/<kind>/<path:filename>")
    def download_report(kind: str, filename: str) -> Any:
        base = config.reports_daily_dir if kind == "daily" else config.reports_master_dir
        try:
            target = safe_resolve_within(base, filename)
        except PermissionError:
            abort(403)
        if not target.exists():
            abort(404)
        return send_file(str(target), as_attachment=True)

    @app.route("/email", methods=["GET", "POST"])
    def email_view() -> Any:
        delivery_svc = GmailDeliveryService(config, db)
        if request.method == "POST":
            run_id = request.form.get("run_id") or ""
            run = repo.get_run(run_id)
            if run and run.get("daily_excel_path"):
                res = delivery_svc.deliver_daily_report(
                    run_id=run_id, attachment_path=Path(run["daily_excel_path"])
                )
                flash(f"Delivery attempt outcome: {res.get('delivery_state')}", "info")
            else:
                flash("Run or daily Excel file missing.", "err")
            return redirect(url_for("email_view"))

        conn = db.connect()
        try:
            rows = [
                dict(r)
                for r in conn.execute("SELECT * FROM email_delivery ORDER BY updated_at DESC LIMIT 100").fetchall()
            ]
        finally:
            conn.close()
        return render_template(
            "operations.html",
            page_title="Email Delivery",
            section="email",
            rows=rows,
            auth_status=delivery_svc.authorization_status(),
            recipient=config.report_recipient,
        )

    @app.route("/jobs", methods=["GET", "POST"])
    def jobs_view() -> Any:
        if request.method == "POST":
            action = request.form.get("action")
            if action == "run_now":
                loc = (request.form.get("locality") or "").strip() or None
                skip_email = request.form.get("skip_email") == "1"
                ok, msg = coordinator.start_background_job(
                    locality_name=loc, trigger_type="manual_daily", skip_email=skip_email
                )
                flash(msg, "ok" if ok else "err")
            elif action == "pause":
                coordinator.set_paused(True)
                flash("Scheduler paused.", "ok")
            elif action == "resume_sched":
                coordinator.set_paused(False)
                flash("Scheduler resumed.", "ok")
            elif action == "cancel":
                if coordinator.request_cancel():
                    flash("Cancellation signal sent to active research job.", "info")
                else:
                    flash("No active in-process job to cancel.", "err")
            elif action == "resume_run":
                run_id = request.form.get("run_id") or ""
                ok, msg = coordinator.start_background_job(resume_run_id=run_id, trigger_type="resume")
                flash(msg, "ok" if ok else "err")
            return redirect(url_for("jobs_view"))

        localities = repo.list_localities_with_coverage()
        conn = db.connect()
        try:
            runs = [
                dict(r)
                for r in conn.execute("SELECT * FROM daily_runs ORDER BY created_at DESC LIMIT 50").fetchall()
            ]
        finally:
            conn.close()
        return render_template("operations.html", page_title="Research Jobs", section="jobs", runs=runs, localities=localities)

    @app.route("/activity")
    def activity_view() -> Any:
        conn = db.connect()
        try:
            rows = [
                dict(r)
                for r in conn.execute("SELECT * FROM agent_execution_logs ORDER BY created_at DESC LIMIT 200").fetchall()
            ]
        finally:
            conn.close()
        return render_template("sections.html", page_title="Antigravity Agent Activity", section="activity", rows=rows)

    @app.route("/health", methods=["GET", "POST"])
    def health_view() -> Any:
        if request.method == "POST" and request.form.get("action") == "backup_db":
            dest = db.backup_to(config.backups_dir, label="manual")
            flash(f"Created SQLite backup: {dest.name}", "ok")
            return redirect(url_for("health_view"))

        db_ok, db_msg = db.integrity_check()
        ai_ok, ai_msg = AntigravityClient(config).validate_executable()
        gmail_auth = GmailDeliveryService(config, db).authorization_status()
        disk = shutil.disk_usage(config.project_root)
        lan_ip = _detect_lan_ip()
        conn = db.connect()
        try:
            checks = [
                dict(r)
                for r in conn.execute("SELECT * FROM system_health ORDER BY checked_at DESC LIMIT 30").fetchall()
            ]
        finally:
            conn.close()
        health_info = {
            "db_ok": db_ok,
            "db_msg": db_msg,
            "ai_ok": ai_ok,
            "ai_msg": ai_msg,
            "gmail": gmail_auth,
            "free_gb": round(disk.free / (1024 ** 3), 2),
            "total_gb": round(disk.total / (1024 ** 3), 2),
            "lan_url": f"http://{lan_ip}:{config.web_port}",
            "scheduler_heartbeat": repo.get_setting("scheduler_heartbeat", "never"),
            "scheduler_state": repo.get_setting("scheduler_state", "UNKNOWN"),
        }
        return render_template("operations.html", page_title="System Health & Backups", section="health", health=health_info, checks=checks)

    @app.route("/settings", methods=["GET", "POST"])
    def settings_view() -> Any:
        if request.method == "POST":
            action = request.form.get("action")
            if action == "save_runtime":
                repo.set_setting("min_daily_leads", request.form.get("min_daily_leads") or "20")
                repo.set_setting("agy_concurrency", request.form.get("agy_concurrency") or "1")
                repo.set_setting("agy_max_requests_per_run", request.form.get("agy_max_requests_per_run") or "12")
                repo.set_setting("schedule_time", f"{request.form.get('schedule_hour','9')}:{request.form.get('schedule_minute','0')}")
                flash("Runtime settings saved.", "ok")
            elif action == "save_services":
                cat = load_services_catalogue(config.project_root)
                enabled_ids = set(request.form.getlist("enabled_services"))
                confirmed_ids = set(request.form.getlist("confirmed_services"))
                for _, cat_obj in cat.get("categories", {}).items():
                    for svc in cat_obj.get("services", []):
                        svc["enabled"] = svc["id"] in enabled_ids
                        svc["confirmed"] = svc["id"] in confirmed_ids
                save_services_catalogue(cat, config.project_root)
                db.seed_reference_data(config)
                flash("Acuity service catalogue updated.", "ok")
            return redirect(url_for("settings_view"))

        catalogue = load_services_catalogue(config.project_root)
        runtime_vals = {
            "min_daily_leads": repo.get_setting("min_daily_leads", str(config.min_daily_leads)),
            "agy_concurrency": repo.get_setting("agy_concurrency", str(config.agy_concurrency)),
            "agy_max_requests_per_run": repo.get_setting("agy_max_requests_per_run", str(config.agy_max_requests_per_run)),
            "schedule_hour": config.schedule_hour,
            "schedule_minute": config.schedule_minute,
        }
        return render_template("operations.html", page_title="Settings & Service Catalogue", section="settings", catalogue=catalogue, runtime=runtime_vals)

    return app
