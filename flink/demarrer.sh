#!/bin/bash
# Le volume Docker des points de contrôle est créé root.
# On le donne à flink, puis l'entrypoint officiel baisse les droits.
set -eu
mkdir -p /opt/flink/checkpoints
chown -R flink:flink /opt/flink/checkpoints
exec /docker-entrypoint.sh "$@"
