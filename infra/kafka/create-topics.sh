#!/bin/sh
# Cria os topicos da plataforma. Pode rodar de novo: o que ja existe fica como esta.
set -eu

server="${KAFKA_BOOTSTRAP_SERVERS:-kafka:9092}"
partitions="${KAFKA_METRICS_PARTITIONS:-6}"
day=86400000

create() { # topico, particoes, retencao em ms
  /opt/kafka/bin/kafka-topics.sh --bootstrap-server "$server" --create --if-not-exists \
    --topic "$1" --partitions "$2" --replication-factor 1 --config "retention.ms=$3"
}

create network-metrics "$partitions" $((7 * day))
create analysis-results 3 $((7 * day))
create simulation-commands 1 $day
create network-metrics-dlq 1 $((30 * day))
create analysis-results-dlq 1 $((30 * day))
