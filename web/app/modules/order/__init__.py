"""訂單模組 — 組員 C"""
from flask import Blueprint

bp = Blueprint(
    "order", __name__,
    url_prefix="/orders",
    template_folder="templates",
    static_folder="static",
)

from . import routes  # noqa: E402,F401  註冊路由
