# Local personal-use console image for phase one. This is not a formal release
# artifact, does not add authentication and must only be published on loopback.
# Base images are pinned by digest; update digests only after a reviewed bump.

FROM node:22.23.1-bookworm-slim@sha256:6c74791e557ce11fc957704f6d4fe134a7bc8d6f5ca4403205b2966bd488f6b3 AS frontend-build
WORKDIR /build/frontend
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY frontend/ ./
RUN npm run build

FROM python:3.11-slim@sha256:7032841967d07aa3353905945dc186901c89b6b319c61425f4439f677a4a8a34 AS runtime

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PIP_NO_CACHE_DIR=1

RUN groupadd --system --gid 10001 aqs \
    && useradd --system --uid 10001 --gid 10001 --no-create-home --shell /usr/sbin/nologin aqs

WORKDIR /app

COPY infrastructure/app/requirements.txt /tmp/requirements.txt
RUN python -m pip install --no-cache-dir --no-compile -r /tmp/requirements.txt \
    && rm /tmp/requirements.txt

COPY --chown=root:root poc /app/poc
COPY --chown=root:root scripts /app/scripts
COPY --chown=root:root config /app/config
COPY --from=frontend-build --chown=root:root /build/frontend/dist /app/frontend/dist

# All mutable state lives under the /data volume. On Linux the secret store falls
# back to 0600 files (logged as file-permissions-0600), not Windows DPAPI.
RUN mkdir -p /data/model-secrets \
    && chown -R 10001:10001 /data \
    && chmod 0700 /data /data/model-secrets

USER 10001:10001

EXPOSE 8770

HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
    CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8770/api/v1/dashboard/overview', timeout=3).read()"]

CMD ["python", "-X", "utf8", "scripts/run_dashboard_service.py", \
     "--host", "0.0.0.0", "--port", "8770", \
     "--database", "/data/research.sqlite3", \
     "--chat-database", "/data/public-chat.sqlite3", \
     "--tasks-database", "/data/tasks.sqlite3", \
     "--model-config-database", "/data/model-config.sqlite3", \
     "--model-secrets-dir", "/data/model-secrets", \
     "--dist", "/app/frontend/dist"]
