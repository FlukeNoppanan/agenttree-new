FROM node:24-bookworm-slim@sha256:873f586f3794f52281bd039bf02c048a0be08fde619338f9941bad1eb6b34530 AS node-runtime

FROM python:3.12-slim-bookworm@sha256:44cf1793efa7c7a476bb0f2cff81443f4a072c90c1cb127e2924933daa3e8c64

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PYTHONPATH=/app

# Node/npm/npx support existing stdio MCP configurations such as the Filesystem server.
RUN apt-get update \
    && apt-get install --no-install-recommends -y git ca-certificates libstdc++6 libatomic1 \
    && rm -rf /var/lib/apt/lists/*
COPY --from=node-runtime /usr/local/bin/node /usr/local/bin/node
COPY --from=node-runtime /usr/local/lib/node_modules/npm /usr/local/lib/node_modules/npm
RUN ln -s /usr/local/lib/node_modules/npm/bin/npm-cli.js /usr/local/bin/npm \
    && ln -s /usr/local/lib/node_modules/npm/bin/npx-cli.js /usr/local/bin/npx

WORKDIR /app
COPY requirements-base.txt requirements-docker.txt requirements-release-constraints.txt ./
COPY .release/core/ .release/core/
RUN (cd .release/core && sha256sum -c SHA256SUMS) && pip install -r requirements-docker.txt
COPY alembic.ini ./
COPY alembic ./alembic
COPY backend ./backend
COPY scripts ./scripts
COPY backend/docker-entrypoint.sh /usr/local/bin/studio-entrypoint
RUN chmod 755 /usr/local/bin/studio-entrypoint \
    && mkdir -p /workspace /var/lib/agenttree-studio

EXPOSE 8000
ENTRYPOINT ["studio-entrypoint"]
