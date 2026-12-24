
"""訂單模組的網址與處理邏輯 — 組員 C。"""
import hashlib
import hmac
import json
import secrets
from functools import wraps

from flask import abort, current_app, flash, redirect, render_template, request, session, url_for
from itsdangerous import URLSafeTimedSerializer, BadData

from app import auth, db
from . import bp
from . import services as svc

ORDER_LABELS = dict(pending="待付款", confirmed="進行中", completed="已完成", cancelled="已取消")
PAYMENT_LABELS = dict(pending="未付款", success="已付款", failed="付款失敗", cancelled="付款已取消")
DELIVERY_LABELS = dict(pending="等待外送員接單", accepted="已接單", picked_up="配送中", delivered="已送達")


def csrf():
    if "order_csrf_token" not in session:
        session["order_csrf_token"] = secrets.token_hex(32)
    return session["order_csrf_token"]


def page(template, **values):
    return render_template("order/" + template + ".html", csrf=csrf(),
                           methods=svc.METHODS, order_labels=ORDER_LABELS,
                           payment_labels=PAYMENT_LABELS, delivery_labels=DELIVERY_LABELS, **values)


@bp.before_request
def verify_csrf():
    if request.method == "POST":
        expected = session.get("order_csrf_token")
        if not expected or not secrets.compare_digest(expected.encode(), request.form.get("csrf_token", "").encode()):
            abort(400, "表單已過期")


def member_required(view):
    @auth.member_required
    @wraps(view)
    def wrapped(*args, **kwargs):
        member = db.query_one("SELECT status FROM member WHERE member_id=%s", (auth.current_user()["id"],))
        if not member or member["status"] != "active":
            abort(403)
        return view(*args, **kwargs)
    return wrapped


def signer():
    return URLSafeTimedSerializer(current_app.secret_key, salt="order-checkout-v1")


def digest(value):
    return hmac.new(current_app.secret_key.encode() if isinstance(current_app.secret_key, str)
                    else current_app.secret_key,
                    json.dumps(value, sort_keys=True, ensure_ascii=False).encode(), hashlib.sha256).hexdigest()


def menu_url(store_id):
    if type(store_id) is int and store_id > 0 and db.query_one(
            "SELECT store_id FROM v_store_list WHERE store_id=%s", (store_id,)):
        return url_for("store.store_menu", store_id=store_id)
    return url_for("store.store_list")


def show_checkout(draft, store, lines, subtotal, addresses, coupons, selected=None,
                  code="", method="cash_on_delivery"):
    # Sign the displayed quote and each selectable address/coupon. Address contents
    # stay on the server and in the HTML, never in the signed form payload.
    draft = {**draft, "quote": digest([store, lines]),
             "addresses": {str(a["address_id"]): digest(a) for a in addresses},
             "coupons": {c["coupon_code"]: [c["coupon_id"], c["discount_amount"]]
                         for c in coupons if c["eligible"]}}
    if code not in draft["coupons"]:
        code = ""
    discount = draft["coupons"][code][1] if code else 0
    return page("checkout", draft=signer().dumps(draft), store=store, lines=lines,
                subtotal=subtotal, addresses=addresses, selected=selected, code=code,
                method=method, discount=discount, coupons=coupons)


def begin_order(store_id, items):
    user = auth.current_user()
    if not user or user["role"] != "member":
        flash("請先登入會員", "warning")
        return redirect(url_for("member.login", next=menu_url(store_id)))
    try:
        with db.transaction() as cur:
            svc.active_member(cur, user["id"])
            store, lines, subtotal = svc.quote(cur, store_id, items)
            addresses = svc.addresses(cur, user["id"])
            coupons = svc.available_coupons(cur, subtotal)
        if not addresses:
            flash("請先新增地址，再回原店家菜單結帳", "warning")
            return redirect(url_for("member.address_new"))
        draft = dict(member=user["id"], store=store_id, items=svc.normalize_items(items),
                     nonce=secrets.token_hex(16))
        session["order_draft"] = draft["nonce"]
        return show_checkout(draft, store, lines, subtotal, addresses, coupons)
    except svc.OrderError as exc:
        flash(str(exc), "warning")
    except db.DatabaseError:
        current_app.logger.exception("開始結帳失敗")
        flash("暫時無法結帳，請再試一次", "danger")
    return redirect(menu_url(store_id))


@bp.post("/checkout")
@member_required
def checkout():
    member_id = auth.current_user()["id"]
    try:
        draft = signer().loads(request.form.get("draft", ""), max_age=1800)
        if draft["member"] != member_id or draft["nonce"] != session.get("order_draft"):
            raise BadData("draft")
    except (BadData, KeyError, TypeError):
        flash("結帳已過期，請重新選餐", "warning")
        return redirect(url_for("store.store_list"))
    code = request.form.get("coupon_code", "").strip()
    method = request.form.get("payment_method")
    selected = request.form.get("address_id", type=int)
    try:
        with db.transaction() as cur:
            svc.active_member(cur, member_id)
            store, lines, subtotal = svc.quote(cur, draft["store"], draft["items"])
            addresses = svc.addresses(cur, member_id)
            address = next((a for a in addresses if a["address_id"] == selected), None)
            if not address or method not in svc.METHODS:
                raise svc.OrderError("請選擇本人的地址及付款方式")
            if request.form.get("action") != "confirm":
                raise svc.OrderError("請重新確認訂單")
            coupon_id, discount = svc.coupon(cur, code, subtotal)
            total = subtotal - discount + store["delivery_fee"]
            if total == 0:
                raise svc.OrderError("零元訂單付款規則尚待確認")
            expected_coupon = draft.get("coupons", {}).get(code) if code else [None, 0]
            if (draft.get("quote") != digest([store, lines])
                    or draft.get("addresses", {}).get(str(selected)) != digest(address)
                    or expected_coupon != [coupon_id, discount]):
                flash("結帳資料已變更，請重新確認", "warning")
                coupons = svc.available_coupons(cur, subtotal)
                return show_checkout(draft, store, lines, subtotal, addresses, coupons,
                                     selected, code, method)
            status = "confirmed" if method == "cash_on_delivery" else "pending"
            cur.execute("""INSERT INTO orders(member_id,store_id,coupon_id,status,
                recipient_name,recipient_phone,delivery_address,delivery_note,delivery_fee,
                discount_amount,payment_method) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                (member_id, draft["store"], coupon_id, status, address["recipient_name"],
                 address["recipient_phone"], address["delivery_address"], address["delivery_note"],
                 store["delivery_fee"], discount, method))
            order_id = cur.lastrowid
            for number, line in enumerate(lines, 1):
                cur.execute("""INSERT INTO order_detail(order_id,line_no,item_id,item_name_snapshot,
                    unit_price,quantity,note) VALUES (%s,%s,%s,%s,%s,%s,%s)""",
                    (order_id, number, line["item_id"], line["name"], line["price"], line["quantity"], line["note"]))
        session.pop("order_draft", None)
        return redirect(url_for("order.detail" if status == "confirmed" else "order.payment", order_id=order_id))
    except svc.OrderError as exc:
        flash(str(exc), "warning")
        return begin_order(draft["store"], draft["items"])
    except db.DatabaseError:
        current_app.logger.exception("建立訂單失敗")
        flash("建立訂單失敗，請重新確認", "danger")
        return redirect(menu_url(draft["store"]))


def check_prepared(order_id):
    """Legacy B notification. Dispatch requires an explicit selection by the store."""
    return None


SUMMARY = """SELECT o.*,s.name AS store_name,v.item_subtotal,v.total_amount,r.review_id
    FROM orders o JOIN store s ON s.store_id=o.store_id
    LEFT JOIN v_order_summary v ON v.order_id=o.order_id
    LEFT JOIN review r ON r.order_id=o.order_id
    WHERE o.member_id=%s"""


def own_order(order_id):
    order = db.query_one(SUMMARY + " AND o.order_id=%s", (auth.current_user()["id"], order_id))
    if not order:
        abort(404)
    return order


def associate_legacy_lines(lines, tasks):
    """Read-only compatibility for the original schema, before the team applies the patch."""
    if not lines or "delivery_id" in lines[0]:
        return
    current = [task for task in tasks if task["status"] != "cancelled"]
    if len(current) == 1:
        for line in lines:
            line["delivery_id"] = current[0]["delivery_id"]


def delivery_progress(order, lines, tasks):
    associate_legacy_lines(lines, tasks)
    if svc.all_lines_delivered(order["order_id"], lines, tasks):
        return "全部送達"
    delivered = {t["delivery_id"] for t in tasks if t["status"] == "delivered"}
    if any(line.get("delivery_id") in delivered for line in lines):
        return "部分送達"
    if any(t["status"] == "picked_up" for t in tasks):
        return "配送中"
    if any(t["status"] in ("accepted", "pending") for t in tasks):
        return "等待配送"
    return "未分配"


@bp.get("/")
@member_required
def index():
    member_id = auth.current_user()["id"]
    orders = db.query(SUMMARY + " ORDER BY o.created_at DESC,o.order_id DESC", (member_id,))
    by_id = {o["order_id"]: o for o in orders}
    for order in orders:
        order["lines"], order["tasks"] = [], []
    for line in db.query("""SELECT d.* FROM order_detail d JOIN orders o ON o.order_id=d.order_id
                            WHERE o.member_id=%s""", (member_id,)):
        by_id[line["order_id"]]["lines"].append(line)
    for task in db.query("""SELECT d.order_id,d.delivery_id,d.status FROM delivery d
                            JOIN orders o ON o.order_id=d.order_id WHERE o.member_id=%s""", (member_id,)):
        by_id[task["order_id"]]["tasks"].append(task)
    for order in orders:
        order["progress"] = delivery_progress(order, order["lines"], order["tasks"])
    return page("index", orders=orders)


@bp.get("/<int:order_id>")
@member_required
def detail(order_id):
    order = own_order(order_id)
    lines = db.query("SELECT * FROM order_detail WHERE order_id=%s ORDER BY line_no", (order_id,))
    tasks = db.query("""SELECT d.delivery_id,d.order_id,d.status,dr.name AS driver_name,
                        r.delivery_review_id FROM delivery d
                        LEFT JOIN driver dr ON dr.driver_id=d.driver_id
                        LEFT JOIN delivery_review r ON r.delivery_id=d.delivery_id
                        WHERE d.order_id=%s ORDER BY d.delivery_id""", (order_id,))
    associate_legacy_lines(lines, tasks)
    groups = {t["delivery_id"]: [] for t in tasks}
    unassigned = []
    for line in lines:
        groups.get(line.get("delivery_id"), unassigned).append(line)
    return page("detail", order=order, lines=lines, tasks=tasks, groups=groups,
                unassigned=unassigned, can_pay=svc.can_pay(order),
                can_cancel=svc.can_cancel(order, lines, tasks))


def owned_locked(cur, order_id):
    member_id = auth.current_user()["id"]
    order = svc.lock_order(cur, order_id)
    if not order or order["member_id"] != member_id:
        abort(404)
    svc.active_member(cur, member_id)
    return order


@bp.route("/<int:order_id>/payment", methods=["GET", "POST"])
@member_required
def payment(order_id):
    if request.method == "GET":
        order = own_order(order_id)
        if not svc.can_pay(order):
            return redirect(url_for("order.detail", order_id=order_id))
        return page("payment", order=order)
    try:
        with db.transaction() as cur:
            order = owned_locked(cur, order_id)
            action = request.form.get("action")
            if not svc.can_pay(order) or request.form.get("attempt", "") != (order["transaction_no"] or ""):
                raise svc.OrderError("付款狀態已變更")
            if action == "pay" and order["payment_status"] in ("pending", "failed"):
                if order["transaction_no"] and not order["transaction_no"].startswith("C-SIM-"):
                    if order["payment_status"] == "pending":
                        raise svc.OrderError("既有交易尚待確認")
                lines = svc.locked_lines(cur, order_id)
                if not lines or sum(l["unit_price"]*l["quantity"] for l in lines) - order["discount_amount"] + order["delivery_fee"] <= 0:
                    raise svc.OrderError("訂單金額需確認")
                transaction = "C-SIM-" + secrets.token_hex(16)
                if order["payment_status"] == "failed":
                    cur.execute("""UPDATE orders SET payment_status='pending',finished_at=NULL,
                        transaction_no=%s WHERE order_id=%s""", (transaction, order_id))
                result = svc.simulate_payment()
                if result not in ("success", "failed"):
                    raise svc.OrderError("付款操作失敗，請稍後再試")
                cur.execute("""UPDATE orders SET payment_status=%s,status=%s,transaction_no=%s,
                    finished_at=NOW() WHERE order_id=%s""",
                    (result, "confirmed" if result == "success" else "pending", transaction, order_id))
            else:
                raise svc.OrderError("付款操作不合法")
        return redirect(url_for("order.detail" if result == "success" else "order.payment", order_id=order_id))
    except svc.OrderError as exc:
        flash(str(exc), "warning")
    except db.DatabaseError:
        current_app.logger.exception("付款失敗")
        flash("付款操作失敗，請重新確認狀態", "danger")
    return redirect(url_for("order.detail", order_id=order_id))


@bp.post("/<int:order_id>/cancel")
@member_required
def cancel(order_id):
    try:
        with db.transaction() as cur:
            order = owned_locked(cur, order_id)
            lines = svc.locked_lines(cur, order_id)
            deliveries = svc.locked_deliveries(cur, order_id)
            if not svc.can_cancel(order, lines, deliveries):
                raise svc.OrderError("目前訂單不可取消，若已有派送任務請聯絡平台")
            cur.execute("""UPDATE orders SET status='cancelled',payment_status='cancelled',
                cancelled_at=NOW(),finished_at=NOW() WHERE order_id=%s""", (order_id,))
        flash("訂單已取消", "success")
    except svc.OrderError as exc:
        flash(str(exc), "warning")
    except db.DatabaseError:
        current_app.logger.exception("取消訂單失敗")
        flash("取消失敗，請重新確認", "danger")
    return redirect(url_for("order.detail", order_id=order_id))
