#!/usr/bin/env bash
set -euo pipefail

# Load .env from repo root if present.
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/../.." && pwd)"
if [[ -f "${REPO_ROOT}/.env" ]]; then
  set -a
  # shellcheck disable=SC1091
  source "${REPO_ROOT}/.env"
  set +a
fi

: "${POSTGRES_DB:?POSTGRES_DB is required in .env}"
: "${POSTGRES_USER:?POSTGRES_USER is required in .env}"
: "${POSTGRES_PASSWORD:?POSTGRES_PASSWORD is required in .env}"

DEBEZIUM_CONNECT_URL="${DEBEZIUM_CONNECT_URL:-http://localhost:8083}"
TOPIC_PREFIX="${CDC_TOPIC_PREFIX:-cerbi}"
CONNECTOR_NAME="${DEBEZIUM_CONNECTOR_NAME:-cerbi-postgres-connector}"
PUBLICATION_NAME="${DEBEZIUM_PUBLICATION_NAME:-cerbi_cdc_pub}"
SLOT_NAME="${DEBEZIUM_SLOT_NAME:-cerbi_debezium_slot}"

PAYLOAD=$(cat <<EOF
{
  "connector.class": "io.debezium.connector.postgresql.PostgresConnector",
  "tasks.max": "1",
  "database.hostname": "postgres",
  "database.port": "5432",
  "database.user": "${POSTGRES_USER}",
  "database.password": "${POSTGRES_PASSWORD}",
  "database.dbname": "${POSTGRES_DB}",
  "topic.prefix": "${TOPIC_PREFIX}",
  "plugin.name": "pgoutput",
  "publication.name": "${PUBLICATION_NAME}",
  "publication.autocreate.mode": "filtered",
  "slot.name": "${SLOT_NAME}",
  "table.include.list": "application.client_submission,application.explorer_event",
  "snapshot.mode": "initial",
  "tombstones.on.delete": "false",
  "key.converter": "org.apache.kafka.connect.json.JsonConverter",
  "value.converter": "org.apache.kafka.connect.json.JsonConverter",
  "key.converter.schemas.enable": "false",
  "value.converter.schemas.enable": "false"
}
EOF
)

echo "Registering Debezium connector '${CONNECTOR_NAME}' at ${DEBEZIUM_CONNECT_URL}..."
curl -fsS -X PUT \
  -H "Content-Type: application/json" \
  -d "${PAYLOAD}" \
  "${DEBEZIUM_CONNECT_URL}/connectors/${CONNECTOR_NAME}/config" | cat
echo ""

echo "Waiting for connector status..."
for _ in $(seq 1 15); do
  STATUS_JSON="$(curl -fsS "${DEBEZIUM_CONNECT_URL}/connectors/${CONNECTOR_NAME}/status" || true)"
  if echo "${STATUS_JSON}" | grep -q '"state":"RUNNING"'; then
    echo "Connector status: ${STATUS_JSON}"
    exit 0
  fi
  sleep 1
done

echo "Connector did not reach RUNNING state in time:"
curl -fsS "${DEBEZIUM_CONNECT_URL}/connectors/${CONNECTOR_NAME}/status" || true
echo ""
exit 1
