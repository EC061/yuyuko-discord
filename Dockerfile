# syntax=docker/dockerfile:1
# Multi-arch image (linux/amd64 + linux/arm64)
# Debian 13 (Trixie) provides glibc 2.41 (>= 2.38 required for prebuilt honker manylinux_2_38 wheels)
FROM python:3.12-slim-trixie

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    UV_LINK_MODE=copy \
    PATH="/app/.venv/bin:$PATH" \
    PLAYWRIGHT_BROWSERS_PATH=/ms-playwright \
    DATA_DIR=/data

WORKDIR /app

# Create non-root user & writable /data up front (cached, avoids late chown copy-up)
RUN useradd -u 10001 -m -s /usr/sbin/nologin botuser \
    && mkdir -p /data \
    && chown botuser:botuser /data

# Install CJK fonts for crisp Chinese card rendering + libatomic1 for Playwright driver
RUN apt-get update && apt-get install -y --no-install-recommends \
    ca-certificates \
    libatomic1 \
    fonts-noto-cjk \
    fonts-noto-color-emoji \
    && rm -rf /var/lib/apt/lists/*

# Install uv
COPY --from=ghcr.io/astral-sh/uv:0.6 /uv /uvx /usr/local/bin/

# Declare ARG here so Playwright version bumps never invalidate base OS / font layers above.
# Install Playwright headless Chromium in its own layer keyed ONLY on PLAYWRIGHT_VERSION
# so unrelated Python lockfile bumps (e.g. httpx, discord.py) never re-download Chromium.
ARG PLAYWRIGHT_VERSION=1.65.2
RUN uvx --from "playwright==${PLAYWRIGHT_VERSION}" playwright install --with-deps --only-shell chromium \
    && chmod -R a+rX /ms-playwright \
    && rm -rf /var/lib/apt/lists/* /root/.cache

# Install Python dependencies BEFORE copying app source so code edits hit Docker cache,
# and fail fast if PLAYWRIGHT_VERSION drifts from uv.lock (e.g. stale default on local docker build).
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project \
    && /app/.venv/bin/python -c "import importlib.metadata as m, os; want = os.environ['PLAYWRIGHT_VERSION']; got = m.version('playwright'); assert got == want, f'PLAYWRIGHT_VERSION ({want}) != uv.lock playwright ({got})'" \
    && rm -rf /root/.cache

# Now copy application source & runtime assets and install project into .venv
# Keep /app root-owned and world-readable (app writes only to DATA_DIR=/data)
COPY --chmod=a+rX README.md ./
COPY --chmod=a+rX src ./src
COPY --chmod=a+rX locales ./locales
COPY --chmod=a+rX templates ./templates
COPY --chmod=a+rX assets ./assets
RUN uv sync --frozen --no-dev \
    && rm -rf /root/.cache

USER botuser

HEALTHCHECK --interval=60s --timeout=10s --start-period=30s --retries=3 \
    CMD ["wows-bot", "--healthcheck"]

ENTRYPOINT ["wows-bot"]
