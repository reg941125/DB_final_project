# 資料庫設計改版：後端同步 Checklist

書面報告與簡報的文字已改成新版設計（付款、移除 DRIVER_LOCATION），但程式、資料庫、測試資料、測試結果與兩張設計圖都還是舊版。請依下列項目同步修改，完成後通知文件負責人填入正式數據、替換圖片並移除「新版設計草稿」標記。

## 新版設計摘要

- PostgreSQL 共 10 張表：APP_USER、PASSENGER、DRIVER、VEHICLE、RIDE_REQUEST、DISPATCH_NOTIFICATION、TRIP、PAYMENT、RATING、ANALYTICS_OUTBOX。
- `PAYMENT(trip_id, payment_time, amount)`
  - `trip_id`：int，PK，同時 FK → `trip(trip_id)`，ON DELETE RESTRICT、ON UPDATE CASCADE
  - `payment_time`：timestamp(0)，NOT NULL
  - `amount`：decimal(10,2)，NOT NULL，CHECK (amount >= 0)
  - 移除 `payment_id`、`payment_type`、`payment_status`；只收現金，沒有退款。
- 移除 PostgreSQL 的 `driver_location` 表；司機即時位置只存在 Redis。MongoDB 的 `driver_location_reported` 事件與 `driver_h3` 欄位保留。
- VEHICLE 的 `is_in_use`、`deleted_at` 不變。

## 1. Schema（`app/schema.sql`、初始化與 migration）

- [ ] 依上述定義重建 `payment`，移除三個舊欄位與 IDENTITY 序號。
- [ ] 移除 `idx_payment_trip`（主鍵已自動提供唯一索引），也刪掉後端啟動時補建它的程式。
- [ ] 刪除 `driver_location` 資料表與其外部鍵。
- [ ] 移除啟動時對舊付款欄位、舊定位表的相容處理。

## 2. 後端邏輯（`app/services.py`、`app/locations.py`）

- [ ] 完成行程：同一筆交易中 `SELECT ... FOR UPDATE` 鎖行程 → 確認為本人且狀態為 ongoing → trip 改 completed、寫入 end_time → 司機改回 available → `INSERT INTO payment(trip_id, payment_time, amount) SELECT trip_id, LOCALTIMESTAMP(0), fare FROM trip WHERE trip_id = ...`。
- [ ] 刪除「先查有沒有成功付款再新增」的判斷，改由主鍵擋下重複收款。
- [ ] 取消行程：不建立付款紀錄，刪除 `refund_payment()` 與所有退款邏輯。
- [ ] 行程紀錄與詳情查詢：`LEFT JOIN LATERAL (... ORDER BY payment_id DESC LIMIT 1)` 改成 `LEFT JOIN payment p ON p.trip_id = t.trip_id`，改取 `p.amount, p.payment_time`。
- [ ] 刪除所有讀寫 PostgreSQL `driver_location` 的程式；位置一律走 Redis。

## 3. 前端（`app/templates/`）

- [ ] 刪掉讀取 `payment_status`、`payment_type` 的地方，改成「有付款紀錄就顯示金額與時間」。
- [ ] 刪掉付款失敗、處理中、退款、信用卡、行動支付等文字。

## 4. 資料生成（`seed.py`、`seed_bulk.py`、`analysis/generate_activity.py`、`simulate_drivers.py`）

- [ ] 每筆已完成行程生成一筆現金付款紀錄；未完成或取消的行程不生成。
- [ ] 不再生成信用卡、行動支付、退款或其他舊版付款資料。
- [ ] 不再寫入 PostgreSQL `driver_location`；保留 MongoDB 司機定位事件。
- [ ] 重新產生資料，並更新 `backup/` 的 PostgreSQL 與 MongoDB 備份（文件負責人確認後才覆蓋舊備份）。

## 5. 分析（`analysis/sql/`、`analysis/run_mongo.py`）

- [ ] 確認 Q1–Q5、N1–N2 沒有用到被移除的付款欄位或 `driver_location` 表（文件判斷：Q2、Q4 用 trip.fare，N2 用 MongoDB 事件，應不受影響）。
- [ ] 用新資料重跑所有分析，把結果交給文件負責人。

## 6. 效能測試（`analysis/benchmark.py`）

- [ ] 移除舊的 LATERAL／DISTINCT ON／idx_payment_trip 比較。
- [ ] 重測司機輪詢目前行程（有／無 `idx_trip_driver`）。
- [ ] 重測 MongoDB N1（填 [-1] 前後）。

## 7. 交易與併行測試（`analysis/concurrency_demo.py`、E2E 測試）

- [ ] 新增：同一趟行程同時送出兩次「完成」，應只產生一筆付款紀錄。
- [ ] 新增：完成與取消同時發生，結果只能是其中一個，且取消的行程沒有付款紀錄。
- [ ] 重跑既有的搶單、重複叫車測試，確認結果不變。
- [ ] 更新 E2E 測試中對付款欄位與 `driver_location` 的斷言。

## 8. 設計圖（負責繪圖的組員）

- [ ] `final_report/figures/ERdiagram.png`：刪除 DRIVER_LOCATION、AT 及其屬性；PAYMENT 改弱實體（雙框）、GENERATES 改識別關係（雙菱形）、TRIP:PAYMENT 改 1 : 0..1（TRIP 部分參與、PAYMENT 完全參與），PAYMENT 只留 Payment_time、Amount；VEHICLE 補 Is_in_use、Deleted_at。
- [ ] `final_report/figures/relational.png`：刪除 DRIVER_LOCATION；PAYMENT 改 `trip_id`（PK、FK）、`payment_time`、`amount`。
- [ ] 換圖後，報告兩張圖說與內文的「舊版圖，待替換」註記要移除。
- [ ] 簡報 P7 左側的簡化 ER 圖同步更新（PAYMENT 改弱實體、基數改 1 : 0..1），並移除「舊版簡化示意」說明。

## 待重新測量或替換的數據

| 數據 | 出現位置 |
|---|---|
| 各資料表筆數（尤其 payment 165,512 筆）、MongoDB 事件數 1,612,332 | 報告表 12、簡報 P14 |
| 請求最終狀態 84.3% / 9.5% / 6.2% | 報告 3.1 節、簡報 P14 |
| Q1–Q5、N1–N2 全部分析結果 | 報告 3.3 節、簡報 P15 |
| 司機輪詢 98.2 ms → 0.03 ms | 報告表 14、簡報 P16 |
| MongoDB N1 超過 10 分鐘 → 約 3 秒 | 報告 3.4.3、簡報 P16 |
| 併行測試結果（既有＋新增完成／取消情境） | 報告 3.6 節、簡報 P17 |
