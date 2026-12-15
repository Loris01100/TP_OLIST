"""Données finales (demi-journée 1, étape 5) : des 9 CSV Olist bruts aux tables PostgreSQL.

1. lit les CSV de data/ en texte, les nettoie avec ``nettoyage.nettoyer_tout`` (aucune règle ici) ;
2. construit les tables finales : renommage en français, colonnes gardées (voir CARNET.md), et les
   trois agrégations décidées à l'étape 5 (prix catalogue, un point par code postal, villes) ;
3. crée le schéma (sql/schema.sql) et charge tables + rejets (``rejets_<table>``) par COPY, dans une
   seule transaction ;
4. crée et remplit le modèle en étoile (sql/etoile.sql) ;
5. vérifie que le chiffre d'affaires de fait_ventes est celui des tables nettoyées.

    # connexion : variables PG* (conteneur jupyter) ou OLIST_DSN (URI libpq)
    python src/donnees_finales.py                  # base vide (refuse si les tables sont remplies)
    python src/donnees_finales.py --remplacer      # vide d'abord les tables nettoyées, rejets et étoile

client_geo (fourni) doit être chargée avant : dim_client y prend la position des clients.
Ensuite : python src/amorcer_segmentation.py … (indicateurs et segments).
"""
from __future__ import annotations

import argparse
import io
import os
import statistics
import sys
import time
from pathlib import Path

import pandas as pd
import psycopg2

sys.path.insert(0, str(Path(__file__).resolve().parent))
import nettoyage as n  # noqa: E402

RACINE = Path(__file__).resolve().parent.parent
SQL = RACINE / "sql"
SOURCE = "olist_kaggle"

FICHIERS = {
    "customers": "olist_customers_dataset.csv",
    "geolocation": "olist_geolocation_dataset.csv",
    "orders": "olist_orders_dataset.csv",
    "order_items": "olist_order_items_dataset.csv",
    "payments": "olist_order_payments_dataset.csv",
    "reviews": "olist_order_reviews_dataset.csv",
    "products": "olist_products_dataset.csv",
    "sellers": "olist_sellers_dataset.csv",
    "translation": "product_category_name_translation.csv",
}

# fichier source -> table de rejets
REJETS = {
    "orders": "rejets_commandes", "order_items": "rejets_articles", "payments": "rejets_paiements",
    "reviews": "rejets_avis", "products": "rejets_produits", "translation": "rejets_categories",
    "customers": "rejets_clients", "sellers": "rejets_vendeurs", "geolocation": "rejets_geolocalisation",
}

# table finale -> (fichier source, {colonne Olist: colonne SQL}). Une colonne absente n'est pas gardée.
RENOMMAGES = {
    "categories": ("translation", {"product_category_name": "categorie",
                                   "product_category_name_english": "categorie_en"}),
    "clients": ("customers", {"customer_id": "id_client", "customer_unique_id": "id_personne",
                              "customer_zip_code_prefix": "code_postal", "customer_city": "ville",
                              "customer_state": "etat"}),
    "vendeurs": ("sellers", {"seller_id": "id_vendeur", "seller_zip_code_prefix": "code_postal",
                             "seller_city": "ville", "seller_state": "etat"}),
    "commandes": ("orders", {"order_id": "id_commande", "customer_id": "id_client",
                             "order_status": "statut", "order_purchase_timestamp": "date_achat",
                             "order_approved_at": "date_validation",
                             "order_delivered_carrier_date": "date_remise_transporteur",
                             "order_delivered_customer_date": "date_livraison",
                             "order_estimated_delivery_date": "date_livraison_estimee"}),
    "articles": ("order_items", {"order_id": "id_commande", "order_item_id": "numero_article",
                                 "product_id": "id_produit", "seller_id": "id_vendeur",
                                 "shipping_limit_date": "date_limite_expedition",
                                 "price": "prix", "freight_value": "frais_port"}),
    "paiements": ("payments", {"order_id": "id_commande", "payment_sequential": "sequence",
                               "payment_type": "type_paiement", "payment_installments": "echeances",
                               "payment_value": "montant"}),
    # review_id : identifiant technique sans usage (un avis par commande) ; titre : vide à 88 %,
    # 2 mots en médiane, l'information est dans le message.
    "avis": ("reviews", {"order_id": "id_commande", "review_score": "note",
                         "review_comment_message": "commentaire", "review_creation_date": "date_creation",
                         "review_answer_timestamp": "date_reponse"}),
}

# Ordre de chargement (clés étrangères) et ordre inverse pour vider.
ORDRE = ["categories", "codes_postaux", "villes", "clients", "vendeurs", "produits",
         "commandes", "articles", "paiements", "avis"]
ETOILE = ["fait_ventes", "dim_client", "dim_produit", "dim_vendeur", "dim_date", "dim_paiement"]


# --------------------------------------------------------------------------- lecture


def lire_bruts(dossier: Path) -> dict[str, pd.DataFrame]:
    """Tout en texte : c'est le nettoyage qui convertit, et les rejets gardent la valeur d'origine."""
    return {nom: pd.read_csv(dossier / f, dtype=str, keep_default_na=False) for nom, f in FICHIERS.items()}


# --------------------------------------------------------------------------- agrégations de l'étape 5


def prix_catalogue(articles: pd.DataFrame, commandes: pd.DataFrame) -> pd.DataFrame:
    """Prix affiché par la boutique : le dernier prix auquel le produit a été vendu (le plus proche
    d'un « prix du jour ») ; frais de port : la médiane des frais payés pour ce produit (ils dépendent de
    la distance acheteur-vendeur, la médiane donne une valeur typique)."""
    a = articles.merge(commandes[["order_id", "order_purchase_timestamp"]], on="order_id")
    dernier = (a.sort_values(["order_purchase_timestamp", "order_id", "order_item_id"], kind="stable")
                .groupby("product_id").price.last())
    # Médiane exacte en Decimal (pas de flottant), arrondie au centime comme le reste du nettoyage.
    port = a.groupby("product_id").freight_value.agg(lambda s: statistics.median(s))
    return pd.DataFrame({"prix": dernier, "frais_port": n.en_decimal(port)})


def _mode(s: pd.Series):
    """Valeur la plus fréquente ; à égalité, la première dans l'ordre alphabétique (reproductible)."""
    m = s.dropna().mode()
    return m.iloc[0] if len(m) else None


def codes_postaux(geo: pd.DataFrame) -> pd.DataFrame:
    """Un point par préfixe : médiane des points (insensible aux points mal placés), ville et État
    les plus fréquents."""
    g = geo.groupby("geolocation_zip_code_prefix")
    return pd.DataFrame({
        "ville": g.geolocation_city.agg(_mode),
        "etat": g.geolocation_state.agg(_mode),
        "latitude": g.geolocation_lat.median().round(6),
        "longitude": g.geolocation_lng.median().round(6),
    }).rename_axis("code_postal").reset_index()


def villes(geo: pd.DataFrame, clients: pd.DataFrame, vendeurs: pd.DataFrame) -> pd.DataFrame:
    """Toutes les villes (ville, État) citées par un client, un vendeur ou un point de geolocation,
    avec la médiane des points de geolocation de la ville quand il y en a."""
    connues = pd.concat([
        geo[["geolocation_city", "geolocation_state"]].set_axis(["ville", "etat"], axis=1),
        clients[["customer_city", "customer_state"]].set_axis(["ville", "etat"], axis=1),
        vendeurs[["seller_city", "seller_state"]].set_axis(["ville", "etat"], axis=1),
    ]).dropna().drop_duplicates()
    centre = (geo.groupby(["geolocation_city", "geolocation_state"])[["geolocation_lat", "geolocation_lng"]]
                 .median().round(6).rename_axis(["ville", "etat"])
                 .set_axis(["latitude", "longitude"], axis=1).reset_index())
    return connues.merge(centre, on=["ville", "etat"], how="left").sort_values(["etat", "ville"])


def construire_tables(propres: dict[str, pd.DataFrame]) -> dict[str, pd.DataFrame]:
    """DataFrames nettoyés (noms Olist) -> tables finales (noms SQL), dans ORDRE."""
    tables = {nom: propres[src][list(cols)].rename(columns=cols) for nom, (src, cols) in RENOMMAGES.items()}

    p = propres["products"]
    prix = prix_catalogue(propres["order_items"], propres["orders"])
    # Un produit jamais vendu n'aurait pas de prix : il ne peut pas être au catalogue (aucun dans Olist).
    tables["produits"] = (
        p.merge(prix, left_on="product_id", right_index=True, how="inner")
         [["product_id", "product_category_name", "prix", "frais_port", "product_weight_g",
           "product_length_cm", "product_height_cm", "product_width_cm"]]
         .set_axis(["id_produit", "categorie", "prix", "frais_port", "poids_g", "longueur_cm",
                    "hauteur_cm", "largeur_cm"], axis=1))
    tables["codes_postaux"] = codes_postaux(propres["geolocation"])
    tables["villes"] = villes(propres["geolocation"], propres["customers"], propres["sellers"])
    return {nom: tables[nom] for nom in ORDRE}


# --------------------------------------------------------------------------- chargement


def copier(cur, table: str, df: pd.DataFrame) -> int:
    """COPY d'un DataFrame (NA -> NULL). Bien plus rapide que des INSERT ligne à ligne."""
    tampon = io.StringIO()
    df.to_csv(tampon, index=False, header=False, na_rep="\\N")
    tampon.seek(0)
    cur.copy_expert(f"COPY {table} ({', '.join(df.columns)}) FROM STDIN WITH (FORMAT csv, NULL '\\N')",
                    tampon)
    return len(df)


def charger(conn, tables: dict[str, pd.DataFrame], rejets: dict[str, pd.DataFrame], remplacer: bool) -> None:
    with conn, conn.cursor() as cur:  # tout ou rien
        cur.execute((SQL / "schema.sql").read_text())
        if remplacer:
            cur.execute("SELECT t FROM unnest(%s) AS t WHERE to_regclass('public.' || t) IS NOT NULL", (ETOILE,))
            etoile = [t for (t,) in cur.fetchall()]  # absentes au tout premier chargement
            cur.execute(f"TRUNCATE {', '.join(etoile + ORDRE[::-1] + list(REJETS.values()))} RESTART IDENTITY")
        else:
            cur.execute("SELECT EXISTS (SELECT 1 FROM commandes)")
            if cur.fetchone()[0]:
                sys.exit("La table commandes n'est pas vide : relancer avec --remplacer pour tout recharger.")
        for nom, df in tables.items():
            print(f"  {nom:<24} {copier(cur, nom, df):>9} lignes")
        for src, table in REJETS.items():
            # Texte brut du CSV, tel quel ; une case vide devient NULL.
            r = rejets[src].astype("string").replace("", pd.NA).assign(source=SOURCE)
            print(f"  {table:<24} {copier(cur, table, r):>9} lignes")


def charger_etoile(conn) -> None:
    with conn, conn.cursor() as cur:
        cur.execute((SQL / "etoile.sql").read_text())
        for t in ETOILE[::-1]:
            cur.execute(f"SELECT count(*) FROM {t}")
            print(f"  {t:<24} {cur.fetchone()[0]:>9} lignes")


def verifier_ca(conn) -> None:
    """Même périmètre des deux côtés : articles des commandes ni annulées ni indisponibles."""
    with conn.cursor() as cur:
        cur.execute("SELECT sum(montant), count(*) FROM fait_ventes")
        ca_etoile, lignes_etoile = cur.fetchone()
        cur.execute("""SELECT sum(a.prix + a.frais_port), count(*) FROM articles a JOIN commandes c USING (id_commande)
                       WHERE c.statut NOT IN ('canceled', 'unavailable')""")
        ca_tables, lignes_tables = cur.fetchone()
    print(f"  fait_ventes      : {ca_etoile:>15,.2f} R$ sur {lignes_etoile} lignes")
    print(f"  tables nettoyées : {ca_tables:>15,.2f} R$ sur {lignes_tables} articles")
    if (ca_etoile, lignes_etoile) != (ca_tables, lignes_tables):
        sys.exit("ÉCART : le grain ou une jointure de fait_ventes perd ou duplique des lignes.")
    print("  identiques : ni ligne perdue ni ligne dupliquée")


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--donnees", default=str(RACINE / "data"), help="dossier des 9 CSV Olist")
    p.add_argument("--remplacer", action="store_true",
                   help="vide les tables nettoyées, les rejets et l'étoile avant de charger")
    args = p.parse_args(argv)

    debut = time.perf_counter()
    print("Lecture et nettoyage…")
    resultats = n.nettoyer_tout(lire_bruts(Path(args.donnees)))
    propres = {nom: pr for nom, (pr, _) in resultats.items()}
    rejets = {nom: rj for nom, (_, rj) in resultats.items()}
    tables = construire_tables(propres)

    conn = psycopg2.connect(os.environ.get("OLIST_DSN", ""))
    try:
        print("Tables nettoyées et rejets :")
        charger(conn, tables, rejets, args.remplacer)
        print("Modèle en étoile :")
        charger_etoile(conn)
        print("Chiffre d'affaires :")
        verifier_ca(conn)
    finally:
        conn.close()
    print(f"Terminé en {time.perf_counter() - debut:.0f} s.")


if __name__ == "__main__":
    main()
