---
name: auth
description: 網站登入「Google OAuth＋角色（admin / member）＋註冊審核」，以及寄給已啟用使用者的策略一 Email 通知。用在要實作、修改或解釋登入、session、權限檢查、使用者管理頁、策略 Email 通知，或決定哪些頁面 / API 要登入才能看的時候。
---

# 登入：Google OAuth＋角色＋審核＋策略 Email 通知

## 1. 目標

現在網站所有頁面跟 API 都是公開的。要改成：

| 誰 | 看得到 |
|---|---|
| 沒登入 | 市場總覽（`/`）、個股診斷（`/stocks`）、指數 / 指標明細頁 |
| 登入了，但還在**等審核** | 跟沒登入一樣，加上一個「等待管理員審核」的提示 |
| 登入了，**審核通過**（member） | 再加上策略總覽（`/strategy`）、訊號紀錄（`/signals`） |
| **admin** | 再加上使用者管理頁（`/admin/users`）、手動執行資料更新（`POST /api/jobs/run`） |

**規則**
- 只能用 Google 帳號登入，不做帳號密碼。
- **第一個登入的人**自動變成 admin，而且直接就是「已啟用」。
- 之後新登入的人一律是 member＋「等審核」，要 admin 在 `/admin/users` 按「核准」後才能看策略頁面。
- admin 可以停用帳號，也可以把別人升成 admin。**最後一個 admin 不能降級或停用自己**（不然就沒有人能審核了）。
- **被拒絕 = `disabled`**（已決定），不刪帳號，之後 admin 可以在使用者管理頁重新打開。
- **策略一的提示用 Email 寄給所有「已啟用」的使用者**（寄到他登入用的 Gmail）。pending、disabled 的人不寄。每個人可以自己關掉（§4.6）。
- **Discord 不變**（已決定）：現有的 Discord 推播照舊、固定只發到你的頻道，這個功能不碰它。

**做完的樣子**：用 A 帳號登入 → A 是 admin，看得到策略頁面。用 B 帳號登入 → 只看到「等待審核」。A 在使用者管理頁核准 B → B 重新整理頁面後就看得到策略頁面。沒登入的人直接打 `/api/strategy/signals` 會拿到 401。

## 2. 帳號狀態

```mermaid
stateDiagram-v2
    [*] --> active_admin: 第一個登入的人
    [*] --> pending: 之後登入的人
    pending --> active: admin 核准
    pending --> disabled: admin 拒絕
    active --> disabled: admin 停用（session 立刻失效）
    disabled --> active: admin 重新啟用
    active --> active_admin: admin 升級
    active_admin --> active: admin 降級（最後一個 admin 不行）
```

- `role`：`admin` | `member`
- `status`：`pending` | `active` | `disabled`
- 權限只看這兩個欄位：
  - **看策略**：`status == active`
  - **管理**：`status == active and role == admin`

## 3. 技術決定（建議做法）

### 3.1 登入方式：Google Identity Services（ID token），不走 redirect flow

```mermaid
sequenceDiagram
    participant B as 瀏覽器（Vercel 前端）
    participant G as Google
    participant V as Vercel rewrite /api/*
    participant A as FastAPI（Render）
    participant D as DB（users / sessions）

    B->>G: 按「用 Google 登入」（GIS 按鈕）
    G-->>B: ID token（JWT，有 email、sub、name）
    B->>V: POST /api/auth/google {credential}
    V->>A: 轉送（同網域）
    A->>G: 驗證 ID token（簽章、aud = 我們的 client id、沒過期、email_verified）
    A->>D: 依 google_sub 找使用者，沒有就新增<br/>（users 表是空的 → admin + active，否則 member + pending）
    A->>D: 新增 session（只存 token 的 sha256）
    A-->>B: Set-Cookie: market_session（HttpOnly; Secure; SameSite=Lax）＋ {user}
    B->>V: GET /api/strategy/overview（自動帶 cookie）
    V->>A: 轉送
    A->>D: cookie → session → user，檢查 status == active
    A-->>B: 200（或 401 沒登入 / 403 還沒審核）
```

為什麼這樣選：
- **不用存 client secret、不用處理 OAuth state / callback**：前端拿到 Google 簽好的 ID token，後端只要驗簽章。比 authorization code flow 少一半的程式碼。
- 我們只需要「知道這個人是誰」，不需要呼叫 Google 的 API（Gmail、Drive…），所以不需要 access token。
- 後端驗證用 `google-auth` 套件的 `id_token.verify_oauth2_token()`（唯一新增的後端依賴）。

### 3.2 前後端要在「同一個網域」：Vercel 把 `/api/*` 轉給 Render

現在前端在 `ace-market.vercel.app`、後端在 `market-api-e3un.onrender.com`，是**兩個不同的網站**。如果 cookie 放在 Render 那邊，對瀏覽器來說是第三方 cookie，Safari 預設會擋、Chrome 也在收緊，登入會時好時壞。

做法：在 `frontend/vercel.json` 加一條 rewrite，把 `/api/:path*` 轉到 Render，前端改成打相對路徑 `/api/...`（`VITE_API_BASE` 留空）。這樣 cookie 是 `ace-market.vercel.app` 自己的，`SameSite=Lax` 就夠了，也不用開 CORS credentials。

本機開發本來就是 Vite 把 `/api` proxy 到 `127.0.0.1:8000`，行為一樣，不用改。本機的 cookie 不能設 `Secure`（http），用設定 `COOKIE_SECURE=0` 關掉。

### 3.3 Session：存在資料庫，不用 JWT

- 登入成功後產生一個隨機 token（`secrets.token_urlsafe(32)`），cookie 放原始 token，DB 只存 `sha256(token)`。
- **為什麼不用 JWT**：admin 停用某人時要**立刻**失效。存在 DB 的 session 只要刪掉那幾列就好；JWT 要等它自己過期。
- 有效期 30 天，每次請求不延長（簡單）。登出 = 刪掉那列 session＋清 cookie。
- 每次請求都要查一次 `sessions JOIN users`。資料量很小，加上主鍵索引，沒問題。

### 3.4 「第一個人是 admin」要注意的地方

- **同時有兩個人第一次登入**：檢查「users 表是不是空的」跟「新增使用者」要放在同一把鎖裡。Render 只跑一個 instance，用 `threading.Lock` 就夠；Postgres 再加 `pg_advisory_xact_lock` 保險。
- **部署後被別人搶先登入**：不加 `BOOTSTRAP_ADMIN_EMAIL`（已決定），就是單純「第一個登入的人」。上線後第一件事就是自己去登入，再到使用者管理頁（§5）確認自己是唯一的 admin。萬一被搶先，用 §10 的 SQL 把自己改成 admin、把對方停用。

### 3.5 首頁的策略資訊怎麼辦

`/api/dashboard`、`/api/stocks` 每個標的都帶了 `regime`（策略一的狀態、提示），首頁卡片上的 `RegimeBadge`、指數明細頁的 `StrategyPanel`、`AlertList` 都會顯示。如果只鎖 `/strategy`、`/signals` 兩個頁面，沒登入的人在首頁還是看得到策略訊號。

**已決定：沒登入（或還沒審核）就藏起來**。做法：**沒有「看策略」權限的人，後端回傳時把 `regime` 設成 `null`**；前端本來就處理 `regime == null`（資料不足 500 天時也是這樣），所以卡片會自動不顯示。dashboard 的快取不變（大家共用同一份），只在回傳前依使用者複製一份、拿掉 `regime`。指數明細頁的 `StrategyPanel`、`AlertList`、圖上的策略背景色跟標記也一樣，沒權限就不打 `/api/strategy/1/{target}`，原本的位置顯示「登入後可以看策略一」。只藏策略，均線、估值指標、溫度計照常顯示。

## 4. 後端

### 4.1 新的資料表（`backend/market/models.py`）

```python
class User(Base):
    __tablename__ = "users"
    id: Mapped[int]                  # PK, autoincrement
    google_sub: Mapped[str]          # unique，Google 帳號的固定 id（email 可能會改，用 sub 認人）
    email: Mapped[str]
    name: Mapped[str | None]
    picture: Mapped[str | None]
    role: Mapped[str]                # admin | member
    status: Mapped[str]              # pending | active | disabled
    created_at: Mapped[datetime]
    last_login_at: Mapped[datetime | None]
    reviewed_at: Mapped[datetime | None]
    reviewed_by: Mapped[int | None]  # 哪個 admin 核准 / 停用的
    email_alerts: Mapped[bool]       # 預設 True；使用者自己可以關掉策略 Email 通知

class UserSession(Base):
    __tablename__ = "sessions"
    token_hash: Mapped[str]          # PK, sha256 hex
    user_id: Mapped[int]             # index
    created_at: Mapped[datetime]
    expires_at: Mapped[datetime]

class SignalEmail(Base):
    """哪一則策略提示已經寄給哪個人，job 重跑也不會重複寄。"""
    __tablename__ = "signal_emails"
    target: Mapped[str]              # PK ┐ 對應 strategy_signals 的主鍵
    date: Mapped[date]               # PK │
    kind: Mapped[str]                # PK ┘
    user_id: Mapped[int]             # PK
    sent_at: Mapped[datetime]
```

`strategy_signals` 本來的 `sent_at` 只管 Discord，不動它。Email 另外記在 `signal_emails`，所以 Discord 寄成功、Email 失敗（或反過來）都不會互相影響，重跑只會補寄沒寄到的。

`init_db()` 用的是 `create_all`，新表會自動建，舊表不受影響，不用 migration。

### 4.2 新模組 `backend/market/auth.py`

- `verify_google_token(credential) -> dict`：包一層 `google-auth`，測試時用 monkeypatch 換掉。
- `login(session, claims) -> (User, raw_token)`：找 / 建使用者（§3.4 的鎖跟第一人邏輯）、更新 `last_login_at`、建 session。
- FastAPI dependencies：
  - `current_user(request) -> User | None`：讀 cookie → 查 session（沒過期）→ user；`disabled` 視為沒登入。
  - `require_member`：沒登入 → 401，`pending` → 403 `{"detail": "pending"}`。
  - `require_admin`：不是 admin → 403。

### 4.3 新 API（`backend/market/api/main.py`）

| 方法 | 路徑 | 權限 | 說明 |
|---|---|---|---|
| POST | `/api/auth/google` | 公開 | body `{credential}`，驗證後設 cookie，回 `{user}` |
| POST | `/api/auth/logout` | 公開 | 刪 session、清 cookie |
| GET | `/api/auth/me` | 公開 | `{user: {id, email, name, picture, role, status, email_alerts} \| null}`，另外回 `google_client_id` 給前端用 |
| POST | `/api/auth/me` | 已啟用 | body `{email_alerts}`，使用者自己開關 Email 通知 |
| GET | `/api/admin/users` | admin | 全部使用者（email、名字、角色、狀態、Email 通知開關、時間），pending 排前面 |
| POST | `/api/admin/users/{id}` | admin | body `{status?, role?}`；停用時一起刪掉他的 session；擋「最後一個 admin」 |

CORS 的 `allow_methods` 本來就有 POST，不用改。

### 4.4 現有 API 加上權限

| 路徑 | 改成 |
|---|---|
| `/api/strategy/overview` | `require_member` |
| `/api/strategy/signals` | `require_member` |
| `/api/strategy/1/{target}` | `require_member` |
| `POST /api/jobs/run` | `require_admin`（**現在是任何人都能觸發**，順便補起來） |
| `/api/dashboard`、`/api/stocks` | 公開，但沒權限的人 `regime` 回 `null`（§3.5） |
| 其他（metrics、indices、prices、jobs/latest） | 不變，公開 |

### 4.5 設定（`backend/market/config.py`、`.env.example`、`render.yaml`）

| 變數 | 說明 |
|---|---|
| `GOOGLE_CLIENT_ID` | Google Cloud Console → APIs & Services → Credentials → OAuth client ID（Web application）。Authorized JavaScript origins 填 `https://ace-market.vercel.app` 跟 `http://localhost:5173`。不是秘密，但沒設的話登入功能關閉 |
| `SESSION_DAYS` | 預設 30 |
| `COOKIE_SECURE` | 預設 1；本機 http 開發設 0 |
| `GMAIL_USER` | 寄件的 Gmail 帳號（例如你自己的 `xxx@gmail.com`）。沒設 = 不寄 Email |
| `GMAIL_APP_PASSWORD` | Gmail 的**應用程式密碼**（16 碼，不是登入密碼）。Google 帳戶 → 安全性 → 兩步驟驗證要先開 → 應用程式密碼 → 建一組。是秘密：放 `backend/.env`，`render.yaml` 用 `sync: false` |
| `MAIL_FROM_NAME` | 寄件人顯示名稱，預設「市場溫度計 策略一」 |

### 4.6 策略一 Email 通知（新模組 `backend/market/email_alerts.py`）

**寄什麼**：跟 Discord 一模一樣的「新提示」（🔴 要動作、🟡 快觸發，前一個交易日沒出現過、或等級 / 天數變了的才算新的，規則見 `plan/strategy-1/SKILL.md` §9.5）。內容也一樣：標題、各行說明、收盤日、免責聲明，加上「到網站看」的連結（`SITE_URL/index/{target}`）。

**寄給誰**：`status == active` 而且 `email_alerts == True` 的使用者（包含 admin）。

**怎麼寄**
- 每天 job 跑完，一個人收**一封**信，把當天所有新提示放在一起（🔴 排前面），主旨例如「策略一：2 個要動作、1 個快觸發（11/28 收盤）」。當天沒有新提示就不寄。
- 每個人分開寄（不要把所有人放在同一封的收件人裡，不然大家會看到彼此的 email）。
- 寄之前查 `signal_emails`，已經寄過的那幾則跳過；寄成功才寫入。某個人寄失敗只記 log，不影響其他人，也不影響 Discord。
- 信尾放「不想收信？到網站右上角關掉 Email 通知」＋連結。

**接到 daily job**：`notify.py` 裡判斷「哪些是新提示」的那段抽成一個函式（例如 `notify.new_alerts()`），Discord 跟 Email 共用。**Discord 送出的內容、時機、去重都不能變**，現有的 `test_notify.py` 要全部照樣通過。`jobs/daily.py` 在呼叫 `notify.record_and_send` 之後多呼叫一次 `email_alerts.send(session)`，job log 多一行「Email：寄給 N 人 / 未設定」。

**手動測試指令**（跟 `notify.py` 一樣的風格）：
```
uv run python -m market.email_alerts --dry-run          # 印出今天會寄給誰、寄什麼，不寄、不記錄
uv run python -m market.email_alerts --test you@gmail.com  # 寄一封測試信
```

**新註冊不發通知**：Discord 不動；admin 到 `/admin/users` 看有沒有人在等審核（「待審核」數字會顯示在最上面）。

## 5. 前端

- `frontend/vercel.json`：在 SPA rewrite **前面**加 `{ "source": "/api/:path*", "destination": "https://market-api-e3un.onrender.com/api/:path*" }`；`frontend/.env.production` 拿掉 `VITE_API_BASE`。
- `src/api.ts`：加 `me()`、`loginWithGoogle(credential)`、`logout()`、`adminUsers()`、`updateUser()`；401 / 403 要變成可以分辨的錯誤（例如 `ApiError.status`），讓頁面顯示對的訊息。
- `src/auth.tsx`（新）：`useMe()`（react-query `["me"]`），登入 / 登出後 invalidate `["me"]` 跟所有資料 query（`regime` 會變）。
- `src/components/LoginButton.tsx`（新）：載入 `https://accounts.google.com/gsi/client`，用 `google.accounts.id.initialize({client_id, callback})` ＋ `renderButton`。不加 npm 套件。
- `src/components/RequireMember.tsx`（新）：包住 `/strategy`、`/signals`。
  - 沒登入 → 「登入後可以看策略總覽」＋登入按鈕
  - pending → 「已收到申請，等管理員審核」
- `src/components/SiteNav.tsx`：右邊放登入按鈕或頭像＋登出；策略總覽、訊號紀錄只在 `status == active` 時顯示；admin 多一個「使用者管理」。頭像點開的選單裡有「Email 通知：開 / 關」（已啟用的人才有）。
- `src/pages/AdminUsers.tsx`（新，路徑 `/admin/users`，只有 admin 看得到）：**一眼看到現在有哪些使用者、他們的 Gmail、名字，以及帳號是打開還是停用**，也在這裡審核。
  - 上方：總數＋各狀態人數（例如「共 5 人：待審核 2、啟用 2、停用 1」），分頁籤「全部 / 待審核 / 啟用 / 停用」，預設「全部」、待審核排最前面。
  - 表格欄位：頭像＋**名字**、**Gmail**、**狀態**（用顏色標籤：🟢 啟用 / ⚪ 停用 / 🟡 待審核，一眼就分得出來）、角色（admin / member）、Email 通知（開 / 關，只顯示不能改，改是使用者自己的事）、申請時間、最後登入時間、審核者＋審核時間。
  - 每列按鈕依狀態顯示：待審核 → 核准 / 拒絕；啟用 → 停用、升 admin / 降 member；停用 → 重新啟用。自己那一列標「（你）」，不能停用或降級自己（最後一個 admin 的保護在後端也要擋）。
  - 停用、降級要跳確認視窗。
- `src/pages/IndexDetail.tsx`：沒權限時不打 `api.strategy1`，`StrategyPanel` 的位置顯示「登入後可以看策略一」。

## 6. 範圍

### 可以改
- `backend/market/auth.py`（新）、`backend/market/email_alerts.py`（新）、`backend/market/models.py`（加三張表）、`backend/market/api/main.py`、`backend/market/config.py`
- `backend/market/notify.py`：**只能**把「哪些是新提示」抽成共用函式，Discord 行為不變
- `backend/market/jobs/daily.py`：**只能**在 `notify.record_and_send` 後面加一行呼叫 Email
- `backend/pyproject.toml`、`uv.lock`（加 `google-auth`；寄信用標準庫 `smtplib`＋`email.message`，不加套件）
- `backend/.env.example`、`render.yaml`
- `backend/tests/test_auth.py`、`backend/tests/test_email_alerts.py`（新）、調整 `test_strategy_api.py`（要帶登入）
- `frontend/vercel.json`、`frontend/.env.production`、`frontend/src/main.tsx`、`src/api.ts`、`src/components/SiteNav.tsx`、`src/pages/IndexDetail.tsx`
- 新的前端檔案：`src/auth.tsx`、`src/components/LoginButton.tsx`、`src/components/RequireMember.tsx`、`src/pages/AdminUsers.tsx`
- `README.md`（部署步驟：Google OAuth client 怎麼申請）

### 不要改
- `backend/market/metrics/*`、`strategy_service.py`、`collectors/*`、`jobs/*`（除了上面那一行）（策略計算、資料抓取跟登入無關）
- Discord 推播的內容、對象、`DISCORD_WEBHOOK_URL` 設定
- `db.py` 的 `upsert` / engine 設定
- 現有資料表的欄位

## 7. 驗證

### 後端測試（`backend/tests/test_auth.py`，TestClient＋SQLite in-memory＋假的 `verify_google_token`）
1. **正常流程**：A 登入 → `role=admin, status=active`，`/api/strategy/overview` 200；B 登入 → `member/pending`，同一個 API 403；A 呼叫 `POST /api/admin/users/{B}` 核准 → B 200。
2. **沒登入 / 偽造 cookie**：`/api/strategy/signals`、`/api/strategy/1/SPX` 401；`POST /api/jobs/run` 401；`/api/dashboard` 200 但每個 `regime` 都是 `null`。
3. **停用 & 最後一個 admin**：A 停用 B → B 原本的 cookie 立刻變 401；A 想把自己降成 member → 400，A 還是 admin。
4. （加碼）Google token 驗證失敗 → 401，不會建使用者；`GET /api/admin/users` member 拿到 403、admin 拿到全部使用者（含 `last_login_at`、`reviewed_by`）。

### Email 測試（`backend/tests/test_email_alerts.py`，假的寄信函式記下寄了什麼）
1. **正常流程**：使用者 A（active）、B（active，`email_alerts=False`）、C（pending）、D（disabled），當天有 2 則新提示 → 只有 A 收到 1 封、裡面 2 則；`signal_emails` 有 2 列。
2. **重跑不重複**：同一天再跑一次 → 0 封。當天中午 admin 核准了 E，再跑一次 → 只有 E 收到。
3. **寄失敗**：寄給 A 時丟例外 → 不寫 `signal_emails`、不影響其他人、job 不會失敗；下次跑會補寄。
4. 現有 `test_notify.py` 全部照樣通過（Discord 沒被改到）。

### 手動驗證
- 本機：`uv run uvicorn ...` ＋ `npm run dev`，用兩個 Google 帳號（一個用無痕視窗）走一次 §1 的「做完的樣子」。
- 上線後：在 Vercel 網址登入，確認 cookie 的網域是 `ace-market.vercel.app`、Safari 也能登入；Render 冷啟動時（免費方案睡著）第一次 `/api/auth/me` 會慢，確認前端有 loading 不會閃出「沒登入」。

### 觀察
- 後端 log：登入成功（user id、新註冊 / 舊使用者）、權限被擋（路徑、401/403），**不印 token 跟 email 以外的個資**。

## 8. 待決定

1. ~~首頁卡片 / 指數明細頁上的策略一資訊沒登入要不要藏？~~ **已決定：藏**（§3.5）。
2. ~~要不要加 `BOOTSTRAP_ADMIN_EMAIL`？~~ **已決定：不加**，改用使用者管理頁看現在有哪些使用者（§5）。
3. ~~新註冊要不要發 Discord 通知？~~ **已決定：不發**，Discord 不動。
4. ~~被拒絕的人怎麼處理？~~ **已決定：`disabled`**，之後可以重新打開。
5. ~~用什麼寄 Email？~~ **已決定：Gmail SMTP＋應用程式密碼**（`smtp.gmail.com:587` STARTTLS，失敗再試 `465` SSL）。
   - 一天上限約 500 封，目前使用者人數遠低於這個量。
   - **Render 免費方案可能擋對外的 SMTP 連接埠**：P5 第一步先在 Render Shell 跑 `uv run python -m market.email_alerts --test 你的@gmail.com`，收得到信再往下做。收不到的話停下來回報，再決定改用寄信 API（例如 Brevo，走 HTTPS）。
   - `email_alerts.py` 把「寄一封信」包成 `send_mail(to, subject, html, text)` 一個函式，日後換服務只改這裡。
   - 一次 job 只開一條 SMTP 連線，寄完所有人再關；每封信都有純文字＋HTML 兩個版本。

## 9. 分階段

| 階段 | 內容 | 完成條件 |
|---|---|---|
| P1 | 資料表、`auth.py`、`/api/auth/*`、權限 dependency 套到策略 API 跟 jobs/run、`regime` 過濾 | §7 後端測試 1–3 通過 |
| P2 | 前端登入按鈕、`useMe`、SiteNav、RequireMember、IndexDetail | 本機兩個帳號手動走一次 |
| P3 | `/admin/users` 頁 | admin 能在網頁上看到所有人的 Gmail、名字、狀態，並核准 / 停用 / 重新打開 |
| P4 | Vercel rewrite、Google OAuth client、Render 環境變數、README | 上線後 Safari / Chrome 都能登入 |
| P5 | 先在 Render 測 Gmail SMTP 連得出去，再做 `email_alerts.py`、`signal_emails` 表、`notify.new_alerts()` 抽出來、daily job 接上、使用者的 Email 開關 | §7 Email 測試通過；Render 上 `--test` 收得到信；隔天 job 跑完收到真的策略信，Discord 照常 |

**實作紀錄**
- 2026-11-28 P1 完成（branch `feat/auth-p1`）：`users` / `sessions` 表（`users.email_alerts` 先建好，P5 才用，免得之後要 migration）、`market/auth.py`、`/api/auth/google|logout|me`、`/api/admin/users`、策略三支 API 要 `require_member`、`POST /api/jobs/run` 要 admin、dashboard / stocks 沒權限時 `regime = null`。`tests/test_auth.py` 涵蓋 §7 後端測試 1–4。後端多一條規則：admin 不能降級 / 停用**自己**（不只是最後一個 admin）。
- 2026-11-28 P2–P5 完成（同一個 branch）：
  - P2/P3：`LoginButton`（GIS，不加 npm 套件）、`RequireMember` / `RequireAdmin` / `MembersOnly`、SiteNav（策略頁面、使用者管理只給有權限的人看）、指數頁沒權限時顯示登入卡片、`/admin/users`。本機用暫時的 SQLite 實測：沒登入 401、pending 403、admin 看得到使用者列表。
  - P4：`frontend/vercel.json` 把 `/api/*` 轉到 Render，`.env.production` 不再設 `VITE_API_BASE`；`render.yaml` 加 `GOOGLE_CLIENT_ID`；README 加申請 OAuth client、第一個管理員、鎖在外面的處理。
  - P5：`notify.new_alerts()` 抽出來（Discord 原本的測試全過）、`market/email_alerts.py`（Gmail SMTP 587 STARTTLS，失敗改 465）、`signal_emails` 表、`POST /api/auth/me` 開關＋右上角「Email 通知」、daily job 的 `update_signals` 同一份 bundle 先 Discord 再 Email。`tests/test_email_alerts.py` 涵蓋 §7 Email 測試 1–4。
  - **還沒做（要你自己操作）**：申請 Google OAuth client ID、在 Render 填 `GOOGLE_CLIENT_ID` / `GMAIL_USER` / `GMAIL_APP_PASSWORD`、在 Render Shell 跑 `--test` 確認 SMTP 沒被擋。本機到 `smtp.gmail.com:587` 是通的，但 Render 還沒測。
- 2026-11-29 正式站登入修正：
  - 正式站的 Vercel 還留著 `VITE_API_BASE`，前端直接打 Render，cookie 變成第三方存不起來 → 前端拿掉 API base 設定，一律走同網域 `/api`（PR #5）。
  - 改完後彈出視窗登入在正式站仍然失敗：小視窗有開、有關，但結果沒有傳回網頁（console：`Cross-Origin-Opener-Policy policy would block the window.postMessage call`）。改成 GIS **整頁跳轉模式**（`ux_mode: "redirect"`）：Google 把 ID token 以表單 POST 到 `/api/auth/google/redirect`，後端設 cookie 後 303 回 `/?login=ok` 或 `/?login_error=<原因>`，前端再跳回原本的頁面。Google Cloud 要多登記 Authorized redirect URIs（README）。驗證 ID token 時多給 10 秒時鐘誤差。
- ⚠️ P1 單獨上線的話，前端還不會登入，正式站的策略總覽、訊號紀錄、指數頁的策略面板都會變成 401。**P2 做完再一起合併到 main**（Render 是 push 到 main 就自動部署）。

## 10. 風險與回復

- **Vercel rewrite 轉送 Render**：Render 冷啟動可能 30 秒以上，Vercel 外部 rewrite 有逾時限制，第一次請求可能失敗。前端 query 本來就會 retry；如果還是常常失敗，再考慮用 cron 定時叫醒 Render。
- **上線瞬間 users 表是空的**：見 §3.4，部署完馬上自己登入，再到 `/admin/users` 確認只有自己是 admin。
- **把自己鎖在外面**（admin 被停用、session 都失效）：可以直接在 Supabase SQL editor 執行 `update users set role='admin', status='active' where email='...'`。README 要寫這一段。
- **Email 被當垃圾信 / 寄太多**：一個人一天最多一封，沒有新提示就不寄；第一次上線請使用者到垃圾信匣把它標成「不是垃圾信」。
- **個資**：使用者的 Gmail 只用來寄策略信，log 只記 user id 跟寄了幾封，不印 email。
- **回復**：權限 dependency 都集中在 `auth.py`，revert 這個 PR 就回到全公開；Email 是 daily job 裡獨立的一行，拿掉那行就停寄。新的三張表留著不影響其他功能。
