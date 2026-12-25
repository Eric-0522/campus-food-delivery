# 資料庫說明

依據全組最終版的 [關聯綱目](關聯綱目.drawio.html) 與 [ERD](校園美食外送平台ERD.drawio.html) 實作。建表 SQL 在 [`db/init/`](../db/init/)。

## 資料表（13 張）

| 資料表 | 中文 | 負責人 | 主鍵 | 外鍵 |
|---|---|---|---|---|
| `member` | 會員 | A | member_id | — |
| `member_address` | 會員地址 | A | address_id | member_id |
| `store` | 店家 | B | store_id | — |
| `category` | 分類（全平台共用） | B | category_id | — |
| `menu_category` | 店家的菜單分類（M:N 中間表） | B | **(store_id, category_id)** | store_id、category_id |
| `menu_item` | 餐點品項 | B | item_id | (store_id, category_id) → `menu_category` |
| `orders` | 訂單（含付款） | C | order_id | member_id、store_id、coupon_id |
| `order_detail` | 訂單明細 | C | **(order_id, line_no)** | order_id、item_id |
| `driver` | 外送員 | D | driver_id | — |
| `delivery` | 外送任務 | D | delivery_id | order_id、driver_id |
| `coupon` | 優惠券 | E | coupon_id | — |
| `review` | 店家評價 | E | review_id | order_id（UNIQUE） |
| `delivery_review` | 外送評價 | E | delivery_review_id | delivery_id（UNIQUE） |

> 資料表叫 `orders` 而不是 `order`，因為 `ORDER` 是 SQL 保留字。

## 共同規則

- 主鍵 `INT UNSIGNED AUTO_INCREMENT`；外鍵型別必須與被參照的主鍵完全相同。
- 金額一律 `INT UNSIGNED`（新台幣整數元）。
- 每張表都有 `created_at`、`updated_at`（自動維護）。
- 外鍵一律 `ON DELETE RESTRICT`。資料不真正刪除，而是改狀態：會員 `deleted`、店家 `closed`、品項 `hidden`、優惠券 `is_active = FALSE`、外送員 `suspended`。
- 時區一律 `+08:00`（Docker 與程式連線都已設定）。

## 重要設計

| 設計 | 說明 |
|---|---|
| 一筆訂單只屬於一家店 | `orders.store_id`；明細的品項必須屬於該店（Trigger 檢查） |
| 店家與分類是 M:N | 分類名稱存在 `category`，全平台共用；`menu_category` 記錄哪家店使用哪些分類，排序與是否顯示各店分開設定。品項另外存 `store_id`，因為分類共用後只靠分類查不出是哪家店 |
| 付款併入訂單 | 付款與訂單 1 對 1，付款欄位放在 `orders`：`payment_id`、`payment_method`、`payment_status`、`transaction_no`、`payment_created_at`、`payment_updated_at`、`finished_at` |
| 訂單明細是弱實體 | 主鍵（`order_id`, `line_no`）；新增時 `line_no` 不填，Trigger 會自動接續編號 |
| 快照 | 下單時把收件人、地址、外送費複製到 `orders`，品名、單價複製到 `order_detail`，之後主檔修改不影響舊訂單 |
| 可以重新派單 | 一筆訂單可有多個外送任務，但同時最多一個「未取消」的任務 |
| 評價拆兩張表 | `review` 評店家（每筆訂單一次）；`delivery_review` 評外送員（每個送達的任務一次） |
| 總金額不存欄位 | 用 `v_order_summary` 即時計算：小計 − 折抵 + 外送費 |
| 店家後台登入 | 帳號是 `store.phone`（UNIQUE），密碼存 `store.password_hash`（bcrypt 雜湊），做法與外送員相同；停權或歇業的店家不能登入 |

### 不在關聯綱目上的輔助欄位

這兩個欄位是 MySQL 自動計算的，只用來實作「最多一個」的限制，程式不需要讀寫：

| 欄位 | 作用 |
|---|---|
| `member_address.default_owner_id` | 每位會員最多一個預設地址 |
| `delivery.active_order_id` | 每筆訂單最多一個未取消的外送任務 |

原理：符合條件時欄位值等於對應的編號，否則為 NULL，再對它加 UNIQUE。NULL 可以重複，所以只有「符合條件」的資料會互相限制。

## View、Trigger、Stored Procedure

定義在 [`db/init/02_objects.sql`](../db/init/02_objects.sql)。

| 類型 | 名稱 | 作用 |
|---|---|---|
| View | `v_member_profile` | 會員資料與預設地址 |
| View | `v_store_list` | 店家列表，含 `is_open_now`（營業中）、平均評分 |
| View | `v_menu` | 菜單頁（只含正常店家、可見分類、未下架品項） |
| View | `v_order_summary` | 訂單的小計、應付總額、是否已付款 |
| Trigger | Email 轉小寫 | 會員新增、修改時 |
| Trigger | 第一個地址設為預設 | 新增地址時 |
| Trigger | 下單檢查 | 停權會員不能下單、停權或歇業店家不能接單 |
| Trigger | 付款更新時間 | 付款欄位變動時自動更新 `payment_updated_at` |
| Trigger | 明細檢查 | 自動編 `line_no`；品項必須屬於訂單的店家 |
| Trigger | 評價檢查 | 訂單完成才能評店家；任務送達才能評外送員 |
| Procedure | `sp_set_default_address(會員, 地址)` | 設定預設地址 |
| Procedure | `sp_delete_address(會員, 地址)` | 刪除地址，必要時自動補上新的預設 |
| Procedure | `sp_accept_delivery(外送員, 任務)` | 接單：必須上線、最多同時 2 筆、防止重複搶單 |

Trigger 和 Procedure 擋下操作時會回傳中文訊息，程式中用 `db.error_message(e)` 取得。

## 主要 CHECK 約束

| 資料表 | 規則 |
|---|---|
| member、member_address、orders、driver | 手機格式 `09` 開頭 10 碼 |
| store | 電話 `0` 開頭 9～10 碼；營業開始與結束時間不同；備餐 1～120 分鐘 |
| driver | 騎機車、開車一定要登記車牌 |
| orders | 沒用優惠券就不能有折抵；已取消 ⇔ 有取消時間；已完成 ⇔ 有完成時間；已完成一定已付款；付款等待中 ⇔ 沒有付款結束時間 |
| order_detail | 數量 > 0；已出餐數量 ≤ 數量 |
| delivery | 已接單後一定有外送員；取餐時間 ≥ 接單時間；送達時間 ≥ 取餐時間；已取消 ⇔ 有取消時間 |
| review、delivery_review | 評分 1～5 |

## 測試資料

[`db/init/03_seed.sql`](../db/init/03_seed.sql) 的資料涵蓋各種狀態，方便開發頁面：

| 訂單 | 狀態 | 用途 |
|---|---|---|
| 1、2 | 已完成、已評價 | 一般完成訂單 |
| 3 | 已完成、已評價 | 示範重新派單（第一個外送任務被取消） |
| 4 | 已完成、**未評價** | 測試評價頁（會員 1） |
| 5 | 配送中 | 外送員 1 的進行中任務 |
| 6 | 等外送員接單 | 貨到付款；測試接單 |
| 7 | 等付款 | 還沒有外送任務 |
| 8 | 已取消 | 測試取消狀態 |

會員 6 停權、會員 12 已註銷；會員 8、10、12 沒有地址。外送員 3 離線、外送員 4 停權。

會員、外送員、店家的測試密碼都是 `Test1234`。店家後台的登入帳號是店家電話：

| 店家 | 登入帳號 | 備註 |
|---|---|---|
| 1 阿姨便當 | `0223630001` | 校內 |
| 2 巷口牛肉麵 | `0223630002` | 校外 |
| 3 午後茶飲 | `0912000003` | 校內；有售完的品項 |
| 4 宵夜鹽酥雞 | `0223630004` | 校外；營業到凌晨 1 點（跨午夜）；有下架的品項 |

## 查詢範例

[`db/queries/04_queries.sql`](../db/queries/04_queries.sql) 有 12 個跨模組查詢（店家列表、待接單、外送員績效、各店營收、熱銷排行、優惠券統計、待評價訂單等），可以直接在 phpMyAdmin 執行，或複製到自己的程式裡。
