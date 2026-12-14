# AI Data Analyst: one container with the API and the built web app on :8000.
#   docker compose up --build        (see docker-compose.yml)

# ---- 1. build the React frontend ----------------------------------------------------------
FROM node:22-slim AS web
WORKDIR /web
COPY web/package.json web/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY web/ ./
RUN npm run build

# ---- 2. Python runtime --------------------------------------------------------------------
FROM python:3.12-slim AS app
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    ANALYST_HOME=/data

WORKDIR /app
# dependencies first, so code changes don't reinstall them
COPY pyproject.toml README.md ./
RUN mkdir -p src/analyst && touch src/analyst/__init__.py \
 && pip install -e . \
 && rm -rf src
COPY src/ src/
COPY data/ data/
COPY --from=web /web/dist web/dist

# The app runs as a normal user. /data (conversations, checkpoints, uploads) is a volume or a
# hosting provider's disk, often mounted root-owned: the entrypoint fixes ownership, then drops
# to that user before starting the server.
RUN useradd --create-home --uid 1000 analyst && mkdir -p /data && chown analyst:analyst /data
COPY docker-entrypoint.sh /usr/local/bin/docker-entrypoint.sh
RUN chmod +x /usr/local/bin/docker-entrypoint.sh

# Render and most hosts pass the port in $PORT; 8000 otherwise
ENV PORT=8000
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
  CMD python -c "import os, urllib.request; urllib.request.urlopen(f'http://127.0.0.1:{os.environ.get(\"PORT\", \"8000\")}/api/health', timeout=4)"

ENTRYPOINT ["docker-entrypoint.sh"]
CMD ["sh", "-c", "exec uvicorn analyst.server:app --host 0.0.0.0 --port \"$PORT\" --app-dir src --proxy-headers --forwarded-allow-ips='*'"]
