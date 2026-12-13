"""店家模組 — 組員 B"""
from flask import Blueprint

bp = Blueprint(
    "store", __name__,
    url_prefix="/stores",
    template_folder="templates",
    static_folder="static",
)

from . import routes  # noqa: E402,F401  註冊路由
