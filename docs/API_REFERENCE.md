# Web Routes & CLI Reference

## Web Dashboard Routes (Session Auth + LAN IP Guard + CSRF on POST)
- `GET/POST /login` — Authenticate using username & PBKDF2-verified password
- `POST /logout` — Clear session
- `GET /` — Executive Overview (KPIs + 4 local SVG analytics charts)
- `GET /leads/today` — Today's qualified leads
- `GET /leads` — All historical leads with search, locality/priority/category/owner filters, pagination
- `GET /leads/hot` — Filtered HOT leads
- `POST /leads/export-selected` — Export selected leads as CSV
- `GET /leads/<restaurant_id>` — Full lead detail, score breakdown, audits, evidence, competitors, draft editor
- `POST /leads/<restaurant_id>/followup` — Update follow-up status, assignee, notes, mark reviewed
- `POST /leads/<restaurant_id>/draft` — Save edited WhatsApp/email/call script draft
- `POST /leads/<restaurant_id>/suppress` — Suppress contact and block compose links
- `GET /leads/<restaurant_id>/download` — Download JSON briefing for one restaurant
- `GET /contacts`, `/audits`, `/opportunities`, `/competitors`, `/pitches`, `/activity` — Module inspection views
- `GET/POST /coverage` — Locality rotation table & priority reordering
- `GET/POST /reports` & `GET /reports/download/<kind>/<filename>` — Daily/Master Excel downloads, regeneration, historical import
- `GET/POST /email` — Gmail OAuth authorization state & delivery retries
- `GET/POST /jobs` — Manual locality trigger, scheduler pause/resume, active cancellation, resume paused runs
- `GET/POST /health` — Integrity check, Antigravity/Gmail/scheduler status, consistent DB backup
- `GET/POST /settings` — Quota caps, lead target, and `config/services.yaml` toggles

## Python CLI (`python -m app.main <command>`)
- `init-db` | `web` | `scheduler` | `run-now [--locality ...] [--resume-run-id ...] [--skip-email]` | `doctor` | `auth-gmail` | `set-password --username ... --password ...` | `export-excel --run-id ...` | `import-excel <path>`
