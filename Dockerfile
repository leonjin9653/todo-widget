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

# Use the virtualenv uv created.
ENV PATH="/app/.venv/bin:$PATH"

# Run through sh so ${PORT} expands (Render sets PORT, default 10000).
# "exec" makes uvicorn replace sh, so it receives the stop signal directly
# and shuts down cleanly on redeploys.
# --proxy-headers: trust Render's proxy, which handles HTTPS in front of us.
CMD ["sh", "-c", "exec uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-10000} --proxy-headers --forwarded-allow-ips='*'"]
