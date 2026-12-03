# TW provider repair — bank main

- Baseline: 295ac70c00cf2b37aa200e34b00ed7c2303028f8.
- Separate same-close quote reuse from a changed TW financial version; use validated cached bars when available.
- HTTP 402 opens the existing FinMind host cooldown.
- Private daily adapter/cache persistence repair is maintained on the private deployment branch, not copied into bank main.
- No strategy/ranking thresholds, pool, schedules, private ledger or NAV changes.
- Push-triggered data collection is intentionally skipped for this code release; existing scheduled jobs remain unchanged.
- Offline acceptance: 59 Node tests passed; 9 Python market-observation tests passed.
