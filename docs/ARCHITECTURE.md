# Architecture Overview

Acuity AI is a modular Python + SQLite business intelligence platform running locally on Android (Termux + Debian PRoot-Distro) with **Google Antigravity CLI (`agy`)** as the sole AI engine.

## System Architecture

```mermaid
flowchart TD
    Sched["APScheduler Daemon (09:00 Asia/Kolkata)"] --> Coord["JobCoordinator + POSIX File Lock"]
    Web["Waitress + Flask Dashboard (:8080)"] --> Coord
    Coord --> Rot["AreaRotationManager (72 Kolkata Localities)"]
    Coord --> Pipe["ResearchPipeline Orchestrator"]

    Pipe --> OSM["OSM Nominatim & Overpass"]
    Pipe --> Agy["AntigravityClient (agy -p --json-schema)"]
    Agy --> AgyCLI["/usr/local/bin/agy (Restricted Sandbox)"]

    OSM --> Verify["URLResolver + Normalization + Qualification"]
    Agy --> Verify
    Verify --> Dedupe["DeduplicationEngine"]
    Dedupe --> Audit["DigitalAuditor (Robots-aware HTTP Probe)"]
    Audit --> Prop["Proposals & Competitor Analysis"]
    Prop --> Score["Deterministic 100-pt Scorer"]

    Score --> DB[("SQLite WAL DB (29 Tables)")]
    DB --> XLS["11-Sheet Excel Generator + Validator"]
    XLS --> Gmail["Gmail API OAuth Delivery State Machine"]
    DB --> Web
```

## Research Data Flow

```mermaid
sequenceDiagram
    participant S as Scheduler (09:00 IST)
    participant P as ResearchPipeline
    participant A as Antigravity CLI
    participant D as SQLite DB
    participant E as Excel + Gmail

    S->>P: Select next pending locality (starting Sodepur)
    P->>A: Discovery Pass 1 & 2 (structured JSON)
    P->>P: Resolve redirects, normalize phones, dedupe vs history
    P->>A: Targeted Owner & Direct Contact Search (batched)
    P->>P: HTTP Digital Audit on official websites
    P->>A: Competitor Analysis & Personalized Sales Drafts
    P->>P: Deterministic 100-pt Scoring
    P->>D: Persist entities, evidence, audits, scores, checkpoints
    P->>E: Generate & reopen-validate Daily + Master .xlsx
    E->>E: Deliver Daily .xlsx via Gmail OAuth (if authorized)
```

## Directory Map
- `app/ai/`: Antigravity CLI adapter, schema validator, error classifier.
- `app/research/`: Discovery, URL resolution, qualification, targeted owner search, HTTP auditor, competitors, and pipeline orchestrator.
- `app/leads/`: Phone/name/address/domain normalization, deduplication, deterministic scoring, outreach scrubber.
- `app/database/`: Migrations (`001_initial.sql`), Pydantic models, SQLite WAL repository & backup utilities.
- `app/reports/`: 11-sheet OpenPyXL workbook builder, reopen validator, historical Excel importer.
- `app/email/`: Gmail API OAuth delivery engine.
- `app/scheduler/`: 72-locality Kolkata rotation and 09:00 IST scheduler with wake-lock and missed-run catch-up.
- `app/web/`: Flask + Waitress dashboard, templates, locally hosted CSS/JS.
- `app/security/`: PBKDF2 password hashing, CSRF, rate limiter, LAN IP restriction, Excel formula & prompt-injection sanitizers.
