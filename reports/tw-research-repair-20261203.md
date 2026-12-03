# 台股研究更新修復與階段驗收 — 2026-12-03

## 完成狀態

- 三個程式缺陷已修正：同日快照缺少歷史陣列、部分失敗覆蓋成功快取、HTTP 402 未進入來源冷卻。
- 零成功批次只保存失敗進度，不覆蓋既有研究榜單；不產生策略賣出事件。
- 私人站修正版已正式上線，健康檢查 HTTP 200 / ok。銀行 main 已合併；銀行畫面執行版本未經登入畫面驗證。
- 後續取得使用者明確接手授權，已以官方版本及保存行情證據恢復 TW 80/80 完整研究；最後完整研究日已為 2026-12-03。原自動 attempts=4 未重設，未重抓全池。
- 程式上線與新資料發布已分開驗收；接手恢復批次 v29-befabd9e90887496 已寫入 Sheets 與 GitHub 並讀回一致。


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

## Stage 3 — repository synchronization and deployment completed

- Stage 1 durable checkpoint: c33ef4a1fdc3970491d980e3964a882cb5e51c85.
- Tested private code checkpoint: b442307c5435002a75c3c0818ba6ae819f2ca954.
- Private PR: https://github.com/monstervincentw-glitch/growth-observatory-bank/pull/23
- Private merged/deployed commit: 3614d4644c451bb8ba4c22096a51074cd62ae990.
- Render deploy: dep-dc8nrcajnfac73eegesg; status live at 2026-12-03T14:34:35.804299Z (22:34 Taipei).
- Health endpoint returned HTTP 200 / ok.
- Branch submission produced no deployment events; one explicit deployment was triggered after confirming no queued deployment. Service configuration was unchanged.
- Bank PR: https://github.com/monstervincentw-glitch/growth-observatory-bank/pull/24
- Bank main merge: 0d3ee19509b535987c99b42f45e15b6f595a0f8a.
- Bank validation: Node 59/59 and Python market-observation 9/9.
- Bank code-only merge used [skip ci]; the merge SHA had zero Actions runs. No push-triggered collection/replay was started; schedules unchanged.

## Stage 4 — post-deploy saved-input verification completed; new TW batch pending

- At 2026-12-03T14:35:49Z, the existing background worker reported COMPLETE for saved holdings inputs, with prices, financial-version checks, funding and NAV stages complete.
- That post-deploy receipt reported zero network requests, zero fetch attempts, zero failures and zero NAV additions. No private holdings, account identifiers or monetary values are included in this report.
- Shared Sheets TW pipeline_status remained the original 2026-12-03T13:28:24Z attempt: PARTIAL, updated 0, retained 80, attempt count 4, next_retry 0, batch v29-86cbf9834f44a0a7.
- No TW source retry was forced after the original time windows/budget were exhausted. No direct all-market run_once, extra monitor_job or nav_recovery was launched.
- Acceptance still pending: a new TW research batch produced by the next original eligible update window. Preserve PARTIAL/unknown if a source remains unavailable; do not claim 80/80 success from code deployment alone.
- Frozen rule, schedule and ledger/NAV files were checked for zero diff.


## Subsequent user-authorized assistant recovery — completed

See reports/tw-assistant-recovery-20261203.md and reports/assistant-recovery-procedure.md. Both TW and US observation tasks now take over verifiable failed updates without changing their schedules. TW 2026-12-03 recovered to COMPLETE 80/80; source evidence is archived in research-data/recovery-evidence/TW/2026-12-03.json. No other-market, ledger, NAV or strategy changes.
