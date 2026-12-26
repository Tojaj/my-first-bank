# syntax=docker/dockerfile:1
#
# One image for the Raspberry Pi 5 (linux/arm64) and PCs (linux/amd64). The base image is pinned by the
# multi-arch index digest. Dependabot renews the digest; both FROM lines must have the same one.
# Secrets are never built in: MFB_SECRET_KEY comes from the runtime environment only.

FROM python:3.13-slim@sha256:608ead88b4be5e5f73e861b3fc7cc07076c9565a907051140a252e4d7be36534 AS builder

ENV PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    UV_PYTHON_DOWNLOADS=never \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy

RUN pip install --no-cache-dir uv==0.11.32 \
    && apt-get update \
    && apt-get install -y --no-install-recommends gettext \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /srv/app
COPY app/pyproject.toml app/uv.lock ./
RUN uv sync --locked --no-dev

COPY app/ ./
RUN msgfmt --check -o locale/cs/LC_MESSAGES/django.mo locale/cs/LC_MESSAGES/django.po
# The settings need a key and a database path, but this command uses neither.
RUN MFB_DEBUG=1 MFB_DB_PATH=/tmp/unused.sqlite3 .venv/bin/python manage.py collectstatic --noinput


FROM python:3.13-slim@sha256:608ead88b4be5e5f73e861b3fc7cc07076c9565a907051140a252e4d7be36534 AS runtime

ENV PATH="/srv/app/.venv/bin:$PATH" \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    MFB_DB_PATH=/data/db.sqlite3

RUN groupadd --system --gid 10001 mfb \
    && useradd --system --uid 10001 --gid mfb --no-create-home --shell /usr/sbin/nologin mfb \
    && mkdir /data \
    && chown mfb:mfb /data

LABEL org.opencontainers.image.source="https://github.com/Tojaj/my-first-bank" \
    org.opencontainers.image.description="My First Bank: teaches kids saving and compound interest" \
    org.opencontainers.image.licenses="GPL-3.0"

COPY --from=builder /srv/app /srv/app
COPY deploy/entrypoint.sh /srv/entrypoint.sh
COPY deploy/backup.sh /srv/backup.sh
WORKDIR /srv/app

# Shown in the log and in the settings, next to the version. Empty in a local build. After the
# copies, so that a new commit keeps the cached layers.
ARG MFB_COMMIT=""
ENV MFB_COMMIT=$MFB_COMMIT

VOLUME /data
EXPOSE 8000
USER 10001

# The health check is in compose.yaml: Podman drops HEALTHCHECK from OCI images.

# Copies and migrates the database, then runs CMD.
ENTRYPOINT ["/srv/entrypoint.sh"]
# One worker, because the lock of the write path, the tick and the jobs belong to one process
# (TIM-021). Several threads, because with one a slow download blocks everyone else, and after
# 30 seconds gunicorn cuts it off and kills the worker.
# No control socket: gunicorn would put it in the home directory, which this user does not have,
# and log an error at every start. Nothing here uses it.
CMD ["gunicorn", "--bind", "0.0.0.0:8000", "--workers", "1", "--threads", "4", "--no-control-socket", "mfb.wsgi:application"]
