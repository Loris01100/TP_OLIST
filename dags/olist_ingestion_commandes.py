"""Ingestion des commandes de la boutique (demi-journée 3, étape 2).

Toutes les 2 minutes, sans rattrapage, une exécution à la fois :

1. ``lister_fichiers``  : les CSV en attente dans donnees/entrantes/ (temporaires ignorés),
   les plus anciens d'abord, au plus ``lot_max`` par exécution ;
2. ``traiter_fichier``  : une tâche par fichier (``.expand``). Lecture, contrôle des colonnes,
   nettoyage avec ``src/nettoyage.py`` (aucune règle n'est réécrite ici), chargement dans une
   seule transaction, puis déplacement vers traitees/AAAA-MM-JJ/ ou rejetees/ (+ raison) ;
3. ``compte_rendu``     : fichiers traités, rejetés, lignes chargées, durée.

``traiter_fichier`` met à jour l'asset ``commandes`` (outlets) : c'est ce qui déclenche
olist_indicateurs_segments et olist_etoile. Dans la même transaction que la commande, la
personne est inscrite dans ``personnes_a_recalculer`` : ses indicateurs seront recalculés.

Idempotence : chaque INSERT a un ``ON CONFLICT DO NOTHING`` sur la clé primaire. Un fichier
rechargé (recopié par erreur, ou rejoué après une panne entre le COMMIT et le déplacement)
ne crée aucun doublon.
Atomicité : client, commande, articles et paiements sont écrits dans la même transaction.
"""
from __future__ import annotations

import json
import logging
import os
import re
import shutil
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path

import pandas as pd
from airflow.sdk import Param, dag, get_current_context, task
from airflow.sdk import TriggerRule

import nettoyage as n
from olist_assets import COMMANDES

log = logging.getLogger(__name__)

CONNEXION = "olist_postgres"
DONNEES = Path(os.environ.get("OLIST_DONNEES_DIR", "/opt/airflow/donnees"))
ENTRANTES = DONNEES / "entrantes"
TRAITEES = DONNEES / "traitees"
REJETEES = DONNEES / "rejetees"
COMPTES_RENDUS = DONNEES / "comptes_rendus"

NOM_FICHIER = re.compile(r"^commande_(\d{8})T(\d{6})Z_([0-9a-f]{32})\.csv$")
COLONNES_CLIENTS = ["customer_id", "customer_unique_id", "customer_zip_code_prefix",
                    "customer_city", "customer_state"]
# Les 22 colonnes du fichier, dans l'ordre de docs/format_csv_commande.md
COLONNES_FICHIER = list(dict.fromkeys(
    n.COLONNES_COMMANDES + COLONNES_CLIENTS[1:] + n.COLONNES_ARTICLES[1:] + n.COLONNES_PAIEMENTS[1:]
))
TOLERANCE_MONTANT = Decimal("0.01")


class FichierInvalide(Exception):
    """Le fichier ne peut pas être chargé : il part dans rejetees/ avec cette raison."""


# --------------------------------------------------------------------------- fichiers


def est_temporaire(nom: str) -> bool:
    return nom.startswith(".") or nom.endswith(".tmp")


def fichiers_en_attente(dossier: Path = ENTRANTES, lot_max: int | None = None) -> list[str]:
    """Noms des fichiers à traiter, dans l'ordre chronologique (le nom commence par l'heure)."""
    noms = sorted(e.name for e in os.scandir(dossier) if e.is_file() and not est_temporaire(e.name))
    return noms[:lot_max] if lot_max else noms


def deplacer(source: Path, dossier: Path) -> Path:
    dossier.mkdir(parents=True, exist_ok=True)
    cible = dossier / source.name
    os.replace(source, cible)  # même système de fichiers : atomique, écrase une copie précédente
    return cible


def rejeter(source: Path, raison: str) -> None:
    """Raison écrite d'abord : la boutique affiche « rejetée » dès que le CSV est dans rejetees/."""
    REJETEES.mkdir(parents=True, exist_ok=True)
    (REJETEES / f"{source.name}.raison.txt").write_text(raison + "\n", encoding="utf-8")
    deplacer(source, REJETEES)


# --------------------------------------------------------------------------- validation


def _resume_rejets(table: str, rejets: pd.DataFrame) -> list[str]:
    return [f"{table} : {raison} ({nb} ligne{'s' if nb > 1 else ''})"
            for raison, nb in rejets.raison_rejet.value_counts().items()]


def preparer(chemin: Path, ids_existants) -> dict[str, pd.DataFrame]:
    """Lit, contrôle et nettoie un fichier de commande. Lève FichierInvalide sinon.

    ``ids_existants(table, ids)`` renvoie ceux des ``ids`` présents dans ``produits`` ou
    ``vendeurs`` : un article qui pointe ailleurs violerait une clé étrangère.
    """
    m = NOM_FICHIER.match(chemin.name)
    if not m:
        raise FichierInvalide(f"nom de fichier inattendu : {chemin.name!r} "
                              "(attendu commande_AAAAMMJJTHHMMSSZ_<order_id>.csv)")
    try:
        brut = pd.read_csv(chemin, dtype=str, keep_default_na=False)
    except pd.errors.EmptyDataError:
        raise FichierInvalide("fichier vide") from None
    except (pd.errors.ParserError, UnicodeDecodeError) as e:
        raise FichierInvalide(f"CSV illisible : {e}") from None

    manquantes = [c for c in COLONNES_FICHIER if c not in brut.columns]
    en_trop = [c for c in brut.columns if c not in COLONNES_FICHIER]
    if manquantes or en_trop:
        raise FichierInvalide(f"colonnes incorrectes : manquantes {manquantes}, en trop {en_trop}")
    if brut.empty:
        raise FichierInvalide("aucune ligne de données")

    ids = set(brut.order_id.str.strip().str.lower())
    if ids != {m.group(3)}:
        raise FichierInvalide(f"order_id {sorted(ids)} différent de celui du nom de fichier ({m.group(3)})")

    # Une table = ses colonnes, dédoublonnées ; puis la même fonction que pour l'historique.
    commandes, rej_c = n.nettoyer_commandes(brut[n.COLONNES_COMMANDES].drop_duplicates())
    clients, rej_cl = n.nettoyer_clients(brut[COLONNES_CLIENTS].drop_duplicates())
    articles_bruts = brut[n.COLONNES_ARTICLES]
    articles, rej_a = n.nettoyer_articles(
        articles_bruts, ids_commandes={m.group(3)},
        ids_produits=ids_existants("produits", set(articles_bruts.product_id.str.strip().str.lower())),
        ids_vendeurs=ids_existants("vendeurs", set(articles_bruts.seller_id.str.strip().str.lower())),
    )
    paiements, rej_p = n.nettoyer_paiements(brut[n.COLONNES_PAIEMENTS].drop_duplicates(),
                                            ids_commandes={m.group(3)})

    # Atomicité : une seule ligne rejetée et c'est toute la commande qui est refusée.
    raisons = (_resume_rejets("commande", rej_c) + _resume_rejets("client", rej_cl)
               + _resume_rejets("articles", rej_a) + _resume_rejets("paiement", rej_p))
    if raisons:
        raise FichierInvalide("\n".join(raisons))
    if len(clients) != 1 or clients.customer_id[0] != commandes.customer_id[0]:
        raise FichierInvalide("le client n'est pas le même sur toutes les lignes")

    attendu = sum(articles.price) + sum(articles.freight_value)
    paye = sum(paiements.payment_value)
    if abs(paye - attendu) > TOLERANCE_MONTANT:
        raise FichierInvalide(f"montant payé {paye} différent de Σ(prix + port) = {attendu}")
    return {"clients": clients, "commandes": commandes, "articles": articles, "paiements": paiements}


# --------------------------------------------------------------------------- chargement

# table cible -> (colonnes du DataFrame nettoyé, colonnes SQL, clé primaire)
CIBLES = {
    "clients": (COLONNES_CLIENTS, ["id_client", "id_personne", "code_postal", "ville", "etat"],
                ["id_client"]),
    "commandes": (n.COLONNES_COMMANDES,
                  ["id_commande", "id_client", "statut", "date_achat", "date_validation",
                   "date_remise_transporteur", "date_livraison", "date_livraison_estimee"],
                  ["id_commande"]),
    "articles": (n.COLONNES_ARTICLES,
                 ["id_commande", "numero_article", "id_produit", "id_vendeur",
                  "date_limite_expedition", "prix", "frais_port"],
                 ["id_commande", "numero_article"]),
    "paiements": (n.COLONNES_PAIEMENTS,
                  ["id_commande", "sequence", "type_paiement", "echeances", "montant"],
                  ["id_commande", "sequence"]),
}


def _python(v):
    """Valeur pandas/numpy -> type que psycopg2 sait envoyer (NA/NaT -> NULL)."""
    if v is None or (not isinstance(v, (str, Decimal)) and pd.isna(v)):
        return None
    if isinstance(v, pd.Timestamp):
        return v.to_pydatetime()
    return v.item() if hasattr(v, "item") else v


# version + 1 si la personne est déjà dans la file : le DAG des segments saura qu'une commande
# est arrivée pendant son calcul et ne la retirera pas de la file.
SQL_A_RECALCULER = """
    INSERT INTO personnes_a_recalculer (id_personne)
    SELECT DISTINCT id_personne FROM clients WHERE id_client = ANY(%s)
    ON CONFLICT (id_personne) DO UPDATE
        SET version = personnes_a_recalculer.version + 1, depuis = now()
"""


def charger(conn, tables: dict[str, pd.DataFrame]) -> dict[str, int]:
    """Insère les quatre tables dans UNE transaction. Renvoie le nombre de lignes réellement ajoutées."""
    ajoutees = {}
    with conn:  # COMMIT si tout passe, ROLLBACK à la moindre exception
        with conn.cursor() as cur:
            for table in ["clients", "commandes", "articles", "paiements"]:  # ordre des clés étrangères
                cols_df, cols_sql, cle = CIBLES[table]
                sql = (f"INSERT INTO {table} ({', '.join(cols_sql)}) "
                       f"VALUES ({', '.join(['%s'] * len(cols_sql))}) "
                       f"ON CONFLICT ({', '.join(cle)}) DO NOTHING")
                ajoutees[table] = 0
                for ligne in tables[table][cols_df].itertuples(index=False):
                    cur.execute(sql, [_python(v) for v in ligne])
                    ajoutees[table] += cur.rowcount
            if ajoutees["commandes"]:  # nouvelle commande -> indicateurs de la personne à recalculer
                cur.execute(SQL_A_RECALCULER, (list(tables["clients"].customer_id),))
    return ajoutees


def ids_existants_dans(conn):
    colonnes = {"produits": "id_produit", "vendeurs": "id_vendeur"}

    def ids_existants(table: str, ids: set[str]) -> set[str]:
        with conn.cursor() as cur:
            cur.execute(f"SELECT {colonnes[table]} FROM {table} WHERE {colonnes[table]} = ANY(%s)",
                        (list(ids),))
            return {r[0] for r in cur.fetchall()}
    return ids_existants


def date_du_fichier(nom: str) -> str:
    j = NOM_FICHIER.match(nom).group(1)
    return f"{j[:4]}-{j[4:6]}-{j[6:]}"


# --------------------------------------------------------------------------- DAG


@dag(
    dag_id="olist_ingestion_commandes",
    schedule="*/2 * * * *",
    start_date=datetime(2026, 1, 1, tzinfo=timezone.utc),
    catchup=False,
    max_active_runs=1,
    params={"lot_max": Param(500, type="integer", minimum=1, maximum=1000,
                             description="nombre maximal de fichiers traités par exécution")},
    tags=["olist", "ingestion"],
    doc_md=__doc__,
)
def olist_ingestion_commandes():

    @task
    def lister_fichiers(params=None) -> list[str]:
        noms = fichiers_en_attente(ENTRANTES, params["lot_max"])
        log.info("%d fichier(s) en attente traité(s) dans cette exécution", len(noms))
        return noms

    # map_index_template : la tâche porte le nom de son fichier dans l'interface (et dans task_instance,
    # ce qui permet de mesurer le délai de chaque commande : src/mesurer_fraicheur.py).
    @task(max_active_tis_per_dagrun=8, retries=2, outlets=[COMMANDES], map_index_template="{{ fichier }}")
    def traiter_fichier(nom: str) -> dict:
        from airflow.providers.postgres.hooks.postgres import PostgresHook

        get_current_context()["fichier"] = nom
        chemin = ENTRANTES / nom
        if not chemin.exists():  # déjà traité par une tentative précédente
            return {"fichier": nom, "statut": "absent", "lignes": 0}
        conn = PostgresHook(postgres_conn_id=CONNEXION).get_conn()
        try:
            try:
                tables = preparer(chemin, ids_existants_dans(conn))
            except FichierInvalide as e:
                log.warning("%s rejeté : %s", nom, e)
                rejeter(chemin, str(e))
                return {"fichier": nom, "statut": "rejeté", "lignes": 0, "raison": str(e)}
            ajoutees = charger(conn, tables)  # une erreur ici (base arrêtée…) -> retry, fichier en place
        finally:
            conn.close()
        deplacer(chemin, TRAITEES / date_du_fichier(nom))
        lignes = sum(ajoutees.values())
        get_current_context()["outlet_events"][COMMANDES].extra = {"fichier": nom, "lignes": lignes}
        log.info("%s chargé : %s", nom, ajoutees)
        return {"fichier": nom, "statut": "traité", "lignes": lignes, "detail": ajoutees}

    @task(trigger_rule=TriggerRule.ALL_DONE)
    def compte_rendu(noms: list[str], resultats) -> dict:
        from airflow.providers.postgres.hooks.postgres import PostgresHook

        ctx = get_current_context()
        resultats = [r for r in (resultats or []) if r]
        par_statut = {s: [r for r in resultats if r["statut"] == s] for s in ("traité", "rejeté", "absent")}
        debut = ctx["dag_run"].start_date
        rapport = {
            "run_id": ctx["run_id"],
            "debut": debut.isoformat(),
            "fichiers_en_attente": len(noms),
            "traites": len(par_statut["traité"]),
            "rejetes": len(par_statut["rejeté"]),
            "deja_absents": len(par_statut["absent"]),
            "en_echec": len(noms) - len(resultats),  # tâches en erreur : fichier resté dans entrantes/
            "lignes_chargees": sum(r["lignes"] for r in resultats),
            "duree_s": round((datetime.now(timezone.utc) - debut).total_seconds(), 1),
            "rejets": {r["fichier"]: r["raison"] for r in par_statut["rejeté"]},
        }
        log.info("Compte rendu : %s", json.dumps(rapport, ensure_ascii=False, indent=2))

        COMPTES_RENDUS.mkdir(parents=True, exist_ok=True)
        with open(COMPTES_RENDUS / "ingestion_commandes.jsonl", "a", encoding="utf-8") as f:
            f.write(json.dumps(rapport, ensure_ascii=False) + "\n")
        if rapport["traites"]:
            PostgresHook(postgres_conn_id=CONNEXION).run(
                "INSERT INTO mise_a_jour_donnees (traitement, date_maj) VALUES ('ingestion_commandes', now()) "
                "ON CONFLICT (traitement) DO UPDATE SET date_maj = EXCLUDED.date_maj")
        return rapport

    noms = lister_fichiers()
    compte_rendu(noms, traiter_fichier.expand(nom=noms))


olist_ingestion_commandes()
