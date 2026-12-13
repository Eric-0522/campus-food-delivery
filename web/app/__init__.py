"""校園美食外送平台 — Flask 應用程式進入點。

每個組員的功能放在 app/modules/<模組名稱>/ 底下，各自是一個 Blueprint，
在這裡統一註冊。
"""
import os

from flask import Flask, flash, jsonify, redirect, render_template, url_for

from . import auth, db
from .modules import delivery, member, order, review, store

MODULES = [member, store, order, delivery, review]


def create_app():
    app = Flask(__name__)
    app.config.from_mapping(
        SECRET_KEY=os.environ.get("SECRET_KEY", "dev-only-secret-key"),
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax",
        DB_HOST=os.environ.get("DB_HOST", "localhost"),
        DB_PORT=int(os.environ.get("DB_PORT", "3307")),
        DB_NAME=os.environ.get("DB_NAME", "campus_food_delivery"),
        DB_USER=os.environ.get("DB_USER", "app"),
        DB_PASSWORD=os.environ.get("DB_PASSWORD", "app_dev_password"),
    )

    db.init_app(app)
    auth.init_app(app)

    for module in MODULES:
        app.register_blueprint(module.bp)

    @app.route("/")
    def index():
        return render_template("index.html")

    @app.route("/logout")
    def logout():
        """共用登出：會員、外送員等所有身分都用這個網址登出。"""
        auth.logout()
        flash("已登出", "success")
        return redirect(url_for("index"))

    @app.route("/health")
    def health():
        """確認網站與資料庫都正常；組員可以用這個網址檢查環境。"""
        row = db.query_one("SELECT NOW() AS db_time, VERSION() AS mysql_version")
        return jsonify(status="ok", db_time=str(row["db_time"]), mysql=row["mysql_version"])

    @app.errorhandler(404)
    def not_found(error):
        return render_template("404.html"), 404

    return app
