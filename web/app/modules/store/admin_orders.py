"""店家後台：訂單、出餐、派送與拒單 — 組員 B

  /stores/admin/orders                                    訂單列表（?tab=active|completed|cancelled&page=）
  /stores/admin/orders/<id>                               訂單內容與出餐
  /stores/admin/orders/<id>/lines/<line_no>/prepared POST 已出餐數量 +1／−1／全部出餐（action=add|remove|all）
  /stores/admin/orders/<id>/dispatch                 POST 派送勾選的餐點（line_no 可以有多個）
  /stores/admin/orders/<id>/reject                   POST 拒單

規則（與組員 C、D 的分工）：
  - 顧客送出的訂單一律視為已接單。pending、confirmed 都算「進行中」，包含還沒付款的
    （貨到付款要送達才付款）。店家不會把訂單改成 confirmed，只能拒單。
  - 已出餐數量（order_detail.prepared_quantity）只能在 0～數量之間；
    訂單已完成或已取消就不能再改；已經派送的餐點不能再減少。
  - 派送由店家決定：勾選已出齊的餐點，建立一個外送任務。一筆訂單可以分成多個任務（拆單），
    但同一行明細只屬於一個任務。建立任務與檢查由訂單模組（組員 C）的
    assign_delivery_lines 負責，這裡只處理店家身分與表單。
  - 拒單只能在每個品項的已出餐數量都是 0、而且還沒有外送任務時。
    拒單會把訂單改成 cancelled；還沒付款的，付款狀態一起改成 cancelled；
    已付款的付款狀態不動，退款交給訂單模組處理。
"""
import re

from flask import abort, current_app, flash, redirect, render_template, request, url_for

from app import db
from app.modules.order.services import OrderError, assign_delivery_lines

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
DELIVERY_STATUSES = {"pending": "等外送員接單", "accepted": "外送員已接單",
                     "picked_up": "配送中", "delivered": "已送達", "cancelled": "外送員已放棄"}


@bp.context_processor
def _order_labels():
    return {
        "ORDER_STATUSES": ORDER_STATUSES,
        "PAYMENT_METHODS": PAYMENT_METHODS,
        "PAYMENT_STATUSES": PAYMENT_STATUSES,
        "DELIVERY_STATUSES": DELIVERY_STATUSES,
    }


# ---------------------------------------------------------------------
# 外送任務
# ---------------------------------------------------------------------

def _split_ready():
    """資料庫是否已套用拆單更新（order/split_delivery.sql，增加 order_detail.delivery_id）。

    還沒套用時只能看、不能派送；套用後不用改程式就會開放。
    """
    return db.query_one("SHOW COLUMNS FROM order_detail LIKE 'delivery_id'") is not None


def _attach_deliveries(orders, split_ready):
    """替每筆訂單加上 lines（明細）與 tasks（全部外送任務，包含外送員已放棄的）。

    每行明細再加上 task（負責的外送任務，還沒派送是 None）與 done（是否已出齊）；
    訂單加上 undispatched（還沒派送的明細）與 can_dispatch（訂單和付款狀態能不能派送）。
    """
    if not orders:
        return
    order_ids = [o["order_id"] for o in orders]
    by_id = {o["order_id"]: o for o in orders}
    for order in orders:
        order["lines"], order["tasks"] = [], []

    for task in db.query(
        """
        SELECT dl.delivery_id, dl.order_id, dl.status, dr.name AS driver_name
        FROM delivery dl
        LEFT JOIN driver dr ON dr.driver_id = dl.driver_id
        WHERE dl.order_id IN %s
        ORDER BY dl.delivery_id
        """,
        (order_ids,),
    ):
        task["lines"] = []
        by_id[task["order_id"]]["tasks"].append(task)

    for line in db.query("SELECT * FROM order_detail WHERE order_id IN %s ORDER BY order_id, line_no",
                         (order_ids,)):
        order = by_id[line["order_id"]]
        if split_ready:
            line["task"] = next((t for t in order["tasks"]
                                 if t["delivery_id"] == line["delivery_id"]), None)
        else:
            # 舊資料表一筆訂單最多一個未取消的任務，整筆訂單都由它負責
            line["task"] = next((t for t in order["tasks"] if t["status"] != "cancelled"), None)
        if line["task"]:
            line["task"]["lines"].append(line)
        line["done"] = line["prepared_quantity"] == line["quantity"]
        order["lines"].append(line)

    for order in orders:
        order["undispatched"] = [l for l in order["lines"] if l["task"] is None]
        # 規則與 assign_delivery_lines 相同，這裡只決定畫面；真正派送時 C 會在交易裡再檢查一次
        order["can_dispatch"] = split_ready and order["status"] == "confirmed" and (
            order["payment_status"] == "success"
            or (order["payment_method"] == "cash_on_delivery" and order["payment_status"] == "pending"))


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
                            ORDER BY d.line_no SEPARATOR '、') AS item_summary
        FROM orders o
        JOIN order_detail d ON d.order_id = o.order_id
        WHERE o.store_id = %s AND o.status IN (%s, %s)
        GROUP BY o.order_id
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
    _attach_deliveries(orders, _split_ready())
    for o in orders:
        # 列表空間小，不列已經重新派單的舊任務；訂單內容頁才會列出全部
        o["tasks"] = [t for t in o["tasks"] if t["status"] != "cancelled" or t["lines"]]

    return render_template("store/admin/orders.html", orders=orders, counts=counts,
                           tab=tab, tabs=ORDER_TABS, page=page, pages=pages)


# ---------------------------------------------------------------------
# 訂單內容與出餐
# ---------------------------------------------------------------------

def _own_order(order_id):
    """目前店家自己的訂單；不是自己的或不存在就 404。"""
    order = db.query_one(
        """
        SELECT order_id, status, created_at, completed_at, cancelled_at,
               payment_method, payment_status, discount_amount, delivery_fee
        FROM orders
        WHERE order_id = %s AND store_id = %s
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
    split_ready = _split_ready()
    _attach_deliveries([order], split_ready)
    lines = order["lines"]
    subtotal = sum(l["unit_price"] * l["quantity"] for l in lines)
    total_quantity = sum(l["quantity"] for l in lines)
    prepared = sum(l["prepared_quantity"] for l in lines)

    is_active = order["status"] in ACTIVE_STATUSES
    reject_block = None
    if is_active:
        if prepared > 0:
            reject_block = "已經開始出餐，不能拒單。"
        elif any(t["status"] != "cancelled" for t in order["tasks"]):
            reject_block = "已經派出外送任務，不能拒單。"

    dispatch_block = None
    if not split_ready:
        dispatch_block = "資料庫還沒套用拆單更新（order/split_delivery.sql），目前不能派送。"
    elif not order["can_dispatch"]:
        dispatch_block = "顧客還沒完成付款，付款後才能派送。可以先出餐。"

    return render_template(
        "store/admin/order_detail.html", order=order, lines=lines, tasks=order["tasks"],
        undispatched=order["undispatched"], dispatch_block=dispatch_block,
        subtotal=subtotal, total=subtotal - order["discount_amount"] + order["delivery_fee"],
        total_quantity=total_quantity, prepared=prepared,
        is_active=is_active,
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
    cur.execute("SELECT delivery_id FROM delivery "
                "WHERE order_id = %s AND status <> 'cancelled' LIMIT 1 FOR SHARE", (order_id,))
    return cur.fetchone() is not None


def _is_dispatched(cur, line):
    """這行明細是否已經派送；資料庫還沒套用拆單更新時，訂單有外送任務就算整筆都派送了。"""
    if "delivery_id" in line:
        return line["delivery_id"] is not None
    return _has_delivery(cur, line["order_id"])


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
        cur.execute("SELECT * FROM order_detail "
                    "WHERE order_id = %s AND line_no = %s FOR UPDATE", (order_id, line_no))
        line = cur.fetchone()
        if line is None:
            abort(404)
        name = line["item_name_snapshot"]

        if order["status"] not in ACTIVE_STATUSES:
            flash("這筆訂單已完成或已取消，不能再修改出餐數量", "warning")
            return redirect(detail_url)
        if action == "remove" and _is_dispatched(cur, line):
            flash(f"「{name}」已經派送，已出餐數量不能再減少", "warning")
            return redirect(detail_url)

        cur.execute(sql, (order_id, line_no))
        if cur.rowcount == 0:
            flash(unchanged_message.format(name=name), "warning")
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
        flash(f"「{name}」已出餐 {prepared}／{line['quantity']} 份", "success")
    return redirect(detail_url)


# ---------------------------------------------------------------------
# 派送（拆單）
# ---------------------------------------------------------------------

@bp.route("/admin/orders/<int:order_id>/dispatch", methods=["POST"])
@store_required
def admin_order_dispatch(order_id):
    """把勾選的餐點交給一個新的外送任務；沒勾到的留著，之後可以再派送一次。"""
    _own_order(order_id)
    detail_url = url_for("store.admin_order_detail", order_id=order_id)

    values = request.form.getlist("line_no")
    if not all(re.fullmatch(r"[0-9]{1,5}", v) for v in values):
        abort(400)
    if not values:
        flash("請先勾選要派送的餐點", "warning")
        return redirect(detail_url)
    if not _split_ready():
        flash("資料庫還沒套用拆單更新，目前不能派送", "warning")
        return redirect(detail_url)

    try:
        # OrderError 要離開交易區塊才處理，讓做到一半的資料一起還原
        with db.transaction() as cur:
            delivery_id = assign_delivery_lines(
                cur, order_id=order_id, store_id=_store_id(), line_nos=[int(v) for v in values])
    except OrderError as exc:
        flash(f"沒有派送：{exc}", "warning")
    except db.DatabaseError:
        current_app.logger.exception("訂單 %s 派送失敗", order_id)
        flash("派送失敗，請重新確認後再試一次", "danger")
    else:
        flash(f"已派送 {len(values)} 項餐點，外送任務 #{delivery_id} 正在等外送員接單", "success")
    return redirect(detail_url)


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
