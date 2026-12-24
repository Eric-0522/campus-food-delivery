# 組員 C｜拆單配送串接

基準 main 23b8c54。原本 B 的 POST /stores/<store_id>/cart 仍在驗證會員及 CSRF 後呼叫
`app.modules.order.routes.begin_order(store_id, items)`，傳入 item_id、quantity、note 的字典清單。
正式結帳維持單一訂單、單一優惠券、一次外送費及餐點、地址快照。付款、出餐都不派單。
B 拒單保留 cancelled + success 與原付款資訊，C 僅顯示退款待平台處理。顧客取消須無付款成功、
無出餐、無已分配明細及無有效任務，仍檢查身分、所有權、CSRF 與原付款條件。

## 共同 SQL（待團隊核准）

[split_delivery.sql](split_delivery.sql) 是既有 schema 的一次性 patch，請先在隔離環境檢查。
C 負責 order_detail.delivery_id（可空的 INT UNSIGNED）、複合外鍵、出餐 CHECK 與禁止刪除
已分配明細的 trigger。D 負責移除 delivery.uk_one_active_delivery_per_order，增加
UNIQUE(order_id, delivery_id)。保留 generated active_order_id，但不能假定唯一。
複合外鍵 ON DELETE/UPDATE RESTRICT，原主鍵及兩個外鍵保留，orders 維持 22 欄。
整合初始化腳本時先建 delivery 再建 order_detail，刪表反向；先載入任務再回填明細。
原 seed 1–8 對應 1、2、4、5、6、7、NULL、NULL，已取消的任務 3 保留。
舊庫只回填全出餐且恰有一筆有效任務的訂單。上線前先查出未全出餐、已有多任務或
無明細的舊任務，人工核對分配。DDL 會隱式提交，先備份、暫停寫入，使用具備建 trigger
權限的帳號。既有正式資料庫不可直接跑初始化腳本。舊 schema 僅支援讀取單一有效任務；
新版分配須先套用 patch。共同 SQL 與 B、D 須協調同時上線。

## 給 B

`from app.modules.order.services import assign_delivery_lines, OrderError`

`assign_delivery_lines(cur, *, order_id, store_id, line_nos) -> int`。
cur 是呼叫端交易的 DictCursor。order_id 與登入店家 store_id 為正整數，line_nos 為
同單不重複的正整數序號 list。每次只建一筆新 pending、driver_id=NULL 的任務，回傳 delivery_id。
店家須 active 且擁有訂單。confirmed 的線上訂單需 success，COD 可 pending 或 success。
每行須全部出餐、尚未分配。驗證失敗拋 OrderError，SQL 錯誤向外傳遞。務必讓例外離開
交易區塊後再處理，避免提交半成品。B 負責登入、CSRF、店家身分及表單驗證。

```python
from app import auth, db
from app.modules.order.services import assign_delivery_lines, OrderError

# 在 B 已驗證的店家 POST 中
try:
    with db.transaction() as cur:
        delivery_id = assign_delivery_lines(
            cur, order_id=order_id, store_id=auth.current_user()["id"], line_nos=[1, 2])
except OrderError as exc:
    flash(str(exc), "warning")
except db.DatabaseError:
    flash("派送失敗，請重新確認", "danger")
```

同單第 3 行出餐後另開交易傳 [3]，應取得另一個 ID。重送 [1] 應拋 OrderError。
舊 `check_prepared(order_id)` 保留為無操作通知。B 要新增選行派單，列出所有任務，
移除單一 active_order_id JOIN 假設，避免金額重複；只限制已分配行不得減量或刪除，
未分配行仍可更正。拒單要檢查全部任務與明細。

## 給 D

`from app.modules.order.services import all_lines_delivered`

`all_lines_delivered(order_id, lines, deliveries, *, delivering_id=None) -> bool`。
傳入同一交易中鎖定的整單資料，lines 為字典序列，每行含 order_id、line_no、quantity、
prepared_quantity、delivery_id（整數或 None）；deliveries 為字典序列，每筆含 order_id、
delivery_id、status。純判斷，不讀寫 DB。未分配、未全出餐、跨單、缺任務、指向取消任務、
有效空任務或尚未全部送達都回 False。未被引用的取消歷史忽略。
delivering_id 僅可預判當前有明細的同單 picked_up 任務。D 先驗證外送員、任務所有權及狀態。

```python
from app import db
from app.modules.order.services import all_lines_delivered, lock_order, locked_lines, locked_deliveries

with db.transaction() as cur:
    order = lock_order(cur, order_id)
    lines = locked_lines(cur, order_id)
    tasks = locked_deliveries(cur, order_id)
    last_batch = all_lines_delivered(order_id, lines, tasks, delivering_id=delivery_id)
    # D 在此交易內驗證並寫入送達，按團隊決議處理 COD，再重新讀取。
    tasks = locked_deliveries(cur, order_id)
    order = lock_order(cur, order_id)
    ready = (order["status"] == "confirmed" and order["payment_status"] == "success"
             and all_lines_delivered(order_id, lines, tasks))
    # 僅 ready 時由 D 更新 completed / completed_at。
```

例如兩組任務分別為 delivered、picked_up，傳第二組 ID 為 True，不傳則 False。
收款仍須成功。COD 最後一批收整單金額是建議，待全組決定。
D 的任務頁與取餐只讀該任務的明細（order_id + delivery_id），送達時重新判斷全單。
放棄重派須在同一交易保留舊 cancelled、建立新 pending、將舊任務全部明細轉移到新 ID，
檢查更新筆數，其他分組保持原樣。所有寫入依 orders → order_detail → delivery 鎖定。
現有 sp_accept_delivery 先鎖 driver 再更新 delivery，D 須核對鎖順序、接單上限與並行安全，
避免內部 START TRANSACTION/COMMIT 切斷呼叫端交易。舊 D 送達會直接完成整單，須先改版。

## 隔離測試紀錄

測試程式保留於本機，以下為開發期間的驗證結果。

MySQL 8.0.46，6 組測試通過。使用真實 B 購物車、出餐及 C 付款、取消、優惠券、頁面，
直接呼叫分配服務，驗證分組、並行、跨單外鍵及回滾。重派及送達資料由測試 fixture 建立，
未操作 D 外送流程。評價連至 E 現有 /reviews/，以任務編號辨識。正式驗收待 B、D 及共用 SQL 整合。
