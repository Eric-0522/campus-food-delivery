-- =====================================================================
-- 校園美食外送平台 — 建立資料表（13 張）
-- 依據：docs/關聯綱目.drawio.html（全組最終版）
-- 資料庫：MySQL 8.0
--
-- 這個檔案放在 db/init/，Docker 第一次建立資料庫時會自動依檔名順序執行。
-- 修改後要重建資料庫才會生效：docker compose down -v && docker compose up
--
-- 建表順序（外鍵參照的表一定先建立）：
--   第 1 層：member、store、category、coupon、driver
--   第 2 層：member_address、menu_category
--   第 3 層：menu_item、orders
--   第 4 層：delivery、review
--   第 5 層：order_detail（參照 delivery）、delivery_review
--
-- 全組共同規則：
--   * 主鍵 INT UNSIGNED AUTO_INCREMENT（order_detail 為複合主鍵）
--   * 金額一律 INT UNSIGNED（新台幣整數元）
--   * 每張表都有 created_at、updated_at
--   * 外鍵一律 ON DELETE RESTRICT；主檔用「改狀態」代替刪除（軟刪除）
-- =====================================================================

-- Docker 自動執行初始化檔案時，用戶端預設不是 UTF-8，必須明確指定，否則中文會變亂碼
SET NAMES utf8mb4;

CREATE DATABASE IF NOT EXISTS campus_food_delivery
  DEFAULT CHARACTER SET utf8mb4
  DEFAULT COLLATE utf8mb4_unicode_ci;

USE campus_food_delivery;
SET time_zone = '+08:00';

DROP TABLE IF EXISTS delivery_review;
DROP TABLE IF EXISTS review;
DROP TABLE IF EXISTS order_detail;
DROP TABLE IF EXISTS delivery;
DROP TABLE IF EXISTS orders;
DROP TABLE IF EXISTS menu_item;
DROP TABLE IF EXISTS menu_category;
DROP TABLE IF EXISTS category;
DROP TABLE IF EXISTS member_address;
DROP TABLE IF EXISTS driver;
DROP TABLE IF EXISTS coupon;
DROP TABLE IF EXISTS store;
DROP TABLE IF EXISTS member;


-- #####################################################################
-- 第 1 層
-- #####################################################################

-- ---------------------------------------------------------------------
-- member（會員）— 組員 A
-- ---------------------------------------------------------------------
CREATE TABLE member (
  member_id      INT UNSIGNED  NOT NULL AUTO_INCREMENT  COMMENT '會員編號',
  email          VARCHAR(100)  NOT NULL                 COMMENT '登入帳號，Trigger 自動轉小寫',
  password_hash  VARCHAR(255)  NOT NULL                 COMMENT 'bcrypt 雜湊值，不存明碼',
  name           VARCHAR(50)   NOT NULL                 COMMENT '姓名',
  phone          CHAR(10)      NOT NULL                 COMMENT '手機 09xxxxxxxx',
  student_id     VARCHAR(20)   NULL                     COMMENT '學號；校外人士不填',
  status         ENUM('active','suspended','deleted')
                               NOT NULL DEFAULT 'active' COMMENT '正常／停權／已註銷（軟刪除）',
  last_login_at  DATETIME      NULL                     COMMENT '最後登入時間',
  created_at     DATETIME      NOT NULL DEFAULT CURRENT_TIMESTAMP,
  updated_at     DATETIME      NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,

  PRIMARY KEY (member_id),
  UNIQUE KEY uk_member_email      (email),
  UNIQUE KEY uk_member_phone      (phone),
  UNIQUE KEY uk_member_student_id (student_id),
  CONSTRAINT chk_member_phone CHECK (REGEXP_LIKE(phone, '^09[0-9]{8}$')),
  CONSTRAINT chk_member_email CHECK (email LIKE '_%@_%._%')
) ENGINE = InnoDB COMMENT = '會員';

-- ---------------------------------------------------------------------
-- store（店家）— 組員 B
-- 店家後台登入：帳號為電話（不可重複），密碼只存 bcrypt 雜湊
-- ---------------------------------------------------------------------
CREATE TABLE store (
  store_id             INT UNSIGNED      NOT NULL AUTO_INCREMENT COMMENT '店家編號',
  name                 VARCHAR(50)       NOT NULL                COMMENT '店名',
  description          VARCHAR(255)      NULL                    COMMENT '店家簡介',
  store_type           ENUM('rice','noodle','drink','breakfast','snack','dessert','other')
                                         NOT NULL DEFAULT 'other' COMMENT '店家類型',
  phone                VARCHAR(10)       NOT NULL                COMMENT '市話或手機，只存數字；同時作為登入帳號',
  password_hash        VARCHAR(255)      NOT NULL                COMMENT 'bcrypt 雜湊值，不存明碼',
  city                 VARCHAR(10)       NOT NULL                COMMENT '縣市',
  district             VARCHAR(10)       NOT NULL                COMMENT '行政區',
  street_address       VARCHAR(100)      NOT NULL                COMMENT '街道地址；也是外送員取餐地點',
  is_on_campus         BOOLEAN           NOT NULL DEFAULT FALSE  COMMENT '是否位於校內',
  image_url            VARCHAR(255)      NULL                    COMMENT '圖片網址',
  open_time            TIME              NOT NULL                COMMENT '營業開始時間',
  close_time           TIME              NOT NULL                COMMENT '營業結束時間；比開始早代表跨午夜',
  is_accepting_orders  BOOLEAN           NOT NULL DEFAULT TRUE   COMMENT '店家手動暫停接單',
  min_order_amount     INT UNSIGNED      NOT NULL DEFAULT 0      COMMENT '最低消費（元）',
  delivery_fee         INT UNSIGNED      NOT NULL DEFAULT 0      COMMENT '外送費（元），下單時複製到 orders',
  prep_minutes         TINYINT UNSIGNED  NOT NULL DEFAULT 15     COMMENT '預估備餐分鐘',
  status               ENUM('active','suspended','closed')
                                         NOT NULL DEFAULT 'active' COMMENT '正常／停權／歇業',
  created_at           DATETIME          NOT NULL DEFAULT CURRENT_TIMESTAMP,
  updated_at           DATETIME          NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,

  PRIMARY KEY (store_id),
  UNIQUE KEY uk_store_phone (phone),
  CONSTRAINT chk_store_phone CHECK (REGEXP_LIKE(phone, '^0[0-9]{8,9}$')),
  CONSTRAINT chk_store_hours CHECK (open_time <> close_time),
  CONSTRAINT chk_store_prep  CHECK (prep_minutes BETWEEN 1 AND 120)
) ENGINE = InnoDB COMMENT = '店家';

-- ---------------------------------------------------------------------
-- category（分類）— 組員 B
-- 全平台共用的分類名稱；哪家店使用哪些分類記在 menu_category
-- 名稱用 utf8mb4_bin 比對：完全相同才算同一個分類（預設的排序規則會把不同的 emoji 當成相同）
-- ---------------------------------------------------------------------
CREATE TABLE category (
  category_id  INT UNSIGNED       NOT NULL AUTO_INCREMENT COMMENT '分類編號',
  name         VARCHAR(30)        CHARACTER SET utf8mb4 COLLATE utf8mb4_bin
                                  NOT NULL                COMMENT '分類名稱',
  created_at   DATETIME           NOT NULL DEFAULT CURRENT_TIMESTAMP,
  updated_at   DATETIME           NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,

  PRIMARY KEY (category_id),
  UNIQUE KEY uk_category_name (name)
) ENGINE = InnoDB COMMENT = '分類（全平台共用）';

-- ---------------------------------------------------------------------
-- coupon（優惠券）— 組員 E
-- ---------------------------------------------------------------------
CREATE TABLE coupon (
  coupon_id         INT UNSIGNED  NOT NULL AUTO_INCREMENT COMMENT '優惠券編號',
  coupon_code       VARCHAR(30)   NOT NULL                COMMENT '優惠代碼，例如 FOOD50',
  coupon_name       VARCHAR(100)  NOT NULL                COMMENT '優惠券名稱',
  discount_amount   INT UNSIGNED  NOT NULL                COMMENT '折抵金額（元）',
  min_order_amount  INT UNSIGNED  NOT NULL DEFAULT 0      COMMENT '最低消費（以餐點小計計算）',
  start_at          DATETIME      NOT NULL                COMMENT '生效時間（含）',
  end_at            DATETIME      NOT NULL                COMMENT '結束時間（不含）',
  is_active         BOOLEAN       NOT NULL DEFAULT TRUE   COMMENT '是否啟用；停用取代刪除',
  created_at        DATETIME      NOT NULL DEFAULT CURRENT_TIMESTAMP,
  updated_at        DATETIME      NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,

  PRIMARY KEY (coupon_id),
  UNIQUE KEY uk_coupon_code (coupon_code),
  CONSTRAINT chk_coupon_discount CHECK (discount_amount > 0),
  CONSTRAINT chk_coupon_period   CHECK (end_at > start_at)
) ENGINE = InnoDB COMMENT = '優惠券';

-- ---------------------------------------------------------------------
-- driver（外送員）— 組員 D
-- ---------------------------------------------------------------------
CREATE TABLE driver (
  driver_id       INT UNSIGNED  NOT NULL AUTO_INCREMENT COMMENT '外送員編號',
  name            VARCHAR(50)   NOT NULL                COMMENT '姓名',
  phone           CHAR(10)      NOT NULL                COMMENT '電話（同時作為登入帳號）',
  password_hash   VARCHAR(255)  NOT NULL                COMMENT 'bcrypt 雜湊值，不存明碼',
  transportation  ENUM('walk','bicycle','motorcycle','car') NOT NULL COMMENT '交通工具',
  car_number      VARCHAR(10)   NULL                    COMMENT '車牌號碼；步行、自行車不用填',
  status          ENUM('offline','online','suspended')
                                NOT NULL DEFAULT 'offline' COMMENT '離線／上線／停權',
  created_at      DATETIME      NOT NULL DEFAULT CURRENT_TIMESTAMP,
  updated_at      DATETIME      NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,

  PRIMARY KEY (driver_id),
  UNIQUE KEY uk_driver_phone (phone),
  CONSTRAINT chk_driver_phone CHECK (REGEXP_LIKE(phone, '^09[0-9]{8}$')),
  CONSTRAINT chk_driver_car_number
    CHECK (transportation IN ('walk','bicycle') OR car_number IS NOT NULL)
) ENGINE = InnoDB COMMENT = '外送員';


-- #####################################################################
-- 第 2 層
-- #####################################################################

-- ---------------------------------------------------------------------
-- member_address（會員地址）— 組員 A
-- ---------------------------------------------------------------------
CREATE TABLE member_address (
  address_id       INT UNSIGNED  NOT NULL AUTO_INCREMENT COMMENT '地址編號',
  member_id        INT UNSIGNED  NOT NULL                COMMENT '會員編號',
  label            VARCHAR(20)   NOT NULL DEFAULT '其他' COMMENT '地址標籤：宿舍、系館、家……',
  recipient_name   VARCHAR(50)   NOT NULL                COMMENT '收件人姓名',
  recipient_phone  CHAR(10)      NOT NULL                COMMENT '收件人電話',
  city             VARCHAR(10)   NOT NULL                COMMENT '縣市',
  district         VARCHAR(10)   NOT NULL                COMMENT '行政區',
  street_address   VARCHAR(100)  NOT NULL                COMMENT '街道地址',
  building_room    VARCHAR(50)   NULL                    COMMENT '大樓與房號',
  delivery_note    VARCHAR(100)  NULL                    COMMENT '配送備註',
  is_default       BOOLEAN       NOT NULL DEFAULT FALSE  COMMENT '是否預設地址',
  created_at       DATETIME      NOT NULL DEFAULT CURRENT_TIMESTAMP,
  updated_at       DATETIME      NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  -- 實作用的輔助欄位（不在關聯綱目上）：
  -- 預設地址 = member_id、非預設 = NULL；加 UNIQUE 後每位會員最多一個預設地址
  default_owner_id INT UNSIGNED
    GENERATED ALWAYS AS (IF(is_default, member_id, NULL)) STORED,

  PRIMARY KEY (address_id),
  KEY idx_address_member (member_id),
  UNIQUE KEY uk_one_default_per_member (default_owner_id),
  CONSTRAINT fk_address_member FOREIGN KEY (member_id) REFERENCES member (member_id)
    ON DELETE RESTRICT ON UPDATE RESTRICT,
  CONSTRAINT chk_address_phone CHECK (REGEXP_LIKE(recipient_phone, '^09[0-9]{8}$'))
) ENGINE = InnoDB COMMENT = '會員地址';

-- ---------------------------------------------------------------------
-- menu_category（店家的菜單分類）— 組員 B
-- store 與 category 的 M:N 中間表：一家店有多個分類，一個分類可被多家店使用
-- 排序、是否顯示放在這裡，所以每家店各自設定，不會互相影響
-- ---------------------------------------------------------------------
CREATE TABLE menu_category (
  store_id     INT UNSIGNED       NOT NULL                COMMENT '店家編號',
  category_id  INT UNSIGNED       NOT NULL                COMMENT '分類編號',
  sort_order   SMALLINT UNSIGNED  NOT NULL DEFAULT 0      COMMENT '排序，小的在前',
  is_visible   BOOLEAN            NOT NULL DEFAULT TRUE   COMMENT '是否顯示',
  created_at   DATETIME           NOT NULL DEFAULT CURRENT_TIMESTAMP,
  updated_at   DATETIME           NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,

  PRIMARY KEY (store_id, category_id),
  CONSTRAINT fk_menu_category_store    FOREIGN KEY (store_id)    REFERENCES store (store_id)
    ON DELETE RESTRICT ON UPDATE RESTRICT,
  CONSTRAINT fk_menu_category_category FOREIGN KEY (category_id) REFERENCES category (category_id)
    ON DELETE RESTRICT ON UPDATE RESTRICT
) ENGINE = InnoDB COMMENT = '店家的菜單分類（M:N）';


-- #####################################################################
-- 第 3 層
-- #####################################################################

-- ---------------------------------------------------------------------
-- menu_item（餐點品項）— 組員 B
-- 分類由多家店共用，只靠 category_id 查不出是哪家店的品項，所以要存 store_id
-- 複合外鍵指向 menu_category：品項只能放在自己店家有使用的分類
-- ---------------------------------------------------------------------
CREATE TABLE menu_item (
  item_id      INT UNSIGNED       NOT NULL AUTO_INCREMENT COMMENT '品項編號',
  store_id     INT UNSIGNED       NOT NULL                COMMENT '店家編號',
  category_id  INT UNSIGNED       NOT NULL                COMMENT '分類編號',
  name         VARCHAR(50)        NOT NULL                COMMENT '品名',
  description  VARCHAR(255)       NULL                    COMMENT '描述',
  price        INT UNSIGNED       NOT NULL                COMMENT '單價（元）',
  image_url    VARCHAR(255)       NULL                    COMMENT '圖片網址',
  status       ENUM('available','sold_out','hidden')
                                  NOT NULL DEFAULT 'available' COMMENT '供應中／今日售完／下架',
  sort_order   SMALLINT UNSIGNED  NOT NULL DEFAULT 0      COMMENT '排序',
  created_at   DATETIME           NOT NULL DEFAULT CURRENT_TIMESTAMP,
  updated_at   DATETIME           NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,

  PRIMARY KEY (item_id),
  UNIQUE KEY uk_item_category_name (store_id, category_id, name),
  CONSTRAINT fk_item_menu_category FOREIGN KEY (store_id, category_id)
    REFERENCES menu_category (store_id, category_id)
    ON DELETE RESTRICT ON UPDATE RESTRICT,
  CONSTRAINT chk_item_price CHECK (price BETWEEN 1 AND 99999)
) ENGINE = InnoDB COMMENT = '餐點品項';

-- ---------------------------------------------------------------------
-- orders（訂單，含付款資訊）— 組員 C
-- 一筆訂單只屬於一家店；付款與訂單 1 對 1，付款欄位直接併入本表
-- 收件資訊、外送費都是「下單當下的快照」
-- ---------------------------------------------------------------------
CREATE TABLE orders (
  order_id            INT UNSIGNED  NOT NULL AUTO_INCREMENT COMMENT '訂單編號',
  member_id           INT UNSIGNED  NOT NULL                COMMENT '會員編號',
  store_id            INT UNSIGNED  NOT NULL                COMMENT '店家編號',
  coupon_id           INT UNSIGNED  NULL                    COMMENT '優惠券編號；沒用為 NULL',
  status              ENUM('pending','confirmed','completed','cancelled')
                                    NOT NULL DEFAULT 'pending' COMMENT '訂單狀態',
  recipient_name      VARCHAR(50)   NOT NULL                COMMENT '快照：收件人姓名',
  recipient_phone     CHAR(10)      NOT NULL                COMMENT '快照：收件人電話',
  delivery_address    VARCHAR(255)  NOT NULL                COMMENT '快照：配送地址',
  delivery_note       VARCHAR(100)  NULL                    COMMENT '快照：配送備註',
  delivery_fee        INT UNSIGNED  NOT NULL                COMMENT '快照：外送費',
  discount_amount     INT UNSIGNED  NOT NULL DEFAULT 0      COMMENT '實際折抵金額',
  created_at          DATETIME      NOT NULL DEFAULT CURRENT_TIMESTAMP,
  updated_at          DATETIME      NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  cancelled_at        DATETIME      NULL                    COMMENT '取消時間',
  completed_at        DATETIME      NULL                    COMMENT '完成時間',
  -- ↓ 付款資訊（原 payment 表併入）
  payment_id          INT UNSIGNED  NULL                    COMMENT '付款編號（由後端產生，格式待全組確認）',
  payment_method      ENUM('cash_on_delivery','credit_card','line_pay','mobile_payment')
                                    NOT NULL                COMMENT '付款方式',
  payment_status      ENUM('pending','success','failed','cancelled')
                                    NOT NULL DEFAULT 'pending' COMMENT '付款狀態',
  transaction_no      VARCHAR(100)  NULL                    COMMENT '外部交易編號',
  payment_created_at  DATETIME      NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '付款建立時間',
  payment_updated_at  DATETIME      NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '付款更新時間（Trigger 維護）',
  finished_at         DATETIME      NULL                    COMMENT '付款結束時間',

  PRIMARY KEY (order_id),
  UNIQUE KEY uk_orders_payment_id  (payment_id),
  UNIQUE KEY uk_orders_transaction (payment_method, transaction_no),
  KEY idx_orders_member (member_id, created_at),
  KEY idx_orders_store  (store_id, created_at),
  KEY idx_orders_coupon (coupon_id),
  CONSTRAINT fk_orders_member FOREIGN KEY (member_id) REFERENCES member (member_id)
    ON DELETE RESTRICT ON UPDATE RESTRICT,
  CONSTRAINT fk_orders_store  FOREIGN KEY (store_id)  REFERENCES store (store_id)
    ON DELETE RESTRICT ON UPDATE RESTRICT,
  CONSTRAINT fk_orders_coupon FOREIGN KEY (coupon_id) REFERENCES coupon (coupon_id)
    ON DELETE RESTRICT ON UPDATE RESTRICT,
  CONSTRAINT chk_orders_phone     CHECK (REGEXP_LIKE(recipient_phone, '^09[0-9]{8}$')),
  CONSTRAINT chk_orders_discount  CHECK (coupon_id IS NOT NULL OR discount_amount = 0),
  CONSTRAINT chk_orders_cancelled CHECK ((status = 'cancelled') = (cancelled_at IS NOT NULL)),
  CONSTRAINT chk_orders_completed CHECK ((status = 'completed') = (completed_at IS NOT NULL)),
  -- 付款等待中 ⇔ 沒有付款結束時間
  CONSTRAINT chk_orders_payment_finished CHECK ((payment_status = 'pending') = (finished_at IS NULL)),
  -- 已完成的訂單一定已成功付款
  CONSTRAINT chk_orders_completed_paid   CHECK (status <> 'completed' OR payment_status = 'success')
) ENGINE = InnoDB COMMENT = '訂單（含付款）';


-- #####################################################################
-- 第 4 層
-- #####################################################################

-- ---------------------------------------------------------------------
-- delivery（外送任務）— 組員 D
-- 一筆訂單可以有多個外送任務：店家把品項分給不同任務（拆單），
-- 由不同外送員同時配送；外送員放棄時重新派單，舊任務留作紀錄
-- ---------------------------------------------------------------------
CREATE TABLE delivery (
  delivery_id    INT UNSIGNED  NOT NULL AUTO_INCREMENT COMMENT '外送任務編號',
  order_id       INT UNSIGNED  NOT NULL                COMMENT '訂單編號',
  driver_id      INT UNSIGNED  NULL                    COMMENT '外送員編號；未接單為 NULL',
  status         ENUM('pending','accepted','picked_up','delivered','cancelled')
                               NOT NULL DEFAULT 'pending' COMMENT '待接單／已接單／配送中／已送達／已取消',
  accepted_at    DATETIME      NULL                    COMMENT '接單時間',
  picked_up_at   DATETIME      NULL                    COMMENT '取餐時間',
  delivered_at   DATETIME      NULL                    COMMENT '送達時間',
  cancelled_at   DATETIME      NULL                    COMMENT '取消時間',
  cancel_reason  VARCHAR(255)  NULL                    COMMENT '取消原因',
  created_at     DATETIME      NOT NULL DEFAULT CURRENT_TIMESTAMP,
  updated_at     DATETIME      NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  -- 實作用的輔助欄位（不在關聯綱目上）：未取消的任務 = order_id、已取消 = NULL
  -- 拆單後一筆訂單可以同時有多個未取消的任務，所以是一般索引，不是 UNIQUE
  active_order_id INT UNSIGNED
    GENERATED ALWAYS AS (IF(status <> 'cancelled', order_id, NULL)) STORED,

  PRIMARY KEY (delivery_id),
  KEY idx_delivery_order (order_id),
  KEY idx_delivery_driver_status (driver_id, status),
  KEY idx_delivery_active_order (active_order_id),
  -- 給 order_detail 的複合外鍵使用：保證明細只能分給「同一筆訂單」的任務
  UNIQUE KEY uk_delivery_order_task (order_id, delivery_id),
  CONSTRAINT fk_delivery_order  FOREIGN KEY (order_id)  REFERENCES orders (order_id)
    ON DELETE RESTRICT ON UPDATE RESTRICT,
  CONSTRAINT fk_delivery_driver FOREIGN KEY (driver_id) REFERENCES driver (driver_id)
    ON DELETE RESTRICT ON UPDATE RESTRICT,
  CONSTRAINT chk_delivery_driver
    CHECK (status IN ('pending','cancelled') OR driver_id IS NOT NULL),
  CONSTRAINT chk_delivery_pickup_after_accept  CHECK (picked_up_at >= accepted_at),
  CONSTRAINT chk_delivery_deliver_after_pickup CHECK (delivered_at >= picked_up_at),
  CONSTRAINT chk_delivery_cancelled CHECK ((status = 'cancelled') = (cancelled_at IS NOT NULL))
) ENGINE = InnoDB COMMENT = '外送任務';

-- ---------------------------------------------------------------------
-- review（店家評價）— 組員 E
-- 每筆已完成的訂單最多一筆；店家透過 orders.store_id 取得
-- ---------------------------------------------------------------------
CREATE TABLE review (
  review_id      INT UNSIGNED  NOT NULL AUTO_INCREMENT COMMENT '評價編號',
  order_id       INT UNSIGNED  NOT NULL                COMMENT '訂單編號',
  store_rating   TINYINT UNSIGNED NOT NULL             COMMENT '店家評分 1～5',
  store_comment  TEXT          NULL                    COMMENT '店家評論',
  created_at     DATETIME      NOT NULL DEFAULT CURRENT_TIMESTAMP,
  updated_at     DATETIME      NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,

  PRIMARY KEY (review_id),
  UNIQUE KEY uk_review_order (order_id),
  CONSTRAINT fk_review_order FOREIGN KEY (order_id) REFERENCES orders (order_id)
    ON DELETE RESTRICT ON UPDATE RESTRICT,
  CONSTRAINT chk_review_store_rating CHECK (store_rating BETWEEN 1 AND 5)
) ENGINE = InnoDB COMMENT = '店家評價';


-- #####################################################################
-- 第 5 層
-- #####################################################################

-- ---------------------------------------------------------------------
-- order_detail（訂單明細）— 組員 C
-- 弱實體：主鍵為（訂單編號, 明細序號）；line_no 不填時由 Trigger 自動編號
-- delivery_id：這一行由哪個外送任務配送（店家拆單派送）；尚未派送為 NULL
-- 參照 delivery，所以建在 delivery 後面
-- ---------------------------------------------------------------------
CREATE TABLE order_detail (
  order_id            INT UNSIGNED       NOT NULL           COMMENT '訂單編號',
  line_no             SMALLINT UNSIGNED  NOT NULL DEFAULT 0 COMMENT '明細序號（每筆訂單從 1 開始；不填時自動編號）',
  item_id             INT UNSIGNED       NOT NULL           COMMENT '品項編號；必須屬於訂單的店家',
  item_name_snapshot  VARCHAR(100)       NOT NULL           COMMENT '品名快照',
  unit_price          INT UNSIGNED       NOT NULL           COMMENT '單價快照',
  quantity            INT UNSIGNED       NOT NULL           COMMENT '數量',
  note                VARCHAR(200)       NULL               COMMENT '客製化備註',
  prepared_quantity   INT UNSIGNED       NOT NULL DEFAULT 0 COMMENT '已出餐數量',
  delivery_id         INT UNSIGNED       NULL DEFAULT NULL  COMMENT '外送任務編號；尚未派送為 NULL',
  created_at          DATETIME           NOT NULL DEFAULT CURRENT_TIMESTAMP,
  updated_at          DATETIME           NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,

  PRIMARY KEY (order_id, line_no),
  KEY idx_detail_item (item_id),
  CONSTRAINT fk_detail_order FOREIGN KEY (order_id) REFERENCES orders (order_id)
    ON DELETE RESTRICT ON UPDATE RESTRICT,
  CONSTRAINT fk_detail_item  FOREIGN KEY (item_id)  REFERENCES menu_item (item_id)
    ON DELETE RESTRICT ON UPDATE RESTRICT,
  -- 複合外鍵：明細只能分給同一筆訂單的外送任務
  CONSTRAINT fk_detail_delivery FOREIGN KEY (order_id, delivery_id)
    REFERENCES delivery (order_id, delivery_id)
    ON DELETE RESTRICT ON UPDATE RESTRICT,
  CONSTRAINT chk_detail_line_no  CHECK (line_no > 0),
  CONSTRAINT chk_detail_quantity CHECK (quantity > 0),
  CONSTRAINT chk_detail_prepared CHECK (prepared_quantity <= quantity),
  -- 全部出餐後才能分配給外送任務
  CONSTRAINT chk_detail_assigned_prepared
    CHECK (delivery_id IS NULL OR prepared_quantity = quantity)
) ENGINE = InnoDB COMMENT = '訂單明細';

-- ---------------------------------------------------------------------
-- delivery_review（外送評價）— 組員 E
-- 每個已送達的外送任務最多一筆；外送員透過 delivery.driver_id 取得
-- ---------------------------------------------------------------------
CREATE TABLE delivery_review (
  delivery_review_id  INT UNSIGNED     NOT NULL AUTO_INCREMENT COMMENT '外送評價編號',
  delivery_id         INT UNSIGNED     NOT NULL                COMMENT '外送任務編號',
  driver_rating       TINYINT UNSIGNED NOT NULL                COMMENT '外送員評分 1～5',
  driver_comment      TEXT             NULL                    COMMENT '外送員評論',
  created_at          DATETIME         NOT NULL DEFAULT CURRENT_TIMESTAMP,
  updated_at          DATETIME         NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,

  PRIMARY KEY (delivery_review_id),
  UNIQUE KEY uk_delivery_review_delivery (delivery_id),
  CONSTRAINT fk_delivery_review_delivery FOREIGN KEY (delivery_id) REFERENCES delivery (delivery_id)
    ON DELETE RESTRICT ON UPDATE RESTRICT,
  CONSTRAINT chk_delivery_review_rating CHECK (driver_rating BETWEEN 1 AND 5)
) ENGINE = InnoDB COMMENT = '外送評價';
