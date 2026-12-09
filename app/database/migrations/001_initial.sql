-- Acuity AI Restaurant Intelligence & Lead Generation Agent
-- Initial Schema (Migration 001) — 29 Core Tables + Migration Tracking

PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS schema_migrations (
    version TEXT PRIMARY KEY,
    applied_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS localities (
    area_id TEXT PRIMARY KEY,
    name TEXT NOT NULL UNIQUE,
    normalized_name TEXT NOT NULL,
    alternative_names_json TEXT NOT NULL DEFAULT '[]',
    pin_codes_json TEXT NOT NULL DEFAULT '[]',
    zone TEXT,
    rotation_position INTEGER NOT NULL,
    active INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS area_coverage (
    area_id TEXT PRIMARY KEY REFERENCES localities(area_id) ON DELETE CASCADE,
    rotation_cycle INTEGER NOT NULL DEFAULT 1,
    coverage_status TEXT NOT NULL DEFAULT 'PENDING',
    previous_research_dates_json TEXT NOT NULL DEFAULT '[]',
    total_businesses_discovered INTEGER NOT NULL DEFAULT 0,
    total_qualified_leads INTEGER NOT NULL DEFAULT 0,
    direct_owner_contacts INTEGER NOT NULL DEFAULT 0,
    last_completed_run_id TEXT,
    last_completed_at TEXT,
    revisit_required INTEGER NOT NULL DEFAULT 0,
    revisit_notes TEXT,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS daily_runs (
    run_id TEXT PRIMARY KEY,
    run_date TEXT NOT NULL,
    area_id TEXT NOT NULL REFERENCES localities(area_id),
    locality_name TEXT NOT NULL,
    trigger_type TEXT NOT NULL DEFAULT 'scheduled',
    status TEXT NOT NULL DEFAULT 'PENDING',
    started_at TEXT,
    finished_at TEXT,
    total_candidates_discovered INTEGER NOT NULL DEFAULT 0,
    total_businesses_researched INTEGER NOT NULL DEFAULT 0,
    total_qualified_leads INTEGER NOT NULL DEFAULT 0,
    verified_owner_names INTEGER NOT NULL DEFAULT 0,
    verified_direct_owner_numbers INTEGER NOT NULL DEFAULT 0,
    general_restaurant_contacts INTEGER NOT NULL DEFAULT 0,
    hot_leads INTEGER NOT NULL DEFAULT 0,
    warm_leads INTEGER NOT NULL DEFAULT 0,
    potential_leads INTEGER NOT NULL DEFAULT 0,
    low_priority_leads INTEGER NOT NULL DEFAULT 0,
    duplicates_removed INTEGER NOT NULL DEFAULT 0,
    pending_count INTEGER NOT NULL DEFAULT 0,
    excluded_count INTEGER NOT NULL DEFAULT 0,
    ai_engine TEXT NOT NULL DEFAULT 'antigravity_cli',
    ai_status TEXT NOT NULL DEFAULT 'PENDING',
    sources_used_json TEXT NOT NULL DEFAULT '[]',
    research_limitations TEXT,
    daily_excel_path TEXT,
    master_excel_path TEXT,
    email_delivery_status TEXT NOT NULL DEFAULT 'PENDING',
    gmail_message_id TEXT,
    next_locality_name TEXT,
    error_message TEXT,
    is_canonical_daily INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE UNIQUE INDEX IF NOT EXISTS idx_daily_runs_canonical_date_area
    ON daily_runs(run_date, area_id) WHERE is_canonical_daily = 1 AND status != 'CANCELLED';

CREATE TABLE IF NOT EXISTS restaurant_entities (
    restaurant_id TEXT PRIMARY KEY,
    canonical_business_id TEXT NOT NULL,
    lead_id TEXT UNIQUE,
    area_id TEXT REFERENCES localities(area_id),
    locality_name TEXT NOT NULL,
    restaurant_name TEXT NOT NULL,
    normalized_name TEXT NOT NULL,
    legal_business_name TEXT,
    brand_name TEXT,
    business_category TEXT NOT NULL,
    cuisine TEXT,
    operational_status TEXT NOT NULL DEFAULT 'OPERATIONAL',
    full_address TEXT,
    normalized_address TEXT,
    pin_code TEXT,
    opening_date_or_year TEXT,
    known_outlets_count INTEGER DEFAULT 1,
    parent_company TEXT,
    franchise_relationship TEXT,
    google_maps_url TEXT,
    google_rating REAL,
    review_count INTEGER,
    published_price_range TEXT,
    official_website TEXT,
    website_domain TEXT,
    facebook_url TEXT,
    instagram_url TEXT,
    zomato_url TEXT,
    swiggy_url TEXT,
    qualification_status TEXT NOT NULL DEFAULT 'PENDING',
    verification_status TEXT NOT NULL DEFAULT 'UNVERIFIED',
    first_discovered_run_id TEXT REFERENCES daily_runs(run_id),
    last_verified_at TEXT,
    sales_followup_status TEXT NOT NULL DEFAULT 'NEW',
    assigned_to TEXT,
    reviewed_by_sales INTEGER NOT NULL DEFAULT 0,
    internal_notes TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS restaurant_aliases (
    alias_id TEXT PRIMARY KEY,
    restaurant_id TEXT NOT NULL REFERENCES restaurant_entities(restaurant_id) ON DELETE CASCADE,
    alias_name TEXT NOT NULL,
    normalized_alias TEXT NOT NULL,
    alias_type TEXT NOT NULL DEFAULT 'brand',
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS restaurant_outlets (
    outlet_id TEXT PRIMARY KEY,
    restaurant_id TEXT NOT NULL REFERENCES restaurant_entities(restaurant_id) ON DELETE CASCADE,
    outlet_name TEXT NOT NULL,
    locality_name TEXT NOT NULL,
    full_address TEXT,
    pin_code TEXT,
    primary_phone TEXT,
    operational_status TEXT NOT NULL DEFAULT 'OPERATIONAL',
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS business_owners (
    owner_id TEXT PRIMARY KEY,
    restaurant_id TEXT NOT NULL REFERENCES restaurant_entities(restaurant_id) ON DELETE CASCADE,
    full_name TEXT NOT NULL,
    normalized_name TEXT NOT NULL,
    designation TEXT,
    professional_association TEXT,
    direct_business_phone TEXT,
    normalized_direct_phone TEXT,
    public_business_email TEXT,
    public_whatsapp_number TEXT,
    profile_url TEXT,
    ownership_evidence TEXT,
    contact_attribution_evidence TEXT,
    verification_status TEXT NOT NULL DEFAULT 'UNVERIFIED',
    confidence REAL NOT NULL DEFAULT 0.0,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS restaurant_contacts (
    contact_id TEXT PRIMARY KEY,
    restaurant_id TEXT NOT NULL REFERENCES restaurant_entities(restaurant_id) ON DELETE CASCADE,
    owner_id TEXT REFERENCES business_owners(owner_id) ON DELETE SET NULL,
    contact_purpose TEXT NOT NULL,
    is_direct_owner INTEGER NOT NULL DEFAULT 0,
    raw_phone TEXT,
    normalized_phone TEXT,
    whatsapp_advertised INTEGER NOT NULL DEFAULT 0,
    whatsapp_number TEXT,
    email_address TEXT,
    department_email TEXT,
    verification_status TEXT NOT NULL DEFAULT 'UNVERIFIED',
    attribution_confidence REAL NOT NULL DEFAULT 0.0,
    source_url TEXT,
    last_checked_at TEXT,
    is_primary INTEGER NOT NULL DEFAULT 0,
    suppressed INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS contact_observations (
    observation_id TEXT PRIMARY KEY,
    restaurant_id TEXT NOT NULL REFERENCES restaurant_entities(restaurant_id) ON DELETE CASCADE,
    contact_id TEXT REFERENCES restaurant_contacts(contact_id) ON DELETE SET NULL,
    observed_raw_value TEXT NOT NULL,
    normalized_value TEXT,
    contact_type TEXT NOT NULL,
    attributed_role TEXT,
    source_url TEXT NOT NULL,
    source_type TEXT NOT NULL,
    observed_at TEXT NOT NULL,
    conflict_flag INTEGER NOT NULL DEFAULT 0,
    preferred_flag INTEGER NOT NULL DEFAULT 0,
    notes TEXT
);

CREATE TABLE IF NOT EXISTS source_evidence (
    evidence_id TEXT PRIMARY KEY,
    run_id TEXT REFERENCES daily_runs(run_id) ON DELETE SET NULL,
    restaurant_id TEXT NOT NULL REFERENCES restaurant_entities(restaurant_id) ON DELETE CASCADE,
    related_person_or_contact_id TEXT,
    field_being_verified TEXT NOT NULL,
    observed_value TEXT NOT NULL,
    original_source_url TEXT NOT NULL,
    source_type TEXT NOT NULL,
    source_publication_date TEXT,
    verification_timestamp TEXT NOT NULL,
    short_observation TEXT,
    verification_status TEXT NOT NULL,
    attribution_confidence REAL NOT NULL DEFAULT 0.5,
    conflict_notes TEXT
);

CREATE TABLE IF NOT EXISTS research_candidates (
    candidate_id TEXT PRIMARY KEY,
    run_id TEXT NOT NULL REFERENCES daily_runs(run_id) ON DELETE CASCADE,
    area_id TEXT NOT NULL REFERENCES localities(area_id),
    restaurant_name TEXT NOT NULL,
    normalized_name TEXT NOT NULL,
    category TEXT,
    address TEXT,
    pin_code TEXT,
    raw_phone TEXT,
    normalized_phone TEXT,
    website TEXT,
    source_url TEXT,
    discovery_method TEXT NOT NULL,
    raw_payload_json TEXT NOT NULL DEFAULT '{}',
    processing_status TEXT NOT NULL DEFAULT 'DISCOVERED',
    matched_restaurant_id TEXT REFERENCES restaurant_entities(restaurant_id),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS research_tasks (
    task_id TEXT PRIMARY KEY,
    run_id TEXT NOT NULL REFERENCES daily_runs(run_id) ON DELETE CASCADE,
    stage_name TEXT NOT NULL,
    batch_index INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL DEFAULT 'PENDING',
    attempts INTEGER NOT NULL DEFAULT 0,
    input_payload_json TEXT NOT NULL DEFAULT '{}',
    output_payload_json TEXT,
    error_message TEXT,
    started_at TEXT,
    finished_at TEXT
);

CREATE TABLE IF NOT EXISTS research_checkpoints (
    checkpoint_id TEXT PRIMARY KEY,
    run_id TEXT NOT NULL REFERENCES daily_runs(run_id) ON DELETE CASCADE,
    stage_name TEXT NOT NULL,
    cursor_index INTEGER NOT NULL DEFAULT 0,
    state_json TEXT NOT NULL DEFAULT '{}',
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS digital_audits (
    audit_id TEXT PRIMARY KEY,
    run_id TEXT REFERENCES daily_runs(run_id) ON DELETE SET NULL,
    restaurant_id TEXT NOT NULL REFERENCES restaurant_entities(restaurant_id) ON DELETE CASCADE,
    target_url TEXT,
    check_date TEXT NOT NULL,
    website_available INTEGER,
    https_enabled INTEGER,
    mobile_responsive INTEGER,
    http_status_code INTEGER,
    response_time_ms INTEGER,
    online_menu_available INTEGER,
    qr_menu_available INTEGER,
    direct_online_ordering INTEGER,
    table_reservation_available INTEGER,
    payment_integration_visible INTEGER,
    loyalty_programme_visible INTEGER,
    enquiry_form_available INTEGER,
    whatsapp_integration_visible INTEGER,
    broken_links_count INTEGER DEFAULT 0,
    finding_category TEXT NOT NULL,
    observed_finding TEXT NOT NULL,
    business_significance TEXT,
    recommended_improvement TEXT,
    evidence_confidence REAL NOT NULL DEFAULT 0.5,
    raw_probe_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS service_catalogue (
    service_id TEXT PRIMARY KEY,
    category_key TEXT NOT NULL,
    category_label TEXT NOT NULL,
    service_name TEXT NOT NULL,
    enabled INTEGER NOT NULL DEFAULT 1,
    confirmed INTEGER NOT NULL DEFAULT 1,
    description TEXT,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS sales_opportunities (
    opportunity_id TEXT PRIMARY KEY,
    run_id TEXT REFERENCES daily_runs(run_id) ON DELETE SET NULL,
    restaurant_id TEXT NOT NULL REFERENCES restaurant_entities(restaurant_id) ON DELETE CASCADE,
    service_id TEXT REFERENCES service_catalogue(service_id),
    opportunity_type TEXT NOT NULL,
    title TEXT NOT NULL,
    rationale TEXT NOT NULL,
    is_confirmed_service INTEGER NOT NULL DEFAULT 1,
    requires_discovery_discussion INTEGER NOT NULL DEFAULT 0,
    priority_rank INTEGER NOT NULL DEFAULT 1,
    evidence_refs_json TEXT NOT NULL DEFAULT '[]',
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS lead_scores (
    score_id TEXT PRIMARY KEY,
    run_id TEXT REFERENCES daily_runs(run_id) ON DELETE SET NULL,
    restaurant_id TEXT NOT NULL REFERENCES restaurant_entities(restaurant_id) ON DELETE CASCADE,
    owner_identity_pts INTEGER NOT NULL DEFAULT 0,
    direct_owner_contact_pts INTEGER NOT NULL DEFAULT 0,
    verified_restaurant_contact_pts INTEGER NOT NULL DEFAULT 0,
    website_digital_opportunity_pts INTEGER NOT NULL DEFAULT 0,
    erp_crm_pos_automation_pts INTEGER NOT NULL DEFAULT 0,
    recent_opening_expansion_pts INTEGER NOT NULL DEFAULT 0,
    other_growth_opportunities_pts INTEGER NOT NULL DEFAULT 0,
    total_score INTEGER NOT NULL DEFAULT 0,
    lead_priority TEXT NOT NULL,
    component_reasons_json TEXT NOT NULL DEFAULT '{}',
    evidence_refs_json TEXT NOT NULL DEFAULT '[]',
    scored_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS sales_messages (
    message_id TEXT PRIMARY KEY,
    run_id TEXT REFERENCES daily_runs(run_id) ON DELETE SET NULL,
    restaurant_id TEXT NOT NULL REFERENCES restaurant_entities(restaurant_id) ON DELETE CASCADE,
    whatsapp_draft TEXT NOT NULL,
    email_subject TEXT NOT NULL,
    email_body TEXT NOT NULL,
    cold_call_script TEXT NOT NULL,
    recommended_services_json TEXT NOT NULL DEFAULT '[]',
    observed_opportunity TEXT NOT NULL,
    meeting_agenda TEXT NOT NULL,
    proposed_solution TEXT NOT NULL,
    competitor_comparison_summary TEXT,
    followup_strategy TEXT NOT NULL,
    draft_status TEXT NOT NULL DEFAULT 'DRAFT_FOR_REVIEW',
    edited_by_user INTEGER NOT NULL DEFAULT 0,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS competitor_entities (
    competitor_id TEXT PRIMARY KEY,
    restaurant_name TEXT NOT NULL,
    normalized_name TEXT NOT NULL,
    locality_name TEXT NOT NULL,
    category TEXT,
    cuisine TEXT,
    price_range TEXT,
    official_website TEXT,
    google_maps_url TEXT,
    google_rating REAL,
    review_count INTEGER,
    zomato_url TEXT,
    swiggy_url TEXT,
    promoted_restaurant_id TEXT REFERENCES restaurant_entities(restaurant_id),
    source_url TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS competitor_relationships (
    relationship_id TEXT PRIMARY KEY,
    target_restaurant_id TEXT NOT NULL REFERENCES restaurant_entities(restaurant_id) ON DELETE CASCADE,
    competitor_id TEXT NOT NULL REFERENCES competitor_entities(competitor_id) ON DELETE CASCADE,
    match_basis TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS competitor_comparisons (
    comparison_id TEXT PRIMARY KEY,
    run_id TEXT REFERENCES daily_runs(run_id) ON DELETE SET NULL,
    target_restaurant_id TEXT NOT NULL REFERENCES restaurant_entities(restaurant_id) ON DELETE CASCADE,
    competitor_id TEXT NOT NULL REFERENCES competitor_entities(competitor_id) ON DELETE CASCADE,
    dimension TEXT NOT NULL,
    target_observation TEXT NOT NULL,
    competitor_observation TEXT NOT NULL,
    target_source_url TEXT,
    competitor_source_url TEXT,
    opportunity_gap TEXT,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS lead_history (
    history_id TEXT PRIMARY KEY,
    restaurant_id TEXT NOT NULL REFERENCES restaurant_entities(restaurant_id) ON DELETE CASCADE,
    lead_id TEXT NOT NULL,
    run_id TEXT NOT NULL REFERENCES daily_runs(run_id) ON DELETE CASCADE,
    delivered_date TEXT NOT NULL,
    locality_name TEXT NOT NULL,
    lead_score INTEGER NOT NULL,
    lead_priority TEXT NOT NULL,
    delivery_status TEXT NOT NULL DEFAULT 'RECORDED',
    source_origin TEXT NOT NULL DEFAULT 'LIVE_RESEARCH',
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS duplicate_records (
    duplicate_id TEXT PRIMARY KEY,
    run_id TEXT REFERENCES daily_runs(run_id) ON DELETE SET NULL,
    candidate_name TEXT NOT NULL,
    matched_restaurant_id TEXT NOT NULL REFERENCES restaurant_entities(restaurant_id) ON DELETE CASCADE,
    match_reason TEXT NOT NULL,
    similarity_score REAL NOT NULL DEFAULT 1.0,
    resolution_status TEXT NOT NULL DEFAULT 'AUTO_DEDUPED',
    decision_notes TEXT,
    decided_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS excluded_leads (
    exclusion_id TEXT PRIMARY KEY,
    run_id TEXT NOT NULL REFERENCES daily_runs(run_id) ON DELETE CASCADE,
    candidate_name TEXT NOT NULL,
    locality_name TEXT NOT NULL,
    reason_code TEXT NOT NULL,
    reason_detail TEXT NOT NULL,
    raw_phone TEXT,
    source_url TEXT,
    status TEXT NOT NULL DEFAULT 'EXCLUDED',
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS email_delivery (
    delivery_id TEXT PRIMARY KEY,
    run_id TEXT NOT NULL UNIQUE REFERENCES daily_runs(run_id) ON DELETE CASCADE,
    recipient_email TEXT NOT NULL,
    subject TEXT NOT NULL,
    attachment_path TEXT,
    attachment_checksum TEXT,
    delivery_state TEXT NOT NULL DEFAULT 'PENDING',
    attempt_count INTEGER NOT NULL DEFAULT 0,
    gmail_message_id TEXT,
    api_response_json TEXT,
    error_message TEXT,
    last_attempt_at TEXT,
    delivered_at TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS application_settings (
    setting_key TEXT PRIMARY KEY,
    setting_value TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS agent_execution_logs (
    log_id TEXT PRIMARY KEY,
    run_id TEXT REFERENCES daily_runs(run_id) ON DELETE SET NULL,
    stage_name TEXT NOT NULL,
    conversation_id TEXT,
    model_name TEXT,
    status TEXT NOT NULL,
    duration_seconds REAL,
    input_tokens INTEGER,
    output_tokens INTEGER,
    total_tokens INTEGER,
    error_message TEXT,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS system_health (
    health_id TEXT PRIMARY KEY,
    checked_at TEXT NOT NULL,
    component TEXT NOT NULL,
    status TEXT NOT NULL,
    details_json TEXT NOT NULL DEFAULT '{}'
);

CREATE TABLE IF NOT EXISTS suppressed_contacts (
    suppression_id TEXT PRIMARY KEY,
    restaurant_id TEXT REFERENCES restaurant_entities(restaurant_id) ON DELETE SET NULL,
    contact_value TEXT NOT NULL,
    contact_type TEXT NOT NULL,
    reason TEXT NOT NULL,
    suppressed_by TEXT NOT NULL,
    suppressed_at TEXT NOT NULL
);

-- Indexes for fast deduplication, search, and reporting
CREATE INDEX IF NOT EXISTS idx_rest_norm_name ON restaurant_entities(normalized_name);
CREATE INDEX IF NOT EXISTS idx_rest_norm_addr ON restaurant_entities(normalized_address);
CREATE INDEX IF NOT EXISTS idx_rest_domain ON restaurant_entities(website_domain);
CREATE INDEX IF NOT EXISTS idx_rest_area ON restaurant_entities(area_id);
CREATE INDEX IF NOT EXISTS idx_rest_qual ON restaurant_entities(qualification_status);
CREATE INDEX IF NOT EXISTS idx_rest_run ON restaurant_entities(first_discovered_run_id);
CREATE INDEX IF NOT EXISTS idx_aliases_norm ON restaurant_aliases(normalized_alias);
CREATE INDEX IF NOT EXISTS idx_contacts_norm_phone ON restaurant_contacts(normalized_phone);
CREATE INDEX IF NOT EXISTS idx_contacts_rest ON restaurant_contacts(restaurant_id);
CREATE INDEX IF NOT EXISTS idx_owners_rest ON business_owners(restaurant_id);
CREATE INDEX IF NOT EXISTS idx_owners_phone ON business_owners(normalized_direct_phone);
CREATE INDEX IF NOT EXISTS idx_evidence_rest ON source_evidence(restaurant_id);
CREATE INDEX IF NOT EXISTS idx_evidence_run ON source_evidence(run_id);
CREATE INDEX IF NOT EXISTS idx_scores_rest ON lead_scores(restaurant_id);
CREATE INDEX IF NOT EXISTS idx_scores_total ON lead_scores(total_score DESC);
CREATE INDEX IF NOT EXISTS idx_history_run ON lead_history(run_id);
CREATE INDEX IF NOT EXISTS idx_history_rest ON lead_history(restaurant_id);
CREATE INDEX IF NOT EXISTS idx_candidates_run ON research_candidates(run_id);
CREATE INDEX IF NOT EXISTS idx_audits_rest ON digital_audits(restaurant_id);
CREATE INDEX IF NOT EXISTS idx_suppressed_value ON suppressed_contacts(contact_value);
