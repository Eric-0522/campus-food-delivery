-- =====================================================================
-- 校園美食外送平台 — View、Trigger、Stored Procedure
-- 在 01_schema.sql 之後執行
--
--   View（4 個）
--     v_member_profile    會員資料與預設地址                    A
--     v_store_list        店家列表（含營業中、平均評分）        B、E
--     v_menu              菜單頁                                B
--     v_order_summary     訂單金額總覽（小計、應付總額、付款）  C
--   Trigger（10 個）
--     trg_member_before_insert／update     Email 轉小寫                    A
--     trg_address_before_insert            第一個地址自動設為預設          A
--     trg_orders_before_insert             會員、店家要是正常狀態才能下單  A、B、C
--     trg_orders_before_update             付款欄位變動時更新付款更新時間  C
--     trg_detail_before_insert／update     自動明細序號；品項須屬於訂單店家 B、C
--     trg_review_before_insert             訂單已完成才能評價店家          C、E
--     trg_delivery_review_before_insert    已送達才能評價外送員            D、E
--   Stored Procedure（4 個）
--     sp_set_default_address、sp_delete_address   地址管理      A
--     sp_check_item_store                         明細品項檢查  C
--     sp_accept_delivery                          外送員接單    D
-- =====================================================================

-- Docker 自動執行初始化檔案時，用戶端預設不是 UTF-8，必須明確指定，否則中文會變亂碼
SET NAMES utf8mb4;

USE campus_food_delivery;
SET time_zone = '+08:00';

DROP VIEW      IF EXISTS v_member_profile;
DROP VIEW      IF EXISTS v_store_list;
DROP VIEW      IF EXISTS v_menu;
DROP VIEW      IF EXISTS v_order_summary;
DROP TRIGGER   IF EXISTS trg_member_before_insert;
DROP TRIGGER   IF EXISTS trg_member_before_update;
DROP TRIGGER   IF EXISTS trg_address_before_insert;
DROP TRIGGER   IF EXISTS trg_orders_before_insert;
DROP TRIGGER   IF EXISTS trg_orders_before_update;
DROP TRIGGER   IF EXISTS trg_detail_before_insert;
DROP TRIGGER   IF EXISTS trg_detail_before_update;
DROP TRIGGER   IF EXISTS trg_detail_assigned_no_delete;
DROP TRIGGER   IF EXISTS trg_review_before_insert;
DROP TRIGGER   IF EXISTS trg_delivery_review_before_insert;
DROP PROCEDURE IF EXISTS sp_set_default_address;
DROP PROCEDURE IF EXISTS sp_delete_address;
DROP PROCEDURE IF EXISTS sp_check_item_store;
DROP PROCEDURE IF EXISTS sp_accept_delivery;


-- #####################################################################
-- View
-- #####################################################################

-- 會員資料與預設地址（A）
-- default_address 的組合方式就是下單時複製到 orders.delivery_address 的格式
CREATE VIEW v_member_profile AS
SELECT
  m.member_id, m.name, m.email, m.phone, m.student_id, m.status,
  m.created_at, m.last_login_at,
  a.address_id AS default_address_id,
  CONCAT_WS(' ', a.city, a.district, a.street_address, a.building_room) AS default_address,
  (SELECT COUNT(*) FROM member_address x WHERE x.member_id = m.member_id) AS address_count
FROM member m
LEFT JOIN member_address a
       ON a.member_id = m.member_id AND a.is_default = TRUE;

-- 店家列表（B）：is_open_now 合併「店家接單開關」與「營業時間（支援跨午夜）」
-- avg_rating 由 E 的 review 即時計算
CREATE VIEW v_store_list AS
SELECT
  s.store_id, s.name, s.description, s.store_type, s.is_on_campus, s.image_url,
  s.city, s.district, s.street_address,
  s.open_time, s.close_time, s.min_order_amount, s.delivery_fee, s.prep_minutes,
  s.is_accepting_orders,
  (s.is_accepting_orders
   AND CASE
         WHEN s.open_time < s.close_time
           THEN CURTIME() >= s.open_time AND CURTIME() < s.close_time
         ELSE CURTIME() >= s.open_time OR CURTIME() < s.close_time
       END) AS is_open_now,
  r.avg_rating,
  COALESCE(r.review_count, 0) AS review_count
FROM store s
LEFT JOIN (
  SELECT o.store_id,
         ROUND(AVG(rv.store_rating), 1) AS avg_rating,
         COUNT(*)                        AS review_count
  FROM review rv
  JOIN orders o ON o.order_id = rv.order_id
  GROUP BY o.store_id
) r ON r.store_id = s.store_id
WHERE s.status = 'active';

-- 菜單頁（B）：只顯示正常店家、可見分類、未下架品項
CREATE VIEW v_menu AS
SELECT
  s.store_id, s.name AS store_name,
  c.category_id, c.name AS category_name, c.sort_order AS category_sort,
  i.item_id, i.name AS item_name, i.description, i.price, i.image_url,
  i.status AS item_status, i.sort_order AS item_sort
FROM store s
JOIN menu_category c ON c.store_id    = s.store_id
JOIN menu_item     i ON i.category_id = c.category_id
WHERE s.status = 'active'
  AND c.is_visible = TRUE
  AND i.status <> 'hidden';

-- 訂單金額總覽（C）：總金額不存在 orders 裡，用明細即時計算
--   餐點小計 = SUM(單價 × 數量)
--   應付總額 = 餐點小計 − 折抵 + 外送費
CREATE VIEW v_order_summary AS
SELECT
  o.order_id, o.member_id, o.store_id, o.coupon_id, o.status, o.created_at,
  o.payment_method, o.payment_status,
  (o.payment_status = 'success')                                       AS is_paid,
  SUM(d.unit_price * d.quantity)                                       AS item_subtotal,
  o.discount_amount,
  o.delivery_fee,
  SUM(d.unit_price * d.quantity) - o.discount_amount + o.delivery_fee AS total_amount
FROM orders o
JOIN order_detail d ON d.order_id = o.order_id
GROUP BY o.order_id;


DELIMITER $$

-- #####################################################################
-- Trigger
-- #####################################################################

-- A：Email 一律轉小寫、去除前後空白
CREATE TRIGGER trg_member_before_insert
BEFORE INSERT ON member
FOR EACH ROW
BEGIN
  SET NEW.email = LOWER(TRIM(NEW.email));
END$$

CREATE TRIGGER trg_member_before_update
BEFORE UPDATE ON member
FOR EACH ROW
BEGIN
  SET NEW.email = LOWER(TRIM(NEW.email));
END$$

-- A：會員新增第一個地址時，自動設為預設
CREATE TRIGGER trg_address_before_insert
BEFORE INSERT ON member_address
FOR EACH ROW
BEGIN
  IF NOT EXISTS (SELECT 1 FROM member_address WHERE member_id = NEW.member_id) THEN
    SET NEW.is_default = TRUE;
  END IF;
END$$

-- A、B → C：停權／已註銷的會員不能下單；停權／歇業的店家不能接單
-- （營業時間交給後端用 v_store_list.is_open_now 判斷）
CREATE TRIGGER trg_orders_before_insert
BEFORE INSERT ON orders
FOR EACH ROW
BEGIN
  DECLARE v_member_status VARCHAR(20);
  DECLARE v_store_status  VARCHAR(20);

  SELECT status INTO v_member_status FROM member WHERE member_id = NEW.member_id;
  SELECT status INTO v_store_status  FROM store  WHERE store_id  = NEW.store_id;

  IF v_member_status <> 'active' THEN
    SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = '會員帳號不是正常狀態，不能下單';
  END IF;
  IF v_store_status <> 'active' THEN
    SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = '店家目前停權或歇業，不能下單';
  END IF;
END$$

-- C：付款相關欄位有變動時，自動更新 payment_updated_at
-- （不能用 ON UPDATE CURRENT_TIMESTAMP，否則改訂單其他欄位也會被更新）
CREATE TRIGGER trg_orders_before_update
BEFORE UPDATE ON orders
FOR EACH ROW
BEGIN
  IF NOT (NEW.payment_id     <=> OLD.payment_id
      AND NEW.payment_method <=> OLD.payment_method
      AND NEW.payment_status <=> OLD.payment_status
      AND NEW.transaction_no <=> OLD.transaction_no
      AND NEW.finished_at    <=> OLD.finished_at) THEN
    SET NEW.payment_updated_at = NOW();
  END IF;
END$$

-- C：檢查「品項屬於訂單的店家」（品項要經過 menu_category 才知道是哪家店）
CREATE PROCEDURE sp_check_item_store(
  IN p_order_id INT UNSIGNED,
  IN p_item_id  INT UNSIGNED
)
BEGIN
  DECLARE v_order_store INT UNSIGNED;
  DECLARE v_item_store  INT UNSIGNED;

  SELECT store_id INTO v_order_store FROM orders WHERE order_id = p_order_id;

  SELECT c.store_id INTO v_item_store
    FROM menu_item i
    JOIN menu_category c ON c.category_id = i.category_id
   WHERE i.item_id = p_item_id;

  IF v_order_store <> v_item_store THEN
    SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = '品項不屬於這筆訂單的店家';
  END IF;
END$$

-- C：新增明細時，line_no 沒填（0）就自動接續編號；並檢查品項店家
CREATE TRIGGER trg_detail_before_insert
BEFORE INSERT ON order_detail
FOR EACH ROW
BEGIN
  DECLARE v_next_line_no SMALLINT UNSIGNED;

  IF NEW.line_no = 0 THEN
    SELECT COALESCE(MAX(line_no), 0) + 1 INTO v_next_line_no
      FROM order_detail WHERE order_id = NEW.order_id;
    SET NEW.line_no = v_next_line_no;
  END IF;
  CALL sp_check_item_store(NEW.order_id, NEW.item_id);
END$$

CREATE TRIGGER trg_detail_before_update
BEFORE UPDATE ON order_detail
FOR EACH ROW
BEGIN
  IF NEW.order_id <> OLD.order_id OR NEW.item_id <> OLD.item_id THEN
    CALL sp_check_item_store(NEW.order_id, NEW.item_id);
  END IF;
END$$

-- C：已分配給外送任務的明細不能刪除（拆單派送）
CREATE TRIGGER trg_detail_assigned_no_delete
BEFORE DELETE ON order_detail
FOR EACH ROW
BEGIN
  IF OLD.delivery_id IS NOT NULL THEN
    SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = '已分配的明細不可刪除';
  END IF;
END$$

-- E：只有已完成的訂單可以評價店家
CREATE TRIGGER trg_review_before_insert
BEFORE INSERT ON review
FOR EACH ROW
BEGIN
  IF NOT EXISTS (SELECT 1 FROM orders
                 WHERE order_id = NEW.order_id AND status = 'completed') THEN
    SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = '訂單完成後才能評價店家';
  END IF;
END$$

-- E：只有已送達的外送任務可以評價外送員
CREATE TRIGGER trg_delivery_review_before_insert
BEFORE INSERT ON delivery_review
FOR EACH ROW
BEGIN
  IF NOT EXISTS (SELECT 1 FROM delivery
                 WHERE delivery_id = NEW.delivery_id AND status = 'delivered') THEN
    SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = '外送任務送達後才能評價外送員';
  END IF;
END$$


-- #####################################################################
-- Stored Procedure
-- #####################################################################

-- A：把某個地址設為預設地址
-- 用法：CALL sp_set_default_address(會員編號, 地址編號);
CREATE PROCEDURE sp_set_default_address(
  IN p_member_id  INT UNSIGNED,
  IN p_address_id INT UNSIGNED
)
BEGIN
  DECLARE EXIT HANDLER FOR SQLEXCEPTION
  BEGIN
    ROLLBACK;
    RESIGNAL;
  END;

  IF NOT EXISTS (SELECT 1 FROM member_address
                 WHERE address_id = p_address_id AND member_id = p_member_id) THEN
    SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = '找不到這個地址，或地址不屬於該會員';
  END IF;

  START TRANSACTION;
    UPDATE member_address SET is_default = FALSE
     WHERE member_id = p_member_id AND is_default = TRUE;
    UPDATE member_address SET is_default = TRUE
     WHERE address_id = p_address_id;
  COMMIT;
END$$

-- A：刪除地址；刪掉預設地址時，自動把最新的另一個地址補成預設
-- 用法：CALL sp_delete_address(會員編號, 地址編號);
CREATE PROCEDURE sp_delete_address(
  IN p_member_id  INT UNSIGNED,
  IN p_address_id INT UNSIGNED
)
BEGIN
  DECLARE v_was_default BOOLEAN;
  DECLARE v_next_id     INT UNSIGNED;

  DECLARE EXIT HANDLER FOR SQLEXCEPTION
  BEGIN
    ROLLBACK;
    RESIGNAL;
  END;

  SELECT is_default INTO v_was_default
    FROM member_address
   WHERE address_id = p_address_id AND member_id = p_member_id;

  IF v_was_default IS NULL THEN
    SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = '找不到這個地址，或地址不屬於該會員';
  END IF;

  START TRANSACTION;
    DELETE FROM member_address WHERE address_id = p_address_id;

    IF v_was_default THEN
      SELECT address_id INTO v_next_id
        FROM member_address
       WHERE member_id = p_member_id
       ORDER BY created_at DESC, address_id DESC
       LIMIT 1;

      IF v_next_id IS NOT NULL THEN
        UPDATE member_address SET is_default = TRUE WHERE address_id = v_next_id;
      END IF;
    END IF;
  COMMIT;
END$$

-- D：外送員接單
-- 規則：外送員必須上線；進行中（accepted、picked_up）的任務少於 2 筆；
--       任務至少要有一個品項（店家拆單時分配的 order_detail）；
--       任務必須仍是 pending 且沒有外送員（避免兩人同時搶同一單）
-- 用法：CALL sp_accept_delivery(外送員編號, 外送任務編號);
CREATE PROCEDURE sp_accept_delivery(
  IN p_driver_id   INT UNSIGNED,
  IN p_delivery_id INT UNSIGNED
)
BEGIN
  DECLARE v_driver_status VARCHAR(20);
  DECLARE v_active_count  INT;

  DECLARE EXIT HANDLER FOR SQLEXCEPTION
  BEGIN
    ROLLBACK;
    RESIGNAL;
  END;

  START TRANSACTION;
    SELECT status INTO v_driver_status
      FROM driver WHERE driver_id = p_driver_id
      FOR UPDATE;

    IF v_driver_status IS NULL THEN
      SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = '找不到這位外送員';
    ELSEIF v_driver_status <> 'online' THEN
      SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = '外送員必須上線才能接單';
    END IF;

    SELECT COUNT(*) INTO v_active_count
      FROM delivery
     WHERE driver_id = p_driver_id AND status IN ('accepted','picked_up');

    IF v_active_count >= 2 THEN
      SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = '同時最多只能承接 2 筆進行中的任務';
    END IF;

    IF NOT EXISTS (SELECT 1 FROM delivery x
                   JOIN order_detail d ON d.order_id = x.order_id AND d.delivery_id = x.delivery_id
                   WHERE x.delivery_id = p_delivery_id) THEN
      SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = '這筆任務沒有要配送的品項';
    END IF;

    UPDATE delivery
       SET driver_id = p_driver_id, status = 'accepted', accepted_at = NOW()
     WHERE delivery_id = p_delivery_id
       AND status = 'pending'
       AND driver_id IS NULL;

    IF ROW_COUNT() = 0 THEN
      SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = '這筆任務已被接走、已取消或不存在';
    END IF;
  COMMIT;
END$$

DELIMITER ;
