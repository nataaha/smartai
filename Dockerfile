# base image — uv on Python 3.13 (Debian slim)
FROM ghcr.io/astral-sh/uv:python3.13-bookworm-slim

# -----------------------------------
# system libraries (build first so this layer caches well)
RUN apt-get update && apt-get upgrade -y \
    && apt-get install -y --no-install-recommends \
        libgl1 libpango-1.0-0 libpangoft2-1.0-0 \
    && rm -rf /var/lib/apt/lists/*

# -----------------------------------
# required folders
RUN mkdir -p /app/smartai /opt/smartai

WORKDIR /app

# -----------------------------------
# install dependencies first, using only the lock metadata
# this layer is cached unless pyproject.toml / uv.lock change
ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=0 \
    PYTHONUNBUFFERED=1

COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-install-project --no-dev

# -----------------------------------
# copy the rest of the source, then install the project itself
COPY ./smartai/ /app/smartai/
COPY ./package_info.json /app/
COPY ./bootstrap.sh /app/
COPY ./README.md /app/
COPY ./docker/config.conf /opt/smartai/config.ini
RUN touch /opt/smartai/cert_public.pem

RUN uv sync --frozen --no-dev

# -----------------------------------
# put the venv on PATH so bootstrap.sh can call granian/celery directly
ENV PATH="/app/.venv/bin:$PATH"

RUN chmod +x /app/bootstrap.sh

# -----------------------------------
EXPOSE 5000
ENTRYPOINT ["/app/bootstrap.sh"]
