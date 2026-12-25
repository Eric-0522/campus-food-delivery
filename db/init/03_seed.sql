-- =====================================================================
-- 校園美食外送平台 — 測試用假資料
-- 在 02_objects.sql 之後執行（Trigger 要先存在）
--
-- 資料皆為虛構。會員、外送員、店家的測試密碼都是：Test1234
--   會員登入帳號：Email，例如 chen.yuting@example.edu
--   外送員登入帳號：手機，例如 0955000001
--   店家登入帳號：電話，例如 0223630001
-- 日期用 NOW() 往前推算，不論哪天建立資料庫，「最近 30 天」等查詢都有結果
--
-- 資料量：會員 12、地址 15、店家 4、分類 7、店家的菜單分類 8、品項 16、優惠券 4、
--         外送員 4、訂單 9、明細 16、外送任務 9、店家評價 3、外送評價 3
-- =====================================================================

-- Docker 自動執行初始化檔案時，用戶端預設不是 UTF-8，必須明確指定，否則中文會變亂碼
SET NAMES utf8mb4;

USE campus_food_delivery;
SET time_zone = '+08:00';

SET FOREIGN_KEY_CHECKS = 0;
TRUNCATE TABLE delivery_review;
TRUNCATE TABLE review;
TRUNCATE TABLE delivery;
TRUNCATE TABLE order_detail;
TRUNCATE TABLE orders;
TRUNCATE TABLE menu_item;
TRUNCATE TABLE menu_category;
TRUNCATE TABLE category;
TRUNCATE TABLE member_address;
TRUNCATE TABLE driver;
TRUNCATE TABLE coupon;
TRUNCATE TABLE store;
TRUNCATE TABLE member;
SET FOREIGN_KEY_CHECKS = 1;

-- bcrypt 雜湊，原始密碼為 Test1234
SET @pw = '$2b$10$OvBxb4VYeB51HT5YYaL3m.NC8W9lDDMFmOCIt0czoB71Xw.u1hUQa';


-- #####################################################################
-- A：會員、地址
-- 會員 6 停權、會員 12 已註銷；會員 8、10、12 沒有地址
-- #####################################################################

INSERT INTO member
  (member_id, email, password_hash, name, phone, student_id, status, last_login_at, created_at)
VALUES
  ( 1, 'chen.yuting@example.edu',    @pw, '陳雨婷', '0912345601', 'B11201001', 'active',    NOW() - INTERVAL 1 DAY,   NOW() - INTERVAL 120 DAY),
  ( 2, 'lin.chiahao@example.edu',    @pw, '林家豪', '0912345602', 'B11201002', 'active',    NOW() - INTERVAL 2 HOUR,  NOW() - INTERVAL 115 DAY),
  ( 3, 'wang.peishan@example.edu',   @pw, '王佩珊', '0912345603', 'B11202015', 'active',    NOW() - INTERVAL 3 DAY,   NOW() - INTERVAL 98 DAY),
  ( 4, 'huang.tsungwei@example.edu', @pw, '黃宗偉', '0912345604', 'M11301007', 'active',    NOW() - INTERVAL 45 DAY,  NOW() - INTERVAL 90 DAY),
  ( 5, 'chang.yawen@example.edu',    @pw, '張雅雯', '0912345605', 'B11303022', 'active',    NOW() - INTERVAL 5 DAY,   NOW() - INTERVAL 75 DAY),
  ( 6, 'liu.chengen@example.edu',    @pw, '劉承恩', '0912345606', 'B11104030', 'suspended', NOW() - INTERVAL 60 DAY,  NOW() - INTERVAL 70 DAY),
  ( 7, 'tsai.ihsuan@example.edu',    @pw, '蔡宜萱', '0912345607', 'B11205011', 'active',    NOW() - INTERVAL 10 HOUR, NOW() - INTERVAL 52 DAY),
  ( 8, 'yang.mingche@example.com',   @pw, '楊明哲', '0912345608', NULL,        'active',    NOW() - INTERVAL 40 DAY,  NOW() - INTERVAL 45 DAY),
  ( 9, 'hsu.shihhan@example.edu',    @pw, '許詩涵', '0912345609', 'B11306018', 'active',    NOW() - INTERVAL 1 DAY,   NOW() - INTERVAL 20 DAY),
  (10, 'cheng.kuanyu@example.edu',   @pw, '鄭冠宇', '0912345610', 'B11306025', 'active',    NULL,                     NOW() - INTERVAL 12 DAY),
  (11, 'hsieh.hsinyi@example.edu',   @pw, '謝欣怡', '0912345611', 'B11307003', 'active',    NOW() - INTERVAL 6 HOUR,  NOW() - INTERVAL 5 DAY),
  (12, 'kuo.chunhung@example.edu',   @pw, '郭俊宏', '0912345612', 'B11008040', 'deleted',   NOW() - INTERVAL 200 DAY, NOW() - INTERVAL 300 DAY);

INSERT INTO member_address
  (member_id, label, recipient_name, recipient_phone, city, district, street_address, building_room, delivery_note, is_default, created_at)
VALUES
  ( 1, '宿舍',   '陳雨婷', '0912345601', '臺北市', '大安區', '大學路 100 號', '女一舍 305',     '請放宿舍一樓取餐架', TRUE,  NOW() - INTERVAL 119 DAY),
  ( 1, '系館',   '陳雨婷', '0912345601', '臺北市', '大安區', '大學路 100 號', '資訊館 2F',      NULL,                 FALSE, NOW() - INTERVAL 60 DAY),
  ( 1, '家',     '陳媽媽', '0987654321', '新北市', '板橋區', '文化路一段 50 號 8 樓', NULL,     '管理室代收',         FALSE, NOW() - INTERVAL 30 DAY),
  ( 2, '宿舍',   '林家豪', '0912345602', '臺北市', '大安區', '大學路 100 號', '男三舍 412',     NULL,                 TRUE,  NOW() - INTERVAL 114 DAY),
  ( 2, '社辦',   '林家豪', '0912345602', '臺北市', '大安區', '大學路 100 號', '學生活動中心 B1', '熱舞社社辦',        FALSE, NOW() - INTERVAL 20 DAY),
  ( 3, '宿舍',   '王佩珊', '0912345603', '臺北市', '大安區', '大學路 100 號', '女二舍 118',     NULL,                 TRUE,  NOW() - INTERVAL 97 DAY),
  ( 4, '研究室', '黃宗偉', '0912345604', '臺北市', '大安區', '大學路 100 號', '工程館 7F 712',  '敲門即可',           TRUE,  NOW() - INTERVAL 89 DAY),
  ( 4, '租屋',   '黃宗偉', '0912345604', '臺北市', '大安區', '溫州街 22 巷 3 號 4 樓', NULL,    '沒有電梯，請打電話', FALSE, NOW() - INTERVAL 80 DAY),
  ( 5, '宿舍',   '張雅雯', '0912345605', '臺北市', '大安區', '大學路 100 號', '女一舍 507',     NULL,                 TRUE,  NOW() - INTERVAL 74 DAY),
  ( 6, '租屋',   '劉承恩', '0912345606', '臺北市', '中正區', '汀州路三段 88 號 3 樓', NULL,     NULL,                 TRUE,  NOW() - INTERVAL 69 DAY),
  ( 7, '宿舍',   '蔡宜萱', '0912345607', '臺北市', '大安區', '大學路 100 號', '女二舍 220',     NULL,                 TRUE,  NOW() - INTERVAL 51 DAY),
  ( 7, '圖書館', '蔡宜萱', '0912345607', '臺北市', '大安區', '大學路 100 號', '總圖書館 正門',  '到了請打電話',       FALSE, NOW() - INTERVAL 15 DAY),
  ( 9, '宿舍',   '許詩涵', '0912345609', '臺北市', '大安區', '大學路 100 號', '女一舍 211',     NULL,                 TRUE,  NOW() - INTERVAL 19 DAY),
  (11, '宿舍',   '謝欣怡', '0912345611', '臺北市', '大安區', '大學路 100 號', '女二舍 108',     '室友代收也可以',     TRUE,  NOW() - INTERVAL 4 DAY),
  (11, '租屋',   '謝欣怡', '0912345611', '臺北市', '中正區', '羅斯福路四段 1 號 5 樓', NULL,    NULL,                 FALSE, NOW() - INTERVAL 2 DAY);


-- #####################################################################
-- B：店家、菜單分類、品項（店家 4 營業到凌晨 1 點，跨午夜）
-- #####################################################################

INSERT INTO store
  (store_id, name, description, store_type, phone, password_hash, city, district, street_address,
   is_on_campus, open_time, close_time, min_order_amount, delivery_fee, prep_minutes)
VALUES
  (1, '阿姨便當',   '學餐人氣便當，附三樣配菜', 'rice',   '0223630001', @pw, '臺北市', '大安區', '大學路 100 號 第二餐廳 1F', TRUE,  '10:30', '20:00',  80, 20, 15),
  (2, '巷口牛肉麵', '湯頭熬煮 8 小時',          'noodle', '0223630002', @pw, '臺北市', '大安區', '溫州街 30 號',              FALSE, '11:00', '21:00', 100, 30, 20),
  (3, '午後茶飲',   '現煮茶飲、鮮奶茶',          'drink',  '0912000003', @pw, '臺北市', '大安區', '大學路 100 號 活動中心 1F', TRUE,  '09:00', '22:00',  50, 15, 5),
  (4, '宵夜鹽酥雞', '讀書到半夜的好夥伴',        'snack',  '0223630004', @pw, '臺北市', '大安區', '新生南路三段 12 號',        FALSE, '17:00', '01:00', 100, 30, 20);

-- 分類由全平台共用；店家 3、4 都使用「茶類」（分類 5），示範 M:N
INSERT INTO category (category_id, name) VALUES
  (1, '主餐'), (2, '湯品'), (3, '麵食'), (4, '小菜'), (5, '茶類'), (6, '奶茶'), (7, '炸物');

INSERT INTO menu_category (store_id, category_id, sort_order) VALUES
  (1, 1, 1), (1, 2, 2),
  (2, 3, 1), (2, 4, 2),
  (3, 5, 1), (3, 6, 2),
  (4, 7, 1), (4, 5, 2);

INSERT INTO menu_item (item_id, store_id, category_id, name, description, price, status, sort_order) VALUES
  ( 1, 1, 1, '雞腿便當',   '附三樣配菜',   100, 'available', 1),
  ( 2, 1, 1, '排骨便當',   '附三樣配菜',    95, 'available', 2),
  ( 3, 1, 1, '素食便當',   '蛋奶素',        85, 'available', 3),
  ( 4, 1, 2, '味噌湯',     NULL,            20, 'available', 1),
  ( 5, 2, 3, '紅燒牛肉麵', NULL,           150, 'available', 1),
  ( 6, 2, 3, '番茄牛肉麵', NULL,           160, 'available', 2),
  ( 7, 2, 4, '燙青菜',     NULL,            40, 'available', 1),
  ( 8, 2, 4, '滷蛋',       NULL,            15, 'available', 2),
  ( 9, 3, 5, '四季春',     NULL,            35, 'sold_out',  1),
  (10, 3, 5, '紅茶',       NULL,            30, 'available', 2),
  (11, 3, 6, '珍珠奶茶',   NULL,            55, 'available', 1),
  (12, 3, 6, '鮮奶茶',     '使用小農鮮乳',  60, 'available', 2),
  (13, 4, 7, '鹽酥雞',     NULL,            70, 'available', 1),
  (14, 4, 7, '甜不辣',     NULL,            45, 'available', 2),
  (15, 4, 5, '冬瓜茶',     NULL,            25, 'available', 1),
  (16, 4, 7, '地瓜球',     '季節限定',      40, 'hidden',    3);


-- #####################################################################
-- E：優惠券
-- #####################################################################

INSERT INTO coupon
  (coupon_id, coupon_code, coupon_name, discount_amount, min_order_amount, start_at, end_at, is_active)
VALUES
  (1, 'FOOD50',     '消費滿額優惠', 50, 200, NOW() - INTERVAL 30 DAY, NOW() + INTERVAL 60 DAY, TRUE),
  (2, 'LUNCH30',    '午餐優惠',     30, 150, NOW() - INTERVAL 30 DAY, NOW() + INTERVAL 30 DAY, TRUE),
  (3, 'SPECIAL100', '限時優惠',    100, 500, NOW() - INTERVAL 7 DAY,  NOW() + INTERVAL 7 DAY,  TRUE),
  (4, 'EXPIRED20',  '過期優惠',     20, 100, NOW() - INTERVAL 90 DAY, NOW() - INTERVAL 31 DAY, TRUE);


-- #####################################################################
-- D：外送員（登入帳號為手機）
-- #####################################################################

INSERT INTO driver (driver_id, name, phone, password_hash, transportation, car_number, status) VALUES
  (1, '王小明', '0955000001', @pw, 'motorcycle', 'ABC-1234', 'online'),
  (2, '李小華', '0955000002', @pw, 'bicycle',    NULL,       'online'),
  (3, '陳大同', '0955000003', @pw, 'walk',       NULL,       'offline'),
  (4, '林志強', '0955000004', @pw, 'motorcycle', 'XYZ-5678', 'suspended');


-- #####################################################################
-- C：訂單（含付款）
-- 收件人、地址、備註從會員的預設地址複製；外送費從店家複製（快照）
--   1～4 已完成（4 還沒評價）、5 配送中、6 等外送員接單、7 等付款、8 已取消、
--   9 研究室團購：店家拆成 2 個外送任務，由不同外送員同時配送
-- #####################################################################

SET @o1 = NOW() - INTERVAL 10 DAY;
SET @o2 = NOW() - INTERVAL 8 DAY;
SET @o3 = NOW() - INTERVAL 6 DAY;
SET @o4 = NOW() - INTERVAL 3 DAY;
SET @o5 = NOW() - INTERVAL 30 MINUTE;
SET @o6 = NOW() - INTERVAL 10 MINUTE;
SET @o7 = NOW() - INTERVAL 5 MINUTE;
SET @o8 = NOW() - INTERVAL 2 DAY;
SET @o9 = NOW() - INTERVAL 20 MINUTE;

INSERT INTO orders
  (order_id, member_id, store_id, coupon_id, status,
   recipient_name, recipient_phone, delivery_address, delivery_note, delivery_fee,
   created_at, cancelled_at, completed_at,
   payment_id, payment_method, payment_status, transaction_no,
   payment_created_at, payment_updated_at, finished_at)
SELECT
  p.order_id, p.member_id, p.store_id, p.coupon_id, p.status,
  a.recipient_name, a.recipient_phone,
  CONCAT_WS(' ', a.city, a.district, a.street_address, a.building_room),
  a.delivery_note,
  s.delivery_fee,
  p.created_at, p.cancelled_at, p.completed_at,
  p.order_id, p.payment_method, p.payment_status, p.transaction_no,
  p.created_at,
  COALESCE(CAST(p.finished_at AS DATETIME), CAST(p.created_at AS DATETIME)),
  p.finished_at
FROM (
            SELECT 1 AS order_id, 1 AS member_id, 1 AS store_id, NULL AS coupon_id, 'completed' AS status,
                   @o1 AS created_at, NULL AS cancelled_at, @o1 + INTERVAL 35 MINUTE AS completed_at,
                   'credit_card' AS payment_method, 'success' AS payment_status, 'CC-00001' AS transaction_no,
                   @o1 + INTERVAL 1 MINUTE AS finished_at
  UNION ALL SELECT 2,  2, 2, 2,    'completed', @o2, NULL, @o2 + INTERVAL 45 MINUTE,
                   'line_pay',         'success',   'LP-00001', @o2 + INTERVAL 3 MINUTE
  UNION ALL SELECT 3,  3, 3, NULL, 'completed', @o3, NULL, @o3 + INTERVAL 30 MINUTE,
                   'cash_on_delivery', 'success',   NULL,       @o3 + INTERVAL 30 MINUTE
  UNION ALL SELECT 4,  1, 4, 1,    'completed', @o4, NULL, @o4 + INTERVAL 50 MINUTE,
                   'line_pay',         'success',   'LP-00002', @o4 + INTERVAL 1 MINUTE
  UNION ALL SELECT 5,  5, 1, NULL, 'confirmed', @o5, NULL, NULL,
                   'credit_card',      'success',   'CC-00002', @o5 + INTERVAL 1 MINUTE
  UNION ALL SELECT 6,  7, 3, NULL, 'confirmed', @o6, NULL, NULL,
                   'cash_on_delivery', 'pending',   NULL,       NULL
  UNION ALL SELECT 7,  9, 2, NULL, 'pending',   @o7, NULL, NULL,
                   'line_pay',         'pending',   NULL,       NULL
  UNION ALL SELECT 8, 11, 1, NULL, 'cancelled', @o8, @o8 + INTERVAL 3 MINUTE, NULL,
                   'credit_card',      'cancelled', NULL,       @o8 + INTERVAL 3 MINUTE
  UNION ALL SELECT 9,  4, 1, NULL, 'confirmed', @o9, NULL, NULL,
                   'credit_card',      'success',   'CC-00003', @o9 + INTERVAL 1 MINUTE
) p
JOIN member_address a ON a.member_id = p.member_id AND a.is_default = TRUE
JOIN store s          ON s.store_id  = p.store_id
ORDER BY p.order_id;

-- 明細：品名、單價從品項複製（快照）
-- delivery_id 先留空，D 區建好外送任務後再填（order_detail 參照 delivery）
INSERT INTO order_detail
  (order_id, line_no, item_id, item_name_snapshot, unit_price, quantity, note, prepared_quantity)
SELECT d.order_id, d.line_no, i.item_id, i.name, i.price, d.quantity, d.note, d.prepared
FROM (
            SELECT 1 AS order_id, 1 AS line_no,  1 AS item_id, 1 AS quantity, NULL AS note, 1 AS prepared
  UNION ALL SELECT 1, 2,  4, 1, NULL,       1
  UNION ALL SELECT 2, 1,  5, 1, NULL,       1
  UNION ALL SELECT 2, 2,  8, 2, NULL,       2
  UNION ALL SELECT 3, 1, 11, 2, '微糖去冰', 2
  UNION ALL SELECT 3, 2, 10, 1, '無糖',     1
  UNION ALL SELECT 4, 1, 13, 2, '小辣',     2
  UNION ALL SELECT 4, 2, 14, 2, NULL,       2
  UNION ALL SELECT 5, 1,  2, 2, '不要酸菜', 2
  UNION ALL SELECT 6, 1, 12, 1, '半糖少冰', 1
  UNION ALL SELECT 7, 1,  6, 1, NULL,       0
  UNION ALL SELECT 8, 1,  3, 1, NULL,       0
  UNION ALL SELECT 8, 2,  4, 1, NULL,       0
  UNION ALL SELECT 9, 1,  1, 2, NULL,       2
  UNION ALL SELECT 9, 2,  2, 1, '飯少',     1
  UNION ALL SELECT 9, 3,  4, 3, NULL,       3
) d
JOIN menu_item i ON i.item_id = d.item_id
ORDER BY d.order_id, d.line_no;

-- 套用優惠券折抵：MIN(優惠券面額, 餐點小計)
UPDATE orders o
JOIN coupon c ON c.coupon_id = o.coupon_id
JOIN (SELECT order_id, SUM(unit_price * quantity) AS subtotal
        FROM order_detail GROUP BY order_id) d ON d.order_id = o.order_id
SET o.discount_amount = LEAST(c.discount_amount, d.subtotal);


-- #####################################################################
-- D：外送任務
-- 訂單 3 示範「重新派單」：第一位外送員取消後，改派另一位送達（品項轉到新任務）
-- 訂單 7 還沒付款、訂單 8 已取消，所以沒有外送任務
-- 訂單 9 示範「拆單同時配送」：任務 8（雞腿便當、味噌湯）由李小華配送中，
--   任務 9（排骨便當）等其他外送員接單；兩個都送達後訂單才完成
-- #####################################################################

INSERT INTO delivery
  (delivery_id, order_id, driver_id, status, created_at,
   accepted_at, picked_up_at, delivered_at, cancelled_at, cancel_reason)
VALUES
  (1, 1, 1,    'delivered', @o1 + INTERVAL 1 MINUTE, @o1 + INTERVAL 5 MINUTE, @o1 + INTERVAL 20 MINUTE, @o1 + INTERVAL 35 MINUTE, NULL, NULL),
  (2, 2, 2,    'delivered', @o2 + INTERVAL 3 MINUTE, @o2 + INTERVAL 6 MINUTE, @o2 + INTERVAL 22 MINUTE, @o2 + INTERVAL 45 MINUTE, NULL, NULL),
  (3, 3, 2,    'cancelled', @o3 + INTERVAL 1 MINUTE, @o3 + INTERVAL 2 MINUTE, NULL,                     NULL,                     @o3 + INTERVAL 6 MINUTE, '腳踏車爆胎，改派其他外送員'),
  (4, 3, 1,    'delivered', @o3 + INTERVAL 7 MINUTE, @o3 + INTERVAL 8 MINUTE, @o3 + INTERVAL 15 MINUTE, @o3 + INTERVAL 30 MINUTE, NULL, NULL),
  (5, 4, 2,    'delivered', @o4 + INTERVAL 1 MINUTE, @o4 + INTERVAL 8 MINUTE, @o4 + INTERVAL 25 MINUTE, @o4 + INTERVAL 50 MINUTE, NULL, NULL),
  (6, 5, 1,    'picked_up', @o5 + INTERVAL 1 MINUTE, @o5 + INTERVAL 3 MINUTE, @o5 + INTERVAL 18 MINUTE, NULL,                     NULL, NULL),
  (7, 6, NULL, 'pending',   @o6 + INTERVAL 1 MINUTE, NULL,                    NULL,                     NULL,                     NULL, NULL),
  (8, 9, 2,    'picked_up', @o9 + INTERVAL 4 MINUTE, @o9 + INTERVAL 5 MINUTE, @o9 + INTERVAL 15 MINUTE, NULL,                     NULL, NULL),
  (9, 9, NULL, 'pending',   @o9 + INTERVAL 6 MINUTE, NULL,                    NULL,                     NULL,                     NULL, NULL);

-- 每一行明細由哪個外送任務配送（已取消的任務 3 沒有明細，它的品項已轉到任務 4）
UPDATE order_detail d
JOIN (
            SELECT 1 AS order_id, NULL AS line_no, 1 AS delivery_id
  UNION ALL SELECT 2, NULL, 2
  UNION ALL SELECT 3, NULL, 4
  UNION ALL SELECT 4, NULL, 5
  UNION ALL SELECT 5, NULL, 6
  UNION ALL SELECT 6, NULL, 7
  UNION ALL SELECT 9, 1,    8
  UNION ALL SELECT 9, 3,    8
  UNION ALL SELECT 9, 2,    9
) m ON m.order_id = d.order_id AND (m.line_no IS NULL OR m.line_no = d.line_no)
SET d.delivery_id = m.delivery_id;


-- #####################################################################
-- E：評價（訂單 4 已完成但還沒評價，可用來測試評價頁）
-- #####################################################################

INSERT INTO review (review_id, order_id, store_rating, store_comment, created_at) VALUES
  (1, 1, 5, '雞腿很嫩，配菜也多',   @o1 + INTERVAL 2 HOUR),
  (2, 2, 4, '湯頭不錯但有點鹹',     @o2 + INTERVAL 1 DAY),
  (3, 3, 3, '珍奶微糖還是有點太甜', @o3 + INTERVAL 3 HOUR);

INSERT INTO delivery_review (delivery_review_id, delivery_id, driver_rating, driver_comment, created_at) VALUES
  (1, 1, 5, '很快就送到', @o1 + INTERVAL 2 HOUR),
  (2, 2, 5, NULL,         @o2 + INTERVAL 1 DAY),
  (3, 4, 4, '準時送達',   @o3 + INTERVAL 3 HOUR);
