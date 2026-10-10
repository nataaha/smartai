# Web app (ui/), built with pnpm: corepack provides the version pinned in
# package.json "packageManager".
FROM node:22-bookworm-slim AS ui
ENV COREPACK_ENABLE_DOWNLOAD_PROMPT=0
RUN corepack enable
WORKDIR /src/ui
COPY ui/package.json ui/pnpm-lock.yaml ./
RUN --mount=type=cache,id=pnpm,target=/root/.local/share/pnpm/store \
    pnpm install --frozen-lockfile
COPY ui/index.html ui/tsconfig.json ui/vite.config.ts ./
COPY ui/src ./src
RUN pnpm run build

FROM ghcr.io/astral-sh/uv:python3.13-bookworm-slim

# system libraries
RUN apt-get update && apt-get upgrade -y \
    && apt-get install -y --no-install-recommends \
        libgl1 libpango-1.0-0 libpangoft2-1.0-0 \
    && rm -rf /var/lib/apt/lists/*

RUN mkdir -p /app/smartai /opt/smartai
WORKDIR /app

# dependency metadata (resolved at runtime by bootstrap.sh, but kept here so the lock travels with the image)
COPY pyproject.toml uv.lock ./

# application code and config
COPY ./smartai/ /app/smartai/
COPY --from=ui /src/ui/dist /app/ui/dist
COPY ./package_info.json /app/
COPY ./bootstrap.sh /app/
COPY ./README.md /app/
COPY ./docker/config.conf /opt/smartai/config.ini
RUN touch /opt/smartai/cert_public.pem && chmod +x /app/bootstrap.sh

ENV PYTHONUNBUFFERED=1 \
    UV_COMPILE_BYTECODE=1 \
    UV_PYTHON_DOWNLOADS=0

EXPOSE 5000 2575
ENTRYPOINT ["/app/bootstrap.sh"]