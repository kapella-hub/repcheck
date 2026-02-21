#!/usr/bin/env bash
set -euo pipefail

# Minimal Postgres backup helper.
# Usage:
#   DATABASE_URL=postgresql://user:pass@host:5432/db ./infra/db/backup.sh

: "${DATABASE_URL:?DATABASE_URL is required}"

TS="$(date -u +%Y%m%dT%H%M%SZ)"
OUT_DIR="${OUT_DIR:-./backups}"
mkdir -p "$OUT_DIR"

OUT_FILE="$OUT_DIR/repcheck-$TS.dump"

echo "Writing $OUT_FILE"
pg_dump --format=custom "$DATABASE_URL" > "$OUT_FILE"

echo "Done"
