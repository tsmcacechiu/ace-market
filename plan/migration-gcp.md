# 遷移計畫：Render + Supabase → GCP e2-micro（後端與 DB 同機）

> 狀態：規劃中（2026-11-30）
> 範圍：只搬後端 API、每日 job、Postgres。前端留在 Vercel，只改 `frontend/vercel.json` 的 `/api` 轉送目標。

## 1. 為什麼要搬、搬完的樣子

| | 現在 | 搬完 |
|---|---|---|
| 前端 | Vercel（`ace-market.vercel.app`） | 不變 |
| 後端 | Render Free，新加坡，**閒置 15 分鐘休眠** | GCP e2-micro，24 小時常駐 |
| DB | Supabase Postgres（ap-southeast-1，Session pooler） | 同一台 VM 上的 Postgres，只聽 `localhost` |
| 每日 06:30 job | 只有 server 醒著才跑，錯過靠「喚醒後補跑」 | 準時跑 |
| 部署 | push `main` → Render 自動部署 | `deploy.sh`（之後可改 GitHub Actions） |
| HTTPS | Render 提供 | Caddy + Let's Encrypt 自動憑證 |

主要好處：不再休眠（排程準時、第一個訪客不用等 1 分鐘）、API 和 DB 在同一台機器（查詢沒有跨網路延遲）、不受 Supabase 免費方案閒置暫停的限制。

```mermaid
flowchart LR
    subgraph Before[現在]
        U1[瀏覽器] --> V1[Vercel<br/>ace-market.vercel.app]
        V1 -- "/api/* rewrite" --> R[Render Free<br/>Singapore]
        R --> S[(Supabase Postgres<br/>ap-southeast-1)]
    end
    subgraph After[搬完]
        U2[瀏覽器] --> V2[Vercel<br/>ace-market.vercel.app]
        V2 -- "/api/* rewrite (HTTPS)" --> C[Caddy :443]
        subgraph VM[GCP e2-micro · us-west1]
            C --> A[uvicorn 單 worker<br/>FastAPI + 內建排程]
            A --> P[(Postgres<br/>127.0.0.1:5432)]
            B[每日備份 timer] --> P
        end
        B -- pg_dump --> G[(GCS bucket)]
    end
```

## 2. 限制與風險（先看這節）

### 2.1 Always Free 的條件
- 只有 **`us-west1`、`us-central1`、`us-east1`** 的 e2-micro 免費。亞洲區不免費 → 選 **`us-west1`（Oregon）**，離台灣最近（RTT 約 130 ms）。
- 30 GB **standard** persistent disk（不是 balanced / SSD，建 VM 時要手動改）。
- 每月 1 GB 從北美出去的流量免費（不含中國、澳洲）。超過按量計費。
- 外部 IPv4：GCP 從 2024 起對 in-use 外部 IP 收費，**免費方案是否涵蓋要在建好後的 Billing 頁確認**（§6 Phase 1 驗收項目）。
- 建議設 **預算警示**（例如 US$1），任何意外收費都會寄信。

### 2.2 1 GB RAM 很緊

e2-micro 只有 1 GB RAM、0.25 vCPU（可短暫 burst 到 2）。同時要跑 Postgres、uvicorn、pandas 計算、yfinance 下載。

對策：
1. **加 2 GB swap**（standard disk 上，慢但能防 OOM）。
2. Postgres 調小：`shared_buffers=128MB`、`work_mem=4MB`、`max_connections=20`、`effective_cache_size=384MB`。
3. 不用 Docker（省 ~100 MB 和一層複雜度），直接 systemd。
4. uvicorn 只開 1 個 worker（README 已要求，多 worker 會重複排程）。
5. Phase 0 先在本機量 job 尖峰記憶體（見 §6），**尖峰 RSS > 600 MB 就要先優化**（例如 `--full` 改分批）。
6. 備案：若 Postgres 吃不下，程式已支援 SQLite（`DATABASE_URL` 不設就用 `backend/data/market.db`，WAL 模式），可以改用 SQLite 省掉 Postgres 程序。但要另寫 Postgres → SQLite 的資料搬移腳本，且 production 改跑沒在 production 驗證過的方言，所以列為備案，不是首選。

### 2.3 資料來源可能擋雲端 IP
Yahoo（yfinance）常對雲端機房 IP 回 429；TWSE、FRED、multpl 從美國 IP 抓的行為也還沒驗證過。**Phase 2 一定要在 VM 上實際跑一次完整 job 才能切換**。如果 Yahoo 被擋：
- 先試降低頻率 / 加 retry；
- 不行的話考慮把 job 留在本機 launchd（`backend/scripts/com.market.daily.plist`）直接寫 VM 的 DB（需要開 SSH tunnel 或 Tailscale），VM 只當 API。

### 2.4 Gmail SMTP
GCP 封鎖對外 **25** port，但 `email_alerts.py` 用的是 **587（STARTTLS）→ 465（SSL）**，不受影響。這反而比 Render Free 好（README 提到 Render 可能擋寄信 port）。

### 2.5 HTTPS 一定要有
Vercel 的 rewrite 會把瀏覽器的 session cookie 轉送到後端。如果後端是 `http://<IP>`，cookie 會以明文跨網路傳送，所以後端**必須是 HTTPS**。需要一個指向 VM 的網域名稱讓 Caddy 申請憑證：

| 選項 | 說明 |
|---|---|
| **A. 自己的網域**（建議，如果有） | 加一筆 `api.<你的網域>` A record → VM 靜態 IP |
| B. `<IP>.sslip.io` | 免費、不用設定 DNS，Let's Encrypt 可以發憑證。缺點：IP 換了網址就換，sslip.io 掛了就斷 |
| C. Cloudflare Tunnel | 不用開 80/443，但要把網域放到 Cloudflare，多一個常駐程序吃記憶體 |

**已決定：採 B（sslip.io）**，搭配靜態外部 IP。之後若要換 A，只改 `frontend/vercel.json` 一行和 `/etc/market/api-host`。

### 2.6 時區
`JobRun.started_at` 等時間是 **server 本地時間（naive）**，Render 靠 `TZ=Asia/Taipei`。VM 要 `timedatectl set-timezone Asia/Taipei`，systemd unit 也設 `Environment=TZ=Asia/Taipei`，否則補跑判斷（`scheduler._missed_today`）會錯 8 小時。

## 3. 不用改的東西

- **Google OAuth**：Authorized origins / redirect URIs 都是 `ace-market.vercel.app`（前端網域），後端搬家不影響。
- **Session cookie**：cookie 屬於 Vercel 網域，只要把 `sessions` 表搬過去，使用者不用重新登入。
- **`CORS_ORIGINS`**：瀏覽器只打同網域 `/api`，照搬現值即可。
- **程式碼**：`db.py` 吃任何 Postgres URL，改 `DATABASE_URL=postgresql+psycopg://market:<pw>@127.0.0.1:5432/market` 就好。`prepare_threshold=None` 對本機 Postgres 無害。

## 4. Repo 要新增 / 修改的檔案

```
deploy/gcp/                       # 已完成，操作步驟見 deploy/gcp/README.md
  README.md                       # 從零建 VM 到上線的指令
  bootstrap.sh                    # 新 VM 一次性安裝：swap、時區、Postgres、uv、Caddy、systemd
  deploy.sh                       # git pull → uv sync --frozen --no-dev → restart → 健康檢查
  restore.sh                      # Supabase pg_dump → 本機 DB（single transaction）
  backup.sh                       # 每日 pg_dump，本機留 7 份 + 上傳 GCS
  Caddyfile                       # <IP>.sslip.io → 127.0.0.1:8000，gzip
  postgresql/market.conf          # §2.2 的記憶體設定
  systemd/market-api.service      # uvicorn 單 worker，EnvironmentFile=/etc/market/market.env
  systemd/market-backup.{service,timer}
frontend/vercel.json     # /api/* 改指向新網址
README.md                # 「部署」「資料庫」兩節改寫；Supabase SQL editor 的救援指令改成 psql
render.yaml              # 觀察期結束後刪除
backend/.env.example     # DATABASE_URL 範例加上本機 Postgres 寫法
```

`market-api.service` 重點：

```ini
[Service]
User=market
WorkingDirectory=/opt/market/backend
EnvironmentFile=/etc/market/market.env      # chmod 600，放所有 secret
Environment=TZ=Asia/Taipei
ExecStart=/opt/market/backend/.venv/bin/uvicorn market.api.main:app \
    --host 127.0.0.1 --port 8000 --workers 1 \
    --proxy-headers --forwarded-allow-ips 127.0.0.1
Restart=always
MemoryMax=700M        # 失控時只殺 API，不拖垮 Postgres
```

建議另外在 FastAPI 或 Caddy 開 gzip：dashboard / chart JSON 壓縮後能大幅減少 §2.1 的 1 GB 出站流量額度消耗。

## 5. 安全設定

- 防火牆只開 **80、443**（Caddy）；**22** 只允許 IAP（`35.235.240.0/20`）或用 `gcloud compute ssh --tunnel-through-iap`，不對全網開放。
- Postgres `listen_addresses = 'localhost'`，不開 5432 對外。
- Secret 放 `/etc/market/market.env`（root:market，600），不進 repo、不放 VM metadata。
- `unattended-upgrades` 開自動安全更新。
- 應用程式用獨立的 `market` 系統帳號跑，不用 root。

## 6. 執行步驟

### Phase 0：前置量測（本機，不動線上）
1. 在 Supabase 查資料量與版本：
   ```sql
   select version();
   select pg_size_pretty(pg_database_size(current_database()));
   select relname, n_live_tup from pg_stat_user_tables order by 2 desc;
   ```
   → 決定 VM 上裝哪個 Postgres 大版本（**≥ Supabase 的版本**，用 PGDG apt repo），確認 30 GB 夠用。
2. 本機量 job 尖峰記憶體：`/usr/bin/time -l uv run --directory backend python -m market.jobs.daily`（看 `maximum resident set size`），`--full` 也量一次。
3. 本機量 API 常駐記憶體（uvicorn 起來、打過 `/api/dashboard`、`/api/strategy/overview` 之後的 RSS）。
4. 決定網域方案（§2.5）。

**驗收**：job 尖峰 + API 常駐 + Postgres(~150 MB) < ~900 MB；否則先處理再往下。

### Phase 1：建 VM（約 1 小時）
1. GCP 專案（可沿用 Google OAuth 那個專案）→ 開 Billing → 設預算警示。
2. 建 VM：e2-micro、`us-west1-b`、Debian 12（或 Ubuntu 24.04 LTS）、**standard persistent disk 30 GB**、保留一個靜態外部 IP。
3. 跑 `deploy/gcp/bootstrap.sh`：swap 2 GB、時區、Postgres + 調參、建 `market` DB/user、uv、Python 3.11、Caddy、`market` 帳號、unattended-upgrades。
4. 防火牆規則（§5）。

**驗收**：`free -h` 看到 swap；`psql` 連得到本機 DB；Billing 頁確認 VM、磁碟、IP 都在免費額度內（隔天再看一次實際帳單）。

### Phase 2：並行試跑（新舊同時在線，使用者無感）
1. clone repo 到 `/opt/market`，`uv sync --frozen --no-dev`。
2. `/etc/market/market.env`：照抄 Render 上的值，但
   - `DATABASE_URL` 改本機 Postgres；
   - **`SCHEDULE_ENABLED=0`**（避免和 Render 重複推播 Discord / 寄 Email）；
   - 試跑期間 **不填 `DISCORD_WEBHOOK_URL`、`GMAIL_*`**，避免重複通知。
3. 從 Supabase 匯入一份快照（只要 `public` schema）：
   ```bash
   pg_dump "$SUPABASE_URL" --schema=public --no-owner --no-privileges -Fc -f market.dump
   pg_restore -d market --no-owner --no-privileges market.dump
   ```
   `pg_dump` 版本要 ≥ Supabase 的 server 版本。
4. 啟動 `market-api`、Caddy，確認 `https://<新網址>/docs`、`/api/dashboard` 正常。
5. **在 VM 上手動跑一次 job**（`python -m market.jobs.daily`），確認 Yahoo / TWSE / FRED / multpl 都抓得到（§2.3），同時用 `journalctl` + `free -h` 看記憶體。
6. 在 VM 上 `python -m market.email_alerts --test <自己的信箱>`（此步暫時填 GMAIL_* 測完再拿掉），確認 SMTP 通。
7. 本機 `frontend/vite.config.ts` 的 proxy 暫指新網址，或用 Vercel preview deployment 改 `vercel.json` 測試登入整頁流程。
8. 設好備份 timer，手動觸發一次並從 GCS 還原到暫存 DB 驗證。

**驗收**：新網址的 dashboard 數字與正式站一致；job 成功；登入在 preview 環境可用；備份可還原。

### Phase 3：切換（維護窗口約 15 分鐘，選 06:30 job 跑完之後）
1. Render 設 `SCHEDULE_ENABLED=0`，等它重新部署（停止舊端寫入排程）。
2. 重新 `pg_dump` Supabase → 清空 VM 的 DB → `pg_restore`（帶上最新的 users / sessions / strategy_signals / signal_emails / job_runs）。
3. VM 的 `market.env`：`SCHEDULE_ENABLED=1`，補上 `DISCORD_WEBHOOK_URL`、`GMAIL_*`、`JOBS_API_KEY`，`systemctl restart market-api`。
4. 改 `frontend/vercel.json` 的 rewrite destination → 新網址，PR → merge → Vercel 部署。
5. 煙霧測試：首頁、個股頁、登入、策略頁、`/admin/users`、`POST /api/jobs/run`（X-API-Key）、`GET /api/jobs/latest`。
6. Render 服務 **Suspend**（不刪），避免有人直連舊網址寫入 Supabase。

> 步驟 1–4 之間登入的使用者，其 session 寫在 Supabase 上不會被搬到；影響只是那幾分鐘內登入的人要重登，可接受。

### Phase 4：觀察期（2 週）
- 每天確認：06:30 job 成功（`/api/jobs/latest`）、Discord / Email 有發、`free -h` 沒長期吃 swap、帳單為 $0。
- 設 GCP Uptime check 打 `/api/metrics`（不碰 DB），掛了寄信。
- **Supabase 免費專案 7 天沒活動會被暫停**：觀察期內若想保留回滾能力，記得每週連一次，或接受它暫停（暫停後仍可在 dashboard 恢復）。

### Phase 5：收尾
- 刪 Render 服務、刪 `render.yaml`。
- 更新 README：部署、資料庫、「把自己鎖在外面時」改成 `sudo -u postgres psql market -c "update users ..."`。
- Supabase 專案最後匯出一次 dump 存檔後刪除。
- （選做）`deploy.sh` 改成 GitHub Actions：push `main` → 透過 IAP SSH 執行 `deploy.sh`，取代 Render 的 autoDeploy。

## 7. 回滾

| 何時發現問題 | 做法 |
|---|---|
| Phase 2 以前 | 什麼都沒動到正式站，直接停 VM |
| 切換後 Phase 4 內 | `frontend/vercel.json` 改回 Render 網址 → Render Resume → Render `SCHEDULE_ENABLED=1`。切換後新增的使用者 / 訊號紀錄要從 VM `pg_dump --data-only` 補回 Supabase（或接受遺失：價格與指標資料下次 job 會自動補齊，真正會遺失的只有 users、sessions、strategy_signals、signal_emails） |
| Phase 5 以後 | 從 GCS 的每日備份還原到任何 Postgres |

## 8. 備份

- `market-backup.timer` 每天 07:30（job 跑完後）：`pg_dump -Fc market | gsutil cp - gs://<bucket>/market-$(date +%F).dump`。
- Bucket 放 `us-west1`（同區、Cloud Storage 有 5 GB 免費額度），設 lifecycle 保留 30 天。
- VM service account 只給這個 bucket 的 `roles/storage.objectCreator`。
- 另外每週一次 GCE **disk snapshot**（注意 snapshot 不在免費額度內，量小但不是 $0；可只靠 pg_dump）。
- 可重建的資料（prices、raw_observations、metric_values）就算備份壞了，跑一次 `--full` 也能補回；真正要保護的是 `users`、`sessions`、`strategy_signals`、`signal_emails`。

## 9. 待決定

1. ~~網域~~：已決定用 `sslip.io`（§2.5）。
2. Phase 0 的記憶體量測結果若太緊：先優化 job，還是改走 SQLite 備案？（§2.2）
3. 如果 Yahoo 擋 GCP IP：job 留本機 launchd，還是換資料來源？（§2.3）
4. 是否要 GitHub Actions 自動部署（Phase 5 選做）？
