# 組員 C 訂單串接

基準：order/feature，HEAD 3b72713（與 origin/main 相同）。C 只修改 order 模組。

## B 的既有呼叫

- `begin_order(store_id, items)` 由 B 的 POST /stores/<store_id>/cart 直接呼叫。items 為 item_id、quantity、note 的 dict list；回傳 Flask render 或 redirect。B 已檢查 B CSRF；C 重驗會員、店家及品項，產生獨立 CSRF、30 分鐘簽章表單及 session nonce。此階段沒有訂單寫入。結帳頁顯示可用優惠券，選擇後即時顯示折抵及應付金額，顧客只需正式送出一次。確認交易重新鎖定資料並核對簽章中的價格、費用、所選地址及券；有變動才要求再次確認。成功後消耗 nonce；cookie session 無持久化 idempotency key，不能保證任意並行確認 exactly-once。
- `check_prepared(order_id)` 由 B 的出餐 POST 交易提交後直接呼叫，不需要回傳值。C 驗證店家身分、狀態及訂單所有權，鎖定訂單、明細與配送紀錄。全部出餐、confirmed、付款條件成立且無配送歷史時建立一筆 pending delivery。其他正常狀態為 no-op；DB 錯誤向 B 傳遞，由 B 原本的 handler 處理。線上付款成功在同一交易內呼叫共用 `maybe_create_initial_delivery(cur, order_id)`，不透過店家 wrapper。訂單鎖與既有 UNIQUE 共同保護重複送出；DB 錯誤 rollback。
- B 拒單保留 cancelled + success 及原付款資料；C 列表及詳情保留已取消、已付款，詳情顯示「退款待平台處理（本系統未實作退款）」。所有終止訂單禁止付款、重試、取消與初次派單。沒有退款執行或持久化退款資料。

## C 頁面及 A/E

- GET /orders/、GET /orders/<order_id>：本人訂單及交易快照、金額、有效配送。
- POST /orders/checkout：正式確認（由 B 呼叫取得第一次結帳表單）。
- GET/POST /orders/<order_id>/payment：顧客只有確認付款與失敗時的重新付款（POST action=pay），服務端模擬器預設成功，測試可替換模擬器結果驗證失敗。每次嘗試使用不同交易識別避免舊嘗試重送。
- POST /orders/<order_id>/cancel：本人未成功付款且當前出餐數均為零，無有效任務，才允許取消。
- 會員地址沿用 A；結帳列出所有有效優惠券，未達餐點消費門檻的選項停用並標示門檻。優惠券預驗沿用 E 的 check_coupon，正式鎖定重驗。評價由 review.index 進入。無地址時新增地址後回原菜單重行結帳。

## D 後續契約

C 初次派送只建立 delivery(order_id, driver_id=NULL, status=pending)。D 接單使用既有 procedure；取餐需驗證全數出餐、有效任務、本人及訂單狀態。D 送達、COD 收款、完成訂單應在同一授權交易依 orders → detail → delivery 鎖定，只有送達且付款成功才可寫 completed/completed_at；COD 成功需同步 payment_status、finished_at。D 尚無路由，未新增跨模組公開 API 或假配送。取消任務後重派由 D 確認。C 不會自動重派。

## 測試

使用獨立 Compose project、資料庫 volume 與 ports。測試會更改測試資料，嚴禁在共用 DB 執行。

PowerShell（repo 根目錄）：
```powershell
$env:DB_PORT='13307'
$env:WEB_PORT='18000'
docker compose -p c-order-test up -d db web
docker compose -p c-order-test exec -T -e ORDER_ISOLATED_TEST=1 -e PYTHONDONTWRITEBYTECODE=1 web python -m unittest discover -s app/modules/order/tests -v
```

實測 14 項成功：B 會員選餐及店家登入、正式確認、COD 部分出餐及全出餐、線上付款前後順序、失敗重試及舊頁重送、真實 B 拒單三分支、已付款禁止顧客取消、CSRF/他人訂單、E 券、未達門檻優惠券停用及後端阻擋、快照、報價變更和地址所有權、重複並行通知及出餐通知與付款並行初次派單、明細 CHECK 故障注入 rollback、跨店及售完直接呼叫驗證、配送歷史不重派、seed 1–8 及 E 評價頁 render、基本輸入限制。未測：完整 D 流程、每一種異常菜單/配送資料組合。測試資料保留在獨立 volume。

## 待團隊確認

- 出餐減回零的歷史語意，當前只能檢查現值。
- payment_id 格式（C 保持 NULL）、零元訂單規則（目前阻擋）、D 重派與完成及收款介面。
- D 尚未實作，完整配送驗收待後續。
- B 的 store.password_hash 及 phone UNIQUE 已合併，舊 README/關聯圖仍待團隊同步。實際本機 DB MySQL 8.0.46 已有 password_hash。
- 全站「我的訂單」導覽入口由全組協調，目前可使用 /orders/。退款不屬本次實作。

