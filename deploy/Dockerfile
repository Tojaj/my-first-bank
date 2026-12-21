# syntax=docker/dockerfile:1
#
# One image for the Raspberry Pi 5 (linux/arm64). The base image is pinned by the
# multi-arch index digest; refresh it deliberately with `docker buildx imagetools inspect`.
# Secrets are never built in: MFB_SECRET_KEY comes from the runtime environment only.

FROM python:3.13-slim@sha256:608ead88b4be5e5f73e861b3fc7cc07076c9565a907051140a252e4d7be36534 AS builder

ENV PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    UV_PYTHON_DOWNLOADS=never \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy

RUN pip install --no-cache-dir uv==0.11.32

WORKDIR /srv/app
COPY app/pyproject.toml app/uv.lock ./
RUN uv sync --locked --no-dev

COPY app/ ./


FROM python:3.13-slim@sha256:608ead88b4be5e5f73e861b3fc7cc07076c9565a907051140a252e4d7be36534 AS runtime

ENV PATH="/srv/app/.venv/bin:$PATH" \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    MFB_DB_PATH=/data/db.sqlite3

RUN groupadd --system --gid 10001 mfb \
    && useradd --system --uid 10001 --gid mfb --no-create-home --shell /usr/sbin/nologin mfb \
    && mkdir /data \
    && chown mfb:mfb /data

COPY --from=builder /srv/app /srv/app
WORKDIR /srv/app

VOLUME /data
EXPOSE 8000
USER 10001

# Host header must be allowed by MFB_ALLOWED_HOSTS (see deploy/env.example).
HEALTHCHECK --interval=10s --timeout=5s --start-period=5s --retries=3 \
    CMD ["python", "-c", "import sys, urllib.request as r; q = r.Request('http://127.0.0.1:8000/healthz', headers={'Host': 'localhost'}); sys.exit(0 if r.urlopen(q, timeout=4).read() == b'ok' else 1)"]

CMD ["gunicorn", "--bind", "0.0.0.0:8000", "--workers", "1", "--threads", "1", "mfb.wsgi:application"]
