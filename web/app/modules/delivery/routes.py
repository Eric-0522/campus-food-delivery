"""外送模組的網址與處理邏輯 — 組員 D

外送員用「手機＋密碼」登入（driver.phone、driver.password_hash），登出用全站共用的 /logout。
所有頁面都只查得到、改得到「目前登入的外送員自己的任務」，改網址也動不到別人的資料。

  /delivery/register                       外送員註冊
  /delivery/login                          外送員登入
  /delivery/                               工作台：上線狀態、我的任務、待接單列表
  /delivery/status                    POST 上線／離線
  /delivery/tasks/<id>                     任務內容（只限自己接過的任務）
  /delivery/tasks/<id>/accept         POST 接單（呼叫 sp_accept_delivery）
  /delivery/tasks/<id>/pickup         POST 取餐：已接單 → 配送中
  /delivery/tasks/<id>/deliver        POST 送達：配送中 → 已送達；整筆訂單的任務都送達時，訂單改成已完成
  /delivery/tasks/<id>/cancel         POST 放棄任務：還沒取餐才能放棄，系統自動重新派單並把品項轉過去；
                                           放棄過的訂單，自己不能再接
  /delivery/history                        外送紀錄與績效
  /delivery/profile                        修改個人資料（姓名、交通工具、車牌）
  /delivery/password                       修改密碼

外送員按右上角共用的「登出」（/logout）時：手上還有任務就不能登出；
沒有任務才登出，並自動改成離線（見 _offline_on_logout）。

外送任務的狀態：
  pending 待接單 → accepted 已接單 → picked_up 配送中 → delivered 已送達
                     ↘ cancelled 已取消（外送員放棄；同一筆訂單會另外建立一筆新的 pending 任務）

拆單配送：店家把一筆訂單的品項分給多個外送任務（order_detail.delivery_id），
由不同外送員同時配送。每位外送員只看得到、只負責自己任務的品項。
  - 送達：整筆訂單的每一行明細都分配給任務、而且所有未取消的任務都已送達，訂單才改成 completed。
  - 貨到付款：由「最後一個送達的任務」收整筆訂單的現金，其他任務送達時不用收錢。
  - 放棄：舊任務改成 cancelled 留作紀錄，建立新的 pending 任務，並把舊任務的品項全部轉過去。

與其他模組的分工（詳見 modules/order/INTEGRATION.md）：
  - 外送任務由店家（B）拆單派送時建立（呼叫訂單模組 C 的 assign_delivery_lines），這裡只建立「重新派單」的任務。
  - 判斷整筆訂單是否全部送達，使用訂單模組的 all_lines_delivered。
  - 取餐、送達、放棄都依 orders → order_detail → delivery 的順序上鎖，與訂單模組相同，避免死結。
"""
import re
import secrets
from datetime import datetime, timedelta, timezone
from functools import wraps
from urllib.parse import quote_plus

from flask import abort, flash, g, redirect, render_template, request, session, url_for

from app import auth, db
from app.modules.order import services as order_svc

from . import bp

PHONE_RE = re.compile(r"^09[0-9]{8}$")                 # 與 driver 表的 chk_driver_phone 相同
CAR_NUMBER_RE = re.compile(r"^[A-Z0-9]+(-[A-Z0-9]+)?$")  # 例如 ABC-1234、123-ABC
PASSWORD_MIN, PASSWORD_MAX_BYTES = 8, 72               # bcrypt 最多只處理 72 個位元組
REASON_MAX = 255                                       # 與 delivery.cancel_reason 相同

# 同時進行中的任務上限。只用來在畫面上提示，真正的檢查在 sp_accept_delivery
MAX_ACTIVE_TASKS = 2

TRANSPORTATION = {"walk": "步行", "bicycle": "腳踏車", "motorcycle": "機車", "car": "汽車"}
NEEDS_CAR_NUMBER = ("motorcycle", "car")               # 與 chk_driver_car_number 相同
DRIVER_STATUSES = {"online": "上線中", "offline": "離線", "suspended": "停權"}
TASK_STATUSES = {"pending": "待接單", "accepted": "已接單・待取餐", "picked_up": "配送中",
                 "delivered": "已送達", "cancelled": "已取消"}
PAYMENT_METHODS = {"cash_on_delivery": "貨到付款", "credit_card": "信用卡",
                   "line_pay": "LINE Pay", "mobile_payment": "行動支付"}
AUTO_REFRESH_SECONDS = 20   # 工作台自動更新的間隔（秒）


# 這個任務送達時要收的現金（SQL 片段，需要 dl、o、v 三個別名）：
# 貨到付款而且還沒付款時，只有「最後一個要送達的任務」收整筆訂單的金額——
# 沒有還沒分配的品項，也沒有其他進行中的任務。其他任務送達時不用收錢。
CASH_TO_COLLECT_SQL = """
    CASE WHEN o.payment_method = 'cash_on_delivery' AND o.payment_status = 'pending'
          AND NOT EXISTS (SELECT 1 FROM order_detail u
                          WHERE u.order_id = o.order_id AND u.delivery_id IS NULL)
          AND NOT EXISTS (SELECT 1 FROM delivery x
                          WHERE x.order_id = o.order_id AND x.delivery_id <> dl.delivery_id
                            AND x.status IN ('pending', 'accepted', 'picked_up'))
         THEN v.total_amount ELSE 0 END
"""

# 這筆訂單目前有幾個未取消的任務（大於 1 代表拆單配送）
TASK_COUNT_SQL = """
    (SELECT COUNT(*) FROM delivery y
      WHERE y.order_id = o.order_id AND y.status <> 'cancelled')
"""

# 這個任務要送的品項（只算分配給這個任務的明細）
# 同時比對 order_id，才用得到複合外鍵 (order_id, delivery_id) 的索引
ITEM_SUMMARY_SQL = """
    (SELECT GROUP_CONCAT(CONCAT(d.item_name_snapshot, ' ×', d.quantity)
                         ORDER BY d.line_no SEPARATOR '、')
       FROM order_detail d WHERE d.order_id = dl.order_id AND d.delivery_id = dl.delivery_id)
"""


class TaskError(Exception):
    """任務操作不符合規則；在交易裡丟出會 rollback，訊息直接顯示給外送員。"""


# ---------------------------------------------------------------------
# 權限
# ---------------------------------------------------------------------

_driver_login_required = auth.role_required("driver", "delivery.login", "外送員")


def driver_required(view):
    """外送員頁面用：必須以外送員身分登入，而且帳號沒有被停權（停權後立即失效）。

    通過檢查後，目前外送員的資料放在 g.driver，例如 g.driver["driver_id"]。
    """
    @wraps(view)
    def wrapped(*args, **kwargs):
        driver = db.query_one("SELECT * FROM driver WHERE driver_id = %s",
                              (auth.current_user()["id"],))
        if driver is None or driver["status"] == "suspended":
            auth.logout()
            flash("外送員帳號已停權，無法使用外送功能", "danger")
            return redirect(url_for("delivery.login"))
        g.driver = driver
        return view(*args, **kwargs)
    return _driver_login_required(wrapped)


def _driver_id():
    return g.driver["driver_id"]


# ---------------------------------------------------------------------
# CSRF（跨站請求偽造）防護：做法與店家、評價模組相同，token 存在自己的 session 欄位
# 模板裡用 {% include "delivery/_csrf.html" %} 放進每個 POST 表單
# ---------------------------------------------------------------------

CSRF_SESSION_KEY = "delivery_csrf_token"
_FORM_PAGES = {"delivery.login", "delivery.register", "delivery.profile", "delivery.password"}


def csrf_token():
    token = session.get(CSRF_SESSION_KEY)
    if not token:
        token = secrets.token_hex(32)
        session[CSRF_SESSION_KEY] = token
    return token


@bp.before_request
def _check_csrf():
    if request.method != "POST":
        return None
    sent = request.form.get("csrf_token", "")
    expected = session.get(CSRF_SESSION_KEY, "")
    if expected and secrets.compare_digest(sent.encode(), expected.encode()):
        return None
    flash("頁面已過期，請重新操作一次", "warning")
    if request.endpoint in _FORM_PAGES:
        return redirect(request.path)
    return redirect(url_for("delivery.dashboard"))


@bp.after_request
def _no_cache(response):
    """外送員頁面的狀態變化很快，不讓瀏覽器快取：按「上一頁」也會重新讀取最新資料。"""
    response.headers["Cache-Control"] = "no-store"
    return response


# ---------------------------------------------------------------------
# 模板工具（只有外送模組的模板看得到）
# ---------------------------------------------------------------------

TAIPEI = timezone(timedelta(hours=8))   # 與資料庫的 time_zone '+08:00' 相同


def fmt_time(value):
    """今天的時間只顯示 14:05，其他日子顯示 12/18 14:05；沒有值顯示 —。

    Docker 容器的時區是 UTC，所以「今天」要用台灣時間判斷，才會和資料庫的時間一致。
    """
    if value is None:
        return "—"
    if value.date() == datetime.now(TAIPEI).date():
        return value.strftime("%H:%M")
    return value.strftime("%m/%d %H:%M")


def map_url(address):
    """Google 地圖搜尋連結，外送員用手機點了就能導航。"""
    return "https://www.google.com/maps/search/?api=1&query=" + quote_plus(address or "")


@bp.context_processor
def _template_tools():
    return {
        "delivery_csrf_token": csrf_token,
        "fmt_time": fmt_time,
        "map_url": map_url,
        "TRANSPORTATION": TRANSPORTATION,
        "DRIVER_STATUSES": DRIVER_STATUSES,
        "TASK_STATUSES": TASK_STATUSES,
        "PAYMENT_METHODS": PAYMENT_METHODS,
        "AUTO_REFRESH_SECONDS": AUTO_REFRESH_SECONDS,
        "MAX_ACTIVE_TASKS": MAX_ACTIVE_TASKS,
    }


# ---------------------------------------------------------------------
# 表單檢查
# ---------------------------------------------------------------------

def _normalize_phone(value):
    """去掉使用者習慣輸入的空白與連字號，例如 0955-000-001 → 0955000001。"""
    return re.sub(r"[\s\-()]", "", value or "")


def _profile_form():
    form = {
        "name": request.form.get("name", "").strip(),
        "transportation": request.form.get("transportation", ""),
        "car_number": re.sub(r"\s", "", request.form.get("car_number", "")).upper(),
    }
    if form["transportation"] not in NEEDS_CAR_NUMBER:
        form["car_number"] = ""          # 步行、腳踏車不用車牌，存成 NULL
    return form


def _validate_profile(form, errors):
    if not form["name"]:
        errors.append("請填寫姓名")
    elif len(form["name"]) > 50:
        errors.append("姓名最多 50 個字")
    if form["transportation"] not in TRANSPORTATION:
        errors.append("請選擇交通工具")
    elif form["transportation"] in NEEDS_CAR_NUMBER:
        if not form["car_number"]:
            errors.append("騎機車或開車一定要填車牌號碼")
        elif len(form["car_number"]) > 10 or not CAR_NUMBER_RE.match(form["car_number"]):
            errors.append("車牌號碼格式不正確，例如 ABC-1234")


def _validate_password(password, confirm, errors, label="密碼"):
    if len(password) < PASSWORD_MIN or len(password.encode("utf-8")) > PASSWORD_MAX_BYTES:
        errors.append(f"{label}長度須為 {PASSWORD_MIN}～{PASSWORD_MAX_BYTES} 個字元")
    if password != confirm:
        errors.append(f"兩次輸入的{label}不一致")


# ---------------------------------------------------------------------
# 註冊、登入
# ---------------------------------------------------------------------

@bp.route("/register", methods=["GET", "POST"])
def register():
    user = auth.current_user()
    if user and user["role"] == "driver":
        return redirect(url_for("delivery.dashboard"))

    form = {"name": "", "phone": "", "transportation": "motorcycle", "car_number": ""}
    errors = []
    if request.method == "POST":
        form = _profile_form()
        form["phone"] = _normalize_phone(request.form.get("phone", ""))
        password = request.form.get("password", "")

        _validate_profile(form, errors)
        if not PHONE_RE.match(form["phone"]):
            errors.append("手機格式應為 09 開頭的 10 位數字")
        _validate_password(password, request.form.get("password_confirm", ""), errors)
        if not errors and db.query_one("SELECT 1 FROM driver WHERE phone = %s", (form["phone"],)):
            errors.append("這個手機號碼已經註冊過")

        if not errors:
            try:
                # status 用預設值 offline：註冊完先離線，自己按「上線」才會開始接單
                driver_id = db.execute(
                    """
                    INSERT INTO driver (name, phone, password_hash, transportation, car_number)
                    VALUES (%s, %s, %s, %s, %s)
                    """,
                    (form["name"], form["phone"], auth.hash_password(password),
                     form["transportation"], form["car_number"] or None),
                )
            except db.DatabaseError as exc:
                errors.append(db.error_message(exc))
            else:
                auth.login("driver", driver_id, form["name"])
                flash("註冊成功！按下「上線」就可以開始接單", "success")
                return redirect(url_for("delivery.dashboard"))

    return render_template("delivery/register.html", form=form, errors=errors)


@bp.route("/login", methods=["GET", "POST"])
def login():
    user = auth.current_user()
    if user and user["role"] == "driver":
        return redirect(url_for("delivery.dashboard"))

    phone = ""
    if request.method == "POST":
        phone = _normalize_phone(request.form.get("phone", ""))
        password = request.form.get("password", "")
        row = db.query_one(
            "SELECT driver_id, name, password_hash, status FROM driver WHERE phone = %s",
            (phone,),
        )
        if row is None or not auth.check_password(password, row["password_hash"]):
            flash("手機或密碼錯誤", "danger")
        elif row["status"] == "suspended":
            flash("這個外送員帳號已停權，無法登入", "danger")
        else:
            auth.login("driver", row["driver_id"], row["name"])
            flash(f"歡迎回來，{row['name']}", "success")
            return redirect(auth.safe_next_url(url_for("delivery.dashboard")))

    return render_template("delivery/login.html", phone=phone,
                           next=request.values.get("next", ""))


# ---------------------------------------------------------------------
# 工作台
# ---------------------------------------------------------------------

@bp.route("/")
@driver_required
def dashboard():
    driver_id = _driver_id()

    # 我的任務（已接單、配送中）：接單後才看得到收件人姓名與電話
    my_tasks = db.query(
        """
        SELECT dl.delivery_id, dl.order_id, dl.status, dl.accepted_at, dl.picked_up_at,
               s.name AS store_name, s.phone AS store_phone,
               CONCAT_WS(' ', s.city, s.district, s.street_address) AS pickup_address,
               o.recipient_name, o.recipient_phone, o.delivery_address, o.delivery_note,
               o.payment_method, o.payment_status, v.total_amount,
               {cash} AS cash_to_collect, {count} AS task_count, {items} AS item_summary
        FROM delivery dl
        JOIN orders o          ON o.order_id = dl.order_id
        JOIN store s           ON s.store_id = o.store_id
        JOIN v_order_summary v ON v.order_id = o.order_id
        WHERE dl.driver_id = %s AND dl.status IN ('accepted', 'picked_up')
        ORDER BY dl.accepted_at, dl.delivery_id
        """.format(cash=CASH_TO_COLLECT_SQL, count=TASK_COUNT_SQL, items=ITEM_SUMMARY_SQL),
        (driver_id,),
    )

    # 待接單列表（改寫自 db/queries/04_queries.sql 的 Q4）：
    # 還沒接單前只顯示取餐與送達地點，不顯示收件人姓名、電話；
    # 品項與份數只算這個任務的（拆單時每個任務只送一部分）
    pending = db.query(
        """
        SELECT dl.delivery_id, o.order_id,
               s.name AS store_name,
               CONCAT_WS(' ', s.city, s.district, s.street_address) AS pickup_address,
               o.delivery_address,
               (SELECT SUM(d.quantity) FROM order_detail d
                 WHERE d.order_id = dl.order_id AND d.delivery_id = dl.delivery_id)
                 AS item_count,
               {items} AS item_summary, {count} AS task_count,
               o.payment_method, o.payment_status,
               {cash} AS cash_to_collect,
               TIMESTAMPDIFF(MINUTE, dl.created_at, NOW()) AS waiting_minutes,
               EXISTS(SELECT 1 FROM delivery x
                      WHERE x.order_id = o.order_id AND x.driver_id = %s
                        AND x.status = 'cancelled') AS abandoned_by_me
        FROM delivery dl
        JOIN orders o          ON o.order_id = dl.order_id
        JOIN store s           ON s.store_id = o.store_id
        JOIN v_order_summary v ON v.order_id = o.order_id
        WHERE dl.status = 'pending' AND dl.driver_id IS NULL AND o.status = 'confirmed'
        ORDER BY dl.created_at, dl.delivery_id
        LIMIT 50
        """.format(cash=CASH_TO_COLLECT_SQL, count=TASK_COUNT_SQL, items=ITEM_SUMMARY_SQL),
        (driver_id,),
    )

    # 今天結束的任務（已送達、已放棄），讓外送員馬上看到剛才操作的結果
    finished_today = db.query(
        """
        SELECT dl.delivery_id, dl.order_id, dl.status, dl.delivered_at, dl.cancelled_at,
               dl.cancel_reason, s.name AS store_name
        FROM delivery dl
        JOIN orders o ON o.order_id = dl.order_id
        JOIN store s  ON s.store_id = o.store_id
        WHERE dl.driver_id = %s AND dl.status IN ('delivered', 'cancelled')
          AND COALESCE(dl.delivered_at, dl.cancelled_at) >= CURDATE()
        ORDER BY COALESCE(dl.delivered_at, dl.cancelled_at) DESC, dl.delivery_id DESC
        """,
        (driver_id,),
    )

    delivered_today = sum(1 for f in finished_today if f["status"] == "delivered")

    return render_template("delivery/dashboard.html", driver=g.driver, my_tasks=my_tasks,
                           pending=pending, finished_today=finished_today,
                           delivered_today=delivered_today,
                           can_accept=(g.driver["status"] == "online"
                                       and len(my_tasks) < MAX_ACTIVE_TASKS))


@bp.route("/status", methods=["POST"])
@driver_required
def set_status():
    """上線或離線。表單送出明確的值，重複按也不會來回切換。"""
    online = request.form.get("online") == "1"
    db.execute("UPDATE driver SET status = %s WHERE driver_id = %s AND status <> 'suspended'",
               ("online" if online else "offline", _driver_id()))
    if online:
        flash("已上線，可以開始接單", "success")
        return redirect(url_for("delivery.dashboard"))

    active = db.query_one(
        "SELECT COUNT(*) AS n FROM delivery WHERE driver_id = %s "
        "AND status IN ('accepted', 'picked_up')",
        (_driver_id(),),
    )["n"]
    if active:
        flash(f"已離線，不會再接到新任務。你手上還有 {active} 筆任務，請記得送達", "warning")
    else:
        flash("已離線，休息一下吧", "success")
    return redirect(url_for("delivery.dashboard"))


# ---------------------------------------------------------------------
# 任務內容
# ---------------------------------------------------------------------

@bp.route("/tasks/<int:delivery_id>")
@driver_required
def task(delivery_id):
    t = db.query_one(
        """
        SELECT dl.*,
               o.status AS order_status, o.created_at AS ordered_at,
               o.recipient_name, o.recipient_phone, o.delivery_address, o.delivery_note,
               o.payment_method, o.payment_status,
               v.item_subtotal, v.discount_amount, v.delivery_fee, v.total_amount,
               {cash} AS cash_to_collect, {count} AS task_count,
               s.name AS store_name, s.phone AS store_phone,
               CONCAT_WS(' ', s.city, s.district, s.street_address) AS pickup_address,
               dvr.driver_rating, dvr.driver_comment
        FROM delivery dl
        JOIN orders o          ON o.order_id = dl.order_id
        JOIN store s           ON s.store_id = o.store_id
        JOIN v_order_summary v ON v.order_id = o.order_id
        LEFT JOIN delivery_review dvr ON dvr.delivery_id = dl.delivery_id
        WHERE dl.delivery_id = %s AND dl.driver_id = %s
        """.format(cash=CASH_TO_COLLECT_SQL, count=TASK_COUNT_SQL),
        (delivery_id, _driver_id()),
    )
    if t is None:
        abort(404)   # 不存在、還沒被接、或是別人的任務

    # 只列出分配給這個任務的品項；放棄的任務品項已轉到新任務，所以會是空的
    lines = db.query(
        """
        SELECT line_no, item_name_snapshot, quantity, prepared_quantity, note
        FROM order_detail WHERE order_id = %s AND delivery_id = %s ORDER BY line_no
        """,
        (t["order_id"], delivery_id),
    )

    # 這筆訂單的所有外送任務（拆單同時配送、有人放棄時重新派單）
    # 其他外送員的姓名不顯示，只標示是不是自己
    dispatches = db.query(
        """
        SELECT dl.delivery_id, dl.status, dl.created_at, dl.cancelled_at, dl.cancel_reason,
               dl.delivered_at, (dl.driver_id = %s) AS is_mine, (dl.driver_id IS NULL) AS unassigned,
               {items} AS item_summary
        FROM delivery dl WHERE dl.order_id = %s
        ORDER BY dl.delivery_id
        """.format(items=ITEM_SUMMARY_SQL),
        (_driver_id(), t["order_id"]),
    )
    return render_template("delivery/task.html", t=t, lines=lines, dispatches=dispatches)


# ---------------------------------------------------------------------
# 接單、取餐、送達、放棄
# ---------------------------------------------------------------------

def _lock_own_task(cur, delivery_id):
    """鎖定自己的任務與整筆訂單，回傳 (任務, 訂單, 整筆訂單的明細, 整筆訂單的任務)。

    上鎖順序 orders → order_detail → delivery 與訂單模組相同（使用訂單模組的函式）；
    整筆訂單都鎖住，兩位外送員同時送達同一筆訂單的不同任務時，會一個一個處理，
    才能正確判斷「誰是最後一個送達的」。
    鎖到之後再檢查一次任務是不是自己的，避免在上鎖前被別人改掉。
    """
    cur.execute("SELECT order_id FROM delivery WHERE delivery_id = %s AND driver_id = %s",
                (delivery_id, _driver_id()))
    row = cur.fetchone()
    if row is None:
        raise TaskError("找不到這筆任務，或這不是你的任務")

    order = order_svc.lock_order(cur, row["order_id"])
    lines = order_svc.locked_lines(cur, row["order_id"])
    tasks = order_svc.locked_deliveries(cur, row["order_id"])
    task_row = next((t for t in tasks if t["delivery_id"] == delivery_id), None)

    if task_row is None or task_row["driver_id"] != _driver_id():
        raise TaskError("找不到這筆任務，或這不是你的任務")
    return task_row, order, lines, tasks


def _my_lines(lines, delivery_id):
    """整筆訂單的明細中，分配給這個任務的那幾行。"""
    return [line for line in lines if line["delivery_id"] == delivery_id]


def _payment_ready(order):
    """可以配送的付款條件（與訂單模組建立外送任務的條件相同）：
    線上付款要已付款；貨到付款是未付款（送達時收現金）或已付款。"""
    if order["payment_method"] == "cash_on_delivery":
        return order["payment_status"] in ("pending", "success")
    return order["payment_status"] == "success"


def _back_to(default_endpoint, **values):
    """操作完成後回到送出表單的那一頁（只接受站內網址）。"""
    return redirect(auth.safe_next_url(url_for(default_endpoint, **values)))


@bp.route("/tasks/<int:delivery_id>/accept", methods=["POST"])
@driver_required
def accept(delivery_id):
    """接單規則都寫在 sp_accept_delivery：必須上線、最多同時 2 筆、防止兩人搶同一單。

    另外加一條外送模組自己的規則：自己放棄過的訂單，重新派單後不能再接回來。
    """
    abandoned = db.query_one(
        """
        SELECT 1 FROM delivery x
        JOIN delivery dl ON dl.order_id = x.order_id
        WHERE dl.delivery_id = %s AND x.driver_id = %s AND x.status = 'cancelled'
        LIMIT 1
        """,
        (delivery_id, _driver_id()),
    )
    if abandoned:
        flash("你放棄過這筆訂單，請讓其他外送員接單", "danger")
        return redirect(url_for("delivery.dashboard"))

    try:
        db.call_proc("sp_accept_delivery", (_driver_id(), delivery_id))
    except db.DatabaseError as exc:
        flash(db.error_message(exc), "danger")
        return redirect(url_for("delivery.dashboard"))
    flash("接單成功！請到店家取餐", "success")
    return redirect(url_for("delivery.task", delivery_id=delivery_id))


@bp.route("/tasks/<int:delivery_id>/pickup", methods=["POST"])
@driver_required
def pickup(delivery_id):
    try:
        with db.transaction() as cur:
            task_row, order, lines, _ = _lock_own_task(cur, delivery_id)
            if task_row["status"] != "accepted":
                raise TaskError("這筆任務目前不是「待取餐」狀態")
            if order["status"] != "confirmed" or not _payment_ready(order):
                raise TaskError("這筆訂單目前無法配送，請聯絡店家確認")
            # 只檢查這個任務要送的品項；同一筆訂單的其他品項由其他任務負責
            mine = _my_lines(lines, delivery_id)
            if not mine:
                raise TaskError("這筆任務沒有要配送的品項，請聯絡店家確認")
            if any(l["prepared_quantity"] < l["quantity"] for l in mine):
                raise TaskError("店家還沒全部出餐，請稍候再取餐")
            cur.execute(
                "UPDATE delivery SET status = 'picked_up', picked_up_at = NOW() "
                "WHERE delivery_id = %s",
                (delivery_id,),
            )
    except TaskError as exc:
        flash(str(exc), "danger")
    except db.DatabaseError as exc:
        flash(db.error_message(exc), "danger")
    else:
        flash("已取餐，開始配送！", "success")
    return _back_to("delivery.dashboard")


@bp.route("/tasks/<int:delivery_id>/deliver", methods=["POST"])
@driver_required
def deliver(delivery_id):
    cash_collected = request.form.get("cash_collected") == "1"
    try:
        with db.transaction() as cur:
            task_row, order, lines, tasks = _lock_own_task(cur, delivery_id)
            if task_row["status"] != "picked_up":
                raise TaskError("要先按「已取餐」，才能標記送達")
            if order["status"] != "confirmed":
                raise TaskError("這筆訂單已取消或已完成，無法標記送達")
            if not _my_lines(lines, delivery_id):
                raise TaskError("這筆任務沒有要配送的品項，請聯絡店家確認")

            # 這次送達後，整筆訂單是不是就全部送達了（自己是最後一個）
            is_last = order_svc.all_lines_delivered(
                order["order_id"], lines, tasks, delivering_id=delivery_id)

            cod_pending = (order["payment_method"] == "cash_on_delivery"
                           and order["payment_status"] == "pending")
            if not cod_pending and order["payment_status"] != "success":
                raise TaskError("這筆訂單還沒付款，無法完成")
            # 貨到付款由最後一個送達的任務收整筆訂單的現金
            collect_cash = cod_pending and is_last
            if collect_cash and not cash_collected:
                raise TaskError("你是這筆訂單最後送達的外送員，請向顧客收取整筆訂單的現金，"
                                "並勾選「已向顧客收取現金」")

            cur.execute(
                "UPDATE delivery SET status = 'delivered', delivered_at = NOW() "
                "WHERE delivery_id = %s",
                (delivery_id,),
            )
            # 整筆訂單都送達了才把訂單改成完成。
            # 已完成的訂單一定要已付款（chk_orders_completed_paid），
            # 貨到付款就在同一個 UPDATE 裡一起把付款改成成功
            if collect_cash:
                cur.execute(
                    """
                    UPDATE orders
                    SET payment_status = 'success', finished_at = NOW(),
                        status = 'completed', completed_at = NOW()
                    WHERE order_id = %s
                    """,
                    (order["order_id"],),
                )
            elif is_last:
                cur.execute(
                    "UPDATE orders SET status = 'completed', completed_at = NOW() "
                    "WHERE order_id = %s",
                    (order["order_id"],),
                )
    except TaskError as exc:
        flash(str(exc), "danger")
        return _back_to("delivery.dashboard")
    except db.DatabaseError as exc:
        flash(db.error_message(exc), "danger")
        return _back_to("delivery.dashboard")

    if is_last:
        flash("已送達，辛苦了！整筆訂單都已送達，訂單已完成", "success")
    else:
        flash("已送達，辛苦了！這筆訂單還有其他外送員的品項在配送，全部送達後訂單才會完成", "success")
    return redirect(url_for("delivery.dashboard"))


@bp.route("/tasks/<int:delivery_id>/cancel", methods=["POST"])
@driver_required
def cancel(delivery_id):
    """放棄任務：只有還沒取餐（accepted）的任務可以放棄。

    放棄後同一筆訂單會建立一筆新的 pending 任務，讓其他外送員接單（重新派單），
    並把舊任務的品項全部轉到新任務；舊任務留作紀錄，不再有品項。
    拆單時只影響這一個任務，同一筆訂單的其他任務不變。
    做法與假資料的訂單 3 相同。已經取餐的任務餐點在外送員手上，必須完成配送。
    """
    reason = re.sub(r"\s+", " ", request.form.get("reason", "")).strip()
    if not reason:
        flash("請填寫放棄任務的原因", "danger")
        return _back_to("delivery.task", delivery_id=delivery_id)
    if len(reason) > REASON_MAX:
        flash(f"原因最多 {REASON_MAX} 個字", "danger")
        return _back_to("delivery.task", delivery_id=delivery_id)

    try:
        with db.transaction() as cur:
            task_row, order, lines, _ = _lock_own_task(cur, delivery_id)
            if task_row["status"] != "accepted":
                raise TaskError("只有還沒取餐的任務可以放棄；已取餐的任務請完成配送")
            cur.execute(
                """
                UPDATE delivery
                SET status = 'cancelled', cancelled_at = NOW(), cancel_reason = %s
                WHERE delivery_id = %s
                """,
                (reason, delivery_id),
            )
            mine = _my_lines(lines, delivery_id)
            redispatched = order["status"] == "confirmed" and bool(mine)
            if redispatched:
                cur.execute(
                    "INSERT INTO delivery (order_id, driver_id, status) "
                    "VALUES (%s, NULL, 'pending')",
                    (order["order_id"],),
                )
                new_id = cur.lastrowid
                cur.execute(
                    "UPDATE order_detail SET delivery_id = %s "
                    "WHERE order_id = %s AND delivery_id = %s",
                    (new_id, order["order_id"], delivery_id),
                )
                if cur.rowcount != len(mine):
                    raise TaskError("重新派單失敗，請重新整理後再試一次")
    except TaskError as exc:
        flash(str(exc), "danger")
        return _back_to("delivery.task", delivery_id=delivery_id)
    except db.DatabaseError as exc:
        flash(db.error_message(exc), "danger")
        return _back_to("delivery.task", delivery_id=delivery_id)

    if redispatched:
        flash("已放棄任務，系統已重新派單給其他外送員。放棄的紀錄在下方「今天結束的任務」", "warning")
    else:
        flash("已放棄任務", "warning")
    return redirect(url_for("delivery.dashboard"))


# ---------------------------------------------------------------------
# 外送紀錄與績效
# ---------------------------------------------------------------------

@bp.route("/history")
@driver_required
def history():
    driver_id = _driver_id()

    # 改寫自 db/queries/04_queries.sql 的 Q5，只算自己
    stats = db.query_one(
        """
        SELECT COUNT(CASE WHEN dl.status = 'delivered' THEN 1 END) AS delivered_count,
               COUNT(CASE WHEN dl.status = 'delivered' AND dl.delivered_at >= CURDATE()
                          THEN 1 END)                              AS delivered_today,
               COUNT(CASE WHEN dl.status = 'cancelled' THEN 1 END) AS cancelled_count,
               ROUND(AVG(CASE WHEN dl.status = 'delivered'
                              THEN TIMESTAMPDIFF(MINUTE, dl.accepted_at, dl.delivered_at)
                         END), 1)                                  AS avg_minutes,
               ROUND(AVG(dvr.driver_rating), 1)                    AS avg_rating,
               COUNT(dvr.delivery_review_id)                       AS review_count
        FROM delivery dl
        LEFT JOIN delivery_review dvr ON dvr.delivery_id = dl.delivery_id
        WHERE dl.driver_id = %s
        """,
        (driver_id,),
    )

    records = db.query(
        """
        SELECT dl.delivery_id, dl.order_id, dl.status,
               dl.accepted_at, dl.delivered_at, dl.cancelled_at, dl.cancel_reason,
               TIMESTAMPDIFF(MINUTE, dl.accepted_at, dl.delivered_at) AS minutes,
               s.name AS store_name, o.delivery_address,
               {items} AS item_summary,
               dvr.driver_rating, dvr.driver_comment
        FROM delivery dl
        JOIN orders o ON o.order_id = dl.order_id
        JOIN store s  ON s.store_id = o.store_id
        LEFT JOIN delivery_review dvr ON dvr.delivery_id = dl.delivery_id
        WHERE dl.driver_id = %s AND dl.status IN ('delivered', 'cancelled')
        ORDER BY COALESCE(dl.delivered_at, dl.cancelled_at) DESC, dl.delivery_id DESC
        LIMIT 50
        """.format(items=ITEM_SUMMARY_SQL),
        (driver_id,),
    )
    return render_template("delivery/history.html", stats=stats, records=records)


# ---------------------------------------------------------------------
# 個人資料、密碼
# ---------------------------------------------------------------------

@bp.route("/profile", methods=["GET", "POST"])
@driver_required
def profile():
    driver = g.driver
    form = {"name": driver["name"], "transportation": driver["transportation"],
            "car_number": driver["car_number"] or ""}
    errors = []
    if request.method == "POST":
        form = _profile_form()
        _validate_profile(form, errors)
        if not errors:
            try:
                db.execute(
                    """
                    UPDATE driver SET name = %s, transportation = %s, car_number = %s
                    WHERE driver_id = %s
                    """,
                    (form["name"], form["transportation"], form["car_number"] or None,
                     _driver_id()),
                )
            except db.DatabaseError as exc:
                errors.append(db.error_message(exc))
            else:
                session["name"] = form["name"]   # 讓頁首顯示新名字
                flash("個人資料已更新", "success")
                return redirect(url_for("delivery.profile"))

    return render_template("delivery/profile.html", driver=driver, form=form, errors=errors)


@bp.route("/password", methods=["GET", "POST"])
@driver_required
def password():
    errors = []
    if request.method == "POST":
        current = request.form.get("current_password", "")
        new = request.form.get("new_password", "")
        if not auth.check_password(current, g.driver["password_hash"]):
            errors.append("目前的密碼不正確")
        _validate_password(new, request.form.get("new_password_confirm", ""), errors, "新密碼")
        if not errors:
            db.execute("UPDATE driver SET password_hash = %s WHERE driver_id = %s",
                       (auth.hash_password(new), _driver_id()))
            flash("密碼已更新", "success")
            return redirect(url_for("delivery.dashboard"))

    return render_template("delivery/password.html", errors=errors)


@bp.before_app_request
def _offline_on_logout():
    """外送員按右上角共用的「登出」時：
      - 手上還有任務（已接單、配送中）→ 不能登出，回到工作台，避免訂單卡住沒人送
      - 沒有任務 → 先把狀態改成離線，再交給共用的登出完成登出

    登出網址 /logout 是全組共用的（app/__init__.py），這裡不改它，
    只在它執行之前替「外送員」這個身分多做檢查；會員、店家登出完全不受影響。
    """
    if request.endpoint != "logout":
        return None
    user = auth.current_user()
    if not user or user["role"] != "driver":
        return None

    active = db.query_one(
        "SELECT COUNT(*) AS n FROM delivery WHERE driver_id = %s "
        "AND status IN ('accepted', 'picked_up')",
        (user["id"],),
    )["n"]
    if active:
        flash(f"你還有 {active} 筆任務沒完成，送達或放棄後才能登出", "danger")
        return redirect(url_for("delivery.dashboard"))

    db.execute("UPDATE driver SET status = 'offline' "
               "WHERE driver_id = %s AND status = 'online'", (user["id"],))
    return None
