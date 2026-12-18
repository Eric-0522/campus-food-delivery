"""店家後台：訂單、出餐與拒單 — 組員 B

  /stores/admin/orders                                    訂單列表（?tab=active|completed|cancelled&page=）
  /stores/admin/orders/<id>                               訂單內容與出餐
  /stores/admin/orders/<id>/lines/<line_no>/prepared POST 已出餐數量 +1／−1／全部出餐（action=add|remove|all）
  /stores/admin/orders/<id>/reject                   POST 拒單

規則（與組員 C、D 的分工）：
  - 顧客送出的訂單一律視為已接單。pending、confirmed 都算「進行中」，包含還沒付款的
    （貨到付款要送達才付款）。店家不會把訂單改成 confirmed，只能拒單。
  - 已出餐數量（order_detail.prepared_quantity）只能在 0～數量之間；
    訂單已完成或已取消就不能再改；已經有外送任務（未取消）之後只能加、不能減。
  - 每次出餐數量有變動，都會呼叫訂單模組的 check_prepared(order_id)，
    由 C 判斷是否已全部出餐、要不要建立外送任務。
  - 拒單只能在每個品項的已出餐數量都是 0、而且還沒有外送任務時。
    拒單會把訂單改成 cancelled；還沒付款的，付款狀態一起改成 cancelled；
    已付款的付款狀態不動，退款交給訂單模組處理。
"""
from flask import abort, current_app, flash, redirect, render_template, request, url_for

from app import db

from . import bp
from .admin import _store_id, store_required
from .helpers import PAGE_SIZE, page_number

ACTIVE_STATUSES = ("pending", "confirmed")

# 分頁：(標題, 對應的兩個訂單狀態, 是否由舊到新排序)
ORDER_TABS = {
    "active": ("進行中", ACTIVE_STATUSES, True),
    "completed": ("已完成", ("completed", "completed"), False),
    "cancelled": ("已取消", ("cancelled", "cancelled"), False),
}
ORDER_STATUSES = {"pending": "進行中", "confirmed": "進行中",
                  "completed": "已完成", "cancelled": "已取消"}
PAYMENT_METHODS = {"cash_on_delivery": "貨到付款", "credit_card": "信用卡",
                   "line_pay": "LINE Pay", "mobile_payment": "行動支付"}
PAYMENT_STATUSES = {"pending": "未付款", "success": "已付款",
                    "failed": "付款失敗", "cancelled": "付款已取消"}
# 只會查到「未取消」的外送任務（delivery.active_order_id）；沒有任務時是 None
DELIVERY_STATUSES = {None: "尚未派單", "pending": "等外送員接單", "accepted": "外送員已接單",
                     "picked_up": "配送中", "delivered": "已送達"}


@bp.context_processor
def _order_labels():
    return {
        "ORDER_STATUSES": ORDER_STATUSES,
        "PAYMENT_METHODS": PAYMENT_METHODS,
        "PAYMENT_STATUSES": PAYMENT_STATUSES,
        "DELIVERY_STATUSES": DELIVERY_STATUSES,
    }


# ---------------------------------------------------------------------
# 訂單列表
# ---------------------------------------------------------------------

@bp.route("/admin/orders")
@store_required
def admin_orders():
    store_id = _store_id()
    tab = request.args.get("tab", "active")
    if tab not in ORDER_TABS:
        tab = "active"
    _, statuses, oldest_first = ORDER_TABS[tab]

    counts = db.query_one(
        """
        SELECT COALESCE(SUM(status IN ('pending', 'confirmed')), 0) AS active,
               COALESCE(SUM(status = 'completed'), 0)               AS completed,
               COALESCE(SUM(status = 'cancelled'), 0)               AS cancelled
        FROM orders
        WHERE store_id = %s
        """,
        (store_id,),
    )
    page, pages = page_number(counts[tab])

    # 進行中：先下單的排前面（照順序做）；已完成、已取消：最新的排前面
    orders = db.query(
        """
        SELECT o.order_id, o.status, o.created_at, o.completed_at, o.cancelled_at,
               o.payment_method, o.payment_status, o.discount_amount, o.delivery_fee,
               TIMESTAMPDIFF(MINUTE, o.created_at, NOW()) AS waited_minutes,
               SUM(d.unit_price * d.quantity)             AS item_subtotal,
               SUM(d.quantity)                            AS total_quantity,
               SUM(d.prepared_quantity)                   AS prepared_quantity,
               GROUP_CONCAT(CONCAT(d.item_name_snapshot, ' ×', d.quantity)
                            ORDER BY d.line_no SEPARATOR '、') AS item_summary,
               dl.status AS delivery_status
        FROM orders o
        JOIN order_detail d   ON d.order_id = o.order_id
        LEFT JOIN delivery dl ON dl.active_order_id = o.order_id
        WHERE o.store_id = %s AND o.status IN (%s, %s)
        GROUP BY o.order_id, dl.delivery_id
        ORDER BY CASE WHEN %s = 1 THEN o.created_at END ASC,
                 CASE WHEN %s = 1 THEN o.order_id END ASC,
                 o.created_at DESC, o.order_id DESC
        LIMIT %s OFFSET %s
        """,
        (store_id, statuses[0], statuses[1], int(oldest_first), int(oldest_first),
         PAGE_SIZE, (page - 1) * PAGE_SIZE),
    )
    for o in orders:
        o["total_amount"] = o["item_subtotal"] - o["discount_amount"] + o["delivery_fee"]

    return render_template("store/admin/orders.html", orders=orders, counts=counts,
                           tab=tab, tabs=ORDER_TABS, page=page, pages=pages)


# ---------------------------------------------------------------------
# 訂單內容與出餐
# ---------------------------------------------------------------------

def _own_order(order_id):
    """目前店家自己的訂單（含未取消的外送任務狀態）；不是自己的或不存在就 404。"""
    order = db.query_one(
        """
        SELECT o.order_id, o.status, o.created_at, o.completed_at, o.cancelled_at,
               o.payment_method, o.payment_status, o.discount_amount, o.delivery_fee,
               dl.status AS delivery_status
        FROM orders o
        LEFT JOIN delivery dl ON dl.active_order_id = o.order_id
        WHERE o.order_id = %s AND o.store_id = %s
        """,
        (order_id, _store_id()),
    )
    if order is None:
        abort(404)
    return order


@bp.route("/admin/orders/<int:order_id>")
@store_required
def admin_order_detail(order_id):
    order = _own_order(order_id)
    lines = db.query(
        """
        SELECT line_no, item_name_snapshot, unit_price, quantity, note, prepared_quantity
        FROM order_detail
        WHERE order_id = %s
        ORDER BY line_no
        """,
        (order_id,),
    )
    subtotal = sum(l["unit_price"] * l["quantity"] for l in lines)
    total_quantity = sum(l["quantity"] for l in lines)
    prepared = sum(l["prepared_quantity"] for l in lines)

    is_active = order["status"] in ACTIVE_STATUSES
    has_delivery = order["delivery_status"] is not None
    reject_block = None
    if is_active:
        if prepared > 0:
            reject_block = "已經開始出餐，不能拒單。"
        elif has_delivery:
            reject_block = "已經派出外送任務，不能拒單。"

    return render_template(
        "store/admin/order_detail.html", order=order, lines=lines,
        subtotal=subtotal, total=subtotal - order["discount_amount"] + order["delivery_fee"],
        total_quantity=total_quantity, prepared=prepared,
        is_active=is_active, can_decrease=is_active and not has_delivery,
        can_reject=is_active and reject_block is None, reject_block=reject_block,
    )


def _lock_order(cur, order_id):
    """交易中鎖住這筆訂單，避免出餐、拒單、顧客取消同時發生；不是自己的就 404。"""
    cur.execute("SELECT status, payment_status FROM orders "
                "WHERE order_id = %s AND store_id = %s FOR UPDATE",
                (order_id, _store_id()))
    order = cur.fetchone()
    if order is None:
        abort(404)
    return order


def _has_delivery(cur, order_id):
    """有沒有未取消的外送任務。FOR SHARE 會擋住交易進行中別人新增任務。"""
    cur.execute("SELECT delivery_id FROM delivery WHERE active_order_id = %s FOR SHARE",
                (order_id,))
    return cur.fetchone() is not None


PREPARED_UPDATES = {
    # 動作: (UPDATE 語法, 做不到時的訊息)；WHERE 再檢查一次上下限，確保不會超出範圍
    "add": ("UPDATE order_detail SET prepared_quantity = prepared_quantity + 1 "
            "WHERE order_id = %s AND line_no = %s AND prepared_quantity < quantity",
            "「{name}」已經全部出餐"),
    "remove": ("UPDATE order_detail SET prepared_quantity = prepared_quantity - 1 "
               "WHERE order_id = %s AND line_no = %s AND prepared_quantity > 0",
               "「{name}」的已出餐數量已經是 0"),
    "all": ("UPDATE order_detail SET prepared_quantity = quantity "
            "WHERE order_id = %s AND line_no = %s AND prepared_quantity < quantity",
            "「{name}」已經全部出餐"),
}


@bp.route("/admin/orders/<int:order_id>/lines/<int:line_no>/prepared", methods=["POST"])
@store_required
def admin_order_prepared(order_id, line_no):
    action = request.form.get("action", "")
    if action not in PREPARED_UPDATES:
        abort(400)
    sql, unchanged_message = PREPARED_UPDATES[action]
    detail_url = url_for("store.admin_order_detail", order_id=order_id)

    with db.transaction() as cur:
        order = _lock_order(cur, order_id)
        cur.execute("SELECT item_name_snapshot AS name, quantity FROM order_detail "
                    "WHERE order_id = %s AND line_no = %s FOR UPDATE", (order_id, line_no))
        line = cur.fetchone()
        if line is None:
            abort(404)

        if order["status"] not in ACTIVE_STATUSES:
            flash("這筆訂單已完成或已取消，不能再修改出餐數量", "warning")
            return redirect(detail_url)
        if action == "remove" and _has_delivery(cur, order_id):
            flash("已經派出外送任務，已出餐數量不能再減少", "warning")
            return redirect(detail_url)

        cur.execute(sql, (order_id, line_no))
        if cur.rowcount == 0:
            flash(unchanged_message.format(name=line["name"]), "warning")
            return redirect(detail_url)

        cur.execute("SELECT prepared_quantity FROM order_detail "
                    "WHERE order_id = %s AND line_no = %s", (order_id, line_no))
        prepared = cur.fetchone()["prepared_quantity"]
        cur.execute("SELECT SUM(prepared_quantity < quantity) AS remaining "
                    "FROM order_detail WHERE order_id = %s", (order_id,))
        all_done = cur.fetchone()["remaining"] == 0

    if all_done:
        flash("這筆訂單的餐點已全部出餐", "success")
    else:
        flash(f"「{line['name']}」已出餐 {prepared}／{line['quantity']} 份", "success")
    _notify_prepared(order_id)
    return redirect(detail_url)


def _notify_prepared(order_id):
    """出餐數量變動後通知訂單模組（組員 C），由 C 判斷是否全部出餐、要不要建立外送任務。

    約定：order 模組的 routes.py 提供 check_prepared(order_id)，沒有回傳值；
    每次出餐數量有變動就會呼叫一次，所以要能重複呼叫（已經有外送任務就不要再建立）。
    C 還沒寫好時直接略過，出餐功能照常可以用。
    """
    try:
        from app.modules.order.routes import check_prepared
    except ImportError:
        current_app.logger.info("order.routes 尚未提供 check_prepared，略過出餐通知")
        return
    try:
        check_prepared(order_id)
    except Exception:
        # 出餐數量已經存好，通知失敗不影響店家；留下紀錄給 C 查
        current_app.logger.exception("check_prepared(%s) 發生錯誤", order_id)
        flash("出餐數量已更新，但通知外送派單時發生錯誤，請聯絡平台", "warning")


# ---------------------------------------------------------------------
# 拒單
# ---------------------------------------------------------------------

@bp.route("/admin/orders/<int:order_id>/reject", methods=["POST"])
@store_required
def admin_order_reject(order_id):
    detail_url = url_for("store.admin_order_detail", order_id=order_id)

    with db.transaction() as cur:
        order = _lock_order(cur, order_id)
        if order["status"] not in ACTIVE_STATUSES:
            flash("這筆訂單已完成或已取消，不能拒單", "warning")
            return redirect(detail_url)

        cur.execute("SELECT COALESCE(SUM(prepared_quantity), 0) AS prepared "
                    "FROM order_detail WHERE order_id = %s FOR UPDATE", (order_id,))
        if cur.fetchone()["prepared"] > 0:
            flash("已經開始出餐，不能拒單", "warning")
            return redirect(detail_url)
        if _has_delivery(cur, order_id):
            flash("已經派出外送任務，不能拒單", "warning")
            return redirect(detail_url)

        if order["payment_status"] == "pending":
            # 付款狀態不是 pending 時一定要有 finished_at（chk_orders_payment_finished）
            cur.execute(
                "UPDATE orders SET status = 'cancelled', cancelled_at = NOW(), "
                "payment_status = 'cancelled', finished_at = NOW() WHERE order_id = %s",
                (order_id,),
            )
        else:
            cur.execute("UPDATE orders SET status = 'cancelled', cancelled_at = NOW() "
                        "WHERE order_id = %s", (order_id,))

    message = f"已拒絕訂單 #{order_id}"
    if order["payment_status"] == "success":
        message += "。顧客已付款，退款由平台處理"
    flash(message, "success")
    return redirect(url_for("store.admin_orders"))
