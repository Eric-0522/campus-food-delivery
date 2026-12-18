"""店家模組內部共用的小工具 — 組員 B

只給店家模組自己（routes.py、admin.py）使用，其他模組請不要 import。

  - CSRF：店家模組的每個 POST 表單都要帶 csrf_token，在 before_request 統一檢查。
    模板裡用 {% include "store/_csrf.html" %} 放進表單即可。
  - 表單欄位整理、長度與整數範圍檢查
  - MySQL TIME 欄位與 "HH:MM" 互轉、營業時間文字
  - 點餐的數量上限與備註整理（前台 routes.py 與 static/menu.js 要一致）
"""
import re
import secrets
from datetime import timedelta
from urllib.parse import urlsplit

from flask import flash, redirect, request, session, url_for

from . import bp

# ---------------------------------------------------------------------
# 選項與格式
# ---------------------------------------------------------------------

STORE_TYPES = {
    "rice": "飯類", "noodle": "麵食", "drink": "飲料", "breakfast": "早餐",
    "snack": "小吃", "dessert": "甜點", "other": "其他",
}
ITEM_STATUSES = {"available": "供應中", "sold_out": "今日售完", "hidden": "已下架"}

CITIES = [
    "臺北市", "新北市", "桃園市", "臺中市", "臺南市", "高雄市", "基隆市", "新竹市", "嘉義市",
    "新竹縣", "苗栗縣", "彰化縣", "南投縣", "雲林縣", "嘉義縣", "屏東縣", "宜蘭縣", "花蓮縣",
    "臺東縣", "澎湖縣", "金門縣", "連江縣",
]

STORE_PHONE_RE = re.compile(r"^0[0-9]{8,9}$")       # 與 store 表的 chk_store_phone 相同
TIME_RE = re.compile(r"^([01][0-9]|2[0-3]):[0-5][0-9]$")
IMAGE_URL_RE = re.compile(r"^(https?://|/)\S*$")
PASSWORD_MIN, PASSWORD_MAX_BYTES = 8, 72             # bcrypt 最多只處理 72 個位元組

# 點餐上限：平常不顯示，加到上限時才提示；static/menu.js 的 limits 由這裡帶入
CART_ITEM_MAX = 99       # 同一品項（各行加總）最多幾份
CART_LINES_MAX = 20      # 購物車最多幾行（同品項不同備註算不同行）
NOTE_MAX = 200           # 客製化備註字數，與 order_detail.note 的 VARCHAR(200) 相同


def normalize_phone(value):
    """去掉使用者習慣輸入的空白、連字號與括號，例如 (02) 2363-0001 → 0223630001。"""
    return re.sub(r"[\s\-()]", "", value or "")


def time_to_hhmm(value):
    """MySQL TIME 欄位（PyMySQL 回傳 timedelta）轉成 "HH:MM"。"""
    if isinstance(value, timedelta):
        minutes = int(value.total_seconds()) // 60
        return f"{minutes // 60:02d}:{minutes % 60:02d}"
    return str(value)[:5] if value else ""


def hours_text(open_time, close_time):
    """營業時間文字，例如 10:30–20:00；打烊時間比開店早代表跨午夜，例如 17:00–隔日 01:00。"""
    start, end = time_to_hhmm(open_time), time_to_hhmm(close_time)
    if end <= start:
        return f"{start}–隔日 {end}"
    return f"{start}–{end}"


def normalize_note(value):
    """客製化備註：連續空白與換行合併成一個空格；只有空白就當成沒填（回傳空字串）。"""
    return re.sub(r"\s+", " ", value or "").strip()


# ---------------------------------------------------------------------
# 表單檢查
# ---------------------------------------------------------------------

def form_values(fields):
    """從表單取出欄位並去掉前後空白。"""
    return {f: request.form.get(f, "").strip() for f in fields}


def check_text(errors, value, limit, label, required=False):
    if required and not value:
        errors.append(f"請填寫{label}")
    elif len(value) > limit:
        errors.append(f"{label}最多 {limit} 個字")


FULLWIDTH_DIGITS = str.maketrans("０１２３４５６７８９", "0123456789")


def parse_int(errors, value, label, low, high):
    """把表單字串轉成整數並檢查範圍；不合法時加入錯誤訊息並回傳 None。

    數字欄位用文字輸入框（避免滑鼠滾輪改到數字），所以中文輸入法打出的全形數字也接受。
    """
    message = f"{label}請填 {low}～{high} 的整數"
    value = (value or "").translate(FULLWIDTH_DIGITS)
    if not re.fullmatch(r"[0-9]{1,9}", value):
        errors.append(message)
        return None
    number = int(value)
    if not low <= number <= high:
        errors.append(message)
        return None
    return number


PAGE_SIZE = 20           # 後台訂單、評價列表每頁筆數


def page_number(total):
    """讀取 ?page=，限制在 1～總頁數之間；回傳 (目前頁, 總頁數)。"""
    pages = max(1, -(-int(total) // PAGE_SIZE))
    page = request.args.get("page", 1, type=int)
    return min(max(page, 1), pages), pages


def check_image_url(errors, value):
    check_text(errors, value, 255, "圖片網址")
    if value and not IMAGE_URL_RE.match(value):
        errors.append("圖片網址要以 http://、https:// 或 / 開頭")


def check_password(errors, password, confirm, label="密碼"):
    if len(password) < PASSWORD_MIN or len(password.encode("utf-8")) > PASSWORD_MAX_BYTES:
        errors.append(f"{label}長度須為 {PASSWORD_MIN}～{PASSWORD_MAX_BYTES} 個字元")
    if password != confirm:
        errors.append(f"兩次輸入的{label}不一致")


# ---------------------------------------------------------------------
# CSRF（跨站請求偽造）防護：做法與評價模組相同，token 存在自己的 session 欄位
# ---------------------------------------------------------------------

CSRF_SESSION_KEY = "store_csrf_token"


def csrf_token():
    token = session.get(CSRF_SESSION_KEY)
    if not token:
        token = secrets.token_hex(32)
        session[CSRF_SESSION_KEY] = token
    return token


def _same_site_referrer():
    """回到送出表單的那一頁；只接受本站網址。"""
    if not request.referrer:
        return None
    parts = urlsplit(request.referrer)
    if parts.netloc != request.host:
        return None
    return (parts.path or "/") + (f"?{parts.query}" if parts.query else "")


@bp.before_request
def _check_csrf():
    if request.method != "POST":
        return None
    sent = request.form.get("csrf_token", "")
    expected = session.get(CSRF_SESSION_KEY, "")
    if expected and secrets.compare_digest(sent.encode(), expected.encode()):
        return None
    flash("頁面已過期，請重新操作一次", "warning")
    fallback = ("store.admin_dashboard" if request.path.startswith("/stores/admin")
                else "store.store_list")
    return redirect(_same_site_referrer() or url_for(fallback))


@bp.context_processor
def _template_tools():
    """店家模組的模板才看得到這些變數，不影響其他模組。"""
    return {
        "store_csrf_token": csrf_token,
        "hhmm": time_to_hhmm,
        "hours_text": hours_text,
        "STORE_TYPES": STORE_TYPES,
        "ITEM_STATUSES": ITEM_STATUSES,
    }
