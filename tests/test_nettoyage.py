"""Tests des règles de nettoyage : un petit DataFrame fabriqué à la main par règle."""

from decimal import Decimal

import pandas as pd
import pytest

import nettoyage as n

# Identifiants au format Olist (32 caractères hexadécimaux)
A, B, C, D = ("a" * 32, "b" * 32, "c" * 32, "d" * 32)


def commande(**colonnes):
    base = {
        "order_id": A, "customer_id": B, "order_status": "delivered",
        "order_purchase_timestamp": "2017-10-02 10:56:33",
        "order_approved_at": "2017-10-02 11:07:15",
        "order_delivered_carrier_date": "2017-10-04 19:55:00",
        "order_delivered_customer_date": "2017-10-10 21:25:13",
        "order_estimated_delivery_date": "2017-10-18 00:00:00",
    }
    return {**base, **colonnes}


def article(**colonnes):
    base = {"order_id": A, "order_item_id": 1, "product_id": C, "seller_id": D,
            "shipping_limit_date": "2017-10-06 11:07:15", "price": 58.90, "freight_value": 13.29}
    return {**base, **colonnes}


def paiement(**colonnes):
    base = {"order_id": A, "payment_sequential": 1, "payment_type": "credit_card",
            "payment_installments": 2, "payment_value": 72.19}
    return {**base, **colonnes}


def avis(**colonnes):
    base = {"review_id": C, "order_id": A, "review_score": 5, "review_comment_title": None,
            "review_comment_message": "ótimo", "review_creation_date": "2017-10-11 00:00:00",
            "review_answer_timestamp": "2017-10-12 03:43:48"}
    return {**base, **colonnes}


def produit(**colonnes):
    base = {"product_id": C, "product_category_name": "perfumaria", "product_name_lenght": 40,
            "product_description_lenght": 287, "product_photos_qty": 1, "product_weight_g": 225,
            "product_length_cm": 16, "product_height_cm": 10, "product_width_cm": 14}
    return {**base, **colonnes}


def client(**colonnes):
    base = {"customer_id": B, "customer_unique_id": D, "customer_zip_code_prefix": "01037",
            "customer_city": "sao paulo", "customer_state": "SP"}
    return {**base, **colonnes}


def geo(**colonnes):
    base = {"geolocation_zip_code_prefix": "01037", "geolocation_lat": -23.54,
            "geolocation_lng": -46.63, "geolocation_city": "sao paulo", "geolocation_state": "SP"}
    return {**base, **colonnes}


def raisons(rejets):
    return list(rejets.raison_rejet)


# --------------------------------------------------------------------------- outils


def test_dates_converties_en_utc_depuis_sao_paulo():
    # Octobre 2017 : heure d'été à São Paulo (UTC-2) ; juin 2017 : heure d'hiver (UTC-3)
    s = n.en_utc(pd.Series(["2017-10-25 10:00:00", "2017-06-01 10:00:00", "pas une date"]))
    assert str(s.dt.tz) == "UTC"
    assert s[0] == pd.Timestamp("2017-10-25 12:00:00", tz="UTC")
    assert s[1] == pd.Timestamp("2017-06-01 13:00:00", tz="UTC")
    assert pd.isna(s[2])


def test_heure_inexistante_au_changement_d_heure():
    # 15/10/2017 : à minuit, São Paulo passe directement à 01:00
    s = n.en_utc(pd.Series(["2017-10-15 00:30:00"]))
    assert s[0] == pd.Timestamp("2017-10-15 03:00:00", tz="UTC")


def test_dates_deja_en_utc_inchangees():
    s = n.en_utc(pd.Series(["2017-10-25 12:00:00+00:00"]))
    assert s[0] == pd.Timestamp("2017-10-25 12:00:00", tz="UTC")


def test_montants_en_decimal_au_centime():
    s = n.en_decimal(pd.Series([58.9, "13,295", "abc", None]))
    assert list(s) == [Decimal("58.90"), Decimal("13.30"), None, None]


@pytest.mark.parametrize("brut, attendu", [
    ("São Paulo", "sao paulo"),
    ("sao paulo / sao paulo", "sao paulo"),
    ("sao paulo - sp", "sao paulo"),
    ("lages - sc", "lages"),
    ("maua/sao paulo", "maua"),
    ("rio de janeiro \\rio de janeiro", "rio de janeiro"),
    ("novo hamburgo, rio grande do sul, brasil", "novo hamburgo"),
    ("arraial d'ajuda (porto seguro)", "arraial d'ajuda"),
    ("santa barbara d´oeste", "santa barbara d'oeste"),
    ("sbc/sp", "sao bernardo do campo"),
    ("sp / sp", "sao paulo"),
    ("embu-guaçu", "embu-guacu"),
    ("quilometro 14 do mutum", "quilometro 14 do mutum"),
    ("04482255", None),
    ("vendas@creditparts.com.br", None),
    (None, None),
])
def test_normaliser_ville(brut, attendu):
    assert n.normaliser_ville(brut) == attendu


def test_code_postal_garde_le_zero_initial():
    s = n.normaliser_cp(pd.Series(["1037", 1037, "01037", "abcde"]))
    assert list(s.fillna("NA")) == ["01037", "01037", "01037", "NA"]


# --------------------------------------------------------------------------- commandes


def test_commande_propre_gardee_et_dates_en_utc():
    propre, rejets = n.nettoyer_commandes(pd.DataFrame([commande()]))
    assert len(propre) == 1 and rejets.empty
    assert str(propre.order_purchase_timestamp.dt.tz) == "UTC"


def test_commande_identifiant_invalide_rejetee():
    _, rejets = n.nettoyer_commandes(pd.DataFrame([commande(order_id="123")]))
    assert raisons(rejets) == ["order_id invalide"]


def test_commande_statut_inconnu_rejete():
    _, rejets = n.nettoyer_commandes(pd.DataFrame([commande(order_status="perdue")]))
    assert raisons(rejets) == ["statut inconnu"]


def test_commande_sans_date_d_achat_rejetee():
    _, rejets = n.nettoyer_commandes(pd.DataFrame([commande(order_purchase_timestamp=None)]))
    assert raisons(rejets) == ["date d'achat manquante ou illisible"]


def test_commande_en_double_rejetee_une_fois():
    propre, rejets = n.nettoyer_commandes(pd.DataFrame([commande(), commande()]))
    assert len(propre) == 1 and raisons(rejets) == ["order_id en double"]


def test_commande_doublon_invalide_ne_chasse_pas_la_bonne_ligne():
    df = pd.DataFrame([commande(order_status="perdue"), commande()])
    propre, rejets = n.nettoyer_commandes(df)
    assert propre.order_status.tolist() == ["delivered"]
    assert raisons(rejets) == ["statut inconnu"]


def test_remise_transporteur_avant_l_achat_effacee():
    df = pd.DataFrame([commande(order_delivered_carrier_date="2017-10-01 08:00:00")])
    propre, rejets = n.nettoyer_commandes(df)
    assert rejets.empty and pd.isna(propre.order_delivered_carrier_date[0])
    assert propre.attrs["corrections"] == {"order_delivered_carrier_date avant l'achat -> NaT": 1}


def test_livree_avant_remise_transporteur_efface_la_remise():
    df = pd.DataFrame([commande(order_delivered_carrier_date="2017-10-12 08:00:00")])
    propre, _ = n.nettoyer_commandes(df)
    assert pd.isna(propre.order_delivered_carrier_date[0])
    assert propre.order_delivered_customer_date.notna()[0]


# --------------------------------------------------------------------------- articles


def test_article_montants_en_decimal():
    propre, rejets = n.nettoyer_articles(pd.DataFrame([article()]))
    assert rejets.empty
    assert propre.price[0] == Decimal("58.90") and isinstance(propre.price[0], Decimal)


@pytest.mark.parametrize("colonnes, raison", [
    ({"price": 0}, "prix nul ou négatif"),
    ({"price": "abc"}, "prix manquant ou illisible"),
    ({"freight_value": -1}, "frais de port négatifs"),
    ({"order_item_id": 0}, "order_item_id invalide"),
    ({"product_id": None}, "product_id invalide"),
])
def test_article_invalide_rejete(colonnes, raison):
    _, rejets = n.nettoyer_articles(pd.DataFrame([article(**colonnes)]))
    assert raisons(rejets) == [raison]


def test_article_port_offert_garde():
    propre, rejets = n.nettoyer_articles(pd.DataFrame([article(freight_value=0)]))
    assert len(propre) == 1 and rejets.empty


def test_article_de_commande_inconnue_rejete():
    _, rejets = n.nettoyer_articles(pd.DataFrame([article()]), ids_commandes={B})
    assert raisons(rejets) == ["commande inconnue"]


def test_article_en_double_rejete():
    _, rejets = n.nettoyer_articles(pd.DataFrame([article(), article()]))
    assert raisons(rejets) == ["article en double"]


# --------------------------------------------------------------------------- paiements


def test_paiement_type_not_defined_rejete():
    _, rejets = n.nettoyer_paiements(pd.DataFrame([paiement(payment_type="not_defined")]))
    assert raisons(rejets) == ["type de paiement inconnu"]


def test_paiement_zero_echeance_devient_une():
    propre, rejets = n.nettoyer_paiements(pd.DataFrame([paiement(payment_installments=0)]))
    assert rejets.empty and propre.payment_installments[0] == 1


def test_paiement_a_zero_garde_negatif_rejete():
    df = pd.DataFrame([paiement(payment_type="voucher", payment_installments=1, payment_value=0),
                       paiement(payment_sequential=2, payment_value=-5)])
    propre, rejets = n.nettoyer_paiements(df)
    assert len(propre) == 1 and raisons(rejets) == ["montant négatif"]


def test_echeances_hors_carte_rejetees():
    _, rejets = n.nettoyer_paiements(pd.DataFrame([paiement(payment_type="boleto")]))
    assert raisons(rejets) == ["plusieurs échéances hors carte de crédit"]


# --------------------------------------------------------------------------- avis


def test_avis_note_hors_bornes_rejetee():
    _, rejets = n.nettoyer_avis(pd.DataFrame([avis(review_score=6), avis(review_id=D, order_id=B,
                                                                         review_score=3.5)]))
    assert raisons(rejets) == ["note hors de 1 à 5"] * 2


def test_avis_plusieurs_par_commande_garde_le_plus_recent():
    df = pd.DataFrame([avis(review_id=D, review_score=1,
                            review_answer_timestamp="2017-10-20 10:00:00"),
                       avis(review_score=5)])
    propre, rejets = n.nettoyer_avis(df)
    assert propre.review_score.tolist() == [1]
    assert raisons(rejets) == ["avis plus ancien pour la même commande"]


def test_avis_commentaire_vide_devient_na():
    propre, _ = n.nettoyer_avis(pd.DataFrame([avis(review_comment_message="   ")]))
    assert pd.isna(propre.review_comment_message[0])


# --------------------------------------------------------------------------- produits


def test_produit_sans_categorie_garde_avec_categorie_inconnue():
    propre, rejets = n.nettoyer_produits(pd.DataFrame([produit(product_category_name=None)]))
    assert rejets.empty and propre.product_category_name[0] == n.CATEGORIE_INCONNUE


def test_produit_poids_nul_efface():
    propre, rejets = n.nettoyer_produits(pd.DataFrame([produit(product_weight_g=0)]))
    assert rejets.empty and pd.isna(propre.product_weight_g[0])


def test_produit_densite_impossible_efface_les_mesures():
    # 30 kg dans 2 cm³
    propre, _ = n.nettoyer_produits(pd.DataFrame([produit(
        product_weight_g=30000, product_length_cm=1, product_height_cm=1, product_width_cm=2)]))
    assert propre[n.MESURES_PRODUITS].isna().all(axis=None)


def test_traductions_completees():
    df = pd.DataFrame({"product_category_name": ["perfumaria"],
                       "product_category_name_english": ["perfumery"]})
    propre, _ = n.nettoyer_traductions(df)
    assert set(n.TRADUCTIONS_MANQUANTES) <= set(propre.product_category_name)


# --------------------------------------------------------------------------- clients, vendeurs, geo


def test_client_ville_et_code_postal_normalises():
    propre, rejets = n.nettoyer_clients(pd.DataFrame([client(customer_zip_code_prefix=1037,
                                                             customer_city="São Paulo")]))
    assert rejets.empty
    assert propre.customer_zip_code_prefix[0] == "01037" and propre.customer_city[0] == "sao paulo"


def test_client_etat_inconnu_rejete():
    _, rejets = n.nettoyer_clients(pd.DataFrame([client(customer_state="XX")]))
    assert raisons(rejets) == ["État inconnu"]


def test_vendeur_ville_illisible_devient_na():
    df = pd.DataFrame([{"seller_id": D, "seller_zip_code_prefix": "04482",
                        "seller_city": "04482255", "seller_state": "SP"}])
    propre, rejets = n.nettoyer_vendeurs(df)
    assert rejets.empty and pd.isna(propre.seller_city[0])


def test_geo_point_hors_bresil_rejete():
    _, rejets = n.nettoyer_geolocalisation(pd.DataFrame([geo(geolocation_lat=48.85,
                                                             geolocation_lng=2.35)]))
    assert raisons(rejets) == ["point hors du Brésil"]


def test_geo_doublons_apres_normalisation_rejetes():
    df = pd.DataFrame([geo(), geo(geolocation_city="são paulo")])
    propre, rejets = n.nettoyer_geolocalisation(df)
    assert len(propre) == 1 and raisons(rejets) == ["point en double"]


def test_colonne_manquante_signalee():
    with pytest.raises(ValueError, match="colonnes manquantes"):
        n.nettoyer_commandes(pd.DataFrame([{"order_id": A}]))


# --------------------------------------------------------------------------- idempotence

CAS = [
    (n.nettoyer_commandes, [commande(), commande(order_id=B,
                                                 order_delivered_carrier_date="2017-10-01 08:00:00")]),
    (n.nettoyer_articles, [article(), article(order_item_id=2, freight_value=0)]),
    (n.nettoyer_paiements, [paiement(), paiement(payment_sequential=2, payment_installments=0)]),
    (n.nettoyer_avis, [avis(), avis(review_id=D, review_answer_timestamp="2017-10-20 10:00:00")]),
    (n.nettoyer_produits, [produit(), produit(product_id=D, product_category_name=None,
                                              product_weight_g=0)]),
    (n.nettoyer_clients, [client(customer_city="São Paulo / SP")]),
    (n.nettoyer_geolocalisation, [geo(), geo(geolocation_city="são paulo")]),
]


@pytest.mark.parametrize("fonction, lignes", CAS, ids=[f.__name__ for f, _ in CAS])
def test_nettoyer_deux_fois_ne_change_rien(fonction, lignes):
    propre, _ = fonction(pd.DataFrame(lignes))
    deux_fois, rejets = fonction(propre)
    assert rejets.empty
    assert deux_fois.attrs["corrections"] == {}
    pd.testing.assert_frame_equal(deux_fois, propre, check_like=False)
