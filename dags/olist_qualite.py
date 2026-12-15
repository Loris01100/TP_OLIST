"""Contrôles de qualité de la chaîne (demi-journée 3, étape 5).

Toutes les 10 minutes, sans rattrapage. Une tâche par contrôle : un contrôle qui ne passe pas est rouge
dans la grille, avec des exemples dans son journal. ``bilan`` écrit le compte rendu
(donnees/comptes_rendus/qualite.jsonl) et échoue si un contrôle a échoué : l'exécution est alors rouge.

| Tâche                     | Contrôle                                                                |
|---------------------------|-------------------------------------------------------------------------|
| commandes_sans_article    | aucune commande de la boutique (ni annulée ni indisponible) sans article |
| montants_negatifs         | aucun prix, port, paiement ou montant de fait négatif (prix > 0)         |
| clients_sans_position     | tout client de dim_client a une latitude et une longitude                |
| paiements_egaux_articles  | commandes récentes : Σ paiements = Σ (prix + port), à la tolérance près  |
| fraicheur_entrantes       | aucun fichier n'attend dans entrantes/ depuis plus de 10 minutes         |
| volume_rejets             | fichiers rejetés sur la dernière heure <= seuil                          |
| etoile_chiffre_affaires   | CA et nombre de lignes de fait_ventes = ceux des tables nettoyées        |
| etoile_orphelins          | aucune ligne de faits ne pointe vers une dimension absente               |

Variables Airflow (valeur par défaut si absente) :
``olist_qualite_seuil_rejets_heure`` (10), ``olist_qualite_tolerance_paiement`` (0.01 R$),
``olist_qualite_fenetre_recente_heures`` (24), ``olist_qualite_attente_max_minutes`` (10).
"""
from __future__ import annotations

import json
import logging
import os
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

from airflow.exceptions import AirflowFailException
from airflow.sdk import TriggerRule, Variable, dag, get_current_context, task

log = logging.getLogger(__name__)

CONNEXION = "olist_postgres"
DONNEES = Path(os.environ.get("OLIST_DONNEES_DIR", "/opt/airflow/donnees"))
ENTRANTES = DONNEES / "entrantes"
REJETEES = DONNEES / "rejetees"
COMPTES_RENDUS = DONNEES / "comptes_rendus"

# Le jeu Olist s'arrête le 17/10/2018 : ce qui est après vient de la boutique.
DEBUT_BOUTIQUE = "2019-01-01"
STATUTS_VENTE = "statut NOT IN ('canceled', 'unavailable')"  # périmètre de fait_ventes

CONTROLES = ["commandes_sans_article", "montants_negatifs", "clients_sans_position", "paiements_egaux_articles",
             "fraicheur_entrantes", "volume_rejets", "etoile_chiffre_affaires", "etoile_orphelins"]


def _variable(cle: str, defaut: float) -> float:
    return float(Variable.get(cle, default=defaut))


def _lignes(sql: str, params=None) -> list[tuple]:
    from airflow.providers.postgres.hooks.postgres import PostgresHook
    return PostgresHook(postgres_conn_id=CONNEXION).get_records(sql, parameters=params)


def _verdict(nom: str, nb: int, exemples: list, seuil: float = 0, **mesures) -> dict:
    """Lève AirflowFailException (pas de nouvel essai : la donnée ne changera pas) si nb > seuil."""
    resultat = {"controle": nom, "valeur": nb, "seuil": seuil, **mesures}
    if nb > seuil:
        raise AirflowFailException(f"{nom} : {nb} > {seuil:g}. Exemples : {exemples[:10]} {mesures or ''}")
    log.info("%s : OK (%s <= %g) %s", nom, nb, seuil, mesures or "")
    return resultat


@dag(
    dag_id="olist_qualite",
    schedule="*/10 * * * *",
    start_date=datetime(2026, 1, 1, tzinfo=timezone.utc),
    catchup=False,
    max_active_runs=1,
    tags=["olist", "qualite"],
    doc_md=__doc__,
)
def olist_qualite():

    @task
    def commandes_sans_article() -> dict:
        # Les 8 commandes historiques dans ce cas (5 created, 2 invoiced, 1 shipped) sont un fait connu de
        # l'audit : le contrôle porte sur les commandes chargées depuis la boutique.
        lignes = _lignes(f"""
            SELECT c.id_commande FROM commandes c
            WHERE c.date_achat >= %s AND c.{STATUTS_VENTE}
              AND NOT EXISTS (SELECT 1 FROM articles a WHERE a.id_commande = c.id_commande)""", (DEBUT_BOUTIQUE,))
        return _verdict("commandes_sans_article", len(lignes), [r[0] for r in lignes])

    @task
    def montants_negatifs() -> dict:
        lignes = _lignes("""
            SELECT 'articles', id_commande FROM articles WHERE prix <= 0 OR frais_port < 0
            UNION ALL SELECT 'paiements', id_commande FROM paiements WHERE montant < 0
            UNION ALL SELECT 'fait_ventes', id_commande FROM fait_ventes WHERE montant < 0 OR prix <= 0 OR frais_port < 0
            UNION ALL SELECT 'produits', id_produit FROM produits WHERE prix <= 0 OR frais_port < 0""")
        return _verdict("montants_negatifs", len(lignes), lignes)

    @task
    def clients_sans_position() -> dict:
        lignes = _lignes("SELECT id_client, ville, etat FROM dim_client WHERE latitude IS NULL OR longitude IS NULL")
        return _verdict("clients_sans_position", len(lignes), lignes)

    @task
    def paiements_egaux_articles() -> dict:
        tolerance = _variable("olist_qualite_tolerance_paiement", 0.01)
        heures = _variable("olist_qualite_fenetre_recente_heures", 24)
        lignes = _lignes(f"""
            WITH recentes AS (
                SELECT id_commande FROM commandes
                WHERE date_achat >= now() - make_interval(hours => %s::int) AND {STATUTS_VENTE}
            ), art AS (
                SELECT id_commande, sum(prix + frais_port) AS facture FROM articles JOIN recentes USING (id_commande)
                GROUP BY id_commande
            ), pai AS (
                SELECT id_commande, sum(montant) AS paye FROM paiements JOIN recentes USING (id_commande)
                GROUP BY id_commande
            )
            SELECT r.id_commande, coalesce(art.facture, 0), coalesce(pai.paye, 0),
                   count(*) OVER () AS nb_recentes
            FROM recentes r LEFT JOIN art USING (id_commande) LEFT JOIN pai USING (id_commande)""", (heures,))
        ecarts = [(i, str(f), str(p)) for i, f, p, _ in lignes if abs(f - p) > tolerance]
        return _verdict("paiements_egaux_articles", len(ecarts), ecarts, commandes_recentes=len(lignes),
                        tolerance=tolerance, fenetre_heures=heures)

    @task
    def fraicheur_entrantes() -> dict:
        attente_max = _variable("olist_qualite_attente_max_minutes", 10) * 60
        maintenant = time.time()
        # mtime : écrit par la boutique juste avant le os.replace qui rend le fichier visible
        ages = sorted(((maintenant - e.stat().st_mtime, e.name) for e in os.scandir(ENTRANTES)
                       if e.is_file() and not e.name.startswith(".") and not e.name.endswith(".tmp")),
                      reverse=True)
        en_retard = [(n, f"{a / 60:.1f} min") for a, n in ages if a > attente_max]
        return _verdict("fraicheur_entrantes", len(en_retard), en_retard, fichiers_en_attente=len(ages),
                        plus_ancien_min=round(ages[0][0] / 60, 1) if ages else 0,
                        attente_max_min=attente_max / 60)

    @task
    def volume_rejets() -> dict:
        seuil = _variable("olist_qualite_seuil_rejets_heure", 10)
        depuis = time.time() - 3600
        # La raison est écrite au moment du rejet ; le CSV, déplacé par os.replace, garde l'heure de la boutique.
        rejets = [e.name for e in os.scandir(REJETEES)
                  if e.name.endswith(".raison.txt") and e.stat().st_mtime >= depuis]
        return _verdict("volume_rejets", len(rejets), sorted(rejets), seuil=seuil)

    # Juste après une ingestion, olist_etoile n'a pas encore ajouté les faits (quelques secondes) :
    # deux nouveaux essais à une minute d'intervalle avant de déclarer un écart.
    @task(retries=2, retry_delay=timedelta(minutes=1))
    def etoile_chiffre_affaires() -> dict:
        (ca_f, n_f, ca_t, n_t), = _lignes(f"""
            SELECT (SELECT sum(montant) FROM fait_ventes), (SELECT count(*) FROM fait_ventes),
                   (SELECT sum(a.prix + a.frais_port) FROM articles a JOIN commandes c USING (id_commande)
                    WHERE c.{STATUTS_VENTE}),
                   (SELECT count(*) FROM articles a JOIN commandes c USING (id_commande) WHERE c.{STATUTS_VENTE})""")
        mesures = {"ca_fait_ventes": str(ca_f), "ca_tables": str(ca_t), "lignes_fait_ventes": n_f, "articles": n_t}
        if (ca_f, n_f) != (ca_t, n_t):
            raise RuntimeError(f"etoile_chiffre_affaires : écart {mesures}")  # RuntimeError : nouvel essai
        log.info("etoile_chiffre_affaires : OK %s", mesures)
        return {"controle": "etoile_chiffre_affaires", "valeur": 0, "seuil": 0, **mesures}

    @task
    def etoile_orphelins() -> dict:
        lignes = _lignes("""
            SELECT f.id_commande, f.numero_article,
                   concat_ws(',', CASE WHEN d.cle_date IS NULL THEN 'date' END,
                                  CASE WHEN c.cle_client IS NULL THEN 'client' END,
                                  CASE WHEN p.cle_produit IS NULL THEN 'produit' END,
                                  CASE WHEN v.cle_vendeur IS NULL THEN 'vendeur' END,
                                  CASE WHEN pa.cle_paiement IS NULL THEN 'paiement' END) AS manquantes
            FROM fait_ventes f
            LEFT JOIN dim_date d ON d.cle_date = f.cle_date
            LEFT JOIN dim_client c ON c.cle_client = f.cle_client
            LEFT JOIN dim_produit p ON p.cle_produit = f.cle_produit
            LEFT JOIN dim_vendeur v ON v.cle_vendeur = f.cle_vendeur
            LEFT JOIN dim_paiement pa ON pa.cle_paiement = f.cle_paiement
            WHERE d.cle_date IS NULL OR c.cle_client IS NULL OR p.cle_produit IS NULL
               OR v.cle_vendeur IS NULL OR pa.cle_paiement IS NULL""")
        return _verdict("etoile_orphelins", len(lignes), lignes)

    @task(trigger_rule=TriggerRule.ALL_DONE)
    def bilan() -> dict:
        ctx = get_current_context()
        resultats = {nom: ctx["ti"].xcom_pull(task_ids=nom) for nom in CONTROLES}
        echecs = [nom for nom, r in resultats.items() if not r]  # pas de valeur de retour : la tâche a échoué
        rapport = {"run_id": ctx["run_id"], "date": datetime.now(timezone.utc).isoformat(),
                   "ok": not echecs, "echecs": echecs, "controles": resultats}
        COMPTES_RENDUS.mkdir(parents=True, exist_ok=True)
        with open(COMPTES_RENDUS / "qualite.jsonl", "a", encoding="utf-8") as f:
            f.write(json.dumps(rapport, ensure_ascii=False, default=str) + "\n")
        if echecs:
            raise AirflowFailException(f"{len(echecs)} contrôle(s) en échec : {', '.join(echecs)}")
        log.info("Tous les contrôles passent : %s", json.dumps(resultats, ensure_ascii=False, default=str))
        return rapport

    [commandes_sans_article(), montants_negatifs(), clients_sans_position(), paiements_egaux_articles(),
     fraicheur_entrantes(), volume_rejets(), etoile_chiffre_affaires(), etoile_orphelins()] >> bilan()


olist_qualite()
