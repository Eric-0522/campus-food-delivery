# 校園美食外送平台

資料庫專題。技術：**Python 3.12 + Flask**、**MySQL 8.0**，全部用 **Docker** 執行。Windows 和 macOS 的操作步驟相同。

- 資料庫設計：[docs/database.md](docs/database.md)
- ERD 與關聯綱目：`docs/` 裡的 `.drawio.html` 檔，用瀏覽器開啟即可

---

## 一、第一次使用

### 1. 安裝軟體（每人只需做一次）

| 軟體 | macOS | Windows |
|---|---|---|
| **Docker Desktop** | [下載](https://www.docker.com/products/docker-desktop/)，依晶片選 Apple Silicon 或 Intel 版 | [下載](https://www.docker.com/products/docker-desktop/)，安裝時勾選 **Use WSL 2**；裝完重開機 |
| **Git** | 終端機輸入 `git --version`，沒有的話會提示安裝 | 安裝 [Git for Windows](https://git-scm.com/download/win)，選項都用預設值 |
| 編輯器（建議） | [VS Code](https://code.visualstudio.com/) | [VS Code](https://code.visualstudio.com/) |

安裝完成後，**先打開 Docker Desktop**，等左下角顯示 Engine running。

### 2. 下載專案

macOS 打開「終端機」，Windows 打開「PowerShell」：

```bash
git clone <這個 repo 的網址>
cd campus-food-delivery
```

### 3. 啟動

```bash
docker compose up --build
```

第一次會下載 MySQL、Python 等映像檔，約需 2～5 分鐘。看到這行就代表完成：

```text
web-1  |  * Running on http://0.0.0.0:8000
```

### 4. 打開瀏覽器

| 網址 | 用途 |
|---|---|
| http://localhost:8000 | 網站首頁 |
| http://localhost:8000/health | 檢查網站與資料庫是否連線 |
| http://localhost:8080 | phpMyAdmin：查看資料表、執行 SQL |

**測試帳號**：會員登入頁 http://localhost:8000/member/login

| 帳號 | 密碼 | 備註 |
|---|---|---|
| `chen.yuting@example.edu` | `Test1234` | 有 3 個地址 |
| `chang.yawen@example.edu` | `Test1234` | 有進行中的訂單 |
| `yang.mingche@example.com` | `Test1234` | 沒有地址 |

`db/init/03_seed.sql` 裡所有會員和外送員的密碼都是 `Test1234`。各筆測試資料的狀態說明見 [docs/database.md](docs/database.md#測試資料)。

---

## 二、日常操作

在專案資料夾執行：

| 要做什麼 | 指令 |
|---|---|
| 啟動（佔用目前視窗，可看到 log） | `docker compose up` |
| 啟動（背景執行） | `docker compose up -d` |
| 查看網站 log | `docker compose logs -f web` |
| 停止 | 在 log 視窗按 `Ctrl + C`，或執行 `docker compose down` |
| **重建資料庫**（回到初始假資料） | `docker compose down -v`，再 `docker compose up` |
| 修改 `requirements.txt` 後重建 | `docker compose up --build` |
| 進入 MySQL 命令列 | `docker compose exec db mysql -uapp -papp_dev_password campus_food_delivery` |

**修改程式後要不要重啟？**

| 修改了什麼 | 要做什麼 |
|---|---|
| `.py`、`.html`、`.css` | 不用，存檔後重新整理瀏覽器即可（網站會自動重新載入） |
| `db/init/*.sql` | 要重建資料庫：`docker compose down -v` 再 `docker compose up` |
| `requirements.txt`、`Dockerfile` | `docker compose up --build` |

> `docker compose down -v` 會**清掉資料庫裡所有資料**，包括你在網頁上新增的資料，然後重新匯入 `db/init/` 的假資料。

---

## 三、專案結構

```text
campus-food-delivery/
├── docker-compose.yml        三個服務：db（MySQL）、web（Flask）、phpmyadmin
├── db/
│   ├── init/                 第一次建立資料庫時自動依序執行
│   │   ├── 01_schema.sql       建立 12 張資料表
│   │   ├── 02_objects.sql      View、Trigger、Stored Procedure
│   │   └── 03_seed.sql         測試用假資料
│   └── queries/
│       └── 04_queries.sql    跨模組查詢範例（不會自動執行）
├── docs/                     資料庫說明、ERD、關聯綱目
└── web/                      Python 程式
    ├── Dockerfile
    ├── requirements.txt
    ├── wsgi.py
    └── app/
        ├── __init__.py       註冊所有模組、首頁
        ├── db.py             資料庫工具（全組共用）
        ├── auth.py           登入工具（全組共用）
        ├── templates/        共用版型 base.html、首頁
        ├── static/css/       共用樣式 base.css
        └── modules/          ★ 每位組員各自的資料夾
            ├── member/         組員 A
            ├── store/          組員 B
            ├── order/          組員 C
            ├── delivery/       組員 D
            └── review/         組員 E
```

---

## 四、分工

每位組員有自己的模組資料夾，網址開頭已經設定好，各自在裡面寫自己的頁面。

| 組員 | 資料夾 | 網址開頭 | 資料表 |
|---|---|---|---|
| A | `web/app/modules/member/` | `/member` | member、member_address |
| B | `web/app/modules/store/` | `/stores` | store、menu_category、menu_item |
| C | `web/app/modules/order/` | `/orders` | orders、order_detail |
| D | `web/app/modules/delivery/` | `/delivery` | driver、delivery |
| E | `web/app/modules/review/` | `/reviews` | review、delivery_review、coupon |

每個模組資料夾的內容：

```text
modules/store/
├── __init__.py               Blueprint 設定（通常不用改）
├── routes.py                 網址與處理邏輯（Python）
├── templates/store/*.html    頁面（Jinja2 模板）
└── static/store.css          這個模組專用的樣式
```

`member` 模組（組員 A）已完成，包含表單驗證、錯誤處理、登入檢查、交易、呼叫 Stored Procedure，可以當作寫法參考。

**會員登入是共用的：** 需要「會員才能使用」的頁面（例如下單、評價），在路由加上 `@auth.member_required`，再用 `auth.current_user()["id"]` 取得目前會員的編號。

**為了避免互相衝突：**

- 平常只改**自己的模組資料夾**。
- 共用檔案要先在群組講一聲再改：`templates/base.html`、`static/css/base.css`、`db.py`、`auth.py`、`docker-compose.yml`、`db/init/*.sql`。
- 修改 `db/init/*.sql` 後，要通知全組執行 `docker compose down -v` 重建資料庫。

---

## 五、寫一個新頁面

以 `store` 模組為例，示範最基本的「查資料庫 → 顯示在頁面」。其他模組把 `store` 換成自己的模組名稱即可。

**1. 在 `routes.py` 加路由**

```python
from flask import render_template
from app import db
from . import bp

@bp.route("/hello")
def hello():
    row = db.query_one("SELECT COUNT(*) AS n FROM store")
    return render_template("store/hello.html", n=row["n"])
```

**2. 新增 `templates/store/hello.html`**

```html
{% extends "base.html" %}
{% block title %}Hello{% endblock %}
{% block content %}
<h1>Hello</h1>
<p>資料庫裡有 {{ n }} 筆資料。</p>
{% endblock %}
```

**3.** 存檔後打開 http://localhost:8000/stores/hello 就能看到。

**4.（選擇性）加到導覽列：** 在 `templates/base.html` 的 `<nav class="main-nav">` 裡加一行連結：

```html
<a href="{{ url_for('store.hello') }}">店家</a>
```

`base.html` 是共用檔案，修改前先在群組說一聲。

### 共用工具速查

**資料庫**（`from app import db`）

| 函式 | 用途 |
|---|---|
| `db.query(sql, params)` | SELECT 多筆，回傳 list of dict |
| `db.query_one(sql, params)` | SELECT 一筆，查不到回傳 `None` |
| `db.execute(sql, params)` | INSERT／UPDATE／DELETE，回傳新資料的編號 |
| `db.call_proc(name, args)` | 呼叫 Stored Procedure |
| `with db.transaction() as cur:` | 多個 SQL 一起成功或一起失敗 |
| `db.error_message(e)` | 把資料庫錯誤轉成中文訊息 |

> SQL 的參數一律用 `%s`，值放在第二個參數。**不要用 f-string 或字串相加組 SQL**，會有 SQL Injection 漏洞。

**登入**（`from app import auth`）

| 函式 | 用途 |
|---|---|
| `@auth.member_required` | 這個頁面要會員登入 |
| `auth.current_user()` | 目前登入者 `{"role", "id", "name"}`，未登入為 `None` |
| `auth.login(role, id, name)` | 登入成功後記錄身分，例如 `auth.login("driver", driver_id, name)` |
| `auth.logout()` | 清除登入狀態（一般不用自己呼叫，直接連到共用的登出網址 `/logout` 即可） |
| `auth.role_required(role, 登入頁, 名稱)` | 產生其他身分的登入檢查，例如 `auth.role_required("driver", "delivery.login", "外送員")` |
| `auth.hash_password(pw)` | 產生密碼雜湊 |
| `auth.check_password(pw, hashed)` | 比對密碼 |

模板裡可以直接用 `{{ current_user.name }}`。

---

## 六、Git 協作流程

```bash
# 1. 開始新功能前，先更新 main
git switch main
git pull

# 2. 開自己的分支（名稱用 模組/功能）
git switch -c member/register

# 3. 寫程式、測試，然後 commit
git add .
git commit -m "會員註冊頁"

# 4. 推上 GitHub
git push -u origin member/register
```

推上去後到 GitHub 開 **Pull Request**，請另一位組員看過再合併進 `main`。

---

## 七、常見問題

**`port is already allocated`（連接埠被佔用）**
把 `.env.example` 複製成 `.env`，修改裡面的 `WEB_PORT`、`PMA_PORT` 或 `DB_PORT`，再重新 `docker compose up`。

**`Cannot connect to the Docker daemon` 或 `docker: command not found`**
Docker Desktop 沒有開啟。先打開 Docker Desktop，等它顯示 running。

**Windows：Docker Desktop 說需要 WSL 2**
用系統管理員身分開 PowerShell，執行 `wsl --install`，重開機後再開 Docker Desktop。

**改了 SQL 卻沒有效果**
`db/init/` 只有在資料庫第一次建立時才會執行。執行 `docker compose down -v` 後再 `docker compose up`。

**資料庫初始化失敗，log 出現 `DELIMITER` 相關錯誤**
SQL 檔被轉成了 Windows 換行（CRLF）。本專案的 `.gitattributes` 已強制使用 LF；如果是在加入這個設定前 clone 的，執行：

```bash
git rm --cached -r .
git reset --hard
```

**網頁顯示資料庫連線錯誤**
資料庫可能還在初始化。執行 `docker compose logs db` 查看；看到 `ready for connections` 後重新整理網頁。

**改了 Python 檔，網頁沒有更新**
執行 `docker compose restart web`。

**想用 MySQL Workbench 或 DBeaver 連線**
主機 `localhost`、連接埠 `3307`、帳號 `app`、密碼 `app_dev_password`、資料庫 `campus_food_delivery`。

---

## 八、待全組確認

- `orders.payment_id` 的格式：目前是 `INT UNSIGNED`、可為 NULL、不可重複，由後端產生。
- 店家要不要登入：目前 `store` 沒有帳號密碼欄位，店家端頁面（管理菜單、出餐）需要另外決定登入方式。
