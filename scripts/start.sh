#!/bin/sh
# Container start command: apply database migrations, then start the server.
# Render's free tier has no separate pre-deploy step, so migrations run here.
set -e

if [ -n "$DATABASE_URL" ]; then
  # Brings the database up to the latest migration. Does nothing if it
  # already is. If it fails, the container exits and Render keeps the old
  # version running.
  alembic upgrade head
else
  echo "WARNING: DATABASE_URL not set; skipping migrations" >&2
fi

# exec: uvicorn replaces this shell, so it receives stop signals directly.
# --proxy-headers: trust Render's proxy, which handles HTTPS in front of us.
exec uvicorn app.main:app --host 0.0.0.0 --port "${PORT:-10000}" \
  --proxy-headers --forwarded-allow-ips='*'
