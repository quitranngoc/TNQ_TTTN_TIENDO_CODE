#!/usr/bin/env bash
set -euo pipefail

COMPOSE_FILE="${COMPOSE_FILE:-docker-compose.yml}"
BACKUP_DIR="${BACKUP_DIR:-./backups}"
DB_USER="${DB_USER:-postgres}"
DB_NAME="${DB_NAME:-ticketdesk}"
RETENTION_DAYS="${RETENTION_DAYS:-14}"

mkdir -p "$BACKUP_DIR"
TIMESTAMP="$(date +%F_%H%M%S)"
DUMP_FILE="${BACKUP_DIR}/ticketdesk_${TIMESTAMP}.dump"

echo "==> Creating PostgreSQL backup: ${DUMP_FILE}"
docker compose -f "$COMPOSE_FILE" exec -T db \
    pg_dump -U "$DB_USER" -Fc "$DB_NAME" > "$DUMP_FILE"

if [ ! -s "$DUMP_FILE" ]; then
    echo "ERROR: Backup file is empty: ${DUMP_FILE}"
    rm -f "$DUMP_FILE"
    exit 1
fi

echo "==> Verifying backup archive..."
docker compose -f "$COMPOSE_FILE" exec -T db \
    pg_restore --list < "$DUMP_FILE" > /dev/null

echo "==> Pruning backups older than ${RETENTION_DAYS} days..."
find "$BACKUP_DIR" -name "ticketdesk_*.dump" -mtime "+${RETENTION_DAYS}" -delete

echo "==> Backup completed successfully: ${DUMP_FILE}"
