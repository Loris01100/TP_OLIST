"""Écriture du fichier CSV d'une commande (format décrit dans docs/format_csv_commande.md).

Un fichier « à plat » : une ligne par unité achetée (comme order_items d'Olist, où un
produit acheté 3 fois donne 3 lignes), avec les colonnes de la commande, du client et du
paiement répétées. Les noms de colonnes sont ceux des fichiers Olist, pour que
src/nettoyage.py s'applique tel quel.
"""
import csv
import os
from datetime import datetime, timedelta
from decimal import Decimal
from pathlib import Path
from zoneinfo import ZoneInfo

FUSEAU_OLIST = ZoneInfo("America/Sao_Paulo")  # heure des fichiers Olist (et de nettoyage.en_utc)
FORMAT_DATE = "%Y-%m-%d %H:%M:%S"

COLONNES = [
    # commande (olist_orders_dataset)
    "order_id", "customer_id", "order_status", "order_purchase_timestamp", "order_approved_at",
    "order_delivered_carrier_date", "order_delivered_customer_date", "order_estimated_delivery_date",
    # client (olist_customers_dataset)
    "customer_unique_id", "customer_zip_code_prefix", "customer_city", "customer_state",
    # article (olist_order_items_dataset)
    "order_item_id", "product_id", "seller_id", "shipping_limit_date", "price", "freight_value",
    # paiement (olist_order_payments_dataset)
    "payment_sequential", "payment_type", "payment_installments", "payment_value",
]

DELAI_EXPEDITION = timedelta(days=6)         # médiane Olist entre achat et shipping_limit_date
DELAI_LIVRAISON_ESTIMEE = timedelta(days=23)  # médiane Olist entre achat et date estimée


def nom_fichier(id_commande: str, instant_utc: datetime) -> str:
    return f"commande_{instant_utc:%Y%m%dT%H%M%SZ}_{id_commande}.csv"


def _local(instant_utc: datetime) -> str:
    return instant_utc.astimezone(FUSEAU_OLIST).strftime(FORMAT_DATE)


def construire_lignes(*, id_commande: str, id_client: str, instant_utc: datetime, compte: dict,
                      articles: list[dict], type_paiement: str, echeances: int) -> list[dict]:
    """`articles` : [{id_produit, id_vendeur, prix, frais_port, quantite}, ...]."""
    total = sum((a["prix"] + a["frais_port"]) * a["quantite"] for a in articles)
    commun = {
        "order_id": id_commande,
        "customer_id": id_client,
        "order_status": "approved",  # paiement simulé, accepté immédiatement
        "order_purchase_timestamp": _local(instant_utc),
        "order_approved_at": _local(instant_utc),
        "order_delivered_carrier_date": "",
        "order_delivered_customer_date": "",
        "order_estimated_delivery_date": _local(instant_utc + DELAI_LIVRAISON_ESTIMEE),
        "customer_unique_id": compte["id_personne"],
        "customer_zip_code_prefix": compte["code_postal"],
        "customer_city": compte["ville"],
        "customer_state": compte["etat"],
        "shipping_limit_date": _local(instant_utc + DELAI_EXPEDITION),
        "payment_sequential": 1,
        "payment_type": type_paiement,
        "payment_installments": echeances,
        "payment_value": f"{Decimal(total):.2f}",
    }
    lignes, numero = [], 0
    for a in articles:
        for _ in range(a["quantite"]):
            numero += 1
            lignes.append({**commun, "order_item_id": numero, "product_id": a["id_produit"],
                           "seller_id": a["id_vendeur"], "price": f"{a['prix']:.2f}",
                           "freight_value": f"{a['frais_port']:.2f}"})
    return lignes


def ecrire_atomiquement(dossier: Path, nom: str, lignes: list[dict]) -> Path:
    """Écrit sous un nom temporaire caché puis renomme : Airflow ne voit jamais un fichier à moitié écrit.

    Le fichier temporaire est dans le même dossier (même système de fichiers), sinon
    os.replace ne serait pas atomique. Airflow ignore les noms qui commencent par « . »
    ou finissent par « .tmp ».
    """
    dossier.mkdir(parents=True, exist_ok=True)
    final = dossier / nom
    temporaire = dossier / f".{nom}.tmp"
    try:
        with open(temporaire, "w", newline="", encoding="utf-8") as f:
            ecrivain = csv.DictWriter(f, fieldnames=COLONNES, lineterminator="\n")
            ecrivain.writeheader()
            ecrivain.writerows(lignes)
            f.flush()
            os.fsync(f.fileno())  # données sur le disque avant le renommage
        os.replace(temporaire, final)
    except BaseException:
        temporaire.unlink(missing_ok=True)
        raise
    return final
