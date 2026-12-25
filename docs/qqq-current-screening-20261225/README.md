# Current QQQ screening correction

Scope: use the verified current QQQ equity roster, apply the existing selection rules, and display every constituent with its data and decision. Historical backtest acquisition is outside this delivery phase.

The current official roster has 101 equity lines as of 2026-12-23. Raw legacy observations are retained for continuity and exit review; they do not enter current QQQ percentiles or entry eligibility.

## Checkpoints

- Phase 01: the 2026-12-24 formal batch contains 51 observed QQQ constituents and 50 pending constituents; 36 satisfy the current entry rules.
- Phase 02: recover only missing 2026-12-24 daily closes from actual same-session closing prints confirmed by matching regular-market quotes. Every other OHLCV, financial, membership and three-report gate remains active.
- The first reserved group was deferred before any constituent request because the QQQ benchmark request failed. Its exact reservation timestamp is retained. No source quota counter is reset.
- Subsequent groups use a hash-checked reference assembled entirely from already acquired 320-session data through 2026-12-23 and the actual acquired 2026-12-24 QQQ bar. No reference price is interpolated.
- Each group contains at most eight members, is checkpointed before I/O, and is read back after publication. At most six groups; one additional constituent attempt per targeted member. Source quota failures stop the run.

## Website

The bank site displays all roster lines, prices and their dates, comparable financial data, score and factor inputs, entry result, and reasons. Pending saved research inputs are explicitly labeled and never silently promoted to a trading signal. Outside legacy holdings appear separately. The private candidate view uses the same reader and three-report gate.

## Verification

- Closing print recovery and reference close: 8 actual-data and rejection tests passed.
- Targeted recovery eligibility/budget: 2 tests passed.
- QQQ membership/ranking: 9 Node tests and 11 Python tests passed.
- Saved reference: 321 bars validated without a source request; altered input was rejected.
- Existing archived selection tests originally generated a future US date before New York midnight; the fixture now uses a fully closed prior session. Production gates were not relaxed.
- Formal snapshot schema, membership, privacy, rank and signal consistency validated before export.

The final counts and unresolved reasons are recorded separately after all groups finish. A pending row does not mean the company failed the investment rules.
