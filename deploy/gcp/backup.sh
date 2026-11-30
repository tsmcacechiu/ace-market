#!/bin/bash
# Daily pg_dump of the `market` DB, run by market-backup.timer as the postgres user.
# Keeps the last 7 dumps in /var/backups/market and, if BACKUP_BUCKET is set in
# /etc/market/backup.env, uploads each one to gs://BACKUP_BUCKET (set a 30-day lifecycle there).
set -euo pipefail

dir=/var/backups/market
file="$dir/market-$(date +%F).dump"

pg_dump -Fc market -f "$file.tmp"
mv "$file.tmp" "$file"
echo "dumped $(du -h "$file" | cut -f1) to $file"

ls -1t "$dir"/market-*.dump | tail -n +8 | xargs -r rm --

if [[ -n "${BACKUP_BUCKET:-}" ]]; then
    gcloud storage cp --quiet "$file" "${BACKUP_BUCKET%/}/"
    echo "uploaded to ${BACKUP_BUCKET%/}/$(basename "$file")"
fi
