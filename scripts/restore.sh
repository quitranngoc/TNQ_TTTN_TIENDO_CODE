#!/usr/bin/env bash
set -euo pipefail

if [ $# -lt 1 ]; then
    echo "Usage: $0 <path-to-backup.dump>"
    exit 1
fi

DUMP_FILE="$1"
COMPOSE_FILE="${COMPOSE_FILE:-docker-compose.yml}"
DB_USER="${DB_USER:-postgres}"
DB_NAME="${DB_NAME:-ticketdesk}"

if [ ! -s "$DUMP_FILE" ]; then
    echo "ERROR: Backup file does not exist or is empty: ${DUMP_FILE}"
    exit 1
fi

echo "==> Validating archive before restore..."
docker compose -f "$COMPOSE_FILE" exec -T db \
    pg_restore --list < "$DUMP_FILE" > /dev/null

echo "==> Restoring database '${DB_NAME}' from ${DUMP_FILE}..."
docker compose -f "$COMPOSE_FILE" exec -T db \
    pg_restore -U "$DB_USER" -d "$DB_NAME" --clean --if-exists --no-owner --no-privileges < "$DUMP_FILE"

echo "==> Restore completed successfully!"
