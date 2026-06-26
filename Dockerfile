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
COPY ./package_info.json /app/
COPY ./bootstrap.sh /app/
COPY ./README.md /app/
COPY ./docker/config.conf /opt/smartai/config.ini
RUN touch /opt/smartai/cert_public.pem && chmod +x /app/bootstrap.sh

ENV PYTHONUNBUFFERED=1 \
    UV_COMPILE_BYTECODE=1 \
    UV_PYTHON_DOWNLOADS=0

EXPOSE 5000
ENTRYPOINT ["/app/bootstrap.sh"]