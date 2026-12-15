#!/bin/bash
# Crée les topics une fois les trois brokers prêts. Idempotent.
set -eu
BS=kafka1:29092
BIN=/opt/kafka/bin

echo "Attente du quorum KRaft…"
for i in $(seq 1 30); do
  if "$BIN/kafka-metadata-quorum.sh" --bootstrap-server "$BS" describe --status; then
    break
  fi
  sleep 2
done

creer() {
  "$BIN/kafka-topics.sh" --bootstrap-server "$BS" --create --if-not-exists \
    --topic "$1" --partitions "$2" --replication-factor 3 \
    --config min.insync.replicas=2 --config retention.ms="$3"
}

# 7 jours, sauf les erreurs (14 jours) pour pouvoir les relire.
creer commandes 3 604800000
creer commandes-enrichies 3 604800000
creer indicateurs-minute 3 604800000
creer alertes 3 604800000
creer commandes-invalides 1 1209600000

"$BIN/kafka-topics.sh" --bootstrap-server "$BS" --describe
