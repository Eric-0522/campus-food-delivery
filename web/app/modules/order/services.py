
"""訂單交易規則；所有寫入由呼叫者的交易管理。"""
import re
from collections import defaultdict

METHODS = {"cash_on_delivery": "貨到付款", "credit_card": "信用卡",
           "line_pay": "LINE Pay", "mobile_payment": "行動支付"}


class OrderError(ValueError):
    pass


def normalize_items(items):
    if not isinstance(items, list) or not 1 <= len(items) <= 20:
        raise OrderError("餐點須為 1 至 20 行")
    totals, merged = defaultdict(int), defaultdict(int)
    for line in items:
        if not isinstance(line, dict):
            raise OrderError("餐點資料錯誤")
        item, qty, note = line.get("item_id"), line.get("quantity"), line.get("note")
        if type(item) is not int or not 0 < item < 10**9 or type(qty) is not int or not 1 <= qty <= 99:
            raise OrderError("餐點編號或數量不合法")
        if note is not None and not isinstance(note, str):
            raise OrderError("備註格式錯誤")
        note = re.sub(r"\s+", " ", note or "").strip()
        totals[item] += qty
        if len(note) > 200 or totals[item] > 99:
            raise OrderError("每品項最多 99 份，備註最多 200 字")
        merged[item, note] += qty
    return [dict(item_id=i, quantity=q, note=n or None) for (i, n), q in merged.items()]


def active_member(cur, member_id):
    cur.execute("SELECT status FROM member WHERE member_id=%s FOR UPDATE", (member_id,))
    if (cur.fetchone() or {}).get("status") != "active":
        raise OrderError("會員帳號無法使用訂單功能")


def quote(cur, store_id, items):
    if type(store_id) is not int or store_id <= 0:
        raise OrderError("店家不存在")
    items = normalize_items(items)
    cur.execute("""SELECT store_id,name,delivery_fee,min_order_amount,
        (is_accepting_orders AND CASE WHEN open_time < close_time
        THEN CURTIME() >= open_time AND CURTIME() < close_time
        ELSE CURTIME() >= open_time OR CURTIME() < close_time END) AS is_open
        FROM store WHERE store_id=%s AND status='active' FOR UPDATE""", (store_id,))
    store = cur.fetchone()
    if not store or not store["is_open"]:
        raise OrderError("店家目前無法接單")
    lines = []
    for line in items:
        cur.execute("""SELECT i.name,i.price FROM menu_item i
            JOIN menu_category c ON c.store_id=i.store_id AND c.category_id=i.category_id
            WHERE i.item_id=%s AND i.store_id=%s AND c.is_visible=1
            AND i.status='available' FOR UPDATE""", (line["item_id"], store_id))
        row = cur.fetchone()
        if not row:
            raise OrderError("餐點已停售或不屬於此店")
        lines.append({**line, **row})
    subtotal = sum(l["price"] * l["quantity"] for l in lines)
    if subtotal < store["min_order_amount"]:
        raise OrderError("未達店家最低消費")
    return store, lines, subtotal


def addresses(cur, member_id):
    cur.execute("""SELECT address_id,label,recipient_name,recipient_phone,delivery_note,
        CONCAT_WS(' ',city,district,street_address,building_room) AS delivery_address
        FROM member_address WHERE member_id=%s ORDER BY is_default DESC,address_id FOR UPDATE""",
        (member_id,))
    return list(cur.fetchall())


def available_coupons(cur, subtotal):
    cur.execute("""SELECT coupon_id,coupon_code,coupon_name,
        discount_amount AS face_amount, min_order_amount,
        LEAST(discount_amount,%s) AS discount_amount,
        min_order_amount<=%s AS eligible FROM coupon
        WHERE is_active=1 AND start_at<=NOW() AND NOW()<end_at
        ORDER BY min_order_amount,coupon_code""", (subtotal, subtotal))
    return list(cur.fetchall())


def simulate_payment():
    """Local payment simulator; tests can replace the result at this boundary."""
    return "success"


def coupon(cur, code, subtotal):
    if not code:
        return None, 0
    from app.modules.review.routes import check_coupon
    result = check_coupon(code, subtotal)
    if not result["ok"]:
        raise OrderError(result["message"])
    cur.execute("""SELECT coupon_id,discount_amount FROM coupon WHERE coupon_code=%s
        AND is_active=1 AND start_at<=NOW() AND NOW()<end_at
        AND min_order_amount<=%s FOR UPDATE""", (code, subtotal))
    row = cur.fetchone()
    if not row:
        raise OrderError("優惠券已失效，請重新確認")
    return row["coupon_id"], min(row["discount_amount"], subtotal)


def lock_order(cur, order_id):
    cur.execute("SELECT * FROM orders WHERE order_id=%s FOR UPDATE", (order_id,))
    return cur.fetchone()


def locked_lines(cur, order_id):
    cur.execute("SELECT * FROM order_detail WHERE order_id=%s ORDER BY line_no FOR UPDATE", (order_id,))
    return cur.fetchall()


def locked_deliveries(cur, order_id):
    cur.execute("SELECT * FROM delivery WHERE order_id=%s ORDER BY delivery_id FOR UPDATE", (order_id,))
    return cur.fetchall()


def assign_delivery_lines(cur, *, order_id, store_id, line_nos):
    """Create one pending task. The caller owns the transaction and must roll back on error."""
    if any(type(value) is not int or value <= 0 for value in (order_id, store_id)):
        raise OrderError("訂單或店家編號錯誤")
    if (not isinstance(line_nos, list) or not line_nos
            or any(type(n) is not int or not 1 <= n <= 65535 for n in line_nos)
            or len(set(line_nos)) != len(line_nos)):
        raise OrderError("請選擇不重複的明細序號")
    order = lock_order(cur, order_id)
    if not order or order["store_id"] != store_id:
        raise OrderError("找不到此店家的訂單")
    lines = {line["line_no"]: line for line in locked_lines(cur, order_id)}
    locked_deliveries(cur, order_id)
    cur.execute("SELECT status FROM store WHERE store_id=%s FOR UPDATE", (store_id,))
    if (cur.fetchone() or {}).get("status") != "active":
        raise OrderError("店家狀態異常")
    allowed = ("pending", "success") if order["payment_method"] == "cash_on_delivery" else ("success",)
    if order["status"] != "confirmed" or order["payment_status"] not in allowed:
        raise OrderError("訂單或付款狀態不允許派送")
    for number in line_nos:
        line = lines.get(number)
        if not line or line["delivery_id"] is not None or line["prepared_quantity"] != line["quantity"]:
            raise OrderError("明細不存在、已分配或尚未全部出餐")
    cur.execute("INSERT INTO delivery(order_id,driver_id,status) VALUES (%s,NULL,'pending')", (order_id,))
    delivery_id = cur.lastrowid
    for number in line_nos:
        cur.execute("""UPDATE order_detail SET delivery_id=%s
            WHERE order_id=%s AND line_no=%s AND delivery_id IS NULL
            AND prepared_quantity=quantity""", (delivery_id, order_id, number))
        if cur.rowcount != 1:
            raise OrderError("分配失敗，請重新確認明細")
    return delivery_id


def all_lines_delivered(order_id, lines, deliveries, *, delivering_id=None) -> bool:
    """Check the full locked order snapshot, optionally projecting one pickup to delivery."""
    if not lines:
        return False
    active = {}
    for task in deliveries:
        if task["order_id"] != order_id or task["status"] == "cancelled":
            continue
        active[task["delivery_id"]] = task["status"]
    assigned = set()
    for line in lines:
        task_id = line.get("delivery_id")
        if (line["order_id"] != order_id or line["quantity"] <= 0
                or line["prepared_quantity"] != line["quantity"]
                or task_id is None or task_id not in active):
            return False
        assigned.add(task_id)
    if assigned != active.keys():
        return False
    if delivering_id is not None and (type(delivering_id) is not int or active.get(delivering_id) != "picked_up"):
        return False
    return all(status == "delivered" or task_id == delivering_id
               for task_id, status in active.items())


def can_pay(order):
    return (order["status"] == "pending" and order["payment_method"] != "cash_on_delivery"
            and order["payment_status"] in ("pending", "failed"))


def can_cancel(order, lines, deliveries):
    return (order["status"] in ("pending", "confirmed")
            and order["payment_status"] != "success"
            and not (order["payment_method"] != "cash_on_delivery"
                     and order["payment_status"] == "pending" and order["transaction_no"]
                     and not order["transaction_no"].startswith("C-SIM-"))
            and bool(lines) and all(l["prepared_quantity"] == 0 and l.get("delivery_id") is None
                                    for l in lines)
            and not any(d["status"] != "cancelled" for d in deliveries))
