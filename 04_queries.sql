-- =====================================================================
-- 校園美食外送平台 — 跨模組查詢範例
-- 不會自動執行；可在 phpMyAdmin 的「SQL」分頁貼上執行，或在程式中參考
-- 程式中請把固定的編號換成 %s，使用參數化查詢
-- =====================================================================

-- Docker 自動執行初始化檔案時，用戶端預設不是 UTF-8，必須明確指定，否則中文會變亂碼
SET NAMES utf8mb4;

USE campus_food_delivery;
SET time_zone = '+08:00';

-- Q1. 店家列表頁【B + E】營業中的排前面，再依評分排序
SELECT store_id, name, store_type, is_on_campus, is_open_now,
       avg_rating, review_count, min_order_amount, delivery_fee, prep_minutes
FROM v_store_list
ORDER BY is_open_now DESC, avg_rating IS NULL, avg_rating DESC, name;

-- Q2. 菜單頁【B】以店家 3 為例；sold_out 的品項顯示但不能點
SELECT category_name, item_id, item_name, price, item_status
FROM v_menu
WHERE store_id = 3
ORDER BY category_sort, item_sort;

-- Q3. 會員的訂單紀錄頁【A + B + C + D + E】以會員 1 為例
--     一筆訂單可以拆成多個外送任務同時配送，所以統計全部任務（不含已取消）
SELECT o.order_id, o.created_at, s.name AS store_name,
       v.total_amount, o.status AS order_status, o.payment_status,
       (SELECT COUNT(*) FROM delivery dl
         WHERE dl.order_id = o.order_id AND dl.status <> 'cancelled')   AS task_count,
       (SELECT COUNT(*) FROM delivery dl
         WHERE dl.order_id = o.order_id AND dl.status = 'delivered')    AS delivered_task_count,
       (SELECT COUNT(*) FROM order_detail d
         WHERE d.order_id = o.order_id AND d.delivery_id IS NULL)       AS unassigned_lines,
       (r.review_id IS NOT NULL) AS has_store_review
FROM orders o
JOIN v_order_summary v ON v.order_id = o.order_id
JOIN store s           ON s.store_id = o.store_id
LEFT JOIN review r     ON r.order_id = o.order_id
WHERE o.member_id = 1
ORDER BY o.created_at DESC;

-- Q4. 外送員的待接單列表【B + C + D】
--     取餐地點來自店家，送達地點來自訂單快照；只列出這個任務要送的品項
--     貨到付款由「最後一個送達的任務」收整筆訂單的現金：
--     沒有尚未分配的品項、也沒有其他進行中的任務時，這個任務才要收現金
SELECT dl.delivery_id, o.order_id,
       s.name AS store_name,
       CONCAT_WS(' ', s.city, s.district, s.street_address) AS pickup_address,
       o.delivery_address, o.delivery_note,
       (SELECT GROUP_CONCAT(CONCAT(d.item_name_snapshot, ' ×', d.quantity)
                            ORDER BY d.line_no SEPARATOR '、')
          FROM order_detail d
         WHERE d.order_id = dl.order_id AND d.delivery_id = dl.delivery_id) AS items,
       (SELECT COUNT(*) FROM delivery x
         WHERE x.order_id = o.order_id AND x.status <> 'cancelled')  AS task_count,
       CASE WHEN o.payment_method = 'cash_on_delivery' AND o.payment_status = 'pending'
             AND NOT EXISTS (SELECT 1 FROM order_detail u
                             WHERE u.order_id = o.order_id AND u.delivery_id IS NULL)
             AND NOT EXISTS (SELECT 1 FROM delivery x
                             WHERE x.order_id = o.order_id AND x.delivery_id <> dl.delivery_id
                               AND x.status IN ('pending', 'accepted', 'picked_up'))
            THEN v.total_amount ELSE 0 END AS cash_to_collect,
       TIMESTAMPDIFF(MINUTE, dl.created_at, NOW()) AS waiting_minutes
FROM delivery dl
JOIN orders o          ON o.order_id = dl.order_id
JOIN store s           ON s.store_id = o.store_id
JOIN v_order_summary v ON v.order_id = o.order_id
WHERE dl.status = 'pending'
ORDER BY dl.created_at;

-- Q5. 外送員績效【D + E】完成件數、取消件數、平均配送時間、平均評分
SELECT dr.driver_id, dr.name, dr.status,
       COUNT(CASE WHEN dl.status = 'delivered' THEN 1 END)               AS delivered_count,
       COUNT(CASE WHEN dl.status = 'cancelled' THEN 1 END)               AS cancelled_count,
       COUNT(CASE WHEN dl.status IN ('accepted','picked_up') THEN 1 END) AS active_count,
       ROUND(AVG(CASE WHEN dl.status = 'delivered'
                      THEN TIMESTAMPDIFF(MINUTE, dl.accepted_at, dl.delivered_at) END), 1)
                                                                           AS avg_delivery_minutes,
       ROUND(AVG(dvr.driver_rating), 1)                                    AS avg_rating,
       COUNT(dvr.delivery_review_id)                                       AS review_count
FROM driver dr
LEFT JOIN delivery dl         ON dl.driver_id   = dr.driver_id
LEFT JOIN delivery_review dvr ON dvr.delivery_id = dl.delivery_id
GROUP BY dr.driver_id, dr.name, dr.status
ORDER BY delivered_count DESC, avg_rating DESC;

-- Q6. 各店營收【B + C】只計已完成訂單；營收以餐點小計計算
SELECT s.store_id, s.name,
       COUNT(v.order_id)                 AS completed_orders,
       COALESCE(SUM(v.item_subtotal), 0) AS revenue
FROM store s
LEFT JOIN v_order_summary v
       ON v.store_id = s.store_id AND v.status = 'completed'
GROUP BY s.store_id, s.name
ORDER BY revenue DESC;

-- Q7. 每家店的熱銷前 3 名品項【B + C】視窗函式 ROW_NUMBER()
SELECT store_name, ranking, item_name, total_quantity
FROM (
  SELECT s.name AS store_name,
         i.name AS item_name,
         SUM(d.quantity) AS total_quantity,
         ROW_NUMBER() OVER (PARTITION BY s.store_id ORDER BY SUM(d.quantity) DESC, i.item_id)
           AS ranking
  FROM order_detail d
  JOIN orders o        ON o.order_id    = d.order_id AND o.status = 'completed'
  JOIN menu_item i     ON i.item_id     = d.item_id
  JOIN menu_category c ON c.category_id = i.category_id
  JOIN store s         ON s.store_id    = c.store_id
  GROUP BY s.store_id, s.name, i.item_id, i.name
) ranked
WHERE ranking <= 3
ORDER BY store_name, ranking;

-- Q8. 優惠券使用統計【C + E】只計已完成訂單；沒人用過的券也要列出
SELECT c.coupon_code, c.coupon_name,
       (c.is_active AND NOW() >= c.start_at AND NOW() < c.end_at) AS is_valid_now,
       COUNT(o.order_id)                   AS used_count,
       COALESCE(SUM(o.discount_amount), 0) AS total_discount
FROM coupon c
LEFT JOIN orders o
       ON o.coupon_id = c.coupon_id AND o.status = 'completed'
GROUP BY c.coupon_id, c.coupon_code, c.coupon_name, c.is_active, c.start_at, c.end_at
ORDER BY used_count DESC, c.coupon_code;

-- Q9. 評價頁：會員已完成、但還沒評價的項目【A + C + D + E】以會員 1 為例
--     店家評價看訂單；外送評價看「送達的那個外送任務」
SELECT o.order_id, s.name AS store_name, dr.name AS driver_name, dl.delivery_id,
       (r.review_id IS NULL)            AS need_store_review,
       (dvr.delivery_review_id IS NULL) AS need_driver_review
FROM orders o
JOIN store s                  ON s.store_id   = o.store_id
JOIN delivery dl              ON dl.order_id  = o.order_id AND dl.status = 'delivered'
JOIN driver dr                ON dr.driver_id = dl.driver_id
LEFT JOIN review r            ON r.order_id   = o.order_id
LEFT JOIN delivery_review dvr ON dvr.delivery_id = dl.delivery_id
WHERE o.member_id = 1
  AND o.status = 'completed'
  AND (r.review_id IS NULL OR dvr.delivery_review_id IS NULL);

-- Q10. 最近 30 天沒有下單的正常會員【A + C】已取消的訂單不算
SELECT m.member_id, m.name, MAX(o.created_at) AS last_order_at
FROM member m
LEFT JOIN orders o
       ON o.member_id = m.member_id AND o.status <> 'cancelled'
WHERE m.status = 'active'
GROUP BY m.member_id, m.name
HAVING last_order_at IS NULL OR last_order_at < NOW() - INTERVAL 30 DAY
ORDER BY m.member_id;

-- Q11. 會員累計消費排行【A + C】只計已完成訂單
SELECT m.member_id, m.name,
       COUNT(v.order_id)                AS completed_orders,
       COALESCE(SUM(v.total_amount), 0) AS total_spent
FROM member m
LEFT JOIN v_order_summary v
       ON v.member_id = m.member_id AND v.status = 'completed'
GROUP BY m.member_id, m.name
HAVING completed_orders > 0
ORDER BY total_spent DESC
LIMIT 10;

-- Q12. 資料一致性檢查【C + D】已完成的訂單：每一行明細都要分配給「已送達」的任務，
--      而且沒有還在進行中的任務。正常情況下沒有任何結果；有結果代表資料出錯
SELECT o.order_id, o.status
FROM orders o
WHERE o.status = 'completed'
  AND (EXISTS (SELECT 1 FROM order_detail d
               LEFT JOIN delivery dl ON dl.delivery_id = d.delivery_id
               WHERE d.order_id = o.order_id
                 AND (dl.delivery_id IS NULL OR dl.status <> 'delivered'))
    OR EXISTS (SELECT 1 FROM delivery dl
               WHERE dl.order_id = o.order_id
                 AND dl.status IN ('pending', 'accepted', 'picked_up')));

-- Q13. 拆單配送明細【C + D】每筆訂單由哪幾位外送員送了哪些品項，以訂單 9 為例
--      已取消的任務沒有品項（品項已轉到重新派單的任務），所以不會出現
SELECT d.order_id, dl.delivery_id, dl.status AS delivery_status,
       COALESCE(dr.name, '（等待接單）') AS driver_name,
       GROUP_CONCAT(CONCAT(d.item_name_snapshot, ' ×', d.quantity)
                    ORDER BY d.line_no SEPARATOR '、') AS items
FROM order_detail d
JOIN delivery dl    ON dl.order_id = d.order_id AND dl.delivery_id = d.delivery_id
LEFT JOIN driver dr ON dr.driver_id   = dl.driver_id
WHERE d.order_id = 9
GROUP BY d.order_id, dl.delivery_id, dl.status, dr.name
ORDER BY dl.delivery_id;
