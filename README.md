# 叫車系統 (DB Final Project, Group 20)

Flask + PostgreSQL + Redis + MongoDB + H3 六邊形網格媒合。

## 功能
### 乘客（一般使用者）
- 註冊 / 登入（註冊時可勾選乘客、司機或兩者皆是；登入時選擇身分；兩種身分都有的帳號可在帳戶選單直接切換，叫車或行程進行中不可切換，司機切換時自動下線）
- 叫車：從常用地點選擇、在地圖上點選 / 拖曳標記，或使用目前位置設定上車點與目的地；即時顯示預估車資（依直線距離計算）
- 付款方式固定為現金。司機完成行程時，系統自動登記收款金額及時間。行程開始前可取消，正常取消流程不建立付款或退款紀錄。
- 媒合中可取消叫車；顯示媒合進度、已通知的司機數；媒合失敗可重新叫車
- 行程中顯示司機姓名、車牌、車輛資訊與行程進度，可直接撥打電話給司機
- 行程紀錄：依日期分組，可篩選全部 / 待評價 / 已完成 / 已取消 / 媒合失敗；上方顯示完成趟數與累計車資
- 行程詳情：路線與上下車時間、車資與收款明細、司機與車輛資訊、雙方評價；在此評價司機
- 司機評價：查看司機給自己的平均評分、星等分布與每則評價（可依星等篩選，點選進入該筆行程詳情）

### 司機（業務經營者）
- 上線 / 結束接單；頂部固定顯示接單狀態、目前接單用車與定位狀態
- 上線後以瀏覽器 GPS 持續回報位置
- 最新位置存入 Redis，預設 60 秒自動過期。媒合會略過沒有有效位置的司機，乘客地圖會移除已過期的位置。
- 接收叫車通知：顯示預估車資、上下車地點、乘客與評分及回應倒數（30 秒），可在地圖查看後接受 / 拒絕
- 執行行程：依序更新狀態（前往上車點 → 已抵達 → 行程中 → 完成）
- 車輛管理：新增、修改（廠牌 / 型號 / 顏色）、刪除車輛，切換接單用車（行程中不可切換）
- 行程紀錄：篩選全部 / 待評價 / 已完成 / 已取消；上方顯示完成趟數與累計車資
- 行程詳情：路線與上下車時間、本次用車、收款資訊、乘客資訊與雙方評價；在此評價乘客
- 乘客評價：查看乘客給自己的平均評分、星等分布與每則評價（可依星等篩選，點選進入該筆行程詳情）

### 媒合與資料一致性
- 以上車點 H3 cell 為中心，先搜尋第 1 圈，無人可接再擴大到第 2、3 圈（最多 37 格）；司機拒絕或 30 秒內未回應即擴圈，已拒絕 / 逾時的司機不會重複通知；全部落空則標記 `unavailable`
- 一請求最多一位司機成功接單（`SELECT ... FOR UPDATE` 鎖定請求列 + `trip.request_id UNIQUE`）

## 介面
- 桌面版與手機版（≤ 767px）各自排版；手機版採 Apple 風格：底部分頁列、底部彈出面板、固定的分頁切換與篩選列
- 地圖：Leaflet + OpenStreetMap（免 API key，需連網載入圖磚與 unpkg 上的 Leaflet）
  - 乘客：瀏覽器 GPS 顯示我的位置並預設為上車點；顯示 H3 搜尋範圍（3 圈 37 格）與範圍內可接單司機；行程中即時顯示司機位置（每 3 秒更新）
  - 司機：地圖顯示自己的位置，叫車通知與行程的上下車點會標在地圖上
  - 手機版地圖為全螢幕，卡片浮在地圖上
- 頁面狀態（新通知、媒合成功、行程狀態改變）由 `/api/*/state` 輪詢，有變化時自動重新整理
- 瀏覽器定位僅在 `localhost` / `127.0.0.1` 或 HTTPS 下可用

## 本機啟動流程

日常使用先確認 PostgreSQL 和 Redis 已啟動，再執行 `python run.py`。只測登入頁或登入功能時，開 PostgreSQL 即可。要同步分析事件或產生報表時，再開 MongoDB。

| 服務 | 預設位址 | 何時需要 |
| --- | --- | --- |
| PostgreSQL | `localhost:5432` | Flask 啟動、註冊、登入、行程與交易資料 |
| Redis | `127.0.0.1:6379` | 司機定位、附近司機查詢與媒合 |
| MongoDB | `127.0.0.1:27017` | 事件同步、分析報表，以及匯入展示用的 MongoDB 歷史事件 |
| Flask | `127.0.0.1:5000` | 提供網頁與 API |

以下以 Windows PowerShell 為例。資料庫的安裝方式及 Compass 操作可參考[本機資料庫啟動指南](local-databases.md)。

### 1. 第一次設定 Python 環境

安裝 Python 後，在專案根目錄執行以下指令。已有 `.env` 時會沿用原檔。

```powershell
python -m pip install -r requirements.txt
if (-not (Test-Path -LiteralPath .env)) { Copy-Item .env.example .env }
```

在 `.env` 的 `DATABASE_URL` 填入 PostgreSQL 帳號、密碼及資料庫名稱。使用上表的位址時，可沿用 `.env.example` 裡的 `REDIS_URL` 和 `MONGODB_URI`。若改用其他位址或連接埠，請同步更新 `.env` 與下方的檢查指令。

### 2. 啟動 PostgreSQL

在 PowerShell 查詢服務狀態。若顯示 `Stopped`，在系統管理員 PowerShell 執行 `Start-Service -Name 'postgresql-x64-18'`，服務名稱以查詢結果為準。

```powershell
Get-Service -Name 'postgresql*'
Test-NetConnection 127.0.0.1 -Port 5432 -InformationLevel Quiet
```

預期看到 `Running` 和 `True`。

### 3. 啟動 Redis

**WSL Ubuntu** 和 **Docker Desktop** 擇一。若已經有 Redis 服務，讓 `REDIS_URL` 指向該服務即可。

**WSL Ubuntu**：在 Ubuntu 終端執行。尚未安裝時，先執行 `sudo apt update` 和 `sudo apt install redis-server`。

```bash
sudo service redis-server start
redis-cli ping
```

**Docker Desktop**：開啟 Docker Desktop 並使用 Linux containers。第一次在 PowerShell 建立容器。

```powershell
docker run -d --name ride-hailing-redis -p 127.0.0.1:6379:6379 redis:8
```

已有容器且已停止時，執行 `docker start ride-hailing-redis`。啟動後驗證 Redis 回應。

```powershell
docker exec ride-hailing-redis redis-cli ping
```

看到 `PONG` 後，在 Windows PowerShell 確認 Flask 也連得到 Redis，預期看到 `True`。

```powershell
Test-NetConnection 127.0.0.1 -Port 6379 -InformationLevel Quiet
```

### 4. 啟動 MongoDB（需要分析時）

若已將 MongoDB Community Server 安裝成 Windows 服務，可用以下指令檢查。若顯示 `Stopped`，在系統管理員 PowerShell 執行 `Start-Service -Name MongoDB`。

```powershell
Get-Service -Name MongoDB
Test-NetConnection 127.0.0.1 -Port 27017 -InformationLevel Quiet
```

預期看到 `Running` 和 `True`。分析時依照 [MongoDB 行為分析](#mongodb-行為分析)執行 `sync` 和 `report`。

### 5. 啟動 Flask 網站

在專案根目錄開啟 PowerShell 執行，並保持視窗開著。

```powershell
python run.py
```

在瀏覽器開啟[登入頁](http://127.0.0.1:5000/login)。首次啟動時，Flask 會初始化 PostgreSQL 資料表。如果指定的資料庫尚未建立，`DATABASE_URL` 使用的帳號需要建立資料庫的權限，也可以先建立空資料庫。

HTML、CSS、JavaScript 和 API 都由 Flask 提供，媒合進度由網頁輪詢。地圖需要網路來載入 Leaflet 和圖磚，測試司機定位時請允許瀏覽器存取位置。

若 `5000` 埠已被其他程式占用，例如 macOS 的 AirPlay 接收器，可用 `python -m flask --app "app:create_app" run --port 5001 --debug` 改用 `5001`，再開啟 [5001 埠的登入頁](http://127.0.0.1:5001/login)。

### 停止網站與資料庫

在執行 Flask 的終端按 `Ctrl+C` 即可關閉網站。若另有執行中的司機模擬或分析腳本，也可在各自的終端按 `Ctrl+C`。資料庫可留著供下次使用。若要一起停，先關閉使用它們的程式，再依啟動方式執行下列指令。

- PostgreSQL 和 MongoDB：在系統管理員 PowerShell 分別執行 `Stop-Service -Name 'postgresql-x64-18'` 和 `Stop-Service -Name MongoDB`。
- Redis（WSL Ubuntu）：在 Ubuntu 終端執行 `sudo service redis-server stop`。
- Redis（Docker Desktop）：在 PowerShell 執行 `docker stop ride-hailing-redis`。

### 選用的展示資料

需要 demo 資料時，可在空白的展示資料庫執行 `python run.py --reset`。它會重建專案的 PostgreSQL 資料表、清除該資料庫對應的 Redis 定位，再匯入 demo 帳號。Demo 座標也會過期，試玩時請開著司機頁面並允許瀏覽器定位。

Demo 帳號（密碼皆 `pass1234`）：乘客 `alice@example.com`、`bob@example.com`；司機 `d1`~`d4@example.com`；乘客兼司機 `carol@example.com`（可在帳戶選單切換身分）。

試玩：司機 d1 登入 → 上線；乘客 alice 叫車（台大正門 → 台北 101）；d1 接受 → 依序更新狀態至完成（自動記錄現金收款）→ 雙方到「行程紀錄 → 行程詳情」互相評價。

也可以直接在 pgAdmin 執行 `app/schema.sql` 建表。

### 大量歷史資料（一年模擬）

在已建好資料表的本機 PostgreSQL 執行 `python seed_bulk.py`。腳本依時間順序模擬平台營運一年，使用 `.env` 設定的 PostgreSQL 與 MongoDB，新增：

- 3,000 位乘客、340 位司機（含車輛），用約 26 萬次叫車嘗試產生叫車紀錄和對應的派單通知、行程、付款及評價。會略過距離過短或找不到活躍乘客的嘗試
- 台北與新北 24 個上下車熱點，涵蓋板橋車站、三重、永和頂溪、新店大坪林與淡水老街等地。模擬包含平日尖峰、週末、雨天、乘客長尾與流失，並使用與網站相同的 H3 擴圈規則
- 對應的 MongoDB 行為事件直接批次匯入

約需數分鐘。預設參數為 `--requests 260000 --passengers 3000 --drivers 340 --days 365 --seed 115`。加上 `--no-mongo` 可只寫 PostgreSQL。原有資料會保留，已有 `bulk-` 帳號時會停止，避免重複匯入。要重建請先執行 `python run.py --reset`（或 `python seed.py`）。這兩個指令會重建 PostgreSQL 資料表，MongoDB 的 `booking_events` 需另行清除。

以乘客身分登入 `bulk-passenger-0001@example.com`～`bulk-passenger-3000@example.com`，司機為 `bulk-driver-0001`～`bulk-driver-0340@example.com`，密碼都是 `bulk-demo-1234`。

### 模擬司機移動

啟動 PostgreSQL 和 Redis，並先用 `python run.py` 初始化資料表。模擬腳本可在另一個終端機執行。

```powershell
python simulate_drivers.py --drivers 30 --duration 180 --interval 3
```

這會讓 30 位模擬司機在台大與台北 101 周邊沿固定路線移動，持續 180 秒、每 3 秒回報一次。可在乘客頁面點「查看附近司機」確認。腳本會建立專用的模擬帳號和車輛，重跑時沿用。寄給模擬司機的派單會依原有倒數逾時。跑完或按 Ctrl+C 時，模擬司機會下線，Redis 的最後一筆座標則依 TTL 到期。模擬更新只寫最新座標。

## MongoDB 行為分析

啟動本機 MongoDB，並在 `.env` 設定 `MONGODB_URI` 與 `MONGODB_DATABASE`（參考 `.env.example`）。啟動 Flask 後：

1. 用乘客帳號選上車點，按「查看附近司機」。可只查看，也可以接著叫車並測試接單或媒合失敗。
2. 以司機帳號送出一次目前位置。
3. 匯出 SQL 已提交的事件，再用 MongoDB 彙總。

```bash
python analytics_cli.py sync
python analytics_cli.py report
```

每次展示前執行 `sync`。它可以排程執行，MongoDB 連線失敗後可重跑。各套 PostgreSQL 展示資料請使用各自的 MongoDB 資料庫。若使用 `--reset` 重建 PostgreSQL，請設定新的 `MONGODB_DATABASE`，避免重用行程請求 ID 時混合新舊紀錄。

### 架構與設計理由

```mermaid
flowchart LR
    P[乘客主動查看附近司機] --> A[Flask]
    D[司機回報位置] --> A
    A --> L[(Redis 最新司機位置)]
    A --> S[(PostgreSQL 叫車交易)]
    A --> O[(PostgreSQL analytics_outbox)]
    O --> W[analytics_cli.py sync]
    W --> M[(MongoDB booking_events)]
    M --> R[區域搜尋漏斗、擴圈與司機分布]
```

Redis 提供派單和乘客地圖所需的最新座標。MongoDB 的 `booking_events` 保存歷史行為，以 H3 網格聚合搜尋需求、派單結果和司機活動。一筆只查車的互動也有獨立的 UUID，乘客真的叫車時，才把該 UUID 記作 `search_id`，以串到 SQL 的 `request_id`。搜尋事件有候選數，派單事件有搜尋半徑或媒合結果，位置事件有司機 ID 和 H3 網格。單一 collection 可以保存這些事件各自的欄位，並直接在 MongoDB 用 aggregation 統計。

| 事件 | 文件欄位及關聯 |
|---|---|
| `availability_searched` | `_id`（查詢 ID）、`passenger_id`、`pickup_h3`、`candidate_count`、`search_radius` |
| `request_created` | `request_id`、`pickup_h3`、可選 `search_id`（同乘客、同網格，且查詢在 30 分鐘內） |
| `search_checked` | `request_id`、`pickup_h3`、`search_radius`、`candidate_count` |
| `matched`、`request_unavailable`、`request_cancelled` | `request_id`、`pickup_h3`。成功事件另帶 `driver_id` 和 `trip_id` |
| `driver_location_reported` | `driver_id` 對應 `driver.user_id`，`driver_h3` 保存回報時所在網格 |

所有文件都有 `occurred_at` 和 `schema_version: 1`。叫車等 SQL 業務寫入和事件佇列使用同一筆交易。司機位置先寫入 Redis，再將 H3 網格事件寫入 PostgreSQL 的 `analytics_outbox`。同步在 MongoDB 用 UUID 做 upsert，再將 SQL 的 outbox 標記為已送達。概念 ER 圖仍可沿用現有業務關係，跨庫 ID 關聯另畫。

### 報表怎麼讀

- `availability` 按上車網格列出主動檢查次數、零候選次數、後續有送單的檢查數，以及後續曾媒合成功的檢查數。一位乘客可以主動查多次。近期檢查可能仍在等待後續操作。
- `dispatch` 按叫車請求去重，統計曾搜到第二圈以上、曾成功媒合、媒合失敗和取消的請求數。已媒合後取消的一筆請求會同時計入成功與取消。
- `location` 按司機回報網格統計回報次數、回報過的不同司機數。這反映回報過的位置分布。搜尋當下的可接單供給以 `candidate_count` 為準。

## 資料分析、效能測試與備份

```bash
python analysis/generate_activity.py                  # 150 位乘客、90 位司機、1,500 次瀏覽或叫車
python analytics_cli.py sync                          # 行為事件同步到 MongoDB
python analysis/run_sql.py                            # 5 個 SQL 分析（尖峰時段、司機績效、派單漏斗、RFM、取消）
python analysis/run_mongo.py                          # 2 個 MongoDB 分析（區域查車漏斗、供需缺口）
python analysis/benchmark.py [--quick]               # 加索引前後與改寫的執行時間（--quick 略過要數分鐘的無索引案例）
```

`benchmark.py` 在交易中建立或移除索引，量完即 `ROLLBACK`，不會改到資料表。

備份檔在 `backup/`：`ride_hailing.dump`（PostgreSQL，`pg_dump -Fc`）與 `ride_hailing_analytics.archive.gz`（MongoDB，`mongodump`）。還原方式：

```bash
createdb ride_hailing && pg_restore --no-owner -d ride_hailing backup/ride_hailing.dump
mongorestore --gzip --archive=backup/ride_hailing_analytics.archive.gz
```

## 與 proposal 的差異
- `USER` 是 Postgres 保留字，資料表命名為 `app_user`。
- H3 cell id 為衍生屬性，不存入資料庫，查詢時由經緯度計算（`app/services.py`）。
- 派單逾時（`DISPATCH_TIMEOUT` = 30 秒）不使用背景排程，而是在乘客 / 司機輪詢狀態時檢查並擴圈（`services.expire_stale_dispatch`）。
- `trip` 新增 `arrived_at`（司機抵達上車點時間，供分析用）；接單時間可由 `dispatch_notification.responded_at` 取得。
- 地圖僅標示直線連線，沒有實際道路路徑規劃（車資也是直線距離）。

## 待辦事項(對照[課程規範](final_report/DB115-1_project_guidelines.pdf))
截止：完整報告、系統、影片 **12/14 (一) 23:59**；現場展示 12/16。

### 必須補(規範明確要求)
- [x] **NoSQL 資料庫**：MongoDB 保存乘客查車、派單搜尋結果及司機位置網格事件，提供區域分析。
- [x] **大量資料**：`seed_bulk.py` 模擬一年約 26 萬次叫車嘗試與對應行為事件，`analysis/generate_activity.py` 經由實際派單邏輯驗證。
- [x] **索引效能比較**：用大量資料比較加索引前後、不同 SQL 寫法的執行時間（報告要寫）。
- [x] **資料庫備份檔**：匯出（`pg_dump`）並放上 GitHub。
- [x] **分析查詢**：報告需列 10 個功能的 SQL / NoSQL 指令，其中至少 5 個是分析用（至少 1 個用到 NoSQL）。

### 建議補
- [ ] **前後端分離**：目前多數頁面由後端直接產生 HTML，只有地圖相關走 `/api/*`；規範希望前後端透過 API 傳資料。
- [ ] **車輛管理**：目前無法修改車牌（可新增、修改廠牌型號顏色、刪除）。
- [ ] `SECRET_KEY` 改為從 `.env` 讀取，不要寫死在程式碼中。

### 付款後續重構

- [ ] 評估移除 `PAYMENT.payment_type`、`payment_status` 及兩欄的 CHECK 約束。正常流程僅寫入 `cash` 和 `succeeded`。
- [ ] 評估將 `TRIP` 與 `PAYMENT` 改成一對零或一，以 `UNIQUE (trip_id)` 強制每趟最多一筆收款。屆時一併調整依行程取最新付款的查詢、索引與圖表。
- [ ] 確認歷史測試資料的處理方案後，移除 `services.refund_payment()`、取消交易內的退款呼叫及前端歷史付款相容顯示，並評估退役 `remove_request_payment_type()` 升級程式。
- [ ] 更新 `tests/e2e.py` 的舊退款與欄位升級情境、資料產生腳本及付款相關效能測試。架構調整後以新版資料重新測量。

### 已符合
- [x] 涵蓋一般使用者與業務經營者：一般使用者 = 乘客（叫車者），業務經營者 = 司機
- [x] 至少 10 張資料表（剛好 10 張）
- [x] 索引、交易管理、併行控制（`FOR UPDATE`、`BEGIN` / `COMMIT`）
- [x] 可同時開兩個前端展示資料同步與併行控制
- [x] README 含簡介、安裝說明、範例
