# 部署到 GCP e2-micro

後端（FastAPI + 每日 job）和 Postgres 放在同一台 e2-micro，前面用 Caddy 處理 HTTPS（網址是 `<IP>.sslip.io`，不用自己的網域）。前端留在 Vercel。為什麼這樣做、遷移步驟、回滾方式見 [plan/migration-gcp.md](../../plan/migration-gcp.md)。

| 檔案 | 用途 |
|---|---|
| `bootstrap.sh` | 新 VM 只跑一次：swap、時區、Postgres、uv、Caddy、systemd、備份 timer、`/etc/market/market.env` |
| `deploy.sh` | 每次更新：`git pull` → `uv sync` → 重啟 → 健康檢查 |
| `restore.sh` | 把 Supabase 的 `pg_dump` 匯入本機 DB（整批成功或整批不動） |
| `backup.sh` | 每天 07:30 `pg_dump`，本機留 7 份，有設 bucket 就上傳 GCS |
| `Caddyfile` | `__API_HOST__` → `127.0.0.1:8000`，gzip，自動申請憑證 |
| `postgresql/market.conf` | 配合 1 GB RAM 調小的 Postgres 設定 |
| `systemd/` | `market-api.service`、`market-backup.service` / `.timer` |

VM 上的位置：程式 `/opt/market`（帳號 `market`）、設定與 secret `/etc/market/market.env`（root:market 640）、API 網址 `/etc/market/api-host`、本機備份 `/var/backups/market/`。

## 1. 建 VM（在自己電腦上，需要 `gcloud`）

```bash
PROJECT=<你的 GCP 專案 ID>
gcloud config set project $PROJECT
gcloud config set compute/zone us-west1-b      # 只有 us-west1 / us-central1 / us-east1 的 e2-micro 免費

# 靜態 IP（sslip.io 的網址跟著 IP 走，IP 不能變）
gcloud compute addresses create market-ip --region us-west1

gcloud compute instances create market \
  --machine-type e2-micro \
  --image-family debian-12 --image-project debian-cloud \
  --boot-disk-size 30GB --boot-disk-type pd-standard \
  --address market-ip \
  --tags market-web \
  --scopes storage-rw,logging-write,monitoring-write

# 防火牆：80/443 對外，SSH 只開給 IAP
gcloud compute firewall-rules create market-allow-web \
  --allow tcp:80,tcp:443 --target-tags market-web
gcloud compute firewall-rules create market-allow-ssh-iap \
  --allow tcp:22 --source-ranges 35.235.240.0/20
gcloud compute firewall-rules delete default-allow-ssh   # 預設網路的「SSH 對全世界開放」，有的話刪掉
```

- 磁碟一定要 `pd-standard`（balanced / SSD 不在免費額度內）。
- 建完到 **Billing → Reports** 確認 VM、磁碟、靜態 IP 都是 $0，隔天再看一次。另外在 **Budgets & alerts** 設 US$1 預算警示。

（選做）備份用的 bucket：

```bash
BUCKET=gs://$PROJECT-market-backup
gcloud storage buckets create $BUCKET --location us-west1
echo '{"rule":[{"action":{"type":"Delete"},"condition":{"age":30}}]}' > /tmp/lifecycle.json
gcloud storage buckets update $BUCKET --lifecycle-file /tmp/lifecycle.json
```

## 2. 初始化 VM

**先把 `deploy/gcp/` push 到 `main`**：VM 是從 GitHub clone 的。

```bash
gcloud compute ssh market --tunnel-through-iap

# 以下在 VM 上
sudo apt-get update && sudo apt-get install -y git
git clone https://github.com/tsmcacechiu/ace-market.git /tmp/ace-market
sudo PG_MAJOR=17 BACKUP_BUCKET=gs://<專案>-market-backup bash /tmp/ace-market/deploy/gcp/bootstrap.sh
```

- `PG_MAJOR` 要 **≥ Supabase 的版本**（在 Supabase SQL editor 跑 `select version();`），不然 dump 匯不進來。
- 沒有 bucket 就把 `BACKUP_BUCKET=...` 拿掉，備份只留在 VM 上。
- 跑完會印出 API 網址，例如 `https://34-82-1-2.sslip.io`。

接著填 secret：

```bash
sudo nano /etc/market/market.env
```

照抄 Render 上的 `GOOGLE_CLIENT_ID`、`JOBS_API_KEY`。**並行試跑期間保持 `SCHEDULE_ENABLED=0`，也不要填 `DISCORD_WEBHOOK_URL`、`GMAIL_*`**，不然通知會發兩次。

## 3. 匯入 Supabase 的資料

在自己電腦上（`pg_dump` 版本要 ≥ Supabase 的版本，macOS：`brew install postgresql@17`）：

```bash
# Session pooler URL，去掉 "+psycopg"
pg_dump "postgresql://postgres.<ref>:<密碼>@aws-0-<region>.pooler.supabase.com:5432/postgres" \
  --schema=public --no-owner --no-privileges -Fc -f market.dump
gcloud compute scp market.dump market:~ --tunnel-through-iap
```

在 VM 上：

```bash
sudo systemctl stop market-api        # 第一次還沒啟動過，會直接過
sudo /opt/market/deploy/gcp/restore.sh ~/market.dump
```

## 4. 啟動 / 更新

```bash
sudo /opt/market/deploy/gcp/deploy.sh
```

之後每次 push 到 `main`，在自己電腦上：

```bash
gcloud compute ssh market --tunnel-through-iap -- sudo /opt/market/deploy/gcp/deploy.sh
```

## 5. 試跑檢查（切換前）

```bash
H=$(gcloud compute ssh market --tunnel-through-iap -- cat /etc/market/api-host)
curl -s https://$H/api/metrics | head -c 200      # API 活著
curl -s https://$H/api/jobs/latest                # 最後一次 job（從 Supabase 搬來的）
```

在 VM 上手動跑一次完整 job，確認 Yahoo / TWSE / FRED / multpl 從 GCP 的 IP 抓得到，同時看記憶體：

```bash
cd /opt/market/backend
sudo -u market bash -c 'set -a; . /etc/market/market.env; set +a; .venv/bin/python -m market.jobs.daily'
free -h      # 另開一個 ssh 視窗看，swap 用量
```

測試寄信（暫時在 `market.env` 填上 `GMAIL_*`，測完再拿掉）：

```bash
sudo -u market bash -c 'set -a; . /etc/market/market.env; set +a; .venv/bin/python -m market.email_alerts --test 你的@gmail.com'
```

測試備份：`sudo systemctl start market-backup && journalctl -u market-backup -n 20`。

## 6. 切換（Phase 3）

見 [plan/migration-gcp.md §6 Phase 3](../../plan/migration-gcp.md)。這台 VM 上要做的是：

1. 依第 3 節重新 dump 一次並 `restore.sh`。
2. `market.env` 改 `SCHEDULE_ENABLED=1`，補上 `DISCORD_WEBHOOK_URL`、`GMAIL_USER`、`GMAIL_APP_PASSWORD`。
3. `sudo /opt/market/deploy/gcp/deploy.sh`。
4. `frontend/vercel.json` 的 `/api/:path*` 改指向 `https://<api-host>/api/:path*`。

## 日常操作

| 要做的事 | 指令（VM 上） |
|---|---|
| 看 API log | `journalctl -u market-api -f` |
| 重啟 | `sudo systemctl restart market-api` |
| 改設定 | `sudo nano /etc/market/market.env && sudo systemctl restart market-api` |
| 連 DB | `sudo -u postgres psql market` |
| 管理員被鎖在外面 | `sudo -u postgres psql market -c "update users set role='admin', status='active' where email='你的@gmail.com';"` |
| 列出本機備份 | `ls -lh /var/backups/market/` |
| 從備份還原 | `sudo systemctl stop market-api && sudo /opt/market/deploy/gcp/restore.sh /var/backups/market/market-YYYY-MM-DD.dump && sudo /opt/market/deploy/gcp/deploy.sh` |
| 記憶體 | `free -h`；`systemctl status market-api` 看 `Memory:` |
