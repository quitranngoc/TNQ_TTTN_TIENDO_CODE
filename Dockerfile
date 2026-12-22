FROM python:3.12-slim AS base
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1
WORKDIR /app

FROM base AS builder
COPY --from=ghcr.io/astral-sh/uv:latest /uv /usr/local/bin/uv
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project

FROM base AS runtime
RUN useradd --create-home --shell /bin/bash app
COPY --from=builder /app/.venv /app/.venv
COPY . .
ENV PATH="/app/.venv/bin:$PATH"
RUN mkdir -p /app/media /app/staticfiles && \
    DJANGO_SECRET_KEY=build-only \
    DATABASE_URL=sqlite:///tmp/build.db \
    USE_REDIS_CACHE=False \
    python manage.py collectstatic --noinput --settings=config.settings_prod && \
    rm -f /tmp/build.db && \
    chown -R app:app /app/media /app/staticfiles

USER app
EXPOSE 8000
CMD ["sh", "-c", "python manage.py migrate --noinput && gunicorn config.wsgi:application --bind 0.0.0.0:${PORT:-8000} --workers ${WEB_CONCURRENCY:-2}"]
