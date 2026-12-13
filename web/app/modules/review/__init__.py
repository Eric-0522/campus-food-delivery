"""評價與優惠券模組 — 組員 E"""
from flask import Blueprint

bp = Blueprint(
    "review", __name__,
    url_prefix="/reviews",
    template_folder="templates",
    static_folder="static",
)

from . import routes  # noqa: E402,F401  註冊路由
