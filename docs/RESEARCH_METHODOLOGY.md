# Research, Verification & Scoring Methodology

## 1. Hybrid Discovery
1. **OpenStreetMap Nominatim + Overpass API**: Queries food/hospitality nodes and ways within ~2.2 km of the target Greater Kolkata locality (`restaurant`, `cafe`, `fast_food`, `bakery`, `bar`, `pub`, `food_court`, `ice_cream`).
2. **Google Antigravity CLI Web Grounding (`agy -p`)**: Runs structured web discovery passes across major roads, markets, complexes, and side streets using English, Bengali transliteration, and Hindi queries.

## 2. Qualification Gates
A candidate qualifies only if it passes all deterministic checks in `app/research/verification.py`:
- Eligible dining/hospitality category (not permanently closed)
- Located inside the assigned target locality (matched via address, locality field, or verified PIN codes)
- At least one usable, publicly advertised business phone number (masked/placeholder numbers rejected)
- At least one traceable public source URL (`source_evidence`)
- Not a duplicate in historical SQLite records (`DeduplicationEngine`)

## 3. Evidence & Contact Attribution
- **Statuses**: `VERIFIED_OFFICIAL`, `CORROBORATED`, `SINGLE_PUBLIC_SOURCE`, `CONFLICTING_INFORMATION`, `HISTORICAL`, `UNAVAILABLE`, `UNVERIFIED`.
- Second targeted Antigravity search enriches missing owner/founder/partner/director/manager identities and direct contacts.
- Directory numbers next to an owner name are never blindly treated as direct owner lines without explicit source attribution.

## 4. Deterministic 100-Point Lead Scoring
| Criterion | Max Points |
| --- | --- |
| Verified owner or decision-maker identity | 15 |
| Published direct decision-maker business contact | 20 |
| Verified restaurant contact and operating location | 10 |
| Evidenced website or digital customer journey opportunity | 20 |
| Potential ERP, CRM, POS, or automation requirement | 15 |
| Recent opening or expansion evidence | 10 |
| Other meaningful digital growth opportunities | 10 |

- **80–100**: `HOT`
- **60–79**: `WARM`
- **40–59**: `POTENTIAL`
- **0–39**: `LOW PRIORITY`
