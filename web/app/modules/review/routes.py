"""評價與優惠券模組 — 組員 E"""

import secrets

from flask import (
    render_template,
    request,
    redirect,
    url_for,
    flash,
    session,
    current_app,
)

from app import db, auth
from . import bp


# =====================================
# 1. 查詢待評價訂單
# =====================================

@bp.route("/")
@auth.member_required
def index():
    member_id = auth.current_user()["id"]

    orders = db.query("""
        SELECT
            o.order_id,
            s.name AS store_name,
            o.created_at,
            o.completed_at
        FROM orders o
        JOIN store s
            ON s.store_id = o.store_id
        LEFT JOIN review r
            ON r.order_id = o.order_id
        WHERE o.member_id = %s
            AND o.status = 'completed'
            AND r.review_id IS NULL
        ORDER BY o.completed_at DESC
    """, (member_id,))

    if "review_csrf_token" not in session:
        session["review_csrf_token"] = secrets.token_hex(32)

    # 查詢尚未評價的外送任務
    deliveries = db.query("""
        SELECT
            d.delivery_id,
            d.order_id,
            dv.name AS driver_name,
            d.delivered_at,
            s.name AS store_name
        FROM delivery d
        JOIN orders o
            ON o.order_id = d.order_id
        JOIN store s
            ON s.store_id = o.store_id
                    JOIN driver dv
            ON dv.driver_id = d.driver_id
        LEFT JOIN delivery_review dr
            ON dr.delivery_id = d.delivery_id
        WHERE o.member_id = %s
            AND d.status = 'delivered'
            AND dr.delivery_review_id IS NULL
        ORDER BY d.delivered_at DESC
    """, (member_id,))

        # 查詢會員的歷史店家評價
    store_reviews = db.query("""
        SELECT
            r.review_id,
            r.order_id,
            s.name AS store_name,
            r.store_rating,
            r.store_comment,
            r.created_at
        FROM review r
        JOIN orders o
            ON o.order_id = r.order_id
        JOIN store s
            ON s.store_id = o.store_id
        WHERE o.member_id = %s
        ORDER BY r.created_at DESC
    """, (member_id,))

    # 查詢會員的歷史外送員評價
    driver_reviews = db.query("""
        SELECT
            dr.delivery_review_id,
            d.delivery_id,
            d.order_id,
            dv.name AS driver_name,
            s.name AS store_name,
            dr.driver_rating,
            dr.driver_comment,
            dr.created_at
        FROM delivery_review dr
        JOIN delivery d
            ON d.delivery_id = dr.delivery_id
        JOIN orders o
            ON o.order_id = d.order_id
        JOIN store s
            ON s.store_id = o.store_id
        LEFT JOIN driver dv
            ON dv.driver_id = d.driver_id
        WHERE o.member_id = %s
        ORDER BY dr.created_at DESC
    """, (member_id,))

    return render_template(
        "review/index.html",
        orders=orders,
        deliveries=deliveries,
        store_reviews=store_reviews,
        driver_reviews=driver_reviews
    )

# =====================================
# 2. 新增店家評價
# =====================================

@bp.route("/store/<int:order_id>", methods=["POST"])
@auth.member_required
def create_store_review(order_id):
    member_id = auth.current_user()["id"]

    # 防止跨站偽造請求
    token = request.form.get("csrf_token", "")
    expected = session.get("review_csrf_token", "")

    if not expected or not secrets.compare_digest(
        token.encode(), expected.encode()
    ):
        flash("表單驗證失敗，請重新操作。", "danger")
        return redirect(url_for(".index"))

    # 取得表單資料
    rating = request.form.get("store_rating", type=int)
    comment = request.form.get("store_comment", "").strip()

    # 檢查評分範圍
    if rating is None or not 1 <= rating <= 5:
        flash("請選擇 1～5 分的評分。", "danger")
        return redirect(url_for(".index"))

    try:
        with db.transaction() as cur:

            # 確認是自己的訂單，且訂單已完成
            cur.execute("""
                SELECT order_id
                FROM orders
                WHERE order_id = %s
                    AND member_id = %s
                    AND status = 'completed'
                FOR UPDATE
            """, (order_id, member_id))

            if cur.fetchone() is None:
                flash("此訂單不符合評價資格。", "danger")
                return redirect(url_for(".index"))

            # 確認尚未評價
            cur.execute("""
                SELECT review_id
                FROM review
                WHERE order_id = %s
            """, (order_id,))

            if cur.fetchone() is not None:
                flash("此訂單已經評價過了。", "warning")
                return redirect(url_for(".index"))

            # 新增店家評價
            cur.execute("""
                INSERT INTO review (
                    order_id,
                    store_rating,
                    store_comment
                )
                VALUES (%s, %s, %s)
            """, (order_id, rating, comment or None))

        flash("店家評價成功！", "success")

    except db.DatabaseError as exc:
        current_app.logger.exception("新增店家評價失敗")

        if exc.args and exc.args[0] == 1062:
            flash("此訂單已經評價過了。", "warning")
        else:
            flash("評價儲存失敗，請稍後再試。", "danger")

    return redirect(url_for(".index"))

# =====================================
# 3. 新增外送員評價
# =====================================

@bp.route("/driver/<int:delivery_id>", methods=["POST"])
@auth.member_required
def create_driver_review(delivery_id):
    member_id = auth.current_user()["id"]

    # 表單安全驗證
    token = request.form.get("csrf_token", "")
    expected = session.get("review_csrf_token", "")

    if not expected or not secrets.compare_digest(
        token.encode(), expected.encode()
    ):
        flash("表單驗證失敗，請重新操作。", "danger")
        return redirect(url_for(".index"))

    # 取得評分及評論
    rating = request.form.get("driver_rating", type=int)
    comment = request.form.get("driver_comment", "").strip()

    # 檢查評分範圍
    if rating is None or not 1 <= rating <= 5:
        flash("請選擇 1～5 分的評分。", "danger")
        return redirect(url_for(".index"))

    try:
        with db.transaction() as cur:

            # 確認外送任務屬於登入會員
            # 且外送狀態必須為已送達
            cur.execute("""
                SELECT d.delivery_id
                FROM delivery d
                JOIN orders o
                    ON o.order_id = d.order_id
                WHERE d.delivery_id = %s
                    AND o.member_id = %s
                    AND d.status = 'delivered'
                FOR UPDATE
            """, (delivery_id, member_id))

            if cur.fetchone() is None:
                flash("此外送任務不符合評價資格。", "danger")
                return redirect(url_for(".index"))

            # 檢查是否已經評價
            cur.execute("""
                SELECT delivery_review_id
                FROM delivery_review
                WHERE delivery_id = %s
            """, (delivery_id,))

            if cur.fetchone() is not None:
                flash("此外送任務已經評價過了。", "warning")
                return redirect(url_for(".index"))

            # 新增外送員評價
            cur.execute("""
                INSERT INTO delivery_review (
                    delivery_id,
                    driver_rating,
                    driver_comment
                )
                VALUES (%s, %s, %s)
            """, (delivery_id, rating, comment or None))

        flash("外送員評價成功！", "success")

    except db.DatabaseError as exc:
        current_app.logger.exception("新增外送員評價失敗")

        if exc.args and exc.args[0] == 1062:
            flash("此外送任務已經評價過了。", "warning")
        else:
            flash("外送評價儲存失敗，請稍後再試。", "danger")

    return redirect(url_for(".index"))

# =====================================
# 4. 優惠券資格驗證
# =====================================

def check_coupon(coupon_code, subtotal):

    if not coupon_code or len(coupon_code) > 30:
        return {
            "ok": False,
            "message": "請輸入有效的優惠代碼。"
        }

    if subtotal is None or subtotal < 0:
        return {
            "ok": False,
            "message": "請輸入正確的餐點小計。"
        }

    coupon = db.query_one("""
        SELECT
            coupon_id,
            coupon_code,
            coupon_name,
            discount_amount,
            min_order_amount,
            is_active,
            CASE
                WHEN NOW() < start_at THEN 'not_started'
                WHEN NOW() >= end_at THEN 'expired'
                ELSE 'valid'
            END AS time_status
        FROM coupon
        WHERE coupon_code = %s
    """, (coupon_code,))

    # 確認優惠券存在
    if coupon is None:
        return {
            "ok": False,
            "message": "優惠代碼不存在。"
        }

    # 確認優惠券已啟用
    if not coupon["is_active"]:
        return {
            "ok": False,
            "message": "此優惠券已停用。"
        }

    # 確認生效時間
    if coupon["time_status"] == "not_started":
        return {
            "ok": False,
            "message": "此優惠券尚未生效。"
        }

    # 確認是否過期
    if coupon["time_status"] == "expired":
        return {
            "ok": False,
            "message": "此優惠券已過期。"
        }

    # 確認最低消費
    if subtotal < coupon["min_order_amount"]:
        return {
            "ok": False,
            "message": (
                f"餐點小計須達 "
                f"{coupon['min_order_amount']} 元。"
            )
        }

    # 試算折抵金額，避免餐點金額為負數
    discount = min(coupon["discount_amount"], subtotal)

    return {
        "ok": True,
        "message": "優惠券可以使用！",
        "coupon_id": coupon["coupon_id"],
        "coupon_name": coupon["coupon_name"],
        "subtotal": subtotal,
        "discount_amount": discount,
        "net_subtotal": subtotal - discount
    }


# =====================================
# 5. 優惠券列表及折抵試算
# =====================================

@bp.route("/coupons", methods=["GET", "POST"])
@auth.member_required
def coupons():

    # 查詢目前有效且已啟用的優惠券
    available_coupons = db.query("""
        SELECT
            coupon_id,
            coupon_code,
            coupon_name,
            discount_amount,
            min_order_amount,
            start_at,
            end_at
        FROM coupon
        WHERE is_active = 1
            AND start_at <= NOW()
            AND NOW() < end_at
        ORDER BY end_at, coupon_id
    """)

    if "review_csrf_token" not in session:
        session["review_csrf_token"] = secrets.token_hex(32)

    result = None
    code = ""
    subtotal_text = ""

    if request.method == "POST":

        code = request.form.get("coupon_code", "").strip()
        subtotal_text = request.form.get("subtotal", "")
        subtotal = request.form.get("subtotal", type=int)

        token = request.form.get("csrf_token", "")
        expected = session.get("review_csrf_token", "")

        if not expected or not secrets.compare_digest(
            token.encode(), expected.encode()
        ):
            result = {
                "ok": False,
                "message": "表單驗證失敗，請重新操作。"
            }
        else:
            result = check_coupon(code, subtotal)

    # 查詢目前登入會員的優惠券使用統計
    member_id = auth.current_user()["id"]

    usage_stats = db.query("""
        SELECT
            c.coupon_id,
            c.coupon_code,
            c.coupon_name,
            COUNT(o.order_id) AS used_count,
            SUM(o.discount_amount) AS total_discount
        FROM orders o
        JOIN coupon c
            ON c.coupon_id = o.coupon_id
        WHERE o.member_id = %s
            AND o.status = 'completed'
            AND o.payment_status = 'success'
        GROUP BY
            c.coupon_id,
            c.coupon_code,
            c.coupon_name
        ORDER BY used_count DESC, c.coupon_id
    """, (member_id,))

    total_used = sum(
        row["used_count"] for row in usage_stats
    )

    total_saved = sum(
        row["total_discount"] for row in usage_stats
    )

    return render_template(
        "review/coupons.html",
        coupons=available_coupons,
        result=result,
        code=code,
        subtotal=subtotal_text,
        usage_stats=usage_stats,
        total_used=total_used,
        total_saved=total_saved
    )