# SQLite Database Schema (`data/acuity_leads.db`)

SQLite operates in `WAL` mode with `PRAGMA foreign_keys = ON`, `busy_timeout = 15000`, transactional writes, automatic pre-migration backups, and `PRAGMA integrity_check` verification.

## Entity Relationship Diagram

```mermaid
erDiagram
    localities ||--|| area_coverage : tracks
    localities ||--o{ daily_runs : schedules
    daily_runs ||--o{ restaurant_entities : discovers
    restaurant_entities ||--o{ business_owners : owned_by
    restaurant_entities ||--o{ restaurant_contacts : reachable_via
    restaurant_entities ||--o{ source_evidence : verified_by
    restaurant_entities ||--o{ digital_audits : audited_in
    restaurant_entities ||--o{ sales_opportunities : targets
    restaurant_entities ||--o{ lead_scores : scored_in
    restaurant_entities ||--o{ sales_messages : pitched_via
    restaurant_entities ||--o{ competitor_relationships : compared_to
    competitor_entities ||--o{ competitor_relationships : peer
    daily_runs ||--o| email_delivery : delivered_via
```

## Core Tables (29 Tables + `schema_migrations`)
1. `localities`, `area_coverage` — 72 Greater Kolkata localities & rotation tracking
2. `daily_runs`, `research_candidates`, `research_tasks`, `research_checkpoints` — Execution lifecycle & resume cursors
3. `restaurant_entities`, `restaurant_aliases`, `restaurant_outlets` — Canonical restaurants, brand aliases, multi-outlet records
4. `business_owners`, `restaurant_contacts`, `contact_observations`, `suppressed_contacts` — Decision-makers, phones/emails/WhatsApp, attribution & suppression
5. `source_evidence` — Field-level verification evidence, URLs, timestamps, conflicts
6. `digital_audits`, `service_catalogue`, `sales_opportunities` — HTTP audit observations & Acuity service alignment
7. `lead_scores`, `sales_messages` — Deterministic 100-pt rubric breakdown & human-reviewable sales drafts
8. `competitor_entities`, `competitor_relationships`, `competitor_comparisons` — Peer intelligence isolated from daily lead counts
9. `lead_history`, `duplicate_records`, `excluded_leads` — Historical deduplication & exclusion audit trail
10. `email_delivery`, `application_settings`, `agent_execution_logs`, `system_health` — Email state machine, settings, AI telemetry, health monitoring
