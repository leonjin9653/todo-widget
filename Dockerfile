# Small official Python image. Same minor version as .python-version.
FROM python:3.13-slim

# Copy the uv binary in from its official image (no pip install needed).
COPY --from=ghcr.io/astral-sh/uv:0.11 /uv /usr/local/bin/uv

WORKDIR /app

# Install dependencies first, in their own layer. Docker reuses this layer
# on later builds as long as pyproject.toml and uv.lock don't change.
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project

# Then copy the code, which changes often.
COPY app ./app
COPY alembic ./alembic
COPY alembic.ini ./
COPY scripts/start.sh ./scripts/start.sh

# Use the virtualenv uv created.
ENV PATH="/app/.venv/bin:$PATH"

# Migrate the database, then start uvicorn. See scripts/start.sh.
CMD ["sh", "scripts/start.sh"]
