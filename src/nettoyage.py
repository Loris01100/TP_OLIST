"""Règles de nettoyage du jeu Olist (demi-journée 1, étape 4).

Une fonction par table. Chacune prend un DataFrame brut et renvoie un couple
``(propre, rejets)`` :

- ``propre`` : les lignes gardées, types convertis (dates en UTC, montants en
  ``Decimal``), corrections appliquées. Le nombre de corrections par règle est
  disponible dans ``propre.attrs["corrections"]`` (et écrit dans les journaux) ;
- ``rejets`` : les lignes écartées, telles qu'elles étaient en entrée, avec une
  colonne ``raison_rejet``. Une ligne qui enfreint plusieurs règles porte la
  raison de la première règle rencontrée.

Aucune fonction ne lit ni n'écrit de fichier : elles transforment, c'est tout.
C'est ce qui permet de les réutiliser telles quelles dans Airflow. Elles sont
idempotentes : nettoyer des données déjà propres ne change rien.

Les règles et leur justification sont décrites dans Carnet.md.
"""

from __future__ import annotations

import logging
import re
import unicodedata
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

import numpy as np
import pandas as pd

log = logging.getLogger(__name__)

FUSEAU_OLIST = "America/Sao_Paulo"

ETATS_BR = frozenset({
    "AC", "AL", "AP", "AM", "BA", "CE", "DF", "ES", "GO", "MA", "MT", "MS", "MG", "PA",
    "PB", "PR", "PE", "PI", "RJ", "RN", "RS", "RO", "RR", "SC", "SP", "SE", "TO",
})

STATUTS_COMMANDE = frozenset({
    "created", "approved", "invoiced", "processing", "shipped", "delivered",
    "canceled", "unavailable",
})

TYPES_PAIEMENT = frozenset({"credit_card", "boleto", "voucher", "debit_card"})

# Rectangle englobant le Brésil (îles océaniques comprises), en degrés.
BRESIL_LAT = (-33.75, 5.27)
BRESIL_LON = (-73.99, -28.84)

# Au-delà de cette densité (g/cm³, plus que l'acier), le poids ou les dimensions sont faux.
DENSITE_MAX = 10.0

# Abréviations de villes rencontrées dans les données (sbc/sp, sp / sp).
ABREVIATIONS_VILLES = {"sp": "sao paulo", "sbc": "sao bernardo do campo", "rj": "rio de janeiro"}

# Traductions absentes du fichier Olist, et catégorie donnée aux produits sans catégorie.
CATEGORIE_INCONNUE = "sem_categoria"
TRADUCTIONS_MANQUANTES = {
    "pc_gamer": "pc_gamer",
    "portateis_cozinha_e_preparadores_de_alimentos": "portable_kitchen_and_food_preparators",
    CATEGORIE_INCONNUE: "uncategorized",
}

_ID_OLIST = re.compile(r"^[0-9a-f]{32}$")


# --------------------------------------------------------------------------- outils


def en_utc(serie: pd.Series, fuseau: str = FUSEAU_OLIST) -> pd.Series:
    """Convertit une colonne de dates en ``datetime64[us, UTC]``.

    Une date sans fuseau est une heure locale de São Paulo (heure des fichiers
    Olist et de la boutique). Une date qui a déjà un fuseau (relecture de données
    propres) est seulement ramenée en UTC. Une valeur illisible devient NaT.

    Changements d'heure (le Brésil avait une heure d'été jusqu'en 2019) : une heure
    qui n'existe pas est décalée vers l'avant, une heure qui existe deux fois est
    lue comme heure d'hiver.
    """
    dates = pd.to_datetime(serie, errors="coerce")
    if dates.dt.tz is None:
        dates = dates.dt.tz_localize(
            fuseau, ambiguous=np.zeros(len(dates), dtype=bool), nonexistent="shift_forward"
        )
    return dates.dt.tz_convert("UTC").dt.as_unit("us")


def en_decimal(serie: pd.Series, decimales: int = 2) -> pd.Series:
    """Convertit des montants en ``Decimal`` arrondis au centime (None si illisible)."""
    pas = Decimal(1).scaleb(-decimales)

    def convertir(x):
        if x is None or (not isinstance(x, (str, Decimal)) and pd.isna(x)):
            return None
        try:
            d = Decimal(str(x).strip().replace(",", "."))
        except InvalidOperation:
            return None
        return d.quantize(pas, rounding=ROUND_HALF_UP) if d.is_finite() else None

    return serie.map(convertir).astype(object)


def _en_float(serie: pd.Series) -> pd.Series:
    """Version flottante d'une colonne de Decimal, pour les comparaisons."""
    return serie.map(lambda x: np.nan if x is None else float(x)).astype("float64")


def _sans_accents(texte: str) -> str:
    return unicodedata.normalize("NFKD", texte).encode("ascii", "ignore").decode("ascii")


def normaliser_ville(ville) -> str | None:
    """Ramène un nom de ville à une forme unique : minuscules, sans accents, sans État.

    ``"São Paulo / SP"``, ``"sao paulo - sp"`` et ``"sp / sp"`` deviennent tous
    ``"sao paulo"``. Une valeur qui n'est pas une ville (code postal, e-mail)
    devient None.
    """
    if ville is None or (not isinstance(ville, str) and pd.isna(ville)):
        return None
    v = _sans_accents(str(ville).replace("´", "'").replace("`", "'")).lower()
    v = re.sub(r"\(.*?\)", " ", v)          # « arraial d'ajuda (porto seguro) »
    v = re.split(r"[/\\,]| - ", v)[0]       # « lages - sc », « maua/sao paulo », « x, rs, brasil »
    v = re.sub(r"\s+", " ", v).strip(" -'.")
    v = ABREVIATIONS_VILLES.get(v, v)
    if not v or v.isdigit() or "@" in v:
        return None
    return v


def normaliser_cp(serie: pd.Series) -> pd.Series:
    """Préfixe postal en texte sur 5 chiffres (le zéro initial est conservé), sinon NA."""
    cp = serie.astype("string").str.strip().str.replace(r"\.0$", "", regex=True).str.zfill(5)
    return cp.where(cp.str.fullmatch(r"\d{5}").fillna(False).astype(bool))


def _id_valide(serie: pd.Series) -> pd.Series:
    """Vrai si la valeur est un identifiant Olist : 32 caractères hexadécimaux."""
    return serie.astype("string").str.fullmatch(_ID_OLIST.pattern).fillna(False).astype(bool)


class _Tri:
    """Accumule les rejets (une raison par ligne) et les corrections d'une table."""

    def __init__(self, table: str, brut: pd.DataFrame, colonnes: list[str]):
        manquantes = [c for c in colonnes if c not in brut.columns]
        if manquantes:
            raise ValueError(f"{table} : colonnes manquantes {manquantes}")
        self.table = table
        self.brut = brut.reset_index(drop=True)
        self.raisons = pd.Series(None, index=self.brut.index, dtype=object)
        self.corrections: dict[str, int] = {}

    @property
    def vivantes(self) -> pd.Series:
        return self.raisons.isna()

    def rejeter(self, masque: pd.Series, raison: str) -> None:
        m = masque.fillna(False).astype(bool) & self.vivantes
        self.raisons[m] = raison

    def rejeter_doublons(self, d: pd.DataFrame, cle: list[str], raison: str, keep="first") -> None:
        # d peut être trié (keep="last" sur un ordre choisi) : on aligne sur son index.
        vivantes = self.vivantes.reindex(d.index)
        doublon = d[vivantes].duplicated(cle, keep=keep).reindex(self.raisons.index, fill_value=False)
        self.rejeter(doublon, raison)

    def corriger(self, d: pd.DataFrame, masque: pd.Series, colonnes, valeur, regle: str) -> None:
        m = masque.fillna(False).astype(bool) & self.vivantes
        if m.any():
            d.loc[m, colonnes] = valeur
        self.corrections[regle] = self.corrections.get(regle, 0) + int(m.sum())

    def resultat(self, d: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame]:
        garde = self.vivantes
        propre = d[garde].reset_index(drop=True)
        rejets = self.brut[~garde].assign(raison_rejet=self.raisons[~garde]).reset_index(drop=True)
        propre.attrs["corrections"] = {k: v for k, v in self.corrections.items() if v}
        log.info("%s : %d gardées, %d rejetées, corrections %s",
                 self.table, len(propre), len(rejets), propre.attrs["corrections"])
        return propre, rejets


def _texte(serie: pd.Series) -> pd.Series:
    """Texte nettoyé des espaces ; une chaîne vide devient NA."""
    s = serie.astype("string").str.strip()
    return s.mask(s == "")


def _entier(serie: pd.Series) -> pd.Series:
    return pd.to_numeric(serie, errors="coerce").round().astype("Int64")


def _hors_liste(serie: pd.Series, valeurs) -> pd.Series:
    return ~serie.isin(list(valeurs))


# --------------------------------------------------------------------------- commandes

COLONNES_COMMANDES = [
    "order_id", "customer_id", "order_status", "order_purchase_timestamp",
    "order_approved_at", "order_delivered_carrier_date", "order_delivered_customer_date",
    "order_estimated_delivery_date",
]
DATES_COMMANDES = COLONNES_COMMANDES[3:]


def nettoyer_commandes(df: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Commandes : identifiants, statut, dates en UTC et chronologie cohérente."""
    tri = _Tri("commandes", df, COLONNES_COMMANDES)
    d = tri.brut.copy()
    d["order_id"] = _texte(d.order_id).str.lower()
    d["customer_id"] = _texte(d.customer_id).str.lower()
    d["order_status"] = _texte(d.order_status).str.lower()
    for col in DATES_COMMANDES:
        d[col] = en_utc(d[col])

    tri.rejeter(~_id_valide(d.order_id), "order_id invalide")
    tri.rejeter(~_id_valide(d.customer_id), "customer_id invalide")
    tri.rejeter(_hors_liste(d.order_status, STATUTS_COMMANDE), "statut inconnu")
    tri.rejeter(d.order_purchase_timestamp.isna(), "date d'achat manquante ou illisible")
    tri.rejeter_doublons(d, ["order_id"], "order_id en double")

    # Aucune étape ne peut précéder l'achat : la date fautive est effacée, la commande gardée.
    achat = d.order_purchase_timestamp
    for col in ["order_approved_at", "order_delivered_carrier_date", "order_delivered_customer_date",
                "order_estimated_delivery_date"]:
        tri.corriger(d, d[col] < achat, col, pd.NaT, f"{col} avant l'achat -> NaT")

    # Livrée avant d'avoir été remise au transporteur : la date du transporteur est la moins fiable.
    tri.corriger(d, d.order_delivered_customer_date < d.order_delivered_carrier_date,
                 "order_delivered_carrier_date", pd.NaT,
                 "remise transporteur après la livraison -> NaT")
    return tri.resultat(d)


# --------------------------------------------------------------------------- articles

COLONNES_ARTICLES = [
    "order_id", "order_item_id", "product_id", "seller_id", "shipping_limit_date",
    "price", "freight_value",
]


def nettoyer_articles(df: pd.DataFrame, ids_commandes=None, ids_produits=None,
                      ids_vendeurs=None) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Articles : clé (order_id, order_item_id), montants en Decimal, prix > 0, port ≥ 0.

    ``ids_commandes``, ``ids_produits`` et ``ids_vendeurs`` (facultatifs) sont les
    identifiants connus : un article qui pointe ailleurs est rejeté.
    """
    tri = _Tri("articles", df, COLONNES_ARTICLES)
    d = tri.brut.copy()
    for col in ["order_id", "product_id", "seller_id"]:
        d[col] = _texte(d[col]).str.lower()
    d["order_item_id"] = _entier(d.order_item_id)
    d["shipping_limit_date"] = en_utc(d.shipping_limit_date)
    d["price"] = en_decimal(d.price)
    d["freight_value"] = en_decimal(d.freight_value)
    prix, port = _en_float(d.price), _en_float(d.freight_value)

    for col in ["order_id", "product_id", "seller_id"]:
        tri.rejeter(~_id_valide(d[col]), f"{col} invalide")
    tri.rejeter(d.order_item_id.isna() | (d.order_item_id < 1), "order_item_id invalide")
    tri.rejeter(prix.isna(), "prix manquant ou illisible")
    tri.rejeter(prix <= 0, "prix nul ou négatif")
    tri.rejeter(port.isna(), "frais de port manquants ou illisibles")
    tri.rejeter(port < 0, "frais de port négatifs")
    if ids_commandes is not None:
        tri.rejeter(_hors_liste(d.order_id, ids_commandes), "commande inconnue")
    if ids_produits is not None:
        tri.rejeter(_hors_liste(d.product_id, ids_produits), "produit inconnu")
    if ids_vendeurs is not None:
        tri.rejeter(_hors_liste(d.seller_id, ids_vendeurs), "vendeur inconnu")
    tri.rejeter_doublons(d, ["order_id", "order_item_id"], "article en double")
    return tri.resultat(d)


# --------------------------------------------------------------------------- paiements

COLONNES_PAIEMENTS = [
    "order_id", "payment_sequential", "payment_type", "payment_installments", "payment_value",
]


def nettoyer_paiements(df: pd.DataFrame, ids_commandes=None) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Paiements : type connu, montant en Decimal ≥ 0, au moins une échéance."""
    tri = _Tri("paiements", df, COLONNES_PAIEMENTS)
    d = tri.brut.copy()
    d["order_id"] = _texte(d.order_id).str.lower()
    d["payment_type"] = _texte(d.payment_type).str.lower()
    d["payment_sequential"] = _entier(d.payment_sequential)
    d["payment_installments"] = _entier(d.payment_installments)
    d["payment_value"] = en_decimal(d.payment_value)
    montant = _en_float(d.payment_value)

    tri.rejeter(~_id_valide(d.order_id), "order_id invalide")
    tri.rejeter(d.payment_sequential.isna() | (d.payment_sequential < 1), "payment_sequential invalide")
    tri.rejeter(_hors_liste(d.payment_type, TYPES_PAIEMENT), "type de paiement inconnu")
    tri.rejeter(montant.isna(), "montant manquant ou illisible")
    tri.rejeter(montant < 0, "montant négatif")
    tri.rejeter(d.payment_installments.isna(), "nombre d'échéances manquant")
    tri.rejeter((d.payment_type != "credit_card") & (d.payment_installments > 1),
                "plusieurs échéances hors carte de crédit")
    if ids_commandes is not None:
        tri.rejeter(_hors_liste(d.order_id, ids_commandes), "commande inconnue")
    tri.rejeter_doublons(d, ["order_id", "payment_sequential"], "paiement en double")

    # Payer en 0 fois n'a pas de sens : c'est un paiement comptant.
    tri.corriger(d, d.payment_installments < 1, "payment_installments", 1, "0 échéance -> 1")
    return tri.resultat(d)


# --------------------------------------------------------------------------- avis

COLONNES_AVIS = [
    "review_id", "order_id", "review_score", "review_comment_title", "review_comment_message",
    "review_creation_date", "review_answer_timestamp",
]


def nettoyer_avis(df: pd.DataFrame, ids_commandes=None) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Avis : note entière de 1 à 5, dates en UTC, un seul avis (le plus récent) par commande."""
    tri = _Tri("avis", df, COLONNES_AVIS)
    d = tri.brut.copy()
    d["review_id"] = _texte(d.review_id).str.lower()
    d["order_id"] = _texte(d.order_id).str.lower()
    note = pd.to_numeric(d.review_score, errors="coerce")
    d["review_score"] = note.round().astype("Int64")
    d["review_comment_title"] = _texte(d.review_comment_title)
    d["review_comment_message"] = _texte(d.review_comment_message)
    d["review_creation_date"] = en_utc(d.review_creation_date)
    d["review_answer_timestamp"] = en_utc(d.review_answer_timestamp)

    tri.rejeter(~_id_valide(d.review_id), "review_id invalide")
    tri.rejeter(~_id_valide(d.order_id), "order_id invalide")
    tri.rejeter(note.isna() | (note != note.round()) | (note < 1) | (note > 5),
                "note hors de 1 à 5")
    if ids_commandes is not None:
        tri.rejeter(_hors_liste(d.order_id, ids_commandes), "commande inconnue")
    tri.rejeter_doublons(d, ["review_id", "order_id"], "avis en double")

    # Plusieurs avis pour une commande : on garde le plus récent, c'est le dernier avis du client.
    ordre = d.sort_values(["order_id", "review_answer_timestamp", "review_creation_date", "review_id"],
                          na_position="first", kind="stable")
    tri.rejeter_doublons(ordre, ["order_id"], "avis plus ancien pour la même commande", keep="last")
    return tri.resultat(d)


# --------------------------------------------------------------------------- produits

COLONNES_PRODUITS = [
    "product_id", "product_category_name", "product_name_lenght", "product_description_lenght",
    "product_photos_qty", "product_weight_g", "product_length_cm", "product_height_cm",
    "product_width_cm",
]
MESURES_PRODUITS = ["product_weight_g", "product_length_cm", "product_height_cm", "product_width_cm"]


def nettoyer_produits(df: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Produits : catégorie renseignée, mesures impossibles effacées.

    Un produit n'est rejeté que si son identifiant est inutilisable : le rejeter
    pour une mesure fausse rendrait orphelins les articles qui le référencent.
    """
    tri = _Tri("produits", df, COLONNES_PRODUITS)
    d = tri.brut.copy()
    d["product_id"] = _texte(d.product_id).str.lower()
    d["product_category_name"] = _texte(d.product_category_name).str.lower()
    for col in COLONNES_PRODUITS[2:]:
        d[col] = _entier(d[col])

    tri.rejeter(~_id_valide(d.product_id), "product_id invalide")
    tri.rejeter_doublons(d, ["product_id"], "product_id en double")

    tri.corriger(d, d.product_category_name.isna(), "product_category_name", CATEGORIE_INCONNUE,
                 f"catégorie manquante -> {CATEGORIE_INCONNUE}")
    for col in MESURES_PRODUITS:
        tri.corriger(d, d[col] <= 0, col, pd.NA, f"{col} nul ou négatif -> NA")
    volume = d.product_length_cm * d.product_height_cm * d.product_width_cm
    densite = (d.product_weight_g / volume).astype("Float64")
    tri.corriger(d, densite > DENSITE_MAX, MESURES_PRODUITS, pd.NA,
                 f"densité > {DENSITE_MAX:g} g/cm3 -> mesures NA")
    return tri.resultat(d)


def nettoyer_traductions(df: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Traductions des catégories : complétées pour les catégories qui n'en ont pas."""
    tri = _Tri("traductions", df, ["product_category_name", "product_category_name_english"])
    d = tri.brut[["product_category_name", "product_category_name_english"]].copy()
    d["product_category_name"] = _texte(d.product_category_name).str.lower()
    d["product_category_name_english"] = _texte(d.product_category_name_english).str.lower()
    tri.rejeter(d.product_category_name.isna(), "catégorie manquante")
    tri.rejeter_doublons(d, ["product_category_name"], "catégorie en double")
    propre, rejets = tri.resultat(d)

    manquantes = {k: v for k, v in TRADUCTIONS_MANQUANTES.items()
                  if k not in set(propre.product_category_name)}
    if manquantes:
        ajout = pd.DataFrame({"product_category_name": list(manquantes),
                              "product_category_name_english": list(manquantes.values())},
                             dtype="string")
        propre = pd.concat([propre, ajout], ignore_index=True)
    propre.attrs["corrections"] = {"traductions ajoutées": len(manquantes)} if manquantes else {}
    return propre, rejets


# --------------------------------------------------------------------------- clients et vendeurs


def _nettoyer_personnes(table, df, id_cols, prefixe):
    cp, ville, etat = f"{prefixe}_zip_code_prefix", f"{prefixe}_city", f"{prefixe}_state"
    tri = _Tri(table, df, id_cols + [cp, ville, etat])
    d = tri.brut.copy()
    for col in id_cols:
        d[col] = _texte(d[col]).str.lower()
        tri.rejeter(~_id_valide(d[col]), f"{col} invalide")
    d[cp] = normaliser_cp(d[cp])
    d[etat] = _texte(d[etat]).str.upper()
    avant = _texte(d[ville])
    d[ville] = d[ville].map(normaliser_ville).astype("string")
    tri.corriger(d, d[ville].isna() & avant.notna(), ville, pd.NA, "ville illisible -> NA")
    tri.corriger(d, d[ville].notna() & (d[ville] != avant).fillna(False), ville, d[ville],
                 "ville réécrite")

    tri.rejeter(_hors_liste(d[etat], ETATS_BR), "État inconnu")
    tri.rejeter_doublons(d, [id_cols[0]], f"{id_cols[0]} en double")
    return tri.resultat(d)


def nettoyer_clients(df: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Clients : identifiants, code postal sur 5 chiffres, ville normalisée, État valide."""
    return _nettoyer_personnes("clients", df, ["customer_id", "customer_unique_id"], "customer")


def nettoyer_vendeurs(df: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Vendeurs : identifiant, code postal sur 5 chiffres, ville normalisée, État valide."""
    return _nettoyer_personnes("vendeurs", df, ["seller_id"], "seller")


# --------------------------------------------------------------------------- géolocalisation

COLONNES_GEO = [
    "geolocation_zip_code_prefix", "geolocation_lat", "geolocation_lng",
    "geolocation_city", "geolocation_state",
]


def nettoyer_geolocalisation(df: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Géolocalisation : points au Brésil seulement, villes normalisées, sans doublons exacts.

    La table reste à plusieurs points par préfixe : le passage à un point par préfixe
    (médiane) est une agrégation, faite au moment de choisir les données finales.
    """
    tri = _Tri("geolocalisation", df, COLONNES_GEO)
    d = tri.brut.copy()
    d["geolocation_zip_code_prefix"] = normaliser_cp(d.geolocation_zip_code_prefix)
    d["geolocation_lat"] = pd.to_numeric(d.geolocation_lat, errors="coerce").astype("float64")
    d["geolocation_lng"] = pd.to_numeric(d.geolocation_lng, errors="coerce").astype("float64")
    d["geolocation_city"] = d.geolocation_city.map(normaliser_ville).astype("string")
    d["geolocation_state"] = _texte(d.geolocation_state).str.upper()

    tri.rejeter(d.geolocation_zip_code_prefix.isna(), "code postal invalide")
    tri.rejeter(d.geolocation_lat.isna() | d.geolocation_lng.isna(), "coordonnées manquantes")
    hors_bresil = (~d.geolocation_lat.between(*BRESIL_LAT)) | (~d.geolocation_lng.between(*BRESIL_LON))
    tri.rejeter(hors_bresil, "point hors du Brésil")
    tri.rejeter(_hors_liste(d.geolocation_state, ETATS_BR), "État inconnu")
    tri.rejeter_doublons(d, COLONNES_GEO, "point en double")
    return tri.resultat(d)


# --------------------------------------------------------------------------- tout le jeu


def nettoyer_tout(bruts: dict[str, pd.DataFrame]) -> dict[str, tuple[pd.DataFrame, pd.DataFrame]]:
    """Nettoie le jeu complet, dans l'ordre qui permet les contrôles entre tables.

    Clés attendues : customers, geolocation, orders, order_items, payments, reviews,
    products, sellers, translation (celles du notebook d'audit).
    """
    r = {
        "orders": nettoyer_commandes(bruts["orders"]),
        "products": nettoyer_produits(bruts["products"]),
        "sellers": nettoyer_vendeurs(bruts["sellers"]),
        "customers": nettoyer_clients(bruts["customers"]),
        "geolocation": nettoyer_geolocalisation(bruts["geolocation"]),
        "translation": nettoyer_traductions(bruts["translation"]),
    }
    commandes = set(r["orders"][0].order_id)
    r["order_items"] = nettoyer_articles(bruts["order_items"], ids_commandes=commandes,
                                         ids_produits=set(r["products"][0].product_id),
                                         ids_vendeurs=set(r["sellers"][0].seller_id))
    r["payments"] = nettoyer_paiements(bruts["payments"], ids_commandes=commandes)
    r["reviews"] = nettoyer_avis(bruts["reviews"], ids_commandes=commandes)
    return r
