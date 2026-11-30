#!/bin/bash
# One-time setup of a fresh GCP e2-micro VM (Debian 12) for the Market API + Postgres.
# Safe to re-run: every step checks whether it is already done.
#
#   sudo PG_MAJOR=17 bash bootstrap.sh
#
# Env:
#   PG_MAJOR       Postgres major version; must be >= the Supabase server version (default 17)
#   REPO_URL       git repo to deploy (default: the public GitHub repo)
#   API_HOST       public host name for Caddy (default: <external-ip>.sslip.io, from GCE metadata)
#   BACKUP_BUCKET  gs://bucket for daily pg_dump uploads (optional; local backups are kept anyway)
#
# Does NOT start market-api: restore the Supabase dump first, then run deploy.sh (see README.md).
set -euo pipefail

PG_MAJOR="${PG_MAJOR:-17}"
REPO_URL="${REPO_URL:-https://github.com/tsmcacechiu/ace-market.git}"
APP_DIR=/opt/market
APP_HOME=/var/lib/market
ETC_DIR=/etc/market
ENV_FILE="$ETC_DIR/market.env"
HERE="$(cd "$(dirname "$0")" && pwd)"

log() { printf '\n==> %s\n' "$*"; }

[[ $EUID -eq 0 ]] || { echo "run as root (sudo)" >&2; exit 1; }
cd /  # sudo -u postgres/market below cannot read the caller's cwd

log "Timezone Asia/Taipei (job timestamps are naive server-local time)"
timedatectl set-timezone Asia/Taipei

log "2 GB swap"
if ! swapon --show=NAME --noheadings | grep -qx /swapfile; then
    [[ -f /swapfile ]] || fallocate -l 2G /swapfile
    chmod 600 /swapfile
    mkswap /swapfile >/dev/null
    swapon /swapfile
fi
grep -q '^/swapfile ' /etc/fstab || echo '/swapfile none swap sw 0 0' >> /etc/fstab
echo 'vm.swappiness=10' > /etc/sysctl.d/90-market-swap.conf
sysctl -q -p /etc/sysctl.d/90-market-swap.conf

log "Base packages"
export DEBIAN_FRONTEND=noninteractive
apt-get update -q
apt-get install -y -q ca-certificates curl git gnupg openssl unattended-upgrades postgresql-common caddy

log "Automatic security updates"
cat > /etc/apt/apt.conf.d/20auto-upgrades <<'EOF'
APT::Periodic::Update-Package-Lists "1";
APT::Periodic::Unattended-Upgrade "1";
EOF

log "PostgreSQL $PG_MAJOR (PGDG repo)"
if [[ ! -f /etc/apt/sources.list.d/pgdg.sources && ! -f /etc/apt/sources.list.d/pgdg.list ]]; then
    /usr/share/postgresql-common/pgdg/apt.postgresql.org.sh -y
fi
apt-get install -y -q "postgresql-$PG_MAJOR" "postgresql-client-$PG_MAJOR"
install -m 644 "$HERE/postgresql/market.conf" "/etc/postgresql/$PG_MAJOR/main/conf.d/market.conf"
systemctl restart "postgresql@$PG_MAJOR-main"

log "App user and directories"
id market >/dev/null 2>&1 || useradd --system --home-dir "$APP_HOME" --create-home --shell /usr/sbin/nologin market
install -d -o market -g market "$APP_DIR"
install -d -m 750 -o root -g market "$ETC_DIR"
install -d -m 750 -o postgres -g postgres /var/backups/market

log "uv"
command -v uv >/dev/null || curl -LsSf https://astral.sh/uv/install.sh | env UV_INSTALL_DIR=/usr/local/bin UV_NO_MODIFY_PATH=1 sh

log "Clone repo"
if [[ ! -d "$APP_DIR/.git" ]]; then
    sudo -u market git clone --quiet "$REPO_URL" "$APP_DIR"
fi

log "Database role and database 'market'"
if [[ ! -f "$ENV_FILE" ]]; then
    DB_PASSWORD="$(openssl rand -hex 24)"  # hex: nothing to URL-encode
    sudo -u postgres psql -v ON_ERROR_STOP=1 -q <<EOF
DO \$\$ BEGIN
  IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'market') THEN
    CREATE ROLE market LOGIN;
  END IF;
END \$\$;
ALTER ROLE market PASSWORD '$DB_PASSWORD';
EOF
    sudo -u postgres psql -tAc "SELECT 1 FROM pg_database WHERE datname = 'market'" | grep -q 1 \
        || sudo -u postgres createdb -O market market

    log "Writing $ENV_FILE (fill in the secrets afterwards)"
    umask 027
    cat > "$ENV_FILE" <<EOF
# Market API settings (systemd EnvironmentFile; no quotes, no 'export').
DATABASE_URL=postgresql+psycopg://market:$DB_PASSWORD@127.0.0.1:5432/market
TZ=Asia/Taipei
SITE_URL=https://ace-market.vercel.app
CORS_ORIGINS=https://ace-market.vercel.app

# Phase 2 (running next to Render): keep the scheduler and notifications OFF here,
# otherwise Discord / email alerts go out twice. Turn them on at cutover (Phase 3).
SCHEDULE_ENABLED=0
# DISCORD_WEBHOOK_URL=
# GMAIL_USER=
# GMAIL_APP_PASSWORD=

GOOGLE_CLIENT_ID=
JOBS_API_KEY=
EOF
    chown root:market "$ENV_FILE"
    chmod 640 "$ENV_FILE"
else
    echo "$ENV_FILE exists, leaving it alone"
fi

log "Backup settings"
if [[ ! -f "$ETC_DIR/backup.env" ]]; then
    echo "BACKUP_BUCKET=${BACKUP_BUCKET:-}" > "$ETC_DIR/backup.env"
    chown root:postgres "$ETC_DIR/backup.env"
    chmod 640 "$ETC_DIR/backup.env"
fi

log "Caddy (HTTPS via Let's Encrypt)"
if [[ -z "${API_HOST:-}" ]]; then
    IP="$(curl -fsS -H 'Metadata-Flavor: Google' \
        http://metadata.google.internal/computeMetadata/v1/instance/network-interfaces/0/access-configs/0/external-ip)"
    API_HOST="${IP//./-}.sslip.io"
fi
echo "$API_HOST" > "$ETC_DIR/api-host"
sed "s/__API_HOST__/$API_HOST/" "$HERE/Caddyfile" > /etc/caddy/Caddyfile
systemctl reload-or-restart caddy

log "systemd units"
install -m 644 "$HERE/systemd/market-api.service" /etc/systemd/system/
install -m 644 "$HERE/systemd/market-backup.service" /etc/systemd/system/
install -m 644 "$HERE/systemd/market-backup.timer" /etc/systemd/system/
systemctl daemon-reload
systemctl enable market-api.service >/dev/null
systemctl enable --now market-backup.timer >/dev/null

cat <<EOF

Done. API host: https://$API_HOST

Next (deploy/gcp/README.md):
  1. Fill in secrets:      sudo nano $ENV_FILE
  2. Restore Supabase:     sudo $APP_DIR/deploy/gcp/restore.sh market.dump
  3. Install and start:    sudo $APP_DIR/deploy/gcp/deploy.sh
EOF
