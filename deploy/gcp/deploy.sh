#!/bin/bash
# Update the VM to the latest origin/main and restart the API. Run on the VM:
#
#   sudo /opt/market/deploy/gcp/deploy.sh
#
# or from your machine:
#
#   gcloud compute ssh market --zone us-west1-b --tunnel-through-iap -- sudo /opt/market/deploy/gcp/deploy.sh
#
# Everything is inside main(), so bash has read the whole script before `git pull` rewrites this file.
set -euo pipefail

main() {
    local app_dir=/opt/market
    local here="$app_dir/deploy/gcp"

    [[ $EUID -eq 0 ]] || { echo "run as root (sudo)" >&2; exit 1; }

    echo "==> git pull"
    sudo -u market git -C "$app_dir" pull --ff-only --quiet origin main
    sudo -u market git -C "$app_dir" log -1 --format='    %h %s'

    echo "==> uv sync"
    (cd "$app_dir/backend" && sudo -u market uv sync --frozen --no-dev --quiet)

    echo "==> systemd units and Caddyfile"
    local changed=0
    for unit in market-api.service market-backup.service market-backup.timer; do
        if ! cmp -s "$here/systemd/$unit" "/etc/systemd/system/$unit"; then
            install -m 644 "$here/systemd/$unit" /etc/systemd/system/
            changed=1
        fi
    done
    if [[ $changed -eq 1 ]]; then systemctl daemon-reload; fi

    local caddy_new
    caddy_new="$(sed "s/__API_HOST__/$(cat /etc/market/api-host)/" "$here/Caddyfile")"
    if [[ "$caddy_new" != "$(cat /etc/caddy/Caddyfile)" ]]; then
        printf '%s\n' "$caddy_new" > /etc/caddy/Caddyfile
        systemctl reload caddy
    fi

    echo "==> restart market-api"
    systemctl restart market-api

    # /api/metrics does not touch the database; the lifespan (init_db, scheduler) runs before
    # uvicorn accepts connections, so a 200 here means startup finished.
    for _ in $(seq 1 60); do
        if curl -fsS -o /dev/null http://127.0.0.1:8000/api/metrics; then
            echo "==> healthy: https://$(cat /etc/market/api-host)/docs"
            return 0
        fi
        sleep 2
    done
    echo "!! market-api did not become healthy in 120s" >&2
    journalctl -u market-api -n 50 --no-pager >&2
    exit 1
}

main "$@"
