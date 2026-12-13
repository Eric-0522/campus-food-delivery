"""會員模組 — 組員 A

資料表：member、member_address
頁面：註冊、登入／登出、個人資料（查看、修改、改密碼、註銷帳號）、
      地址管理（列表、新增、編輯、刪除、設為預設）
"""
from flask import Blueprint

bp = Blueprint(
    "member", __name__,
    url_prefix="/member",
    template_folder="templates",
    static_folder="static",
)

from . import routes  # noqa: E402,F401  註冊路由
