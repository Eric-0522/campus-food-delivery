"""登入狀態與密碼工具（全組共用）。

登入狀態存在 session，包含身分（role）、編號（id）、名稱（name）。
會員（role = "member"）的登入頁在 member 模組（組員 A）。

其他身分（例如外送員）由負責的組員自行做登入頁，登入成功時呼叫：

    auth.login("driver", driver_id, name)

並在自己的模組建立對應的檢查：

    driver_required = auth.role_required("driver", "delivery.login", "外送員")

在自己的路由使用：

    from app.auth import member_required, current_user

    @bp.route("/my-page")
    @member_required
    def my_page():
        member_id = current_user()["id"]
        ...

所有模板都可以直接使用 current_user 變數，例如 {{ current_user.name }}。
"""
from functools import wraps

import bcrypt
from flask import flash, redirect, request, session, url_for


def hash_password(plain):
    """產生 bcrypt 雜湊，註冊或改密碼時使用。"""
    return bcrypt.hashpw(plain.encode("utf-8"), bcrypt.gensalt(rounds=10)).decode("ascii")


def check_password(plain, hashed):
    """比對使用者輸入的密碼與資料庫裡的雜湊值。"""
    try:
        return bcrypt.checkpw(plain.encode("utf-8"), hashed.encode("ascii"))
    except ValueError:
        return False


def login(role, user_id, name):
    session.clear()
    session["role"] = role
    session["user_id"] = user_id
    session["name"] = name


def logout():
    session.clear()


def current_user():
    """回傳目前登入者 {"role", "id", "name"}；未登入時回傳 None。"""
    if "user_id" not in session:
        return None
    return {"role": session["role"], "id": session["user_id"], "name": session["name"]}


def role_required(role, login_endpoint, label):
    """產生「必須以某身分登入」的 decorator；未登入時導向 login_endpoint。"""
    def decorator(view):
        @wraps(view)
        def wrapped(*args, **kwargs):
            user = current_user()
            if user is None or user["role"] != role:
                flash(f"請先以{label}身分登入", "warning")
                return redirect(url_for(login_endpoint, next=request.path))
            return view(*args, **kwargs)
        return wrapped
    return decorator


member_required = role_required("member", "member.login", "會員")


def safe_next_url(default):
    """登入後要導回的頁面；只接受站內路徑，避免被導到外部網站。"""
    target = request.args.get("next") or request.form.get("next") or ""
    if target.startswith("/") and not target.startswith("//"):
        return target
    return default


def init_app(app):
    @app.context_processor
    def inject_user():
        return {"current_user": current_user()}
