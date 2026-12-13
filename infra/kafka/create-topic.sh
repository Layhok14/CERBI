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

KAFKA_CONTAINER="${KAFKA_CONTAINER:-cerbi-kafka}"
TOPIC_PREFIX="${CDC_TOPIC_PREFIX:-cerbi}"
PARTITIONS="${KAFKA_TOPIC_PARTITIONS:-3}"
REPLICATION_FACTOR="${KAFKA_TOPIC_REPLICATION_FACTOR:-1}"

TOPICS=(
  "${TOPIC_PREFIX}.application.client_submission"
  "${TOPIC_PREFIX}.application.explorer_event"
)

for topic in "${TOPICS[@]}"; do
  echo "Ensuring Kafka topic exists: ${topic}"
  docker exec "${KAFKA_CONTAINER}" /opt/kafka/bin/kafka-topics.sh \
    --bootstrap-server localhost:9092 \
    --create \
    --if-not-exists \
    --topic "${topic}" \
    --partitions "${PARTITIONS}" \
    --replication-factor "${REPLICATION_FACTOR}"
done

echo "Current CDC topics:"
docker exec "${KAFKA_CONTAINER}" /opt/kafka/bin/kafka-topics.sh \
  --bootstrap-server localhost:9092 \
  --list | grep "^${TOPIC_PREFIX}\." || true
