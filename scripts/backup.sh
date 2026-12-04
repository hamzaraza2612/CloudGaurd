#!/usr/bin/env bash
# CloudGuard backup: PostgreSQL dump + log store archive.
# Usage: scripts/backup.sh [backup-dir]   (default ./backups). Run from the repo root.
set -euo pipefail
DIR="${1:-./backups}"
TS="$(date -u +%Y%m%dT%H%M%SZ)"
OUT="$DIR/cloudguard-$TS"
mkdir -p "$OUT"
echo "Dumping database..."
docker compose exec -T postgres pg_dump -U cloudguard -d cloudguard -Fc > "$OUT/db.dump"
echo "Archiving log store..."
docker compose exec -T api tar -C /var/lib/cloudguard/logs -czf - . > "$OUT/logs.tar.gz"
( cd "$OUT" && sha256sum db.dump logs.tar.gz > SHA256SUMS )
echo "Backup written to $OUT"
# Keep the 14 newest backups
ls -1dt "$DIR"/cloudguard-* 2>/dev/null | tail -n +15 | xargs -r rm -rf
