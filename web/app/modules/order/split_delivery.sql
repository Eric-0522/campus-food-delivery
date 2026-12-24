-- Apply once to the existing schema, before enabling split delivery.
-- Team review required: D owns the delivery indexes.
ALTER TABLE delivery
    ADD UNIQUE KEY uk_delivery_order_task (order_id, delivery_id),
    DROP INDEX uk_one_active_delivery_per_order;

ALTER TABLE order_detail
    ADD COLUMN delivery_id INT UNSIGNED NULL DEFAULT NULL,
    ADD CONSTRAINT fk_detail_delivery
        FOREIGN KEY (order_id, delivery_id) REFERENCES delivery(order_id, delivery_id)
        ON DELETE RESTRICT ON UPDATE RESTRICT,
    ADD CONSTRAINT chk_detail_assigned_prepared
        CHECK (delivery_id IS NULL OR prepared_quantity = quantity);

-- Only backfill legacy orders with exactly one non-cancelled task.
UPDATE order_detail AS line
JOIN (SELECT order_id, MIN(delivery_id) AS delivery_id
      FROM delivery WHERE status <> 'cancelled'
      GROUP BY order_id HAVING COUNT(*) = 1) AS task
    ON task.order_id = line.order_id
SET line.delivery_id = task.delivery_id
WHERE line.delivery_id IS NULL AND line.prepared_quantity = line.quantity;

DELIMITER $$
CREATE TRIGGER trg_detail_assigned_no_delete
BEFORE DELETE ON order_detail FOR EACH ROW
BEGIN
    IF OLD.delivery_id IS NOT NULL THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = '已分配的明細不可刪除';
    END IF;
END$$
DELIMITER ;
