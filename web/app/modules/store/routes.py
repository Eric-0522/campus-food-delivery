"""店家模組的網址與處理邏輯 — 組員 B

這個模組的網址開頭是 /stores。

  前台（顧客）：本檔
    /stores/                         店家列表（?type=&campus=1&open=1 篩選）
    /stores/<id>                     店家資訊、菜單、最近評價；點餐小視窗與購物車見 static/menu.js
    /stores/<id>/cart           POST 前往結帳：重新檢查購物車後交給訂單模組（組員 C）

  後台（店家）：
    admin.py           登入、後台首頁、店家資料、菜單管理
    admin_orders.py    訂單、出餐、拒單
    admin_reports.py   評價、營收與熱銷統計

  模組內共用的小工具（CSRF 檢查、表單檢查）：見 helpers.py

購物車存在瀏覽器的 sessionStorage（每家店分開，只存品項編號、數量、備註），
伺服器不保存購物車；按下「前往結帳」時，menu.js 才把購物車轉成表單送到 submit_cart。
"""
import re

from flask import abort, current_app, flash, redirect, render_template, request, url_for

from app import auth, db

from . import bp
from . import helpers  # noqa: E402,F401  註冊 CSRF 檢查與模板工具
from . import admin  # noqa: E402,F401  註冊店家後台路由
from . import admin_orders, admin_reports  # noqa: E402,F401  後台：訂單與出餐、評價與營收
from .helpers import (
    CART_ITEM_MAX, CART_LINES_MAX, NOTE_MAX, STORE_TYPES, hours_text, normalize_note, parse_int,
)


# ---------------------------------------------------------------------
# 店家列表
# ---------------------------------------------------------------------

@bp.route("/")
def store_list():
    store_type = request.args.get("type", "")
    if store_type not in STORE_TYPES:
        store_type = ""
    campus_only = request.args.get("campus") == "1"
    open_only = request.args.get("open") == "1"

    # 篩選條件沒選時，對應的 %s 讓該條件恆成立，SQL 本身固定不變
    stores = db.query(
        """
        SELECT store_id, name, description, store_type, is_on_campus, image_url,
               open_time, close_time, is_accepting_orders, is_open_now,
               avg_rating, review_count, min_order_amount, delivery_fee, prep_minutes
        FROM v_store_list
        WHERE (%s = '' OR store_type = %s)
          AND (%s = 0 OR is_on_campus = TRUE)
          AND (%s = 0 OR is_open_now = 1)
        ORDER BY is_open_now DESC, avg_rating IS NULL, avg_rating DESC, name, store_id
        """,
        (store_type, store_type, int(campus_only), int(open_only)),
    )
    return render_template(
        "store/list.html", stores=stores,
        filters={"type": store_type, "campus": campus_only, "open": open_only},
    )


# ---------------------------------------------------------------------
# 店家頁（資訊、菜單、最近評價）
# ---------------------------------------------------------------------

def _active_store(store_id):
    """v_store_list 只有正常營業（active）的店家；停權或歇業的店家回傳 None。"""
    return db.query_one("SELECT * FROM v_store_list WHERE store_id = %s", (store_id,))


def _menu_rows(store_id):
    """v_menu 已排除隱藏的分類與下架的品項；今日售完的品項仍會列出（顯示但不能點）。"""
    return db.query(
        """
        SELECT category_id, category_name, item_id, item_name, description, price,
               image_url, item_status
        FROM v_menu
        WHERE store_id = %s
        ORDER BY category_sort, category_id, item_sort, item_id
        """,
        (store_id,),
    )


@bp.route("/<int:store_id>")
def store_menu(store_id):
    store = _active_store(store_id)
    if store is None:
        abort(404)

    categories = []
    for row in _menu_rows(store_id):
        if not categories or categories[-1]["category_id"] != row["category_id"]:
            # 不能用 "items" 當鍵：模板裡 c.items 會先拿到 dict 的 items 方法
            categories.append({"category_id": row["category_id"],
                               "name": row["category_name"], "item_list": []})
        categories[-1]["item_list"].append(row)

    # review 沒有店家欄位，透過訂單找到店家；不顯示會員姓名
    reviews = db.query(
        """
        SELECT rv.store_rating, rv.store_comment, rv.created_at
        FROM review rv
        JOIN orders o ON o.order_id = rv.order_id
        WHERE o.store_id = %s
        ORDER BY rv.created_at DESC, rv.review_id DESC
        LIMIT 5
        """,
        (store_id,),
    )

    user = auth.current_user()
    role = user["role"] if user else None
    last_order_id = None
    if role == "member":
        row = db.query_one(
            "SELECT MAX(order_id) AS last_id FROM orders WHERE member_id = %s AND store_id = %s",
            (user["id"], store_id),
        )
        last_order_id = row["last_id"]

    menu_url = url_for("store.store_menu", store_id=store_id)
    # 給 menu.js 的資料；模板用 |tojson 輸出，會跳脫 < > & ' 等字元
    cart_config = {
        "storeId": store_id,
        "minOrder": store["min_order_amount"],
        "deliveryFee": store["delivery_fee"],
        "isOpen": bool(store["is_open_now"]),
        "role": role,
        # 會員在這家店最新的訂單編號：比購物車建立時還新，代表已經下單，menu.js 會清空購物車
        "lastOrderId": last_order_id,
        "loginUrl": url_for("member.login", next=menu_url),
        "limits": {"itemQty": CART_ITEM_MAX, "lines": CART_LINES_MAX, "note": NOTE_MAX},
        "items": {
            str(item["item_id"]): {
                "name": item["item_name"],
                "description": item["description"] or "",
                "price": item["price"],
                "status": item["item_status"],
            }
            for c in categories for item in c["item_list"]
        },
    }
    return render_template(
        "store/menu.html", store=store, categories=categories, reviews=reviews,
        role=role, cart_config=cart_config,
    )


# ---------------------------------------------------------------------
# 前往結帳：重新檢查購物車後交給訂單模組（組員 C）
# ---------------------------------------------------------------------

def _parse_cart_form():
    """把表單的 item_id／quantity／note（三個欄位一組，可重複）轉成購物車。

    回傳 (lines, errors)；lines 是 [{"item_id", "quantity", "note"}]，
    同品項同備註的行會合併，備註只有空白時是 None。
    """
    errors = []
    item_ids = request.form.getlist("item_id")
    quantities = request.form.getlist("quantity")
    notes = request.form.getlist("note")

    if not item_ids:
        return [], ["購物車是空的"]
    if not len(item_ids) == len(quantities) == len(notes):
        return [], ["購物車資料不完整，請重新整理頁面後再試一次"]
    if len(item_ids) > CART_LINES_MAX:
        return [], [f"購物車最多 {CART_LINES_MAX} 項餐點"]

    merged = {}
    for raw_id, raw_qty, raw_note in zip(item_ids, quantities, notes):
        if not re.fullmatch(r"[0-9]{1,9}", raw_id):
            errors.append("購物車資料不完整，請重新整理頁面後再試一次")
            continue
        quantity = parse_int(errors, raw_qty, "數量", 1, CART_ITEM_MAX)
        note = normalize_note(raw_note)
        if len(note) > NOTE_MAX:
            errors.append(f"備註最多 {NOTE_MAX} 個字")
        if quantity is None or len(note) > NOTE_MAX:
            continue
        key = (int(raw_id), note)
        merged[key] = merged.get(key, 0) + quantity

    lines = [{"item_id": item_id, "quantity": qty, "note": note or None}
             for (item_id, note), qty in merged.items()]
    return lines, list(dict.fromkeys(errors))  # 相同訊息只留一次


def _check_cart(store, lines):
    """用資料庫裡的品項狀態與價格檢查購物車；回傳錯誤訊息清單。"""
    menu = {row["item_id"]: row for row in _menu_rows(store["store_id"])}
    errors = []
    totals = {}
    subtotal = 0
    for line in lines:
        item = menu.get(line["item_id"])
        if item is None:  # 不是這家店的、已下架或分類被隱藏
            errors.append("購物車中有餐點已下架，請重新整理頁面後再確認")
            continue
        if item["item_status"] != "available":
            errors.append(f"{item['item_name']} 今日已售完")
            continue
        totals[item["item_id"]] = totals.get(item["item_id"], 0) + line["quantity"]
        subtotal += item["price"] * line["quantity"]

    for item_id, total in totals.items():
        if total > CART_ITEM_MAX:
            errors.append(f"{menu[item_id]['item_name']} 最多點 {CART_ITEM_MAX} 份")

    if not errors and subtotal < store["min_order_amount"]:
        errors.append(f"餐點小計 NT$ {subtotal:,}，未達最低消費 NT$ {store['min_order_amount']:,}")
    return list(dict.fromkeys(errors))


def _find_begin_order():
    """取得訂單模組接手下單的函式；C 還沒寫好時回傳 None。

    約定：order 模組的 routes.py 提供
        begin_order(store_id, items) -> Flask 回應（通常是導向 C 的結帳頁）
    items 是已經通過 _check_cart 的購物車：
        [{"item_id": int, "quantity": int, "note": str 或 None}]
    價格與品名請 C 在建立訂單時再從資料庫讀取（寫入明細的快照）。
    """
    try:
        from app.modules.order.routes import begin_order
    except ImportError:
        current_app.logger.info("order.routes 尚未提供 begin_order，結帳功能暫不開放")
        return None
    return begin_order


@bp.route("/<int:store_id>/cart", methods=["POST"])
def submit_cart(store_id):
    menu_url = url_for("store.store_menu", store_id=store_id)

    # 不用 member_required：它會導回這個只接受 POST 的網址，改成登入後回到店家頁
    user = auth.current_user()
    if user is None:
        flash("請先登入會員再結帳，購物車內容會保留", "warning")
        return redirect(url_for("member.login", next=menu_url))
    if user["role"] != "member":
        flash("店家帳號不能點餐，請改用會員帳號登入", "warning")
        return redirect(menu_url)

    store = _active_store(store_id)
    if store is None:
        flash("這家店目前無法點餐", "warning")
        return redirect(url_for("store.store_list"))
    if not store["is_open_now"]:
        if store["is_accepting_orders"]:
            flash(f"目前休息中，營業時間 {hours_text(store['open_time'], store['close_time'])}",
                  "warning")
        else:
            flash("店家目前暫停接單", "warning")
        return redirect(menu_url)

    lines, errors = _parse_cart_form()
    if not errors:
        errors = _check_cart(store, lines)
    if errors:
        for message in errors:
            flash(message, "danger")
        return redirect(menu_url)

    begin_order = _find_begin_order()
    if begin_order is None:
        flash("結帳功能尚未開放", "warning")
        return redirect(menu_url)
    return begin_order(store_id, lines)
