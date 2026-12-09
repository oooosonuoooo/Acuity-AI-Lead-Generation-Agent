# Excel Workbook Format (`Acuity_Restaurant_Leads_YYYY-MM-DD_Locality.xlsx`)

Every generated workbook (both daily and cumulative `Acuity_Kolkata_Restaurant_Master.xlsx`) contains **11 validated worksheets** written atomically and reopened for automated QA (`app/reports/validation.py`):

1. `DAILY DASHBOARD` — 20 executive KPIs + 2 embedded OpenPyXL BarCharts (`Lead Priority Distribution`, `Service Opportunity Distribution`)
2. `RESTAURANT MASTER` — All 36 required identity, contact, URL, audit, service, score, priority, verification, follow-up, and note columns
3. `OWNER AND CONTACT DIRECTORY` — Direct vs general contact attribution, normalized & raw phones, emails, suppression state
4. `DIGITAL AUDIT` — HTTP reachability, HTTPS, viewport mobile check, latency, menu/ordering/reservation/payment/WhatsApp flags, findings
5. `SALES OPPORTUNITIES` — Aligned `config/services.yaml` recommendations, catalogue confirmation flag, discovery flags
6. `PERSONALIZED SALES PITCHES` — Email subject/body, WhatsApp draft, cold-call script, meeting agenda, proposed solution, follow-up cadence
7. `COMPETITOR ANALYSIS` — Target vs peer restaurant digital benchmarking and source URLs
8. `SOURCES AND VERIFICATION` — Field-level evidence, verification status, timestamps, conflict notes
9. `AREA COVERAGE HISTORY` — 72-locality rotation cycle, discovered counts, qualified counts, direct owners, revisit flags
10. `LEAD HISTORY` — Canonical historical delivery log preventing cross-run duplicates
11. `EXCLUDED AND PENDING LEADS` — Duplicates, closed businesses, out-of-locality items, and missing-phone pending candidates

## Spreadsheet Safeguards
- Phone numbers stored strictly as Excel text (`data_type="s"`, `number_format="@"`).
- Untrusted strings starting with `=`, `+`, `-`, `@`, `\t`, or `\r` are escaped with a leading `'` (`CWE-1236`).
- Dark navy (`#0F172A`) headers, frozen header rows, auto-filters, clickable hyperlinks, priority color highlighting (`HOT` green, `WARM` yellow, `POTENTIAL` orange, `LOW PRIORITY` gray).
