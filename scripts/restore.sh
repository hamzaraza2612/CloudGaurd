#!/usr/bin/env bash
# CloudGuard restore. DESTRUCTIVE: replaces the current database and log store.
# Usage: scripts/restore.sh backups/cloudguard-YYYYMMDDTHHMMSSZ
set -euo pipefail
SRC="${1:?usage: scripts/restore.sh <backup-dir>}"
( cd "$SRC" && sha256sum -c SHA256SUMS )
read -r -p "This replaces ALL current CloudGuard data. Type RESTORE to continue: " ans
[ "$ans" = "RESTORE" ] || { echo "Aborted."; exit 1; }
docker compose stop api worker scheduler web
docker compose up -d postgres
sleep 3
docker compose exec -T postgres pg_restore -U cloudguard -d cloudguard --clean --if-exists --no-owner < "$SRC/db.dump"
docker compose run --rm --no-deps -T --entrypoint sh api -c 'find /var/lib/cloudguard/logs -mindepth 1 -delete; tar -C /var/lib/cloudguard/logs -xzf -' < "$SRC/logs.tar.gz"
docker compose up -d
echo "Restore complete. Logs older than 7 days will be purged by the next retention run."
