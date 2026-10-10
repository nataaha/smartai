#!/usr/bin/env bash
# Superset for SmartAI with plain podman, from the image CI publishes — the same
# services as docker/docker-compose-superset.yaml, started in order:
#
#   superset-db (PostgreSQL) → superset-cache (Valkey) → superset-init (one-off:
#   schema, service account, roles; must succeed) → superset (port 8088)
#
# Usage (from the repository root):
#   cp docker/superset.env.example docker/superset.env   # fill in the secrets
#   docker/superset/podman-up.sh            # pull and start (again: updates the image)
#   docker/superset/podman-up.sh down       # stop and remove the containers (keeps the data)
#
# SUPERSET_IMAGE picks the image (default: the compose file's), SUPERSET_PORT the
# host port (8088), SUPERSET_ENV_FILE the env file (docker/superset.env).
set -euo pipefail

here=$(cd "$(dirname "$0")" && pwd)
image=${SUPERSET_IMAGE:-docker.io/nataaha/smartai-superset:6.1.0}
port=${SUPERSET_PORT:-8088}
env_file=${SUPERSET_ENV_FILE:-$here/../superset.env}
network=smartai-superset
containers=(smartai-superset smartai-superset-init smartai-superset-cache smartai-superset-db)

if [[ ${1:-up} == down ]]; then
  podman rm -f "${containers[@]}" >/dev/null 2>&1 || true
  echo "Stopped. Data stays in the smartai-superset-db volume (podman volume rm smartai-superset-db to drop it)."
  exit 0
fi

[[ -f $env_file ]] || { echo "Missing $env_file: cp docker/superset.env.example docker/superset.env and fill it in." >&2; exit 1; }

# Pulled before anything starts, so a missing image or login fails fast.
if [[ $image != localhost/* ]]; then
  podman pull "$image"
fi
podman network exists "$network" || podman network create "$network" >/dev/null
podman volume exists smartai-superset-db || podman volume create smartai-superset-db >/dev/null
# Recreated on every run, so a new image or env file takes effect.
podman rm -f smartai-superset smartai-superset-init >/dev/null 2>&1 || true

if ! podman container exists smartai-superset-db; then
  podman run -d --name smartai-superset-db --network "$network" --network-alias superset-db \
    --restart unless-stopped \
    -e POSTGRES_USER=superset -e POSTGRES_PASSWORD=superset -e POSTGRES_DB=superset \
    -v smartai-superset-db:/var/lib/postgresql/data \
    docker.io/library/postgres:16 >/dev/null
fi
podman start smartai-superset-db >/dev/null
echo -n "Waiting for PostgreSQL"
for _ in $(seq 1 60); do
  podman exec smartai-superset-db pg_isready -U superset >/dev/null 2>&1 && break
  echo -n .
  sleep 2
done
podman exec smartai-superset-db pg_isready -U superset >/dev/null || { echo " not ready." >&2; exit 1; }
echo " ready."

if ! podman container exists smartai-superset-cache; then
  podman run -d --name smartai-superset-cache --network "$network" --network-alias superset-cache \
    --restart unless-stopped docker.io/valkey/valkey:8 >/dev/null
fi
podman start smartai-superset-cache >/dev/null

superset_args=(
  --network "$network"
  --env-file "$env_file"
  -e SUPERSET_DATABASE_URI=postgresql+psycopg2://superset:superset@superset-db:5432/superset
  -e SUPERSET_CACHE_URL=redis://superset-cache:6379/0
  # The SmartAI API on the host (SMARTAI_INTERNAL_URL).
  --add-host host.containers.internal:host-gateway
)

# superset-init: in the foreground; Superset only starts once it has succeeded.
echo "Running superset-init (schema, service account, roles)…"
podman run --name smartai-superset-init "${superset_args[@]}" "$image" /app/docker/smartai-init.sh
status=$(podman inspect -f '{{.State.ExitCode}}' smartai-superset-init)
podman rm smartai-superset-init >/dev/null
[[ $status == 0 ]] || { echo "superset-init failed (exit $status)." >&2; exit 1; }

podman run -d --name smartai-superset "${superset_args[@]}" --restart unless-stopped \
  -p "$port:8088" "$image" >/dev/null
echo -n "Waiting for Superset"
for _ in $(seq 1 90); do
  curl -fsS "http://localhost:$port/health" >/dev/null 2>&1 && { echo " up: http://localhost:$port"; exit 0; }
  echo -n .
  sleep 2
done
echo " not answering yet — podman logs smartai-superset" >&2
exit 1
