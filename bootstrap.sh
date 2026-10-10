#!/usr/bin/env bash
set -euo pipefail

# uv keeps its default cache location; when a volume is mounted at /pip-cache
# (the Helm chart does this) the default location is symlinked to it.
unset UV_CACHE_DIR
PIP_CACHE_MOUNT=/pip-cache
if [[ -d "$PIP_CACHE_MOUNT" ]]; then
  uv_cache_dir="$(uv cache dir)"
  if [[ "$(readlink -f "$uv_cache_dir")" != "$(readlink -f "$PIP_CACHE_MOUNT")" ]]; then
    mkdir -p "$(dirname "$uv_cache_dir")"
    rm -rf "$uv_cache_dir"
    ln -s "$PIP_CACHE_MOUNT" "$uv_cache_dir"
  fi
  echo "uv cache: $uv_cache_dir -> $PIP_CACHE_MOUNT"
fi

# Optional extras to install (pyproject.toml [project.optional-dependencies]).
# "server" = nlp + vector + pdf: everything the API's routes use. Add e.g. "ml"
# for the standalone vision services, or set it empty for the core only.
SMARTAI_EXTRAS="${SMARTAI_EXTRAS-server}"
extra_args=()
for extra in $SMARTAI_EXTRAS; do extra_args+=(--extra "$extra"); done

echo "Syncing python packages (extras: ${SMARTAI_EXTRAS:-none})"
uv sync --frozen --no-dev "${extra_args[@]}"

if [[ -n "${PURGE_CACHE:-}" ]]; then
  echo "PURGE_CACHE is set. Purging uv cache..."
  uv cache clean
else
  echo "PURGE_CACHE is not set. Skipping cache purge."
fi

echo "Starting the ingestion worker and the stream pipelines"
echo "====================================="
pkill -f "smartai.orchestration.worker" || true
pkill -f "smartai.connectors.dhis2.pipeline" || true
pkill -f "smartai.connectors.forms.pipeline" || true
pkill -f "smartai.connectors.http.pipeline" || true
pkill -f "smartai.connectors.fhir.pipeline" || true
pkill -f "smartai.connectors.hl7.pipeline" || true
pkill -f "smartai.connectors.hl7.listener" || true
# Move the per-type ClickHouse tables (dhis2_data, dhis2_metadata, http_records, the old
# dhis2 database) into the shared connection tables and drop them. Idempotent; a failure
# (ClickHouse or Postgres not up yet) does not stop the boot — it runs again next start.
uv run python -m smartai.connectors.migrate || echo "connection table migration not run; retried on the next start"
# Temporal worker: runs the scheduled DHIS2, HTTP and FHIR connection -> Kafka fetches; imports the
# dhis2 config sources as DHIS2 connections on start.
uv run python -m smartai.orchestration.worker &
# QuixStreams app: DHIS2 -> normalise/validate/dedup -> shared ClickHouse tables, continuously.
uv run python -m smartai.connectors.dhis2.pipeline &
# QuixStreams app: form events (forms.events) -> ClickHouse, continuously.
uv run python -m smartai.connectors.forms.pipeline &
# QuixStreams app: HTTP connection records (http.raw.records) -> shared ClickHouse tables, continuously.
uv run python -m smartai.connectors.http.pipeline &
# QuixStreams app: FHIR connection resources (fhir.raw.resources) -> shared ClickHouse tables, continuously.
uv run python -m smartai.connectors.fhir.pipeline &
# HL7 v2: the MLLP listener senders push to (hl7.port, default 2575), and its Kafka -> ClickHouse pipeline.
uv run python -m smartai.connectors.hl7.listener &
uv run python -m smartai.connectors.hl7.pipeline &

echo "##################"
echo "Starting the application"
echo "====================================="
uv run granian \
  --interface asgi \
  --host 0.0.0.0 \
  --port 5000 \
  --workers 1 \
  smartai.app:app