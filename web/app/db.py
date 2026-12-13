"""資料庫連線與查詢工具（全組共用，請勿各自另寫連線程式）。

使用方式：

    from app import db

    rows = db.query("SELECT * FROM v_store_list WHERE store_type = %s", ("drink",))
    row  = db.query_one("SELECT * FROM member WHERE member_id = %s", (member_id,))
    new_id = db.execute("INSERT INTO review (order_id, store_rating) VALUES (%s, %s)",
                        (order_id, rating))
    db.call_proc("sp_accept_delivery", (driver_id, delivery_id))

    # 多個 SQL 要一起成功或一起失敗時，用交易：
    with db.transaction() as cur:
        cur.execute("INSERT INTO orders (...) VALUES (...)", (...))
        order_id = cur.lastrowid
        cur.execute("INSERT INTO order_detail (...) VALUES (...)", (...))

重要：SQL 裡的參數一律用 %s 佔位，再把值放在第二個參數傳入。
      不要用 f-string 或字串相加組 SQL，否則會有 SQL Injection 漏洞。
"""
from contextlib import contextmanager

import pymysql
from flask import current_app, g

# 讓各模組可以用 db.DatabaseError 捕捉資料庫錯誤
DatabaseError = pymysql.MySQLError


def get_db():
    """取得這次請求使用的資料庫連線（同一個請求內共用一條連線）。"""
    if "db" not in g:
        cfg = current_app.config
        g.db = pymysql.connect(
            host=cfg["DB_HOST"],
            port=cfg["DB_PORT"],
            user=cfg["DB_USER"],
            password=cfg["DB_PASSWORD"],
            database=cfg["DB_NAME"],
            charset="utf8mb4",
            cursorclass=pymysql.cursors.DictCursor,  # 查詢結果是 dict：row["name"]
            autocommit=False,
            init_command="SET time_zone = '+08:00'",
        )
    return g.db


def close_db(error=None):
    conn = g.pop("db", None)
    if conn is not None:
        conn.close()


def query(sql, params=None):
    """執行 SELECT，回傳所有資料列（list of dict）。"""
    with get_db().cursor() as cur:
        cur.execute(sql, params)
        return cur.fetchall()


def query_one(sql, params=None):
    """執行 SELECT，只回傳第一列（dict）；查不到時回傳 None。"""
    with get_db().cursor() as cur:
        cur.execute(sql, params)
        return cur.fetchone()


def execute(sql, params=None):
    """執行 INSERT／UPDATE／DELETE 並立即 commit，回傳新增資料的自動編號（lastrowid）。"""
    conn = get_db()
    try:
        with conn.cursor() as cur:
            cur.execute(sql, params)
            last_id = cur.lastrowid
        conn.commit()
        return last_id
    except Exception:
        conn.rollback()
        raise


def call_proc(name, args=()):
    """呼叫 Stored Procedure 並 commit，回傳 Procedure 最後一個 SELECT 的結果（沒有則為空 list）。"""
    conn = get_db()
    try:
        with conn.cursor() as cur:
            cur.callproc(name, args)
            rows = cur.fetchall()
        conn.commit()
        return list(rows)
    except Exception:
        conn.rollback()
        raise


@contextmanager
def transaction():
    """多個 SQL 包成一個交易：區塊內全部成功才 commit，任何錯誤都 rollback。"""
    conn = get_db()
    cur = conn.cursor()
    try:
        yield cur
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        cur.close()


def error_message(exc):
    """把資料庫錯誤轉成可以顯示給使用者的訊息。

    Trigger／Procedure 用 SIGNAL 丟出的中文訊息會直接回傳，
    例如「同時最多只能承接 2 筆進行中的任務」。
    """
    if isinstance(exc, pymysql.MySQLError) and len(exc.args) >= 2:
        code, message = exc.args[0], exc.args[1]
        if code == 1644:  # SIGNAL SQLSTATE '45000'
            return message
        if code == 1062:
            return "資料重複，請確認是否已經存在"
        if code == 3819:
            return "資料不符合規則，請檢查輸入內容"
        if code in (1451, 1452):
            return "資料仍被其他資料使用，或參照的資料不存在"
        return f"資料庫錯誤（{code}）：{message}"
    return str(exc)


def init_app(app):
    app.teardown_appcontext(close_db)
