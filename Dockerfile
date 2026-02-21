# syntax=docker/dockerfile:1.7

# RepCheck Dockerfile
# - Multi-stage with dev + prod
# - Secrets via environment variables (no secrets baked into image)

ARG PYTHON_VERSION=3.11

########################
# Base (shared)
########################
FROM python:${PYTHON_VERSION}-slim AS base

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app

# Runtime libs for Pillow + reportlab
RUN apt-get update && apt-get install -y --no-install-recommends \
      ca-certificates \
      curl \
      libjpeg62-turbo \
      zlib1g \
      libfreetype6 \
      liblcms2-2 \
      libopenjp2-7 \
      libtiff6 \
    && rm -rf /var/lib/apt/lists/*

########################
# Builder (wheels)
########################
FROM base AS builder

RUN apt-get update && apt-get install -y --no-install-recommends \
      build-essential \
    && rm -rf /var/lib/apt/lists/*

# Copy only metadata first for better layer caching
COPY pyproject.toml README.md LICENSE .
COPY src ./src

RUN python -m pip install -U pip \
  && python -m pip wheel --wheel-dir /wheels .

########################
# Production
########################
FROM base AS prod

# Create non-root user
RUN useradd -r -u 10001 -g root repcheck

COPY --from=builder /wheels /wheels
RUN python -m pip install --no-cache-dir /wheels/* \
  && rm -rf /wheels

# Optional: store bot state + logs
RUN mkdir -p /data && chown -R repcheck:root /data

USER repcheck

# Healthcheck: ensures code imports and required env vars exist
# (Container becomes unhealthy if secrets are missing)
HEALTHCHECK --interval=30s --timeout=10s --start-period=20s --retries=3 \
  CMD repcheck config doctor >/dev/null 2>&1 || exit 1

# Default: run Twitter bot
ENV REPCHECK_ENV=prod
CMD ["repcheck", "bot", "twitter", "--poll-interval", "20", "--state-path", "/data/.repcheck-twitter-state.json"]

########################
# Development
########################
FROM base AS dev

RUN apt-get update && apt-get install -y --no-install-recommends \
      build-essential \
      git \
    && rm -rf /var/lib/apt/lists/*

COPY pyproject.toml README.md LICENSE .
COPY src ./src
COPY tests ./tests

RUN python -m pip install -U pip \
  && pip install -e ".[dev]"

CMD ["bash"]
