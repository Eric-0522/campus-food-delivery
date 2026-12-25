"""店家後台的網址與處理邏輯 — 組員 B

店家用「電話＋密碼」登入（store.phone、store.password_hash），登出用全站共用的 /logout。
後台所有查詢都限定「目前登入的店家」，改網址也動不到別家店的資料。

  /stores/admin/login                             店家登入
  /stores/admin/                                  後台首頁（營業狀態、今日訂單、菜單概況）
  /stores/admin/accepting                    POST 開始／暫停接單（is_accepting_orders）
  /stores/admin/profile                           修改店家資料
  /stores/admin/password                          修改密碼
  /stores/admin/menu                              菜單管理（含隱藏的分類、下架的品項）
  /stores/admin/categories/new                    新增分類
  /stores/admin/categories/<id>/edit              編輯分類
  /stores/admin/categories/<id>/visibility   POST 顯示／隱藏分類（取代刪除）
  /stores/admin/items/new                         新增品項（?category_id= 預先選好分類）
  /stores/admin/items/<id>/edit                   編輯品項
  /stores/admin/items/<id>/status            POST 供應中／今日售完／下架（下架取代刪除）

店家與分類是 M:N：分類名稱存在 category（全平台共用），店家使用哪些分類、排序與是否顯示
存在 menu_category。網址裡的分類 <id> 是 category_id，查詢時一定要搭配 store_id。

訂單與出餐見 admin_orders.py；評價與營收統計見 admin_reports.py。
"""
import re
from functools import wraps

from flask import abort, flash, redirect, render_template, request, session, url_for

from app import auth, db

from . import bp
from .helpers import (
    CITIES, ITEM_STATUSES, STORE_PHONE_RE, STORE_TYPES, TIME_RE, check_image_url,
    check_password, check_text, form_values, normalize_phone, parse_int, time_to_hhmm,
)

PROFILE_FIELDS = ("name", "description", "store_type", "phone", "city", "district",
                  "street_address", "image_url", "open_time", "close_time",
                  "min_order_amount", "delivery_fee", "prep_minutes")
CATEGORY_FIELDS = ("name", "sort_order")
ITEM_FIELDS = ("category_id", "name", "description", "price", "image_url", "sort_order",
               "status")


# ---------------------------------------------------------------------
# 權限
# ---------------------------------------------------------------------

_store_login_required = auth.role_required("store", "store.admin_login", "店家")


def store_required(view):
    """後台頁面用：必須以店家身分登入，而且店家現在仍是正常狀態（停權後立即失效）。"""
    @wraps(view)
    def wrapped(*args, **kwargs):
        row = db.query_one("SELECT status FROM store WHERE store_id = %s", (_store_id(),))
        if row is None or row["status"] != "active":
            auth.logout()
            flash("店家已停權或歇業，無法使用後台", "danger")
            return redirect(url_for("store.admin_login"))
        return view(*args, **kwargs)
    return _store_login_required(wrapped)


def _store_id():
    return auth.current_user()["id"]


def _own_category(category_id):
    """取得目前店家有使用的分類；沒有使用或不存在就回傳 404。"""
    row = db.query_one(
        """
        SELECT c.category_id, c.name, mc.sort_order, mc.is_visible
        FROM menu_category mc
        JOIN category c ON c.category_id = mc.category_id
        WHERE mc.category_id = %s AND mc.store_id = %s
        """,
        (category_id, _store_id()),
    )
    if row is None:
        abort(404)
    return row


def _own_item(item_id):
    """取得目前店家自己的品項；不是自己的或不存在就回傳 404。"""
    row = db.query_one(
        "SELECT * FROM menu_item WHERE item_id = %s AND store_id = %s",
        (item_id, _store_id()),
    )
    if row is None:
        abort(404)
    return row


def _own_categories():
    return db.query(
        """
        SELECT c.category_id, c.name, mc.sort_order, mc.is_visible
        FROM menu_category mc
        JOIN category c ON c.category_id = mc.category_id
        WHERE mc.store_id = %s
        ORDER BY mc.sort_order, c.category_id
        """,
        (_store_id(),),
    )


# ---------------------------------------------------------------------
# 登入與後台首頁
# ---------------------------------------------------------------------

@bp.route("/admin/login", methods=["GET", "POST"])
def admin_login():
    user = auth.current_user()
    if user and user["role"] == "store":
        return redirect(url_for("store.admin_dashboard"))

    phone = ""
    if request.method == "POST":
        phone = normalize_phone(request.form.get("phone", ""))
        password = request.form.get("password", "")
        row = db.query_one(
            "SELECT store_id, name, password_hash, status FROM store WHERE phone = %s",
            (phone,),
        )
        if row is None or not auth.check_password(password, row["password_hash"]):
            flash("電話或密碼錯誤", "danger")
        elif row["status"] != "active":
            flash("這個店家已停權或歇業，無法登入後台", "danger")
        else:
            auth.login("store", row["store_id"], row["name"])
            flash(f"歡迎回來，{row['name']}", "success")
            return redirect(auth.safe_next_url(url_for("store.admin_dashboard")))

    return render_template("store/admin/login.html", phone=phone,
                           next=request.values.get("next", ""))


@bp.route("/admin/")
@store_required
def admin_dashboard():
    store_id = _store_id()
    # v_store_list 只含正常店家；store_required 已確認是正常狀態
    store = db.query_one("SELECT * FROM v_store_list WHERE store_id = %s", (store_id,))
    phone = db.query_one("SELECT phone FROM store WHERE store_id = %s", (store_id,))["phone"]
    menu = db.query_one(
        """
        SELECT COUNT(DISTINCT mc.category_id)                              AS categories,
               COUNT(DISTINCT CASE WHEN mc.is_visible THEN mc.category_id END) AS visible_categories,
               COALESCE(SUM(i.status = 'available'), 0)                   AS available,
               COALESCE(SUM(i.status = 'sold_out'), 0)                    AS sold_out,
               COALESCE(SUM(i.status = 'hidden'), 0)                      AS hidden,
               COALESCE(SUM(mc.is_visible AND i.status = 'available'), 0) AS orderable
        FROM menu_category mc
        LEFT JOIN menu_item i ON i.store_id = mc.store_id AND i.category_id = mc.category_id
        WHERE mc.store_id = %s
        """,
        (store_id,),
    )
    # 進行中 = pending、confirmed（含未付款）；今日營收與營收統計頁相同，以餐點小計計算
    orders = db.query_one(
        """
        SELECT COALESCE(SUM(status IN ('pending', 'confirmed')), 0)                AS active,
               COALESCE(SUM(status IN ('pending', 'confirmed') AND unprepared > 0), 0) AS waiting,
               COALESCE(SUM(status = 'completed' AND completed_at >= CURDATE()), 0) AS completed_today,
               COALESCE(SUM(CASE WHEN status = 'completed' AND completed_at >= CURDATE()
                                 THEN item_subtotal END), 0)                    AS revenue_today
        FROM (
          SELECT o.order_id, o.status, o.completed_at,
                 SUM(d.quantity - d.prepared_quantity) AS unprepared,
                 SUM(d.unit_price * d.quantity)        AS item_subtotal
          FROM orders o
          JOIN order_detail d ON d.order_id = o.order_id
          WHERE o.store_id = %s
          GROUP BY o.order_id
        ) x
        """,
        (store_id,),
    )
    return render_template("store/admin/dashboard.html", store=store, phone=phone, menu=menu,
                           orders=orders)


@bp.route("/admin/accepting", methods=["POST"])
@store_required
def admin_set_accepting():
    """開始或暫停接單。表單送出明確的值，重複按也不會來回切換。"""
    accepting = request.form.get("accepting") == "1"
    db.execute("UPDATE store SET is_accepting_orders = %s WHERE store_id = %s",
               (accepting, _store_id()))
    if accepting:
        flash("已開始接單", "success")
    else:
        flash("已暫停接單，顧客暫時無法向你點餐", "warning")
    return redirect(url_for("store.admin_dashboard"))


# ---------------------------------------------------------------------
# 店家資料、密碼
# ---------------------------------------------------------------------

def _validate_profile(form, errors):
    """檢查店家資料，回傳轉成整數的金額與分鐘數。"""
    check_text(errors, form["name"], 50, "店名", required=True)
    check_text(errors, form["description"], 255, "店家簡介")
    if form["store_type"] not in STORE_TYPES:
        errors.append("請選擇店家類型")
    if not STORE_PHONE_RE.match(form["phone"]):
        errors.append("電話格式應為 0 開頭的 9～10 位數字，例如 0223630001")
    if form["city"] not in CITIES:
        errors.append("請選擇縣市")
    check_text(errors, form["district"], 10, "行政區", required=True)
    check_text(errors, form["street_address"], 100, "街道地址", required=True)
    check_image_url(errors, form["image_url"])

    times_ok = True
    for field, label in (("open_time", "營業開始時間"), ("close_time", "營業結束時間")):
        if not TIME_RE.match(form[field]):
            errors.append(f"請填寫{label}")
            times_ok = False
    if times_ok and form["open_time"] == form["close_time"]:
        errors.append("營業開始與結束時間不能相同")

    return {
        "min_order_amount": parse_int(errors, form["min_order_amount"], "最低消費", 0, 99999),
        "delivery_fee": parse_int(errors, form["delivery_fee"], "外送費", 0, 9999),
        "prep_minutes": parse_int(errors, form["prep_minutes"], "備餐時間", 1, 120),
    }


@bp.route("/admin/profile", methods=["GET", "POST"])
@store_required
def admin_profile():
    store_id = _store_id()
    store = db.query_one(
        """
        SELECT name, description, store_type, phone, city, district, street_address,
               image_url, open_time, close_time, min_order_amount, delivery_fee,
               prep_minutes, is_on_campus
        FROM store
        WHERE store_id = %s
        """,
        (store_id,),
    )
    form = {f: "" if store[f] is None else str(store[f]) for f in PROFILE_FIELDS}
    form["open_time"] = time_to_hhmm(store["open_time"])
    form["close_time"] = time_to_hhmm(store["close_time"])
    form["is_on_campus"] = bool(store["is_on_campus"])
    errors = []

    if request.method == "POST":
        form = form_values(PROFILE_FIELDS)
        form["phone"] = normalize_phone(form["phone"])
        form["is_on_campus"] = bool(request.form.get("is_on_campus"))
        numbers = _validate_profile(form, errors)
        if not errors and db.query_one(
            "SELECT 1 FROM store WHERE phone = %s AND store_id <> %s", (form["phone"], store_id)
        ):
            errors.append("這個電話已被其他店家使用")

        if not errors:
            try:
                db.execute(
                    """
                    UPDATE store
                       SET name = %s, description = %s, store_type = %s, phone = %s,
                           city = %s, district = %s, street_address = %s, is_on_campus = %s,
                           image_url = %s, open_time = %s, close_time = %s,
                           min_order_amount = %s, delivery_fee = %s, prep_minutes = %s
                     WHERE store_id = %s
                    """,
                    (form["name"], form["description"] or None, form["store_type"],
                     form["phone"], form["city"], form["district"], form["street_address"],
                     form["is_on_campus"], form["image_url"] or None, form["open_time"],
                     form["close_time"], numbers["min_order_amount"], numbers["delivery_fee"],
                     numbers["prep_minutes"], store_id),
                )
            except db.DatabaseError as e:
                errors.append(db.error_message(e))
            else:
                session["name"] = form["name"]   # 讓頁首顯示新店名
                message = "店家資料已更新"
                if form["phone"] != store["phone"]:
                    message += f"，下次請用新電話 {form['phone']} 登入"
                flash(message, "success")
                return redirect(url_for("store.admin_dashboard"))

    return render_template("store/admin/profile.html", form=form, errors=errors, cities=CITIES)


@bp.route("/admin/password", methods=["GET", "POST"])
@store_required
def admin_password():
    store_id = _store_id()
    errors = []
    if request.method == "POST":
        current = request.form.get("current_password", "")
        new = request.form.get("new_password", "")
        row = db.query_one("SELECT password_hash FROM store WHERE store_id = %s", (store_id,))

        if not auth.check_password(current, row["password_hash"]):
            errors.append("目前的密碼不正確")
        check_password(errors, new, request.form.get("new_password_confirm", ""), "新密碼")
        if not errors and current == new:
            errors.append("新密碼不能和目前的密碼相同")

        if not errors:
            db.execute("UPDATE store SET password_hash = %s WHERE store_id = %s",
                       (auth.hash_password(new), store_id))
            flash("密碼已更新", "success")
            return redirect(url_for("store.admin_dashboard"))

    return render_template("store/admin/password.html", errors=errors)


# ---------------------------------------------------------------------
# 菜單管理：分類
# ---------------------------------------------------------------------

@bp.route("/admin/menu")
@store_required
def admin_menu():
    categories = _own_categories()
    items = db.query(
        """
        SELECT item_id, category_id, name, description, price, status, sort_order
        FROM menu_item
        WHERE store_id = %s
        ORDER BY status = 'hidden', sort_order, item_id
        """,
        (_store_id(),),
    )
    by_category = {c["category_id"]: [] for c in categories}
    for item in items:
        by_category[item["category_id"]].append(item)
    for c in categories:
        # 不能叫 items：模板裡 c.items 會先抓到 dict 內建的 .items() 方法
        c["item_list"] = by_category[c["category_id"]]
    return render_template("store/admin/menu.html", categories=categories)


def _validate_category(form, errors, category_id=0):
    check_text(errors, form["name"], 30, "分類名稱", required=True)
    sort_order = parse_int(errors, form["sort_order"] or "0", "排序", 0, 9999)
    if not errors and db.query_one(
        """
        SELECT 1
        FROM menu_category mc
        JOIN category c ON c.category_id = mc.category_id
        WHERE mc.store_id = %s AND c.name = %s AND c.category_id <> %s
        """,
        (_store_id(), form["name"], category_id),
    ):
        errors.append("已經有同名的分類")
    return sort_order


def _shared_category_id(cur, name):
    """取得這個名稱的共用分類編號，還沒有就新增。

    用一個 SQL 完成「找不到才新增」，兩家店同時新增同名分類時也只會有一筆；
    這筆分類會鎖定到交易結束，不會在使用前被別的交易刪掉。
    """
    cur.execute(
        "INSERT INTO category (name) VALUES (%s) "
        "ON DUPLICATE KEY UPDATE category_id = LAST_INSERT_ID(category_id)",
        (name,),
    )
    return cur.lastrowid


def _rename_category(cur, store_id, old_id, name):
    """把店家的分類換成另一個名稱，回傳新的分類編號。

    分類由多家店共用，直接改 category.name 會連別家店的菜單一起改掉，
    所以改成使用新名稱的分類，再把自己的品項移過去。
    """
    new_id = _shared_category_id(cur, name)
    cur.execute(
        """
        INSERT INTO menu_category (store_id, category_id, sort_order, is_visible, created_at)
        SELECT store_id, %s, sort_order, is_visible, created_at
        FROM menu_category WHERE store_id = %s AND category_id = %s
        """,
        (new_id, store_id, old_id),
    )
    cur.execute("UPDATE menu_item SET category_id = %s WHERE store_id = %s AND category_id = %s",
                (new_id, store_id, old_id))
    cur.execute("DELETE FROM menu_category WHERE store_id = %s AND category_id = %s",
                (store_id, old_id))
    # 沒有任何店家使用的舊名稱就清掉
    cur.execute(
        "DELETE FROM category WHERE category_id = %s "
        "AND NOT EXISTS (SELECT 1 FROM menu_category WHERE category_id = %s)",
        (old_id, old_id),
    )
    return new_id


@bp.route("/admin/categories/new", methods=["GET", "POST"])
@store_required
def admin_category_new():
    store_id = _store_id()
    errors = []
    if request.method == "POST":
        form = form_values(CATEGORY_FIELDS)
        is_visible = bool(request.form.get("is_visible"))
        sort_order = _validate_category(form, errors)
        if not errors:
            try:
                with db.transaction() as cur:
                    category_id = _shared_category_id(cur, form["name"])
                    cur.execute(
                        "INSERT INTO menu_category (store_id, category_id, sort_order, is_visible) "
                        "VALUES (%s, %s, %s, %s)",
                        (store_id, category_id, sort_order, is_visible),
                    )
            except db.DatabaseError as e:
                errors.append(db.error_message(e))
            else:
                flash(f"已新增分類「{form['name']}」，接著新增這個分類的品項吧", "success")
                return redirect(url_for("store.admin_item_new", category_id=category_id))
    else:
        next_sort = db.query_one(
            "SELECT COALESCE(MAX(sort_order), 0) + 1 AS n FROM menu_category WHERE store_id = %s",
            (store_id,),
        )["n"]
        form = {"name": "", "sort_order": str(next_sort)}
        is_visible = True

    return render_template("store/admin/category_form.html", form=form, errors=errors,
                           is_visible=is_visible, category_id=None)


@bp.route("/admin/categories/<int:category_id>/edit", methods=["GET", "POST"])
@store_required
def admin_category_edit(category_id):
    category = _own_category(category_id)
    form = {"name": category["name"], "sort_order": str(category["sort_order"])}
    is_visible = bool(category["is_visible"])
    errors = []

    if request.method == "POST":
        form = form_values(CATEGORY_FIELDS)
        is_visible = bool(request.form.get("is_visible"))
        sort_order = _validate_category(form, errors, category_id)
        if not errors:
            try:
                with db.transaction() as cur:
                    new_id = category_id
                    if form["name"] != category["name"]:
                        new_id = _rename_category(cur, _store_id(), category_id, form["name"])
                    cur.execute(
                        "UPDATE menu_category SET sort_order = %s, is_visible = %s "
                        "WHERE category_id = %s AND store_id = %s",
                        (sort_order, is_visible, new_id, _store_id()),
                    )
            except db.DatabaseError as e:
                errors.append(db.error_message(e))
            else:
                flash("分類已更新", "success")
                return redirect(url_for("store.admin_menu", _anchor=f"category-{new_id}"))

    return render_template("store/admin/category_form.html", form=form, errors=errors,
                           is_visible=is_visible, category_id=category_id)


@bp.route("/admin/categories/<int:category_id>/visibility", methods=["POST"])
@store_required
def admin_category_visibility(category_id):
    """隱藏分類取代刪除：隱藏後分類與其中品項都不會出現在顧客的菜單上。"""
    category = _own_category(category_id)
    visible = request.form.get("visible") == "1"
    db.execute("UPDATE menu_category SET is_visible = %s WHERE category_id = %s AND store_id = %s",
               (visible, category_id, _store_id()))
    if visible:
        flash(f"分類「{category['name']}」已重新顯示", "success")
    else:
        flash(f"分類「{category['name']}」已隱藏，其中的品項不會出現在菜單上", "success")
    return redirect(url_for("store.admin_menu", _anchor=f"category-{category_id}"))


# ---------------------------------------------------------------------
# 菜單管理：品項
# ---------------------------------------------------------------------

def _validate_item(form, errors, categories, item_id=0):
    """檢查品項資料，回傳轉成整數的分類編號、價格與排序。"""
    own_ids = {c["category_id"] for c in categories}
    raw = form["category_id"]
    category_id = int(raw) if re.fullmatch(r"[0-9]{1,9}", raw) else None
    if category_id not in own_ids:
        errors.append("請選擇分類")
        category_id = None
    check_text(errors, form["name"], 50, "品名", required=True)
    check_text(errors, form["description"], 255, "描述")
    price = parse_int(errors, form["price"], "價格", 1, 99999)
    check_image_url(errors, form["image_url"])
    sort_order = parse_int(errors, form["sort_order"] or "0", "排序", 0, 9999)
    if form["status"] not in ITEM_STATUSES:
        errors.append("請選擇供應狀態")

    if not errors and db.query_one(
        "SELECT 1 FROM menu_item "
        "WHERE store_id = %s AND category_id = %s AND name = %s AND item_id <> %s",
        (_store_id(), category_id, form["name"], item_id),
    ):
        errors.append("這個分類已經有同名的品項")
    return {"category_id": category_id, "price": price, "sort_order": sort_order}


@bp.route("/admin/items/new", methods=["GET", "POST"])
@store_required
def admin_item_new():
    categories = _own_categories()
    if not categories:
        flash("請先新增一個分類，再新增品項", "warning")
        return redirect(url_for("store.admin_category_new"))
    errors = []

    if request.method == "POST":
        form = form_values(ITEM_FIELDS)
        values = _validate_item(form, errors, categories)
        if not errors:
            try:
                db.execute(
                    """
                    INSERT INTO menu_item
                      (store_id, category_id, name, description, price, image_url, status,
                       sort_order)
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                    """,
                    (_store_id(), values["category_id"], form["name"],
                     form["description"] or None, values["price"], form["image_url"] or None,
                     form["status"], values["sort_order"]),
                )
            except db.DatabaseError as e:
                errors.append(db.error_message(e))
            else:
                flash(f"已新增品項「{form['name']}」", "success")
                return redirect(url_for("store.admin_menu",
                                        _anchor=f"category-{values['category_id']}"))
    else:
        own_ids = {c["category_id"] for c in categories}
        category_id = request.args.get("category_id", type=int)
        if category_id not in own_ids:
            category_id = categories[0]["category_id"]
        next_sort = db.query_one(
            "SELECT COALESCE(MAX(sort_order), 0) + 1 AS n FROM menu_item "
            "WHERE store_id = %s AND category_id = %s",
            (_store_id(), category_id),
        )["n"]
        form = {f: "" for f in ITEM_FIELDS}
        form.update(category_id=str(category_id), sort_order=str(next_sort), status="available")

    return render_template("store/admin/item_form.html", form=form, errors=errors,
                           categories=categories, item_id=None)


@bp.route("/admin/items/<int:item_id>/edit", methods=["GET", "POST"])
@store_required
def admin_item_edit(item_id):
    item = _own_item(item_id)
    categories = _own_categories()
    form = {f: "" if item[f] is None else str(item[f]) for f in ITEM_FIELDS}
    errors = []

    if request.method == "POST":
        form = form_values(ITEM_FIELDS)
        values = _validate_item(form, errors, categories, item_id)
        if not errors:
            try:
                db.execute(
                    """
                    UPDATE menu_item
                       SET category_id = %s, name = %s, description = %s, price = %s,
                           image_url = %s, status = %s, sort_order = %s
                     WHERE item_id = %s
                    """,
                    (values["category_id"], form["name"], form["description"] or None,
                     values["price"], form["image_url"] or None, form["status"],
                     values["sort_order"], item_id),
                )
            except db.DatabaseError as e:
                errors.append(db.error_message(e))
            else:
                flash("品項已更新", "success")
                return redirect(url_for("store.admin_menu",
                                        _anchor=f"category-{values['category_id']}"))

    return render_template("store/admin/item_form.html", form=form, errors=errors,
                           categories=categories, item_id=item_id)


@bp.route("/admin/items/<int:item_id>/status", methods=["POST"])
@store_required
def admin_item_status(item_id):
    """快速切換供應狀態；下架（hidden）取代刪除，歷史訂單仍參照得到這個品項。"""
    item = _own_item(item_id)
    status = request.form.get("status", "")
    if status not in ITEM_STATUSES:
        abort(400)
    db.execute("UPDATE menu_item SET status = %s WHERE item_id = %s", (status, item_id))
    flash(f"「{item['name']}」已改為{ITEM_STATUSES[status]}", "success")
    return redirect(url_for("store.admin_menu", _anchor=f"category-{item['category_id']}"))
