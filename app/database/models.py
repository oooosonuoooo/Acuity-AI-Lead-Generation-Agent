"""Pydantic schemas and domain constants for Acuity AI."""

from __future__ import annotations

from typing import Literal, Optional

from pydantic import BaseModel, Field

VerificationStatus = Literal[
    "VERIFIED_OFFICIAL",
    "CORROBORATED",
    "SINGLE_PUBLIC_SOURCE",
    "CONFLICTING_INFORMATION",
    "HISTORICAL",
    "UNAVAILABLE",
    "UNVERIFIED",
]

AuditFindingCategory = Literal[
    "OBSERVED_ISSUE",
    "OBSERVED_STRENGTH",
    "COMPARATIVE_GAP",
    "POTENTIAL_OPPORTUNITY",
    "NOT_TESTED",
    "UNKNOWN",
]

LeadPriority = Literal["HOT", "WARM", "POTENTIAL", "LOW PRIORITY"]

ContactPurpose = Literal[
    "direct_owner",
    "manager",
    "reception",
    "reservation",
    "delivery",
    "whatsapp_business",
    "general_business",
]


class ContactInput(BaseModel):
    raw_phone: Optional[str] = None
    contact_purpose: str = "general_business"
    is_direct_owner: bool = False
    whatsapp_advertised: bool = False
    whatsapp_number: Optional[str] = None
    email_address: Optional[str] = None
    source_url: str = ""
    attribution_note: str = ""


class OwnerInput(BaseModel):
    full_name: str
    designation: str = "Owner"
    professional_association: Optional[str] = None
    direct_business_phone: Optional[str] = None
    public_business_email: Optional[str] = None
    public_whatsapp_number: Optional[str] = None
    profile_url: Optional[str] = None
    ownership_evidence: str = ""
    contact_attribution_evidence: str = ""
    source_url: str = ""
    verification_status: str = "SINGLE_PUBLIC_SOURCE"
    confidence: float = Field(default=0.7, ge=0.0, le=1.0)


class EvidenceInput(BaseModel):
    field_being_verified: str
    observed_value: str
    original_source_url: str
    source_type: str = "public_web"
    source_publication_date: Optional[str] = None
    short_observation: str = ""
    verification_status: str = "SINGLE_PUBLIC_SOURCE"
    attribution_confidence: float = Field(default=0.7, ge=0.0, le=1.0)
    conflict_notes: Optional[str] = None


class DiscoveredRestaurant(BaseModel):
    restaurant_name: str
    legal_business_name: Optional[str] = None
    brand_name: Optional[str] = None
    business_category: str = "Restaurant"
    cuisine: Optional[str] = None
    operational_status: str = "OPERATIONAL"
    full_address: Optional[str] = None
    locality: str
    pin_code: Optional[str] = None
    opening_date_or_year: Optional[str] = None
    known_outlets_count: int = 1
    parent_company: Optional[str] = None
    franchise_relationship: Optional[str] = None
    google_maps_url: Optional[str] = None
    google_rating: Optional[float] = None
    review_count: Optional[int] = None
    published_price_range: Optional[str] = None
    official_website: Optional[str] = None
    facebook_url: Optional[str] = None
    instagram_url: Optional[str] = None
    zomato_url: Optional[str] = None
    swiggy_url: Optional[str] = None
    contacts: list[ContactInput] = Field(default_factory=list)
    owners: list[OwnerInput] = Field(default_factory=list)
    evidence: list[EvidenceInput] = Field(default_factory=list)


class DiscoveryBatchOutput(BaseModel):
    locality: str
    search_queries_used: list[str] = Field(default_factory=list)
    restaurants: list[DiscoveredRestaurant] = Field(default_factory=list)
    notes: Optional[str] = None


class EnrichedRestaurantVerification(BaseModel):
    restaurant_name: str
    full_address: Optional[str] = None
    pin_code: Optional[str] = None
    operational_status: str = "OPERATIONAL"
    owners: list[OwnerInput] = Field(default_factory=list)
    additional_contacts: list[ContactInput] = Field(default_factory=list)
    evidence: list[EvidenceInput] = Field(default_factory=list)
    recent_opening_or_expansion: bool = False
    opening_evidence: Optional[str] = None


class VerificationBatchOutput(BaseModel):
    enriched: list[EnrichedRestaurantVerification] = Field(default_factory=list)


class CompetitorItem(BaseModel):
    competitor_name: str
    locality_name: str
    category: Optional[str] = None
    cuisine: Optional[str] = None
    price_range: Optional[str] = None
    official_website: Optional[str] = None
    google_maps_url: Optional[str] = None
    google_rating: Optional[float] = None
    review_count: Optional[int] = None
    source_url: str
    dimension_summary: str
    target_observation: str
    competitor_observation: str
    opportunity_gap: str


class AuditInsightItem(BaseModel):
    finding_category: str = "POTENTIAL_OPPORTUNITY"
    observed_finding: str
    business_significance: str
    recommended_improvement: str
    target_url: Optional[str] = None
    evidence_confidence: float = Field(default=0.75, ge=0.0, le=1.0)


class ProposalForRestaurant(BaseModel):
    restaurant_name: str
    website_or_digital_opportunity_evidenced: bool = False
    erp_crm_pos_automation_opportunity: bool = False
    other_digital_growth_opportunity: bool = False
    audit_findings: list[AuditInsightItem] = Field(default_factory=list)
    recommended_service_ids: list[str] = Field(default_factory=list)
    competitors: list[CompetitorItem] = Field(default_factory=list)
    whatsapp_draft: str
    email_subject: str
    email_body: str
    cold_call_script: str
    observed_opportunity: str
    meeting_agenda: str
    proposed_solution: str
    competitor_comparison_summary: str
    followup_strategy: str


class ProposalsBatchOutput(BaseModel):
    proposals: list[ProposalForRestaurant] = Field(default_factory=list)


class ScoreBreakdown(BaseModel):
    owner_identity_pts: int = 0
    direct_owner_contact_pts: int = 0
    verified_restaurant_contact_pts: int = 0
    website_digital_opportunity_pts: int = 0
    erp_crm_pos_automation_pts: int = 0
    recent_opening_expansion_pts: int = 0
    other_growth_opportunities_pts: int = 0
    total_score: int = 0
    lead_priority: LeadPriority = "LOW PRIORITY"
    component_reasons: dict[str, str] = Field(default_factory=dict)
    evidence_refs: list[str] = Field(default_factory=list)
