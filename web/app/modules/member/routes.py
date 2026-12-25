"""會員模組的網址與處理邏輯 — 組員 A

  /member/register                     註冊
  /member/login                        登入（登出用全站共用的 /logout）
  /member/profile                      個人資料
  /member/profile/edit                 修改個人資料
  /member/password                     修改密碼
  /member/deactivate              POST 註銷帳號（軟刪除）
  /member/addresses                    地址列表
  /member/addresses/new                新增地址
  /member/addresses/<id>/edit          編輯地址
  /member/addresses/<id>/default  POST 設為預設地址（sp_set_default_address）
  /member/addresses/<id>/delete   POST 刪除地址（sp_delete_address）
"""
import re

from flask import abort, flash, redirect, render_template, request, session, url_for

from app import auth, db

from . import bp

EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
PHONE_RE = re.compile(r"^09[0-9]{8}$")
PASSWORD_MIN, PASSWORD_MAX = 8, 72  # bcrypt 最多只處理 72 個位元組

CITIES = [
    "臺北市", "新北市", "桃園市", "臺中市", "臺南市", "高雄市", "基隆市", "新竹市", "嘉義市",
    "新竹縣", "苗栗縣", "彰化縣", "南投縣", "雲林縣", "嘉義縣", "屏東縣", "宜蘭縣", "花蓮縣",
    "臺東縣", "澎湖縣", "金門縣", "連江縣",
]
ADDRESS_LABELS = ["宿舍", "系館", "研究室", "社辦", "家", "租屋", "其他"]

PROFILE_FIELDS = ("name", "phone", "student_id")
ADDRESS_FIELDS = ("label", "recipient_name", "recipient_phone", "city", "district",
                  "street_address", "building_room", "delivery_note")


# ---------------------------------------------------------------------
# 共用小工具
# ---------------------------------------------------------------------

def _form(fields):
    """從表單取出欄位並去掉前後空白。"""
    return {f: request.form.get(f, "").strip() for f in fields}


def _max_len(errors, value, limit, label):
    if len(value) > limit:
        errors.append(f"{label}最多 {limit} 個字")


def _validate_profile(form, errors):
    if not form["name"]:
        errors.append("請填寫姓名")
    _max_len(errors, form["name"], 50, "姓名")
    if not PHONE_RE.match(form["phone"]):
        errors.append("手機格式應為 09 開頭的 10 位數字")
    _max_len(errors, form["student_id"], 20, "學號")


def _validate_password(password, confirm, errors, label="密碼"):
    if not PASSWORD_MIN <= len(password) <= PASSWORD_MAX:
        errors.append(f"{label}長度須為 {PASSWORD_MIN}～{PASSWORD_MAX} 個字元")
    if password != confirm:
        errors.append(f"兩次輸入的{label}不一致")


def _duplicate_errors(errors, email=None, phone=None, student_id=None, exclude_id=0):
    """檢查 Email、手機、學號是否已被其他會員使用（exclude_id 為自己的編號）。"""
    row = db.query_one(
        """
        SELECT COALESCE(SUM(email = %s), 0)      AS email_taken,
               COALESCE(SUM(phone = %s), 0)      AS phone_taken,
               COALESCE(SUM(student_id = %s), 0) AS student_id_taken
        FROM member
        WHERE member_id <> %s
        """,
        (email, phone, student_id or None, exclude_id),
    )
    if row["email_taken"]:
        errors.append("這個 Email 已經註冊過")
    if row["phone_taken"]:
        errors.append("這個手機號碼已被其他會員使用")
    if row["student_id_taken"]:
        errors.append("這個學號已被其他會員使用")


def _validate_address(form, errors):
    if not form["label"]:
        form["label"] = "其他"
    _max_len(errors, form["label"], 20, "地址標籤")
    if not form["recipient_name"]:
        errors.append("請填寫收件人姓名")
    _max_len(errors, form["recipient_name"], 50, "收件人姓名")
    if not PHONE_RE.match(form["recipient_phone"]):
        errors.append("收件人電話格式應為 09 開頭的 10 位數字")
    if form["city"] not in CITIES:
        errors.append("請選擇縣市")
    if not form["district"]:
        errors.append("請填寫行政區")
    _max_len(errors, form["district"], 10, "行政區")
    if not form["street_address"]:
        errors.append("請填寫街道地址")
    _max_len(errors, form["street_address"], 100, "街道地址")
    _max_len(errors, form["building_room"], 50, "大樓與房號")
    _max_len(errors, form["delivery_note"], 100, "配送備註")


def _get_own_address(address_id):
    """取得目前會員自己的地址；不是自己的或不存在就回傳 404。"""
    row = db.query_one(
        "SELECT * FROM member_address WHERE address_id = %s AND member_id = %s",
        (address_id, auth.current_user()["id"]),
    )
    if row is None:
        abort(404)
    return row


def _sync_own_phone(cur, member_id, names, phone):
    """把收件人是會員本人的地址都改成同一支電話，回傳更新筆數；其他收件人不受影響。"""
    cur.execute(
        "UPDATE member_address SET recipient_phone = %s "
        "WHERE member_id = %s AND recipient_name IN %s AND recipient_phone <> %s",
        (phone, member_id, names, phone),
    )
    return cur.rowcount


def _synced_message(message, synced):
    return f"{message}，並同步更新 {synced} 個地址的收件人電話" if synced else message


# ---------------------------------------------------------------------
# 註冊、登入、登出
# ---------------------------------------------------------------------

@bp.route("/register", methods=["GET", "POST"])
def register():
    if auth.current_user():
        return redirect(url_for("member.profile"))

    form = {"email": "", "name": "", "phone": "", "student_id": ""}
    errors = []
    if request.method == "POST":
        form = _form(("email",) + PROFILE_FIELDS)
        form["email"] = form["email"].lower()
        password = request.form.get("password", "")

        if not EMAIL_RE.match(form["email"]):
            errors.append("Email 格式不正確")
        _max_len(errors, form["email"], 100, "Email")
        _validate_password(password, request.form.get("password_confirm", ""), errors)
        _validate_profile(form, errors)
        if not errors:
            _duplicate_errors(errors, form["email"], form["phone"], form["student_id"])

        if not errors:
            try:
                member_id = db.execute(
                    """
                    INSERT INTO member (email, password_hash, name, phone, student_id)
                    VALUES (%s, %s, %s, %s, %s)
                    """,
                    (form["email"], auth.hash_password(password), form["name"],
                     form["phone"], form["student_id"] or None),
                )
            except db.DatabaseError as e:
                errors.append(db.error_message(e))
            else:
                auth.login("member", member_id, form["name"])
                flash("註冊成功！先新增一個外送地址吧。", "success")
                return redirect(url_for("member.address_new"))

    return render_template("member/register.html", form=form, errors=errors)


@bp.route("/login", methods=["GET", "POST"])
def login():
    email = request.args.get("email", "")
    if request.method == "POST":
        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")

        row = db.query_one(
            "SELECT member_id, name, password_hash, status FROM member WHERE email = %s",
            (email,),
        )
        if row is None or not auth.check_password(password, row["password_hash"]):
            flash("Email 或密碼錯誤", "danger")
        elif row["status"] != "active":
            flash("這個帳號已停權或註銷，無法登入", "danger")
        else:
            db.execute("UPDATE member SET last_login_at = NOW() WHERE member_id = %s",
                       (row["member_id"],))
            auth.login("member", row["member_id"], row["name"])
            flash(f"歡迎回來，{row['name']}", "success")
            return redirect(auth.safe_next_url(url_for("member.profile")))

    return render_template("member/login.html", email=email,
                           next=request.values.get("next", ""))


# ---------------------------------------------------------------------
# 個人資料
# ---------------------------------------------------------------------

@bp.route("/profile")
@auth.member_required
def profile():
    info = db.query_one("SELECT * FROM v_member_profile WHERE member_id = %s",
                        (auth.current_user()["id"],))
    return render_template("member/profile.html", info=info)


@bp.route("/profile/edit", methods=["GET", "POST"])
@auth.member_required
def profile_edit():
    member_id = auth.current_user()["id"]
    member = db.query_one("SELECT email, name, phone, student_id FROM member WHERE member_id = %s",
                          (member_id,))
    form = {f: member[f] or "" for f in PROFILE_FIELDS}
    errors = []

    if request.method == "POST":
        form = _form(PROFILE_FIELDS)
        _validate_profile(form, errors)
        if not errors:
            _duplicate_errors(errors, phone=form["phone"], student_id=form["student_id"],
                              exclude_id=member_id)
        if not errors:
            try:
                synced = 0
                # 會員資料和地址電話放在同一個交易，避免只更新一半
                with db.transaction() as cur:
                    cur.execute(
                        "UPDATE member SET name = %s, phone = %s, student_id = %s WHERE member_id = %s",
                        (form["name"], form["phone"], form["student_id"] or None, member_id),
                    )
                    if form["phone"] != member["phone"]:
                        # 姓名可能同時修改，所以新、舊姓名都算本人
                        synced = _sync_own_phone(cur, member_id, (member["name"], form["name"]),
                                                 form["phone"])
            except db.DatabaseError as e:
                errors.append(db.error_message(e))
            else:
                session["name"] = form["name"]   # 讓頁首顯示新名字
                flash(_synced_message("個人資料已更新", synced), "success")
                return redirect(url_for("member.profile"))

    return render_template("member/profile_edit.html", form=form, email=member["email"],
                           errors=errors)


@bp.route("/password", methods=["GET", "POST"])
@auth.member_required
def change_password():
    member_id = auth.current_user()["id"]
    errors = []
    if request.method == "POST":
        current = request.form.get("current_password", "")
        new = request.form.get("new_password", "")
        row = db.query_one("SELECT password_hash FROM member WHERE member_id = %s", (member_id,))

        if not auth.check_password(current, row["password_hash"]):
            errors.append("目前的密碼不正確")
        _validate_password(new, request.form.get("new_password_confirm", ""), errors, "新密碼")
        if not errors and current == new:
            errors.append("新密碼不能和目前的密碼相同")

        if not errors:
            db.execute("UPDATE member SET password_hash = %s WHERE member_id = %s",
                       (auth.hash_password(new), member_id))
            flash("密碼已更新", "success")
            return redirect(url_for("member.profile"))

    return render_template("member/password.html", errors=errors)


@bp.route("/deactivate", methods=["POST"])
@auth.member_required
def deactivate():
    """註銷帳號：只把狀態改成 deleted（軟刪除），歷史訂單仍保留。"""
    member_id = auth.current_user()["id"]
    row = db.query_one("SELECT password_hash FROM member WHERE member_id = %s", (member_id,))
    if not auth.check_password(request.form.get("password", ""), row["password_hash"]):
        flash("密碼不正確，帳號沒有註銷", "danger")
        return redirect(url_for("member.profile"))

    active_orders = db.query_one(
        "SELECT COUNT(*) AS n FROM orders WHERE member_id = %s AND status IN ('pending', 'confirmed')",
        (member_id,),
    )["n"]
    if active_orders:
        flash(f"還有 {active_orders} 筆進行中的訂單，完成或取消後才能註銷帳號", "danger")
        return redirect(url_for("member.profile"))

    db.execute("UPDATE member SET status = 'deleted' WHERE member_id = %s", (member_id,))
    auth.logout()
    flash("帳號已註銷，謝謝你的使用", "success")
    return redirect(url_for("index"))


# ---------------------------------------------------------------------
# 地址管理
# ---------------------------------------------------------------------

@bp.route("/addresses")
@auth.member_required
def addresses():
    rows = db.query(
        """
        SELECT address_id, label, recipient_name, recipient_phone,
               CONCAT_WS(' ', city, district, street_address, building_room) AS full_address,
               delivery_note, is_default
        FROM member_address
        WHERE member_id = %s
        ORDER BY is_default DESC, created_at DESC, address_id DESC
        """,
        (auth.current_user()["id"],),
    )
    return render_template("member/addresses.html", addresses=rows)


@bp.route("/addresses/new", methods=["GET", "POST"])
@auth.member_required
def address_new():
    member_id = auth.current_user()["id"]
    # 電話優先帶入本人地址目前使用的號碼，避免新增時把其他地址同步回舊電話
    me = db.query_one(
        """
        SELECT m.name,
               COALESCE((SELECT a.recipient_phone FROM member_address a
                         WHERE a.member_id = m.member_id AND a.recipient_name = m.name
                         ORDER BY a.address_id DESC LIMIT 1), m.phone) AS phone
        FROM member m
        WHERE m.member_id = %s
        """,
        (member_id,),
    )
    errors = []

    if request.method == "POST":
        form = _form(ADDRESS_FIELDS)
        set_default = bool(request.form.get("set_default"))
        _validate_address(form, errors)
        if not errors:
            try:
                synced = 0
                # 要設為預設時，先取消舊的預設再新增，兩步放在同一個交易
                with db.transaction() as cur:
                    if set_default:
                        cur.execute(
                            "UPDATE member_address SET is_default = FALSE "
                            "WHERE member_id = %s AND is_default = TRUE",
                            (member_id,),
                        )
                    cur.execute(
                        """
                        INSERT INTO member_address
                          (member_id, label, recipient_name, recipient_phone, city, district,
                           street_address, building_room, delivery_note, is_default)
                        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                        """,
                        (member_id, form["label"], form["recipient_name"], form["recipient_phone"],
                         form["city"], form["district"], form["street_address"],
                         form["building_room"] or None, form["delivery_note"] or None,
                         set_default),
                    )
                    if form["recipient_name"] == me["name"]:
                        synced = _sync_own_phone(cur, member_id, (me["name"],),
                                                 form["recipient_phone"])
            except db.DatabaseError as e:
                errors.append(db.error_message(e))
            else:
                flash(_synced_message("地址已新增", synced), "success")
                return redirect(url_for("member.addresses"))
    else:
        # 預先帶入會員本人的姓名、手機
        form = {f: "" for f in ADDRESS_FIELDS}
        form.update(recipient_name=me["name"], recipient_phone=me["phone"], city="臺北市")
        set_default = False

    has_address = db.query_one("SELECT COUNT(*) AS n FROM member_address WHERE member_id = %s",
                               (member_id,))["n"] > 0
    return render_template("member/address_form.html", form=form, errors=errors,
                           set_default=set_default, is_default=False, is_first=not has_address,
                           my_name=me["name"],
                           cities=CITIES, labels=ADDRESS_LABELS, address_id=None)


@bp.route("/addresses/<int:address_id>/edit", methods=["GET", "POST"])
@auth.member_required
def address_edit(address_id):
    member_id = auth.current_user()["id"]
    address = _get_own_address(address_id)
    my_name = db.query_one("SELECT name FROM member WHERE member_id = %s", (member_id,))["name"]
    form = {f: address[f] or "" for f in ADDRESS_FIELDS}
    errors = []
    set_default = False

    if request.method == "POST":
        form = _form(ADDRESS_FIELDS)
        set_default = bool(request.form.get("set_default"))
        _validate_address(form, errors)
        if not errors:
            try:
                synced = 0
                with db.transaction() as cur:
                    cur.execute(
                        """
                        UPDATE member_address
                           SET label = %s, recipient_name = %s, recipient_phone = %s, city = %s,
                               district = %s, street_address = %s, building_room = %s,
                               delivery_note = %s
                         WHERE address_id = %s AND member_id = %s
                        """,
                        (form["label"], form["recipient_name"], form["recipient_phone"],
                         form["city"], form["district"], form["street_address"],
                         form["building_room"] or None, form["delivery_note"] or None,
                         address_id, member_id),
                    )
                    # 只有電話（或收件人）真的改了才同步，單純改地址內容不影響其他地址
                    changed = (form["recipient_phone"] != address["recipient_phone"]
                               or form["recipient_name"] != address["recipient_name"])
                    if changed and form["recipient_name"] == my_name:
                        synced = _sync_own_phone(cur, member_id, (my_name,),
                                                 form["recipient_phone"])
                if set_default and not address["is_default"]:
                    db.call_proc("sp_set_default_address", (member_id, address_id))
            except db.DatabaseError as e:
                errors.append(db.error_message(e))
            else:
                flash(_synced_message("地址已更新", synced), "success")
                return redirect(url_for("member.addresses"))

    return render_template("member/address_form.html", form=form, errors=errors,
                           set_default=set_default, is_default=address["is_default"],
                           is_first=False, my_name=my_name, cities=CITIES, labels=ADDRESS_LABELS,
                           address_id=address_id)


@bp.route("/addresses/<int:address_id>/default", methods=["POST"])
@auth.member_required
def address_set_default(address_id):
    try:
        db.call_proc("sp_set_default_address", (auth.current_user()["id"], address_id))
        flash("已設為預設地址", "success")
    except db.DatabaseError as e:
        flash(db.error_message(e), "danger")
    return redirect(url_for("member.addresses"))


@bp.route("/addresses/<int:address_id>/delete", methods=["POST"])
@auth.member_required
def address_delete(address_id):
    try:
        db.call_proc("sp_delete_address", (auth.current_user()["id"], address_id))
        flash("地址已刪除", "success")
    except db.DatabaseError as e:
        flash(db.error_message(e), "danger")
    return redirect(url_for("member.addresses"))
