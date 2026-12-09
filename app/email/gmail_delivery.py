"""Gmail API OAuth report delivery with strict allowlist, checksums, and state machine."""

from __future__ import annotations

import base64
import hashlib
import json
import os
from email.message import EmailMessage
from pathlib import Path
from typing import Any

from app.config import AppConfig
from app.database.repositories import AcuityRepository, DatabaseManager, new_id, now_ist_iso
from app.security.sanitizers import redact_secrets

GMAIL_SCOPES = ["https://www.googleapis.com/auth/gmail.send"]


def file_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def build_daily_report_email(
    *,
    run: dict[str, Any],
    opp_counts: dict[str, int],
    recipient: str,
    attachment_path: Path,
) -> tuple[str, str, EmailMessage]:
    locality = run["locality_name"]
    run_date = run["run_date"]
    total_leads = int(run.get("total_qualified_leads") or 0)
    owner_cnt = int(run.get("verified_owner_names") or 0)
    direct_cnt = int(run.get("verified_direct_owner_numbers") or 0)
    hot_cnt = int(run.get("hot_leads") or 0)
    warm_cnt = int(run.get("warm_leads") or 0)

    subject = f"Daily Kolkata Restaurant Sales Leads | {locality} | {run_date} | {total_leads} Leads"
    body = (
        "Dear Sales Team,\n\n"
        "Please find attached today's restaurant business lead generation and digital opportunity report "
        "for Acuity Software Services Pvt. Ltd.\n\n"
        f"Research Area: {locality}\n"
        f"Date: {run_date}\n"
        f"Total Qualified Leads: {total_leads}\n"
        f"Verified Owner Contacts: {owner_cnt}\n"
        f"Direct Owner Business Numbers: {direct_cnt}\n"
        f"Hot Leads: {hot_cnt}\n"
        f"Warm Leads: {warm_cnt}\n"
        f"Website Development Opportunities: {opp_counts.get('website', 0)}\n"
        f"ERP, CRM and POS Opportunities: {opp_counts.get('erp_crm_pos', 0)}\n"
        f"AI Automation Opportunities: {opp_counts.get('ai', 0)}\n\n"
        "The attached workbook contains restaurant details, publicly published business contact information, "
        "digital audit findings, recommended services, competitor comparisons and personalized sales pitches.\n\n"
        "Kindly prioritize the high-scoring leads for business development.\n\n"
        "Best regards,\n"
        "AI Business Intelligence and Lead Generation Agent\n"
        "Acuity Software Services Pvt. Ltd.\n"
    )

    msg = EmailMessage()
    msg["To"] = recipient
    msg["Subject"] = subject
    msg.set_content(body)

    if attachment_path.exists():
        data = attachment_path.read_bytes()
        msg.add_attachment(
            data,
            maintype="application",
            subtype="vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            filename=attachment_path.name,
        )
    return subject, body, msg


class GmailDeliveryService:
    """Delivers validated daily workbooks via authorized Gmail API OAuth only."""

    def __init__(self, config: AppConfig, db: DatabaseManager) -> None:
        self.config = config
        self.db = db
        self.repo = AcuityRepository(db)

    def authorization_status(self) -> dict[str, Any]:
        creds_ok = self.config.gmail_credentials_file.exists()
        token_ok = self.config.gmail_token_file.exists()
        if not creds_ok:
            return {
                "authorized": False,
                "state": "CREDENTIALS_MISSING",
                "message": f"OAuth client credentials not found at {self.config.gmail_credentials_file}",
            }
        if not token_ok:
            return {
                "authorized": False,
                "state": "AUTH_REQUIRED",
                "message": f"Run ./scripts/setup_gmail.sh to authorize Gmail OAuth token ({self.config.gmail_token_file})",
            }
        try:
            from google.oauth2.credentials import Credentials

            creds = Credentials.from_authorized_user_file(str(self.config.gmail_token_file), GMAIL_SCOPES)
            if creds and (creds.valid or creds.refresh_token):
                return {"authorized": True, "state": "AUTHORIZED", "message": "Gmail OAuth token ready"}
            return {"authorized": False, "state": "TOKEN_EXPIRED", "message": "Gmail OAuth token expired and lacks refresh token"}
        except Exception as exc:
            return {"authorized": False, "state": "INVALID_TOKEN", "message": redact_secrets(str(exc))}

    def run_interactive_oauth(self) -> Path:
        """One-time administrator OAuth consent procedure storing token with 0600 permissions."""
        if not self.config.gmail_credentials_file.exists():
            raise FileNotFoundError(
                f"Place Google OAuth Desktop client JSON at {self.config.gmail_credentials_file} before authorizing."
            )
        from google_auth_oauthlib.flow import InstalledAppFlow

        flow = InstalledAppFlow.from_client_secrets_file(
            str(self.config.gmail_credentials_file), GMAIL_SCOPES
        )
        creds = flow.run_local_server(port=0, open_browser=False)
        self.config.gmail_token_file.parent.mkdir(parents=True, exist_ok=True)
        self.config.gmail_token_file.write_text(creds.to_json(), encoding="utf-8")
        os.chmod(self.config.gmail_token_file, 0o600)
        return self.config.gmail_token_file

    def _get_opportunity_counts(self, run_id: str) -> dict[str, int]:
        conn = self.db.connect()
        try:
            rows = conn.execute(
                "SELECT opportunity_type, service_id FROM sales_opportunities WHERE run_id = ?",
                (run_id,),
            ).fetchall()
            counts = {"website": 0, "erp_crm_pos": 0, "ai": 0}
            for r in rows:
                otype = (r["opportunity_type"] or "").lower()
                sid = (r["service_id"] or "").lower()
                if "website" in otype or "menu" in sid or "order" in sid:
                    counts["website"] += 1
                if "business_management" in otype or any(k in sid for k in ("erp", "crm", "pos", "billing", "inventory")):
                    counts["erp_crm_pos"] += 1
                if "ai" in otype or "whatsapp" in sid or "automation" in sid:
                    counts["ai"] += 1
            return counts
        finally:
            conn.close()

    def deliver_daily_report(self, *, run_id: str, attachment_path: Path) -> dict[str, Any]:
        run = self.repo.get_run(run_id)
        if not run:
            raise ValueError(f"Run {run_id} not found")

        recipient = self.config.report_recipient.strip()
        allowed = {x.strip().lower() for x in self.config.allowed_recipients}
        if recipient.lower() not in allowed:
            raise PermissionError(f"Recipient '{recipient}' is not in ACUITY_ALLOWED_RECIPIENTS")

        if not attachment_path.exists():
            raise FileNotFoundError(f"Validated report file not found: {attachment_path}")

        checksum = file_sha256(attachment_path)
        size_mb = attachment_path.stat().st_size / (1024 * 1024)
        now = now_ist_iso()

        conn = self.db.connect()
        try:
            existing = conn.execute(
                "SELECT * FROM email_delivery WHERE run_id = ?", (run_id,)
            ).fetchone()
            existing_dict = dict(existing) if existing else None
        finally:
            conn.close()

        # Prevent duplicate delivery for the same run
        if existing_dict and existing_dict["delivery_state"] == "DELIVERED":
            return {
                "delivery_state": "DELIVERED",
                "gmail_message_id": existing_dict.get("gmail_message_id"),
                "already_delivered": True,
            }

        if existing_dict and existing_dict["delivery_state"] == "RECONCILE_REQUIRED":
            return {
                "delivery_state": "RECONCILE_REQUIRED",
                "gmail_message_id": existing_dict.get("gmail_message_id"),
                "error_message": "Previous attempt outcome uncertain; reconcile manually before resending.",
            }

        opp_counts = self._get_opportunity_counts(run_id)
        subject, _, email_msg = build_daily_report_email(
            run=run, opp_counts=opp_counts, recipient=recipient, attachment_path=attachment_path
        )

        # Create/update delivery record
        delivery_id = existing_dict["delivery_id"] if existing_dict else new_id("EML")
        attempts = (int(existing_dict["attempt_count"]) if existing_dict else 0) + 1

        if size_mb > self.config.max_attachment_mb:
            self._upsert_delivery(
                delivery_id=delivery_id,
                run_id=run_id,
                recipient=recipient,
                subject=subject,
                attachment_path=str(attachment_path),
                checksum=checksum,
                state="SKIPPED_OVER_LIMIT",
                attempts=attempts,
                error=f"Attachment {size_mb:.2f} MB exceeds max {self.config.max_attachment_mb} MB; retained locally.",
                now=now,
            )
            return {"delivery_state": "SKIPPED_OVER_LIMIT", "gmail_message_id": None}

        auth = self.authorization_status()
        if not auth["authorized"]:
            self._upsert_delivery(
                delivery_id=delivery_id,
                run_id=run_id,
                recipient=recipient,
                subject=subject,
                attachment_path=str(attachment_path),
                checksum=checksum,
                state="AUTH_REQUIRED",
                attempts=attempts,
                error=auth["message"],
                now=now,
            )
            return {
                "delivery_state": "AUTH_REQUIRED",
                "gmail_message_id": None,
                "error_message": auth["message"],
            }

        self._upsert_delivery(
            delivery_id=delivery_id,
            run_id=run_id,
            recipient=recipient,
            subject=subject,
            attachment_path=str(attachment_path),
            checksum=checksum,
            state="SENDING",
            attempts=attempts,
            now=now,
        )

        try:
            from google.auth.transport.requests import Request
            from google.oauth2.credentials import Credentials
            from googleapiclient.discovery import build
            from googleapiclient.errors import HttpError

            creds = Credentials.from_authorized_user_file(str(self.config.gmail_token_file), GMAIL_SCOPES)
            if creds.expired and creds.refresh_token:
                creds.refresh(Request())
                self.config.gmail_token_file.write_text(creds.to_json(), encoding="utf-8")
                os.chmod(self.config.gmail_token_file, 0o600)

            service = build("gmail", "v1", credentials=creds, cache_discovery=False)
            raw_b64 = base64.urlsafe_b64encode(email_msg.as_bytes()).decode("ascii")
            resp = service.users().messages().send(userId="me", body={"raw": raw_b64}).execute()
            msg_id = resp.get("id")
            if not msg_id:
                self._upsert_delivery(
                    delivery_id=delivery_id,
                    run_id=run_id,
                    recipient=recipient,
                    subject=subject,
                    attachment_path=str(attachment_path),
                    checksum=checksum,
                    state="RECONCILE_REQUIRED",
                    attempts=attempts,
                    api_resp=json.dumps(resp),
                    error="Gmail API returned no message id; verify Sent folder before retrying.",
                    now=now,
                )
                return {"delivery_state": "RECONCILE_REQUIRED", "gmail_message_id": None}

            self._upsert_delivery(
                delivery_id=delivery_id,
                run_id=run_id,
                recipient=recipient,
                subject=subject,
                attachment_path=str(attachment_path),
                checksum=checksum,
                state="DELIVERED",
                attempts=attempts,
                gmail_msg_id=msg_id,
                api_resp=json.dumps(resp),
                delivered_at=now_ist_iso(),
                now=now,
            )
            return {"delivery_state": "DELIVERED", "gmail_message_id": msg_id}

        except TimeoutError as exc:
            self._upsert_delivery(
                delivery_id=delivery_id,
                run_id=run_id,
                recipient=recipient,
                subject=subject,
                attachment_path=str(attachment_path),
                checksum=checksum,
                state="RECONCILE_REQUIRED",
                attempts=attempts,
                error=f"Ambiguous timeout during send: {redact_secrets(str(exc))}",
                now=now,
            )
            return {"delivery_state": "RECONCILE_REQUIRED", "gmail_message_id": None}
        except Exception as exc:
            status_code = getattr(getattr(exc, "resp", None), "status", None)
            state = "FAILED_RETRYABLE" if status_code in (429, 500, 502, 503, 504, None) else "FAILED_PERMANENT"
            self._upsert_delivery(
                delivery_id=delivery_id,
                run_id=run_id,
                recipient=recipient,
                subject=subject,
                attachment_path=str(attachment_path),
                checksum=checksum,
                state=state,
                attempts=attempts,
                error=redact_secrets(str(exc))[:500],
                now=now,
            )
            return {
                "delivery_state": state,
                "gmail_message_id": None,
                "error_message": redact_secrets(str(exc)),
            }

    def _upsert_delivery(
        self,
        *,
        delivery_id: str,
        run_id: str,
        recipient: str,
        subject: str,
        attachment_path: str,
        checksum: str,
        state: str,
        attempts: int,
        now: str,
        gmail_msg_id: str | None = None,
        api_resp: str | None = None,
        error: str | None = None,
        delivered_at: str | None = None,
    ) -> None:
        with self.db.transaction() as tx:
            tx.execute(
                """
                INSERT INTO email_delivery(
                    delivery_id, run_id, recipient_email, subject, attachment_path,
                    attachment_checksum, delivery_state, attempt_count, gmail_message_id,
                    api_response_json, error_message, last_attempt_at, delivered_at,
                    created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(run_id) DO UPDATE SET
                    recipient_email = excluded.recipient_email,
                    subject = excluded.subject,
                    attachment_path = excluded.attachment_path,
                    attachment_checksum = excluded.attachment_checksum,
                    delivery_state = excluded.delivery_state,
                    attempt_count = excluded.attempt_count,
                    gmail_message_id = COALESCE(excluded.gmail_message_id, email_delivery.gmail_message_id),
                    api_response_json = COALESCE(excluded.api_response_json, email_delivery.api_response_json),
                    error_message = excluded.error_message,
                    last_attempt_at = excluded.last_attempt_at,
                    delivered_at = COALESCE(excluded.delivered_at, email_delivery.delivered_at),
                    updated_at = excluded.updated_at
                """,
                (
                    delivery_id,
                    run_id,
                    recipient,
                    subject,
                    attachment_path,
                    checksum,
                    state,
                    attempts,
                    gmail_msg_id,
                    api_resp,
                    error,
                    now,
                    delivered_at,
                    now,
                    now,
                ),
            )
