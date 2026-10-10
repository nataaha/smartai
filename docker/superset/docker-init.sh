#!/usr/bin/env bash
# One-off: metadata schema, the SmartAI service account (an Admin: it mints guest
# tokens and turns embedding on), roles (incl. smartai_dashboard_editor).
set -euo pipefail
: "${SUPERSET_SERVICE_PASSWORD:?set it in docker/superset.env}"

superset db upgrade
superset fab create-admin \
  --username "${SUPERSET_SERVICE_USER:-smartai}" \
  --firstname SmartAI --lastname Service \
  --email "${SUPERSET_SERVICE_EMAIL:-smartai-service@localhost}" \
  --password "${SUPERSET_SERVICE_PASSWORD}" || true
superset init
