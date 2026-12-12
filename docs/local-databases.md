# Windows 本機資料庫啟動指南

| 資料庫 | 專案預設連線 | 用途 |
| --- | --- | --- |
| PostgreSQL | `localhost:5432` | 帳號、車輛、叫車、行程、付款和待同步的行為事件 |
| Redis | `127.0.0.1:6379`，第 0 號資料庫 | 司機最新座標，預設 60 秒過期 |
| MongoDB | `127.0.0.1:27017` | 同步後的行為事件與區域分析報表 |

平常測試網站時先啟動 PostgreSQL 和 Redis。要同步叫車事件或看分析報表時，再確認 MongoDB 已啟動。

## 1. 啟動 PostgreSQL

在 PowerShell 查詢服務。這台開發電腦的服務名稱是 `postgresql-x64-18`。

```powershell
Get-Service -Name 'postgresql*'
```

如果顯示 `Stopped`，用系統管理員身分開啟 PowerShell 執行 `Start-Service -Name 'postgresql-x64-18'`，服務名稱以剛查到的為準。再確認服務和連接埠。

```powershell
Get-Service -Name 'postgresql*'
Test-NetConnection 127.0.0.1 -Port 5432 -InformationLevel Quiet
```

看到 `Running` 和 `True` 就可啟動網站。第一次安裝可使用 PostgreSQL 的 Windows 安裝程式，保留預設連接埠 `5432`，並記下安裝時為 `postgres` 設定的密碼。[PostgreSQL Windows 安裝程式](https://www.postgresql.org/download/windows/)

## 2. 啟動 Redis（WSL Ubuntu）

在 Ubuntu 終端執行下面的指令。若 Ubuntu 還沒有 Redis，在同一個終端先執行 `sudo apt update` 和 `sudo apt install redis-server`。[Redis 官方 Ubuntu 安裝說明](https://redis.io/docs/latest/getting-started/installation/install-redis-on-linux/)

```bash
sudo service redis-server start
redis-cli ping
```

看到 `PONG` 後，回到 Windows PowerShell 確認 Flask 也能從 Windows 連到 Redis。

```powershell
Test-NetConnection 127.0.0.1 -Port 6379 -InformationLevel Quiet
```

如果本來使用 README 的 Docker 方式，開啟 Docker Desktop 後用下面的指令啟動既有容器。[Redis 官方 Docker 說明](https://redis.io/docs/latest/operate/oss_and_stack/install/install-stack/docker/)

```powershell
docker start ride-hailing-redis
docker exec ride-hailing-redis redis-cli ping
```

## 3. 啟動 MongoDB

第一次安裝時，下載 MongoDB Community Server 的 Windows x64 MSI，安裝時勾選 **Install MongoD as a Service**，採用預設 **Network Service** 帳號與 `MongoDB` 服務名稱。安裝完成後，Windows 會啟動服務。[MongoDB 下載頁](https://www.mongodb.com/try/download/community) · [Windows 安裝說明](https://www.mongodb.com/docs/manual/administration/install-community-windows/?win-method=wizard)

在 PowerShell 執行以下指令，預期看到 `Running` 和 `True`。

```powershell
Get-Service -Name MongoDB
Test-NetConnection 127.0.0.1 -Port 27017 -InformationLevel Quiet
```

若狀態是 `Stopped`，在系統管理員 PowerShell 執行 `Start-Service -Name MongoDB`。

## 4. 啟動網站

在專案根目錄開啟 PowerShell。第一次設定時，從 [`.env.example`](../.env.example) 複製一份 `.env`，並在 `DATABASE_URL` 填入自己的 PostgreSQL 密碼。已有 `.env` 就沿用。Redis 和 MongoDB 使用上表的位址及連接埠時，可以使用專案預設值。

```powershell
if (-not (Test-Path -LiteralPath .env)) { Copy-Item .env.example .env }
python -m pip install -r requirements.txt
```

確認 `.env` 裡的 `DATABASE_URL` 已填妥，再啟動 Flask。

```powershell
python run.py
```

瀏覽器開啟 [http://127.0.0.1:5000](http://127.0.0.1:5000)。第一次啟動時，程式會初始化專案的 PostgreSQL 資料表。日常啟動只需 `python run.py`，`--reset` 會重建資料表並清除該資料庫對應的 Redis 司機位置。

## 5. 同步事件並在 Compass 查看資料

1. 在網站登入乘客帳號，選上車點，按一次「查看附近司機」。
2. 保持網站運作，在另一個 PowerShell 視窗進入專案根目錄，同步事件並產生報表。

   ```powershell
   python analytics_cli.py sync
   python analytics_cli.py report
   ```

3. 開啟 MongoDB Compass，輸入 `mongodb://127.0.0.1:27017/`，按 **Save & Connect**。同步後，在左側展開 `ride_hailing_analytics` → `booking_events`。若 Compass 已開著，可重新整理左側清單。

如果同步顯示 `已同步 0 筆事件`，目前沒有新的事件待同步。操作一次「查看附近司機」後，再執行 `sync`。網站會先把行為事件寫入 PostgreSQL 的 `analytics_outbox`。
