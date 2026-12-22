#!/usr/bin/env bash
set -euo pipefail

APP_DIR="${APP_DIR:-/srv/ticketdesk}"
COMPOSE_FILE="${COMPOSE_FILE:-docker-compose.prod.yml}"
HEALTHCHECK_URL="${HEALTHCHECK_URL:-http://127.0.0.1:8000/healthz/}"

if [ -n "${1:-}" ]; then
    export TICKETDESK_IMAGE="ghcr.io/quitranngoc/tnq_tttn_tiendo_code:${1}"
fi

cd "$APP_DIR"
echo "==> Pulling image: ${TICKETDESK_IMAGE:-ghcr.io/quitranngoc/tnq_tttn_tiendo_code:latest}"
docker compose -f "$COMPOSE_FILE" pull

echo "==> Running Django migrations..."
docker compose -f "$COMPOSE_FILE" run --rm web python manage.py migrate --noinput

echo "==> Starting services..."
docker compose -f "$COMPOSE_FILE" up -d --remove-orphans

echo "==> Waiting 5s before health check..."
sleep 5
curl -fsS "$HEALTHCHECK_URL" || {
    echo "Health check FAIL at $HEALTHCHECK_URL"
    exit 1
}

echo ""
echo "==> Deploy succeeded!"
