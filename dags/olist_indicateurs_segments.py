"""Indicateurs et segments des clients touchés par de nouvelles commandes (demi-journée 3, étape 3).

Pas d'horaire : le DAG est déclenché par l'asset ``commandes`` que met à jour la tâche de
chargement de ``olist_ingestion_commandes``.

1. ``lire_file``            : les personnes de ``personnes_a_recalculer`` (alimentée par l'ingestion
   dans la même transaction que la commande). File vide -> rien à faire, la suite est sautée ;
2. ``calculer_indicateurs`` : ``indicateurs_clients`` recalculé pour ces personnes seulement ;
3. ``attribuer_segments``   : modèle publié dans modeles/ + sa standardisation, ``predict`` (pas de
   réentraînement), ``segments_clients`` et ``historique_segments`` mis à jour, personnes retirées
   de la file, heure de mise à jour enregistrée pour le dashboard. Met à jour l'asset ``segments``.

Toutes les formules sont dans ``src/segmentation.py``, partagées avec l'amorçage et le réentraînement.
"""
from __future__ import annotations

import logging
import os
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

from airflow.sdk import dag, task

import segmentation as s
from olist_assets import COMMANDES, SEGMENTS

log = logging.getLogger(__name__)

CONNEXION = "olist_postgres"
MODELES = Path(os.environ.get("OLIST_MODELES_DIR", "/opt/airflow/modeles"))


def _connexion():
    from airflow.providers.postgres.hooks.postgres import PostgresHook
    return PostgresHook(postgres_conn_id=CONNEXION).get_conn()


@dag(
    dag_id="olist_indicateurs_segments",
    schedule=[COMMANDES],
    start_date=datetime(2026, 1, 1, tzinfo=timezone.utc),
    catchup=False,
    max_active_runs=1,
    tags=["olist", "segmentation"],
    doc_md=__doc__,
)
def olist_indicateurs_segments():

    @task.short_circuit
    def lire_file() -> list[list]:
        """[[id_personne, version], ...] ; une liste vide arrête le DAG ici."""
        conn = _connexion()
        try:
            with conn.cursor() as cur:
                cur.execute("SELECT id_personne, version FROM personnes_a_recalculer ORDER BY depuis")
                file = [[i, v] for i, v in cur.fetchall()]
        finally:
            conn.close()
        log.info("%d personne(s) à recalculer", len(file))
        return file

    @task
    def calculer_indicateurs(file: list[list]) -> int:
        paquet = s.charger_courant(MODELES)  # même date de référence que l'entraînement du modèle
        conn = _connexion()
        try:
            with conn, conn.cursor() as cur:
                nb = s.calculer_indicateurs(cur, paquet["date_reference"], [i for i, _ in file])
        finally:
            conn.close()
        log.info("indicateurs_clients : %d personne(s) recalculée(s) sur %d dans la file", nb, len(file))
        return nb

    @task(outlets=[SEGMENTS])
    def attribuer_segments(file: list[list], nb_indicateurs: int) -> dict:
        from psycopg2.extras import execute_values

        paquet = s.charger_courant(MODELES)
        conn = _connexion()
        try:
            with conn, conn.cursor() as cur:  # segments, historique et file : une seule transaction
                df = s.lire_indicateurs(cur, [i for i, _ in file])
                segments = s.predire(paquet, df)
                stats = s.ecrire_segments(cur, df.id_personne.tolist(), segments, paquet)
                # Retirées de la file seulement si aucune commande n'est arrivée depuis lire_file
                # (version inchangée) ; sinon elles seront recalculées au prochain passage.
                execute_values(cur, """
                    DELETE FROM personnes_a_recalculer p USING (VALUES %s) AS lues (id_personne, version)
                    WHERE p.id_personne = lues.id_personne::char(32) AND p.version = lues.version""",
                    [tuple(x) for x in file])
                stats["retirees_de_la_file"] = cur.rowcount
                cur.execute(
                    "INSERT INTO mise_a_jour_donnees (traitement, date_maj) VALUES ('indicateurs_segments', now()) "
                    "ON CONFLICT (traitement) DO UPDATE SET date_maj = EXCLUDED.date_maj")
        finally:
            conn.close()
        stats.update({
            "version_modele": paquet["version"],
            "personnes": len(file),
            "sans_commande_valide": len(file) - len(df),  # ex. commande annulée : pas de segment
            "repartition": dict(Counter(paquet["noms_segments"][int(x)] for x in segments)),
        })
        log.info("Segments : %s", stats)
        return stats

    file = lire_file()
    attribuer_segments(file, calculer_indicateurs(file))


olist_indicateurs_segments()
