#!/bin/bash
# Load a pg_dump (custom format) of the Supabase `public` schema into the local `market` DB,
# replacing what is there. Used in Phase 2 (first copy) and Phase 3 (cutover).
#
# Make the dump (on your machine or the VM; pg_dump must be >= the Supabase server version):
#   pg_dump "$SUPABASE_URL" --schema=public --no-owner --no-privileges -Fc -f market.dump
#   ($SUPABASE_URL is the Session pooler URL WITHOUT the "+psycopg" part)
#
# Then on the VM:
#   sudo systemctl stop market-api
#   sudo /opt/market/deploy/gcp/restore.sh market.dump
#   sudo /opt/market/deploy/gcp/deploy.sh
set -euo pipefail

[[ $EUID -eq 0 ]] || { echo "run as root (sudo): it reads /etc/market/market.env" >&2; exit 1; }
dump="${1:?usage: restore.sh <file.dump>}"
[[ -r "$dump" ]] || { echo "cannot read $dump" >&2; exit 1; }

if systemctl is-active --quiet market-api; then
    echo "market-api is running; stop it first: sudo systemctl stop market-api" >&2
    exit 1
fi

# --single-transaction: any error rolls the whole restore back, the old data stays.
# DATABASE_URL from the env file, minus SQLAlchemy's "+psycopg" driver suffix.
url="$(grep '^DATABASE_URL=' /etc/market/market.env | cut -d= -f2- | sed 's/+psycopg//')"

pg_restore --dbname="$url" --clean --if-exists --no-owner --no-privileges --single-transaction "$dump"

echo "Restored. Row counts:"
psql "$url" -c "
  select relname as table, n_live_tup as rows
  from pg_stat_user_tables order by relname;" 2>/dev/null || true
psql "$url" -qc "analyze;"
