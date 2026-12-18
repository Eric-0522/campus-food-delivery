"""店家後台：評價與營收統計 — 組員 B

  /stores/admin/reviews                  店家評價（平均、星等分布、每則評價；?page=）
  /stores/admin/stats                    營收與熱銷前 3 名（?period=today|7d|30d|all）

review 表沒有店家編號，透過 orders.store_id 找到店家；不顯示會員資料。
營收的定義與 db/queries/04_queries.sql 的 Q6 相同：只算已完成的訂單，以餐點小計計算
（不扣優惠券折抵、不含外送費）；熱銷排行沿用 Q7 的 ROW_NUMBER() 寫法。
期間以訂單的完成時間（completed_at）計算。
"""
from flask import render_template, request

from app import db

from . import bp
from .admin import _store_id, store_required
from .helpers import PAGE_SIZE, page_number

# 期間：(標題, 天數；0 代表全部)。「近 7 天」含今天
PERIODS = {"today": ("今天", 1), "7d": ("近 7 天", 7), "30d": ("近 30 天", 30), "all": ("全部", 0)}


@bp.route("/admin/reviews")
@store_required
def admin_reviews():
    store_id = _store_id()
    summary = db.query_one(
        """
        SELECT COUNT(*)                        AS total,
               ROUND(AVG(r.store_rating), 1)   AS avg_rating,
               COALESCE(SUM(r.store_rating = 5), 0) AS s5,
               COALESCE(SUM(r.store_rating = 4), 0) AS s4,
               COALESCE(SUM(r.store_rating = 3), 0) AS s3,
               COALESCE(SUM(r.store_rating = 2), 0) AS s2,
               COALESCE(SUM(r.store_rating = 1), 0) AS s1
        FROM review r
        JOIN orders o ON o.order_id = r.order_id
        WHERE o.store_id = %s
        """,
        (store_id,),
    )
    total = summary["total"]
    distribution = [
        {"stars": n, "count": int(summary[f"s{n}"]),
         "percent": round(summary[f"s{n}"] * 100 / total) if total else 0}
        for n in (5, 4, 3, 2, 1)
    ]

    page, pages = page_number(total)
    reviews = db.query(
        """
        SELECT r.review_id, r.order_id, r.store_rating, r.store_comment, r.created_at
        FROM review r
        JOIN orders o ON o.order_id = r.order_id
        WHERE o.store_id = %s
        ORDER BY r.created_at DESC, r.review_id DESC
        LIMIT %s OFFSET %s
        """,
        (store_id, PAGE_SIZE, (page - 1) * PAGE_SIZE),
    )
    return render_template("store/admin/reviews.html", summary=summary,
                           distribution=distribution, reviews=reviews, page=page, pages=pages)


@bp.route("/admin/stats")
@store_required
def admin_stats():
    store_id = _store_id()
    period = request.args.get("period", "7d")
    if period not in PERIODS:
        period = "7d"
    days = PERIODS[period][1]

    # days = 0 時條件恆成立（全部）；否則從 (days - 1) 天前的 0 點起算
    revenue = db.query_one(
        """
        SELECT COUNT(*)                          AS completed_orders,
               COALESCE(SUM(v.item_subtotal), 0) AS revenue
        FROM v_order_summary v
        JOIN orders o ON o.order_id = v.order_id
        WHERE v.store_id = %s AND v.status = 'completed'
          AND (%s = 0 OR o.completed_at >= CURDATE() - INTERVAL (%s - 1) DAY)
        """,
        (store_id, days, days),
    )
    top_items = db.query(
        """
        SELECT ranking, item_name, total_quantity, total_sales
        FROM (
          SELECT i.name                         AS item_name,
                 SUM(d.quantity)                AS total_quantity,
                 SUM(d.unit_price * d.quantity) AS total_sales,
                 ROW_NUMBER() OVER (ORDER BY SUM(d.quantity) DESC, i.item_id) AS ranking
          FROM order_detail d
          JOIN orders o    ON o.order_id = d.order_id AND o.status = 'completed'
          JOIN menu_item i ON i.item_id  = d.item_id
          WHERE o.store_id = %s
            AND (%s = 0 OR o.completed_at >= CURDATE() - INTERVAL (%s - 1) DAY)
          GROUP BY i.item_id, i.name
        ) ranked
        WHERE ranking <= 3
        ORDER BY ranking
        """,
        (store_id, days, days),
    )
    return render_template("store/admin/stats.html", periods=PERIODS, period=period,
                           revenue=revenue, top_items=top_items)
