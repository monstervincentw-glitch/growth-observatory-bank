# TW research retry repair — 2026-12-03

## Stage 1 — baseline and confirmed defects

- Private branch baseline: `1f3dfcd97506de12bea149e5af172c4be2cd2342`.
- Bank main baseline: `295ac70c00cf2b37aa200e34b00ed7c2303028f8`.
- Render service: `srv-dbt82tu7bikc73datrkg`; source branch remains `deployment/private-portfolio-v1`.
- Same-close provider responses intentionally omit `_bars`, while the daily adapter unconditionally calls `result._bars.at(-1)`.
- Partial outcomes build a new financial-version map containing only successful instruments; replacing persisted runtime with this map discards prior successful keys.
- HTTP 402 is raised before Python body-level quota handling; Node host cooldown recognizes HTTP 403/429 but not HTTP 402.
- No edits to strategy rules, schedules, universe, historical filing evidence, ledger, or existing NAV amounts are in scope.
- No live source collection has been run for this repair. Tests will use synthetic data and saved receipts only.

## Required acceptance

1. Same-close retry uses the existing verified price without requesting quotes again.
2. Changed financial versions are checked independently of same-close quote reuse.
3. One failed symbol retains its own prior price/version and cannot discard neighbors' successful cache keys.
4. HTTP/body quota responses enforce one shared provider cooldown, including retry-after and restart persistence where existing runtime is saved.
5. Unknown source state stays unknown; source isolation never creates a strategy sell event.
6. Private valuation/NAV independence and the existing three-attempt bound continue to pass.
7. Deployment must be verified against the exact code commit. Live TW data success is a separate acceptance result.

## Later stages

## Stage 2 — implemented and offline verified

- Reproduced the exact same-close `.at` failure with the real provider and network forbidden.
- Fixed adapter reconciliation for reused snapshots; changed TW financial versions no longer bypass financial work because a quote is current.
- Successful per-symbol history and financial-version checkpoints are merged across partial attempts.
- HTTP/body FinMind quota responses block the host, honor Retry-After, and persist cooldown information in the existing runtime checkpoint.
- All-failed attempts record PARTIAL / retained_no_progress and never replace bank_snapshot.
- Added synthetic regressions for partial-cache round trips, same-close retries, changed same-day filings, quota host isolation, process/cold restarts, zero-progress publication and the existing three-attempt bound.
- Validation: Node 23/23; Python 126/126. Two third-party deprecation warnings; no test failures.
- No strategy, threshold, universe, schedule, ledger, baseline or NAV changes. No live full-pool requests or backtests performed.

- Stage 3: repository synchronization and deployment — pending.
- Stage 4: read-only live verification / authorized TW incremental validation — pending; no all-market run_once.
