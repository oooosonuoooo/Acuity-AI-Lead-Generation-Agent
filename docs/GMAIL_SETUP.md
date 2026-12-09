# Gmail API OAuth Setup Guide

Gmail delivery uses Google's proprietary Gmail REST API via OAuth 2.0 (`https://www.googleapis.com/auth/gmail.send` scope). Gmail account passwords are **never** collected or stored.

## One-Time OAuth Authorization Steps
1. In Google Cloud Console, create (or select) a project and enable the **Gmail API**.
2. Configure the OAuth Consent Screen and add the authorized sender Google account as a test user (if in testing mode).
3. Create **OAuth Client ID** credentials of type **Desktop app** and download the JSON file.
4. Save the file on Termux at:
   `config/gmail_credentials.json` (`chmod 600 config/gmail_credentials.json`).
5. Run:
   ```bash
   ./scripts/setup_gmail.sh
   ```
   Follow the authorization URL printed in the terminal, sign in with the authorized sender account, and grant `gmail.send` permission.
6. The refreshable OAuth token is saved to `config/gmail_token.json` (`chmod 600`).

## Safety & Delivery State Machine
- **Allowlist Enforcement**: Recipients are validated against `ACUITY_ALLOWED_RECIPIENTS` (`sales@acuitysoftwareservices.com`).
- **Duplicate Prevention**: `email_delivery` enforces one unique record per `run_id`. Once `delivery_state = DELIVERED`, re-runs or Excel regeneration never resend the same run email.
- **Ambiguous Outcomes**: Timeouts without confirmation enter `RECONCILE_REQUIRED` for administrator check rather than risking duplicate sends.
- **Pending State**: When `gmail_credentials.json` or `gmail_token.json` is absent, daily Excel generation still completes and email delivery is cleanly marked `AUTH_REQUIRED` for later retry from `/email`.
