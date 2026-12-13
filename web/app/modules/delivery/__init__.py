"""外送模組 — 組員 D"""
from flask import Blueprint

bp = Blueprint(
    "delivery", __name__,
    url_prefix="/delivery",
    template_folder="templates",
    static_folder="static",
)

from . import routes  # noqa: E402,F401  註冊路由
