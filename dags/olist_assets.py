"""Assets partagés entre les DAG Olist (pas de DAG dans ce fichier).

Le provider Postgres impose la forme postgres://hôte:port/base/schéma/table :
« postgres://olist/commandes » est refusé à l'import du DAG.
"""
from airflow.sdk import Asset

# Écrit par olist_ingestion_commandes (une mise à jour par fichier traité).
COMMANDES = Asset("postgres://postgres:5432/olist/public/commandes")
# Écrit par olist_indicateurs_segments quand des segments ont été recalculés.
SEGMENTS = Asset("postgres://postgres:5432/olist/public/segments_clients")
