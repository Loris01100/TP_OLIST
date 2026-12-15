"""Réentraînement hebdomadaire de la segmentation (demi-journée 3, étape 4).

Chaque lundi à 3 h UTC (à déclencher à la main pendant le TP), sans rattrapage :

1. ``reentrainer``   : recalcule ``indicateurs_clients`` pour tout le monde, entraîne un KMeans avec le
   même k que le modèle publié, renumérote ses segments sur ceux de l'ancien (mêmes numéros, mêmes
   noms) et l'enregistre, daté, dans modeles/ — sans le publier ;
2. ``comparer``      : silhouette des deux modèles sur un échantillon fixe, taille des segments, part
   des clients qui changeraient de segment ; applique la règle de décision ;
3. ``decider``       : branche (``@task.branch``) vers ``publier`` ou ``garder_ancien`` ;
4. ``publier``       : le nouveau modèle devient le modèle courant, tous les clients sont resegmentés
   (``segments_clients``, ``historique_segments``) ; met à jour l'asset ``segments`` (-> olist_etoile) ;
   ``garder_ancien`` : l'ancien reste, une alerte est écrite dans les journaux ;
5. ``historiser``    : une ligne par modèle dans ``historique_modeles``, quelle que soit la décision.

Règle : publié si la silhouette du nouveau est **strictement** meilleure ET si moins de 30 % des clients
changent de segment. Un modèle identique (mêmes données, même graine) n'est donc pas republié.
"""
from __future__ import annotations

import json
import logging
import os
from datetime import datetime, timezone
from pathlib import Path

from airflow.sdk import Param, dag, task
from airflow.sdk import TriggerRule

from olist_assets import SEGMENTS

log = logging.getLogger(__name__)

CONNEXION = "olist_postgres"
MODELES = Path(os.environ.get("OLIST_MODELES_DIR", "/opt/airflow/modeles"))
SQL_SEGMENTS = Path("/opt/airflow/sql/segments.sql")


def _connexion():
    from airflow.providers.postgres.hooks.postgres import PostgresHook
    return PostgresHook(postgres_conn_id=CONNEXION).get_conn()


def _indicateurs(recalculer: bool, reference=None):
    """DataFrame des indicateurs de toutes les personnes (recalculés d'abord si demandé)."""
    import segmentation as s

    conn = _connexion()
    try:
        if recalculer:
            with conn, conn.cursor() as cur:
                cur.execute(SQL_SEGMENTS.read_text())  # historique_modeles si absente (idempotent)
                nb = s.calculer_indicateurs(cur, reference)
                log.info("indicateurs_clients recalculés pour %d personnes", nb)
        with conn.cursor() as cur:
            return s.lire_indicateurs(cur)
    finally:
        conn.close()


@dag(
    dag_id="olist_reentrainement",
    schedule="0 3 * * 1",
    start_date=datetime(2026, 1, 1, tzinfo=timezone.utc),
    catchup=False,
    max_active_runs=1,
    params={
        "graine": Param(42, type="integer", description="random_state du KMeans"),
        "seuil_changement": Param(0.30, type="number", minimum=0, maximum=1,
                                  description="part maximale de clients qui changent de segment"),
    },
    tags=["olist", "segmentation"],
    doc_md=__doc__,
)
def olist_reentrainement():

    @task
    def reentrainer(params=None) -> dict:
        import segmentation as s

        ancien = s.charger_courant(MODELES)
        k = ancien["modele"].n_clusters
        # Même « aujourd'hui » que le modèle publié pour la récence : les indicateurs restent comparables
        # (voir CARNET.md : les commandes de la boutique sont en 2026, l'historique s'arrête en 2018).
        df = _indicateurs(recalculer=True, reference=ancien["date_reference"])
        nouveau = s.renumeroter(s.entrainer(df, k, graine=params["graine"]), ancien, df)
        chemin = s.enregistrer(nouveau, MODELES, publier=False)
        log.info("modèle %s entraîné (k=%d, %d clients) : %s", nouveau["version"], k, len(df), chemin.name)
        return {"version": nouveau["version"], "fichier": chemin.name, "k": k,
                "date_entrainement": nouveau["date_entrainement"].isoformat(),
                "ancien_version": ancien["version"],
                "ancien_fichier": json.loads((MODELES / s.FICHIER_COURANT).read_text())["fichier"],
                "ancien_date_entrainement": ancien["date_entrainement"].isoformat()}

    @task
    def comparer(modeles: dict, params=None) -> dict:
        import segmentation as s

        ancien = s.charger_fichier(MODELES, modeles["ancien_fichier"])
        nouveau = s.charger_fichier(MODELES, modeles["fichier"])
        scores = s.comparer(ancien, nouveau, _indicateurs(recalculer=False))
        meilleur = scores["silhouette_nouveau"] > scores["silhouette_ancien"]
        stable = scores["part_changement"] < params["seuil_changement"]
        decision = "publié" if meilleur and stable else "refusé"
        raison = (f"silhouette {scores['silhouette_nouveau']:.4f} "
                  f"{'>' if meilleur else '<='} {scores['silhouette_ancien']:.4f} (ancien) ; "
                  f"{scores['part_changement']:.1%} des clients changent de segment "
                  f"({'<' if stable else '>='} {params['seuil_changement']:.0%})")
        log.info("Comparaison %s -> %s : %s\n%s", modeles["ancien_version"], modeles["version"], raison,
                 json.dumps(scores, ensure_ascii=False, indent=2))
        return {**modeles, **scores, "decision": decision, "raison": raison}

    @task.branch
    def decider(comparaison: dict) -> str:
        return "publier" if comparaison["decision"] == "publié" else "garder_ancien"

    @task(outlets=[SEGMENTS])
    def publier(comparaison: dict) -> dict:
        import segmentation as s

        paquet = s.charger_fichier(MODELES, comparaison["fichier"])
        df = _indicateurs(recalculer=False)
        segments = s.predire(paquet, df)
        conn = _connexion()
        try:
            with conn, conn.cursor() as cur:  # segments + historique : une transaction
                stats = s.ecrire_segments(cur, df.id_personne.tolist(), segments, paquet)
                cur.execute(
                    "INSERT INTO mise_a_jour_donnees (traitement, date_maj) VALUES ('indicateurs_segments', now()) "
                    "ON CONFLICT (traitement) DO UPDATE SET date_maj = EXCLUDED.date_maj")
            # Le pointeur après le COMMIT : si l'écriture échoue, les DAG gardent l'ancien modèle, cohérent
            # avec segments_clients.
            s.publier_fichier(MODELES, paquet["version"], comparaison["fichier"])
        finally:
            conn.close()
        log.info("Modèle %s publié ; segments : %s", paquet["version"], stats)
        return stats

    @task
    def garder_ancien(comparaison: dict) -> None:
        log.warning("ALERTE réentraînement : modèle %s REFUSÉ, %s reste en service. %s",
                    comparaison["version"], comparaison["ancien_version"], comparaison["raison"])

    @task(trigger_rule=TriggerRule.NONE_FAILED_MIN_ONE_SUCCESS)
    def historiser(c: dict) -> None:
        conn = _connexion()
        sql = """
            INSERT INTO historique_modeles (version, fichier, date_entrainement, k, nb_clients, silhouette,
                inertie, tailles_segments, version_comparee, silhouette_comparee, part_changement, decision, raison)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            ON CONFLICT (version) DO NOTHING"""
        try:
            with conn, conn.cursor() as cur:
                # L'ancien modèle, s'il n'a jamais été historisé (le premier, publié par l'amorçage)
                cur.execute(sql, (c["ancien_version"], c["ancien_fichier"], c["ancien_date_entrainement"], c["k"],
                                  c["nb_clients"], round(c["silhouette_ancien"], 4), None,
                                  json.dumps(c["tailles_ancien"], ensure_ascii=False), None, None, None,
                                  "initial", "modèle en service, publié hors de ce DAG (amorçage ou à la main)"))
                cur.execute(sql, (c["version"], c["fichier"], c["date_entrainement"], c["k"], c["nb_clients"],
                                  round(c["silhouette_nouveau"], 4), c["inertie_nouveau"],
                                  json.dumps(c["tailles_nouveau"], ensure_ascii=False), c["ancien_version"],
                                  round(c["silhouette_ancien"], 4), round(c["part_changement"], 4),
                                  c["decision"], c["raison"]))
        finally:
            conn.close()

    comparaison = comparer(reentrainer())
    branche = decider(comparaison)
    branche >> [publier(comparaison), garder_ancien(comparaison)] >> historiser(comparaison)


olist_reentrainement()
