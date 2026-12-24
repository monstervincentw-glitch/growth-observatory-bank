# QQQ 歷史股票池修正：2026-12-24 執行紀錄

本階段不需要使用者登入。已執行歷史名單重建、舊資料復原、離線財報重建及逐檔行情／財報檢查。**完整新策略績效尚未產生**；目前不能把資料缺失當作股票不符合策略條件。

## 已完成

|工作|結果|
|---|---|
|復原原研究輸入|4 份 Library ZIP，保存檔案雜湊及來源 ID|
|歷史候選名單|2006–2026，156 個區間、135 批異動、累計 300 個歷史代號|
|逐期名單檢查|跨年銜接與增刪操作均通過|
|已查證官方異動比對|7／7 批吻合|
|最新 QQQ 持股比對|2026-12-22 的 101 檔股票與候選名單完全相符|
|回測日期檢查|2006-01-03 至 2026-12-23，共 5,277 個交易日|
|舊 89 檔早期財報離線重建|5,785 筆事件，3,810 筆具備本次盤點要求的完整欄位|
|第一批公開補檔|9 檔行情（含 ABNB 測試）＋8 檔 SEC 財報；18 次公開資料請求全成功、零重試|
|新增候選財報事件|568 筆；全部通過申報日至可用日不少於兩天的檢查|
|原研究離線重建|不連線、不消耗網站原資料供應商更新請求|

300 是全期間曾出現的**代號數**，包含更名及不同股別，不代表同時持有 300 檔，也不是 300 家不同公司。101 是已核對持股日的股票列數。

## 目前阻擋完整回測的資料缺口

- 300 個歷史代號中，234 個在本階段快取內完全沒有行情檔（原始缺口為 243，第一批補入 9 檔）。
- 242 個沒有本次盤點所需的完整財報事件（原始缺口為 249）；「有事件檔」也不表示整個持有期間已完整覆蓋。
- 第一批 8 檔 SEC 財報中，7 檔產生本次要求的完整欄位；PCAR 缺營業利益率，保留為資料缺口，不判為基本面不合格。
- 舊財報擷取與官方結構化資料有 17 筆衝突，逐筆列於 `results/early-financial-conflicts.csv`，重建完成不代表來源衝突已解決。
- 候選名單是公開的 Nasdaq-100 指數歷史重建。七批官方事件及最新 QQQ 名單吻合，仍不足以證明每個歷史交易日的 QQQ ETF 實際持股日；2006 官方公告允許 ETF 在指數生效日前後三個營業日調整。
- 舊代號與證券身分、下市／併購、名稱重複使用仍須逐一核對。不得把舊 ALTR、MNST、SNDK 等直接接到同代號的新公司或上市批次。
- 離線重建沿用原研究「申報日加兩天」的可用日規則；目前三份財報與公告時間規則仍須另外核對。不能只加上股票池過濾就宣稱完成新版回測。

`results/preflight-run.json` 明確記錄 `BLOCKED_INPUT_GAPS`、`performance_emitted=false`。本次沒有產生可發布的績效曲線，沒有覆寫正式網站、台股、私人持股或交易紀錄。

## 檔案與重現

- `vendor/n100tickers`：以 Git blob 雜湊固定的公開名單來源，保留 MIT 授權；只以安全 YAML 載入器讀資料，未執行來源套件程式。
- `results/source-manifest.json`：來源樹、各檔 Git blob SHA 與 SHA-256。
- `results/candidate-membership-intervals.json`：候選指數成分區間；維持 `CANDIDATE_NDX_RECONSTRUCTION`，不冒充已驗證 QQQ 歷史名單。
- `results/official-crosschecks.json`：七批官方異動與候選名單對照。
- `results/symbol-input-coverage.csv`、`missing-price-symbols.csv`、`missing-financial-symbols.csv`：逐檔缺口。
- `results/daily-input-coverage.csv`：逐日行情覆蓋；財報欄為有無完整事件檔，**不是逐日基本面合格數**。
- `results/offline-rebuild-summary.json`：離線重建與原始 ZIP 檔案指紋。
- `results/request-ledger.json`：本階段資料請求及額度紀錄。

原始輸入留在工作區 `qqq-backtest-inputs`；可由摘要內的 Library ID 再取得。已重建的 `engine_verified` 為中間資料，尚未通過新版規則及來源衝突檢查。

以已有 pandas、PyYAML 的 Python 執行：

```sh
python3 research/qqq-history-20261224/audit_inputs.py /absolute/path/qqq-backtest-inputs
```

下一步按缺口清單核對證券身分，取得確實缺少的歷史期間，並核對 ETF 生效日與公告時鐘。每批查詢先查快取、設硬上限、保存失敗原因，遇到提供者限額即停止；不整批重抓既有 89 檔。
