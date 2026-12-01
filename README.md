# 叫車系統 (DB Final Project, Group 20)

依 proposal 實作的初版:Flask + PostgreSQL + H3 六邊形網格媒合。

## 功能
- 乘客:註冊/登入、查看附近可接單司機、叫車(固定預估車資)、取消、查看媒合結果與行程、付款、評價司機
- 司機:上/下線、更新位置、管理車輛(新增/修改)、接受/拒絕叫車通知、更新行程狀態、歷史行程、查看與給出評價
- 媒合:以上車點 H3 cell 為中心,先搜尋第 1 圈,無人可接再擴大到第 2、3 圈(最多 37 格);已拒絕的司機不會重複通知;全部落空則標記 `unavailable`
- 一請求最多一位司機成功接單(`SELECT ... FOR UPDATE` 鎖定請求列 + `trip.request_id UNIQUE`)

## 地圖 UI
- Leaflet + OpenStreetMap(免 API key,需連網載入圖磚與 unpkg 上的 Leaflet)
- 乘客:瀏覽器 GPS 顯示我的位置並預設為上車點;點地圖 / 拖曳標記設定上車點與目的地;即時車資;顯示 H3 搜尋範圍(3 圈 37 格)與範圍內可接單司機;行程中即時顯示司機位置(每 3 秒更新)
- 司機:地圖顯示自己的位置(可用 GPS、持續回報 GPS,或點地圖 / 拖曳標記模擬),通知與行程的上下車點會標在地圖上
- 頁面狀態(新通知、媒合成功、行程狀態改變)由 `/api/*/state` 輪詢,有變化時自動重新整理
- 瀏覽器定位僅在 `localhost` / `127.0.0.1` 或 HTTPS 下可用

## 執行
```bash
pip install -r requirements.txt
cp .env.example .env        # 填入你的 Postgres 密碼(.env 已被 git 忽略)
python run.py --reset       # 建立資料庫/資料表並匯入 demo 資料(只會 DROP 本專案的資料表)
python run.py               # http://127.0.0.1:5000
```
Demo 帳號(密碼皆 `pass1234`):乘客 `alice@example.com`、`bob@example.com`;司機 `d1`~`d4@example.com`。
試玩:司機 d1 登入 → 上線;乘客 alice 叫車(台大正門 → 台北 101);d1 接受 → 依序更新狀態 → alice 付款、雙方評價。

也可以直接在 pgAdmin 執行 `app/schema.sql` 建表。

## 與 proposal 的差異
- `USER` 是 Postgres 保留字,資料表命名為 `app_user`。
- H3 cell id 為衍生屬性,不存入資料庫,查詢時由經緯度計算(`app/services.py`)。
- 回應期限(逾時 expired)尚未實作計時器;目前僅在全員拒絕後自動擴圈。
- 地圖僅標示直線連線,沒有實際道路路徑規劃(車資也是直線距離)。
