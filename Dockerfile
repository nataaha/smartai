# ---------- builder ----------
FROM ghcr.io/astral-sh/uv:python3.13-bookworm-slim AS builder

ENV UV_COMPILE_BYTECODE=1 \
    UV_PYTHON_DOWNLOADS=0

WORKDIR /app
COPY pyproject.toml uv.lock ./
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-install-project --no-dev

COPY ./smartai/ /app/smartai/
COPY ./README.md /app/
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-dev

# ---------- runtime ----------
FROM python:3.13-slim-bookworm

RUN apt-get update && apt-get upgrade -y \
    && apt-get install -y --no-install-recommends \
        libgl1 libpango-1.0-0 libpangoft2-1.0-0 \
    && rm -rf /var/lib/apt/lists/*

RUN mkdir -p /app/smartai /opt/smartai
WORKDIR /app

# copy only the built virtualenv and app code
COPY --from=builder /app/.venv /app/.venv
COPY ./smartai/ /app/smartai/
COPY ./package_info.json /app/
COPY ./bootstrap.sh /app/
COPY ./README.md /app/
COPY ./docker/config.conf /opt/smartai/config.ini
RUN touch /opt/smartai/cert_public.pem && chmod +x /app/bootstrap.sh

ENV PATH="/app/.venv/bin:$PATH" \
    PYTHONUNBUFFERED=1

EXPOSE 5000
ENTRYPOINT ["/app/bootstrap.sh"]