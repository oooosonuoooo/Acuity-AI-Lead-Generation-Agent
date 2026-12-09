# Free-Tier Limitations & Mobile Optimization

## Antigravity CLI Free-Tier Guardrails
- Antigravity accounts enforce rolling **5-hour** and **weekly** model usage limits (`agy usage`).
- To protect free-tier quota on mobile:
  - Deterministic discovery (OpenStreetMap Overpass), phone/URL normalization, HTTP website audits, and 100-point scoring execute locally in Python with **zero AI tokens**.
  - Antigravity requests are batched (`AGY_BATCH_SIZE=6`) and capped (`AGY_MAX_REQUESTS_PER_RUN=12`, `AGY_CONCURRENCY=1`).
  - Every stage saves SQLite checkpoints (`research_checkpoints`), so hitting a quota limit pauses cleanly without losing discovered leads.
  - `useG1Credits` is explicitly forced `false` in runtime `--settings` so paid overage credits are never consumed.

## Android / Termux Operational Limits
- Android cannot guarantee real-time wakeups if the user or OEM system forcibly kills Termux ("Force Stop") or enables extreme battery restriction.
- Wake locks (`termux-wake-lock`) are acquired only during active research jobs when enabled (`ACUITY_USE_WAKE_LOCK=true`) and released immediately afterward to minimize battery drain.
- Idle RAM consumption is kept minimal by using Waitress + Flask + pure-CSS/JS frontend assets without Chromium, Selenium, Node build tooling, or continuously resident AI processes.
