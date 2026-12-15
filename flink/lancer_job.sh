#!/bin/bash
# À lancer dans le JobManager : docker compose exec jobmanager /opt/olist/flink/lancer_job.sh
set -eu
: "${POSTGRES_PASSWORD:?POSTGRES_PASSWORD manquant}"
sed "s/__POSTGRES_PASSWORD__/${POSTGRES_PASSWORD}/" /opt/olist/flink/job_temps_reel.sql \
  > /tmp/job_temps_reel.sql
exec /opt/flink/bin/sql-client.sh -f /tmp/job_temps_reel.sql
