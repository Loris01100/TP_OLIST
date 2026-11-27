"""Mise à jour incrémentale du modèle en étoile (demi-journée 3, étape 3).

Déclenché par l'asset ``commandes`` (nouvelles commandes chargées) ou par l'asset ``segments``
(segments recalculés par olist_indicateurs_segments).

1. ``ajouter_dimensions``    : nouveaux clients, produits, vendeurs et jours AVANT les faits :
   un fait référence ses dimensions par leur clé de substitution (cle_client…), qui n'existe
   qu'une fois la ligne de dimension créée — et les clés étrangères de fait_ventes l'exigent ;
2. ``ajouter_faits``         : les seuls articles des nouvelles commandes absents de fait_ventes.
   ``ON CONFLICT DO NOTHING`` sur (id_commande, numero_article) : relancer ne crée aucun doublon ;
3. ``synchroniser_segments`` : dim_client.segment = segment courant (type 1, écrasé) ;
   l'historique reste dans historique_segments.

Mêmes règles que le chargement initial de l'étoile : une ligne = un article d'une commande
ni annulée ni indisponible, montant = prix + port, date = jour d'achat à São Paulo, paiement =
type du plus gros montant (« aucun » sinon) et échelonné si plus d'une échéance.
"""
from __future__ import annotations

import logging
from datetime import datetime, timezone

from airflow.sdk import dag, task

from olist_assets import COMMANDES, SEGMENTS

log = logging.getLogger(__name__)

CONNEXION = "olist_postgres"

# Articles à ajouter : commande valide et article pas encore dans fait_ventes (anti-jointure sur la
# clé primaire), parmi les commandes %(commandes)s retenues au début de l'exécution : une commande
# arrivée pendant l'exécution sera traitée à la suivante (son chargement met à jour l'asset).
SQL_COMMANDES_NOUVELLES = """
SELECT DISTINCT a.id_commande
FROM articles a JOIN commandes c USING (id_commande)
WHERE c.statut NOT IN ('canceled', 'unavailable')
  AND NOT EXISTS (SELECT 1 FROM fait_ventes f
                  WHERE f.id_commande = a.id_commande AND f.numero_article = a.numero_article)
"""
CTE_NOUVEAUX = """
WITH nouveaux AS (
    SELECT a.id_commande, a.numero_article, a.id_produit, a.id_vendeur, a.prix, a.frais_port,
           c.id_client, c.statut, c.date_achat, c.date_livraison, c.date_livraison_estimee
    FROM articles a
    JOIN commandes c USING (id_commande)
    WHERE a.id_commande = ANY(%(commandes)s)
      AND c.statut NOT IN ('canceled', 'unavailable')
      AND NOT EXISTS (SELECT 1 FROM fait_ventes f
                      WHERE f.id_commande = a.id_commande AND f.numero_article = a.numero_article)
)
"""

SQL_DIMENSIONS = {
    "dim_date": CTE_NOUVEAUX + """
        INSERT INTO dim_date (cle_date, date_jour, annee, trimestre, mois, annee_mois, jour, jour_semaine, est_weekend)
        SELECT to_char(j, 'YYYYMMDD')::int, j, extract(year FROM j), extract(quarter FROM j), extract(month FROM j),
               to_char(j, 'YYYY-MM'), extract(day FROM j), extract(isodow FROM j), extract(isodow FROM j) >= 6
        FROM (SELECT DISTINCT (date_achat AT TIME ZONE 'America/Sao_Paulo')::date AS j FROM nouveaux) d
        ON CONFLICT DO NOTHING""",
    "dim_produit": CTE_NOUVEAUX + """
        INSERT INTO dim_produit (id_produit, categorie, categorie_en, poids_g)
        SELECT p.id_produit, p.categorie, c.categorie_en, p.poids_g
        FROM produits p JOIN categories c USING (categorie)
        WHERE p.id_produit IN (SELECT id_produit FROM nouveaux)
        ON CONFLICT (id_produit) DO NOTHING""",
    "dim_vendeur": CTE_NOUVEAUX + """
        INSERT INTO dim_vendeur (id_vendeur, ville, etat, latitude, longitude)
        SELECT v.id_vendeur, v.ville, v.etat, cp.latitude, cp.longitude
        FROM vendeurs v LEFT JOIN codes_postaux cp USING (code_postal)
        WHERE v.id_vendeur IN (SELECT id_vendeur FROM nouveaux)
        ON CONFLICT (id_vendeur) DO NOTHING""",
    # Coordonnées : celles du client Olist si connues, sinon le centre de son code postal
    # (les clients de la boutique n'ont pas de géolocalisation propre). Segment : le courant, s'il existe déjà.
    "dim_client": CTE_NOUVEAUX + """
        INSERT INTO dim_client (id_client, id_personne, ville, etat, latitude, longitude, segment, nom_segment)
        SELECT cl.id_client, cl.id_personne, cl.ville, cl.etat,
               coalesce(g.latitude, cp.latitude), coalesce(g.longitude, cp.longitude), s.segment, s.nom_segment
        FROM clients cl
        LEFT JOIN client_geo g ON g.customer_id = cl.id_client
        LEFT JOIN codes_postaux cp ON cp.code_postal = cl.code_postal
        LEFT JOIN segments_clients s ON s.id_personne = cl.id_personne
        WHERE cl.id_client IN (SELECT id_client FROM nouveaux)
        ON CONFLICT (id_client) DO NOTHING""",
}

SQL_FAITS = CTE_NOUVEAUX + """
, pai AS (
    SELECT id_commande, (array_agg(type_paiement ORDER BY montant DESC, sequence))[1] AS type_principal,
           max(echeances) > 1 AS echelonne
    FROM paiements WHERE id_commande IN (SELECT id_commande FROM nouveaux)
    GROUP BY id_commande
)
INSERT INTO fait_ventes (id_commande, numero_article, cle_date, cle_client, cle_produit, cle_vendeur,
                         cle_paiement, statut, prix, frais_port, montant, delai_livraison_jours,
                         en_retard, note_avis)
SELECT n.id_commande, n.numero_article,
       to_char(n.date_achat AT TIME ZONE 'America/Sao_Paulo', 'YYYYMMDD')::int,
       dc.cle_client, dp.cle_produit, dv.cle_vendeur, dpa.cle_paiement, n.statut,
       n.prix, n.frais_port, n.prix + n.frais_port,
       round((extract(epoch FROM n.date_livraison - n.date_achat) / 86400)::numeric, 2),
       (n.date_livraison AT TIME ZONE 'America/Sao_Paulo')::date
           > (n.date_livraison_estimee AT TIME ZONE 'America/Sao_Paulo')::date,
       av.note
FROM nouveaux n
JOIN dim_client dc ON dc.id_client = n.id_client
JOIN dim_produit dp ON dp.id_produit = n.id_produit
JOIN dim_vendeur dv ON dv.id_vendeur = n.id_vendeur
LEFT JOIN pai ON pai.id_commande = n.id_commande
JOIN dim_paiement dpa ON dpa.type_principal = coalesce(pai.type_principal, 'aucun')
                     AND dpa.paiement_echelonne = coalesce(pai.echelonne, false)
LEFT JOIN avis av ON av.id_commande = n.id_commande
ON CONFLICT (id_commande, numero_article) DO NOTHING
"""

SQL_SEGMENTS = """
UPDATE dim_client d SET segment = s.segment, nom_segment = s.nom_segment
FROM segments_clients s
WHERE s.id_personne = d.id_personne
  AND (d.segment IS DISTINCT FROM s.segment OR d.nom_segment IS DISTINCT FROM s.nom_segment)
"""


def _executer(requetes: dict[str, str], params: dict | None = None) -> dict[str, int]:
    """Exécute les requêtes dans une transaction ; renvoie le nombre de lignes touchées par chacune."""
    from airflow.providers.postgres.hooks.postgres import PostgresHook

    conn = PostgresHook(postgres_conn_id=CONNEXION).get_conn()
    try:
        with conn, conn.cursor() as cur:
            lignes = {}
            for nom, sql in requetes.items():
                cur.execute(sql, params)
                lignes[nom] = cur.rowcount
            return lignes
    finally:
        conn.close()


@dag(
    dag_id="olist_etoile",
    schedule=(COMMANDES | SEGMENTS),
    start_date=datetime(2026, 1, 1, tzinfo=timezone.utc),
    catchup=False,
    max_active_runs=1,
    tags=["olist", "etoile"],
    doc_md=__doc__,
)
def olist_etoile():

    @task
    def ajouter_dimensions() -> dict:
        from airflow.providers.postgres.hooks.postgres import PostgresHook

        commandes = [r[0] for r in PostgresHook(postgres_conn_id=CONNEXION).get_records(SQL_COMMANDES_NOUVELLES)]
        ajouts = _executer(SQL_DIMENSIONS, {"commandes": commandes})
        log.info("%d commande(s) nouvelle(s) ; dimensions, lignes ajoutées : %s", len(commandes), ajouts)
        return {"commandes": commandes, "ajouts": ajouts}

    @task
    def ajouter_faits(dimensions: dict) -> dict:
        ajouts = _executer({"fait_ventes": SQL_FAITS, "restants": CTE_NOUVEAUX + "SELECT 1 FROM nouveaux"},
                           {"commandes": dimensions["commandes"]})
        log.info("fait_ventes : %d ligne(s) ajoutée(s)", ajouts["fait_ventes"])
        if ajouts["restants"]:  # une dimension manque : le fait aurait été perdu en silence
            raise RuntimeError(f"{ajouts['restants']} article(s) sans dimension, non chargé(s) dans fait_ventes")
        return ajouts

    @task
    def synchroniser_segments(faits: dict) -> dict:
        maj = _executer({"dim_client_segments": SQL_SEGMENTS, "mise_a_jour": """
            INSERT INTO mise_a_jour_donnees (traitement, date_maj) VALUES ('etoile', now())
            ON CONFLICT (traitement) DO UPDATE SET date_maj = EXCLUDED.date_maj"""})
        log.info("dim_client : %d segment(s) mis à jour", maj["dim_client_segments"])
        return maj

    synchroniser_segments(ajouter_faits(ajouter_dimensions()))


olist_etoile()
