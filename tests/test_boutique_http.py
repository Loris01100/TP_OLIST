"""Tests de bout en bout de la boutique, par HTTP (fonctionnels et sécurité).

La boutique doit tourner. Depuis le conteneur jupyter :
    docker compose exec jupyter pytest tests/test_boutique_http.py -v

Les comptes créés ont une adresse pytest.<hex>@exemple.com.br ; ils sont supprimés à la fin,
avec leurs fichiers de commande (pour qu'Airflow ne les charge pas comme de vraies commandes).
"""
import csv
import os
import re
import time
import uuid
from decimal import Decimal
from pathlib import Path

import pytest

requests = pytest.importorskip("requests")

RACINE = Path(__file__).resolve().parent.parent
URL = os.environ.get("BOUTIQUE_URL", "http://localhost:8000").rstrip("/")
ENTRANTES = RACINE / "donnees" / "entrantes"
MOT_DE_PASSE = "motdepasse-de-test"
COLONNES_CSV = [
    "order_id", "customer_id", "order_status", "order_purchase_timestamp", "order_approved_at",
    "order_delivered_carrier_date", "order_delivered_customer_date", "order_estimated_delivery_date",
    "customer_unique_id", "customer_zip_code_prefix", "customer_city", "customer_state",
    "order_item_id", "product_id", "seller_id", "shipping_limit_date", "price", "freight_value",
    "payment_sequential", "payment_type", "payment_installments", "payment_value",
]


def _env() -> dict:
    fichier = RACINE / ".env"
    valeurs = {}
    if fichier.exists():
        for ligne in fichier.read_text().splitlines():
            if "=" in ligne and not ligne.lstrip().startswith("#"):
                cle, valeur = ligne.split("=", 1)
                valeurs[cle.strip()] = valeur.strip()
    return {**valeurs, **os.environ}


ENV = _env()

try:
    requests.get(URL + "/catalogue", timeout=3)
except requests.RequestException:
    pytest.skip(f"boutique injoignable sur {URL}", allow_module_level=True)


# --------------------------------------------------------------------------- outils


def nouvel_email() -> str:
    return f"pytest.{uuid.uuid4().hex[:12]}@exemple.com.br"


def inscription(session, **champs):
    donnees = dict(nom="Ana Teste", email=nouvel_email(), mot_de_passe=MOT_DE_PASSE,
                   confirmation=MOT_DE_PASSE, code_postal="01310-100", ville="São Paulo", etat="SP")
    donnees.update(champs)
    return session.post(URL + "/inscription", data=donnees, allow_redirects=False), donnees


def produits_du_catalogue(n=3, **params):
    texte = requests.get(URL + "/catalogue", params=params).text
    return list(dict.fromkeys(re.findall(r"/produit/([0-9a-f]{32})", texte)))[:n]


def connexion_postgres(utilisateur=None, mot_de_passe=None):
    psycopg2 = pytest.importorskip("psycopg2")
    try:
        return psycopg2.connect(host=ENV.get("PGHOST", "localhost"), port=ENV.get("PGPORT", "5432"),
                                dbname="olist", user=utilisateur or ENV.get("PGUSER", "olist"),
                                password=mot_de_passe or ENV.get("PGPASSWORD", ENV.get("POSTGRES_PASSWORD")),
                                connect_timeout=3)
    except psycopg2.OperationalError as e:
        pytest.skip(f"PostgreSQL injoignable : {e}")


@pytest.fixture(scope="session", autouse=True)
def nettoyage_final():
    yield
    try:
        conn = connexion_postgres()
    except pytest.skip.Exception:
        return
    with conn, conn.cursor() as cur:
        cur.execute("""SELECT cb.fichier FROM commandes_boutique cb JOIN comptes c USING (id_compte)
                       WHERE c.email LIKE 'pytest.%%@exemple.com.br'""")
        for (fichier,) in cur.fetchall():
            (ENTRANTES / fichier).unlink(missing_ok=True)
        cur.execute("""DELETE FROM commandes_boutique WHERE id_compte IN
                       (SELECT id_compte FROM comptes WHERE email LIKE 'pytest.%%@exemple.com.br')""")
        cur.execute("DELETE FROM comptes WHERE email LIKE 'pytest.%%@exemple.com.br'")
    conn.close()


@pytest.fixture
def client():
    s = requests.Session()
    r, donnees = inscription(s)
    assert r.status_code == 303, r.text
    s.email = donnees["email"]
    return s


@pytest.fixture
def admin():
    if not ENV.get("BOUTIQUE_ADMIN_EMAIL"):
        pytest.skip("BOUTIQUE_ADMIN_EMAIL non renseigné")
    s = requests.Session()
    r = s.post(URL + "/admin/connexion", data={"email": ENV["BOUTIQUE_ADMIN_EMAIL"],
                                               "mot_de_passe": ENV["BOUTIQUE_ADMIN_MOT_DE_PASSE"]})
    assert r.status_code == 200 and "Dashboard" in r.text
    return s


def commander(session, paniers: dict, **paiement):
    for produit, quantite in paniers.items():
        session.post(URL + "/panier/ajouter", data={"id_produit": produit, "quantite": quantite})
    r = session.post(URL + "/commande", data={"type_paiement": "credit_card", "echeances": 3, **paiement})
    m = re.search(r"Commande ([0-9a-f]{8}) enregistrée", r.text)
    assert r.status_code == 200 and m, r.text[:500]
    fichiers = []
    for _ in range(40):  # le CSV arrive tout de suite, ou quelques secondes plus tard via ecrivain_csv
        fichiers = list(ENTRANTES.glob(f"commande_*_{m.group(1)}*.csv"))
        if fichiers:
            break
        time.sleep(0.25)
    assert len(fichiers) == 1
    return r, fichiers[0]


# --------------------------------------------------------------------------- catalogue


def test_catalogue_pagine():
    r = requests.get(URL + "/catalogue")
    assert r.status_code == 200 and "32 951 produits" in r.text and "Page 1 / 1373" in r.text
    assert "Page 1373 / 1373" in requests.get(URL + "/catalogue", params={"page": 1373}).text


def test_filtre_categorie_et_recherche():
    assert "Beleza saude" in requests.get(URL + "/catalogue", params={"categorie": "beleza_saude"}).text
    assert "Aucun produit" not in requests.get(URL + "/catalogue", params={"q": "Beleza Saúde"}).text
    assert requests.get(URL + "/catalogue", params={"categorie": "xxx"}).status_code == 404


def test_fiche_produit():
    produit = produits_du_catalogue(1)[0]
    r = requests.get(URL + f"/produit/{produit}")
    assert r.status_code == 200 and "Poids" in r.text and "Livraison" in r.text and "<svg" in r.text
    assert requests.get(URL + "/produit/abc").status_code == 422


# --------------------------------------------------------------------------- inscription


@pytest.mark.parametrize("champs, attendu", [
    ({"email": "pas-un-email"}, "adresse e-mail invalide"),
    ({"mot_de_passe": "court", "confirmation": "court"}, "au moins 10"),
    ({"confirmation": "autre-chose-123"}, "pas identiques"),
    ({"etat": "XX"}, "27 États"),
    ({"ville": "Atlantis"}, "inconnue au Brésil"),
    ({"ville": "Campinas", "etat": "RJ"}, "Elle existe dans : AC, SP"),
    ({"code_postal": "12"}, "CEP"),
])
def test_inscription_refusee(champs, attendu):
    r, _ = inscription(requests.Session(), **champs)
    assert r.status_code == 400 and attendu in r.text


def test_email_unique_sans_casse(client):
    r, _ = inscription(requests.Session(), email=client.email.upper())
    assert r.status_code == 400 and "existe déjà" in r.text


def test_mot_de_passe_hache(client):
    conn = connexion_postgres()
    with conn, conn.cursor() as cur:
        cur.execute("SELECT mot_de_passe FROM comptes WHERE email = %s", (client.email,))
        (h,) = cur.fetchone()
    assert h.startswith("$argon2id$") and MOT_DE_PASSE not in h


def test_cookie_de_session():
    r, _ = inscription(requests.Session())
    entete = r.headers["set-cookie"].lower()
    assert "boutique_session=" in entete and "httponly" in entete and "samesite=lax" in entete


# --------------------------------------------------------------------------- panier


def test_panier(client):
    produit = produits_du_catalogue(1)[0]
    r = client.post(URL + "/panier/ajouter", data={"id_produit": produit, "quantite": 2})
    assert "Produit ajouté" in r.text and "Panier (2)" in r.text
    assert "Panier (5)" in client.post(URL + "/panier/modifier", data={"id_produit": produit, "quantite": 5}).text
    assert "panier est vide" in client.post(URL + "/panier/retirer", data={"id_produit": produit}).text


def test_panier_refuse_les_valeurs_aberrantes(client):
    produit = produits_du_catalogue(1)[0]
    assert client.post(URL + "/panier/ajouter", data={"id_produit": "0" * 32, "quantite": 1}).status_code == 404
    for q in (-1, 1000, "abc"):
        assert client.post(URL + "/panier/ajouter", data={"id_produit": produit, "quantite": q}).status_code == 422


def test_panier_reserve_aux_clients():
    r = requests.get(URL + "/panier", allow_redirects=False)
    assert r.status_code == 303 and r.headers["location"].startswith("/connexion")


# --------------------------------------------------------------------------- commande et fichier CSV


def test_commande_ecrit_un_fichier_csv(client):
    produits = produits_du_catalogue(2)
    r, fichier = commander(client, {produits[0]: 2, produits[1]: 1}, echeances=4)
    assert re.fullmatch(r"commande_\d{8}T\d{6}Z_[0-9a-f]{32}\.csv", fichier.name)
    assert not list(ENTRANTES.glob(".*.tmp")), "fichier temporaire oublié"
    with open(fichier, newline="") as f:
        lecteur = csv.DictReader(f)
        assert lecteur.fieldnames == COLONNES_CSV
        lignes = list(lecteur)
    assert len(lignes) == 3                                   # une ligne par unité, comme Olist
    assert [l["order_item_id"] for l in lignes] == ["1", "2", "3"]
    assert len({l["order_id"] for l in lignes}) == 1 and fichier.name.endswith(lignes[0]["order_id"] + ".csv")
    total = sum(Decimal(l["price"]) + Decimal(l["freight_value"]) for l in lignes)
    assert all(Decimal(l["payment_value"]) == total for l in lignes)
    assert lignes[0]["payment_installments"] == "4" and lignes[0]["customer_city"] == "sao paulo"
    assert "Panier (0)" in r.text and "en cours de traitement" in r.text


def test_fichier_accepte_par_le_nettoyage(client):
    nettoyage = pytest.importorskip("nettoyage")
    pd = pytest.importorskip("pandas")
    _, fichier = commander(client, {produits_du_catalogue(1)[0]: 2}, type_paiement="boleto")
    d = pd.read_csv(fichier, dtype=str, keep_default_na=False)
    resultats = [
        nettoyage.nettoyer_commandes(d[nettoyage.COLONNES_COMMANDES].drop_duplicates()),
        nettoyage.nettoyer_articles(d[nettoyage.COLONNES_ARTICLES]),
        nettoyage.nettoyer_paiements(d[nettoyage.COLONNES_PAIEMENTS].drop_duplicates()),
        nettoyage.nettoyer_clients(d[["customer_id", "customer_unique_id", "customer_zip_code_prefix",
                                      "customer_city", "customer_state"]].drop_duplicates()),
    ]
    assert all(len(rejets) == 0 for _, rejets in resultats)
    assert d.payment_installments.iloc[0] == "1"  # boleto : une seule échéance, même si on en demande plus


def test_prix_envoye_par_le_navigateur_ignore(client):
    produit = produits_du_catalogue(1)[0]
    client.post(URL + "/panier/ajouter", data={"id_produit": produit, "quantite": 1, "prix": "0.01"})
    _, fichier = commander(client, {}, payment_value="0.01", price="0.01")
    conn = connexion_postgres()
    with conn, conn.cursor() as cur:
        cur.execute("SELECT prix + frais_port FROM produits WHERE id_produit = %s", (produit,))
        (attendu,) = cur.fetchone()
    with open(fichier, newline="") as f:
        assert Decimal(next(csv.DictReader(f))["payment_value"]) == attendu


def test_commande_panier_vide_refusee(client):
    r = client.post(URL + "/commande", data={"type_paiement": "voucher"})
    assert "panier est vide" in r.text


def test_historique_ne_montre_que_ses_commandes(client):
    _, fichier = commander(client, {produits_du_catalogue(1)[0]: 1})
    id_commande = fichier.stem.split("_")[-1]
    autre = requests.Session()
    inscription(autre)
    assert id_commande[:8] not in autre.get(URL + "/mes-commandes").text
    assert id_commande[:8] in client.get(URL + "/mes-commandes").text


# --------------------------------------------------------------------------- administration


def test_admin_dashboard_et_clients(admin, client):
    r = admin.get(URL + "/admin")
    assert "Les 20 dernières commandes" in r.text and "Données mises à jour" in r.text
    assert len(re.findall(r"<code>[0-9a-f]{8}</code>", r.text)) == 20
    assert client.email in admin.get(URL + "/admin/clients").text


def test_admin_reserve_aux_administrateurs(client):
    r = requests.get(URL + "/admin", allow_redirects=False)
    assert r.status_code == 303 and r.headers["location"].startswith("/admin/connexion")
    assert client.get(URL + "/admin").status_code == 403
    assert client.get(URL + "/admin/clients").status_code == 403


def test_roles_separes(admin, client):
    r = requests.post(URL + "/connexion", data={"email": ENV["BOUTIQUE_ADMIN_EMAIL"],
                                                "mot_de_passe": ENV["BOUTIQUE_ADMIN_MOT_DE_PASSE"]})
    assert r.status_code == 401  # un admin ne se connecte pas par la page client
    r = requests.post(URL + "/admin/connexion", data={"email": client.email, "mot_de_passe": MOT_DE_PASSE})
    assert r.status_code == 401
    assert admin.get(URL + "/panier").status_code == 403


# --------------------------------------------------------------------------- sécurité


@pytest.mark.parametrize("email", ["' OR '1'='1' --", "admin@boutique-olist.fr' --", "x\" OR 1=1 #"])
def test_injection_sql_connexion(email):
    r = requests.post(URL + "/connexion", data={"email": email, "mot_de_passe": "' OR '1'='1"})
    assert r.status_code == 401


def test_injection_sql_recherche():
    r = requests.get(URL + "/catalogue", params={"q": "%' OR 1=1 --"})
    assert r.status_code == 200 and "Aucun produit" in r.text
    r = requests.get(URL + "/catalogue", params={"q": "%"})  # joker LIKE échappé : pris tel quel
    assert "Aucun produit" in r.text


def test_xss_echappe(admin):
    s = requests.Session()
    r, donnees = inscription(s, nom="<script>alert(1)</script>")
    assert r.status_code == 303
    page = s.get(URL + "/catalogue").text
    assert "<script>alert(1)</script>" not in page and "&lt;script&gt;" in page
    assert "<script>alert(1)</script>" not in admin.get(URL + "/admin/clients").text


def test_cookie_falsifie_ignore(client):
    vrai = client.cookies.get("boutique_session")
    faux = requests.Session()
    faux.cookies.set("boutique_session", vrai[:-4] + "AAAA")
    assert faux.get(URL + "/panier", allow_redirects=False).status_code == 303
    # Un cookie forgé avec un rôle admin mais sans la clé secrète ne passe pas
    import base64, json
    forge = base64.b64encode(json.dumps({"id_compte": 1, "role": "admin"}).encode()).decode()
    faux.cookies.set("boutique_session", forge + ".x.y")
    assert faux.get(URL + "/admin", allow_redirects=False).status_code == 303


def test_redirection_externe_refusee(client):
    s = requests.Session()
    r = s.post(URL + "/connexion", data={"email": client.email, "mot_de_passe": MOT_DE_PASSE,
                                         "suivant": "//site-pirate.example"}, allow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/catalogue"


def test_csrf_origine_etrangere_refusee(client):
    produit = produits_du_catalogue(1)[0]
    r = client.post(URL + "/panier/ajouter", data={"id_produit": produit, "quantite": 1},
                    headers={"Origin": "https://site-pirate.example"})
    assert r.status_code == 403


def test_limitation_des_tentatives(client):
    s = requests.Session()
    for _ in range(5):
        assert s.post(URL + "/connexion", data={"email": client.email, "mot_de_passe": "faux-mot-de-passe"}).status_code == 401
    r = s.post(URL + "/connexion", data={"email": client.email, "mot_de_passe": MOT_DE_PASSE})
    assert r.status_code == 429  # même le bon mot de passe est refusé pendant 15 minutes


def test_en_tetes_de_securite():
    h = requests.get(URL + "/catalogue").headers
    assert "frame-ancestors 'none'" in h["content-security-policy"]
    assert h["x-content-type-options"] == "nosniff" and h["x-frame-options"] == "DENY"


def test_documentation_api_desactivee():
    for chemin in ("/docs", "/redoc", "/openapi.json"):
        assert requests.get(URL + chemin).status_code == 404


def test_role_postgres_boutique_a_droits_minimaux():
    psycopg2 = pytest.importorskip("psycopg2")
    if not ENV.get("BOUTIQUE_DB_PASSWORD"):
        pytest.skip("BOUTIQUE_DB_PASSWORD non renseigné")
    conn = connexion_postgres("boutique", ENV["BOUTIQUE_DB_PASSWORD"])
    for requete in ("DELETE FROM produits", "UPDATE comptes SET role = 'admin'",
                    "DELETE FROM comptes", "INSERT INTO commandes SELECT * FROM commandes LIMIT 0",
                    "CREATE TABLE pirate (x int)", "DROP TABLE fait_ventes"):
        with pytest.raises(psycopg2.Error):
            with conn.cursor() as cur:
                cur.execute(requete)
        conn.rollback()
    conn.close()
