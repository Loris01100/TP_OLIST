"""Réglages lus dans l'environnement (jamais de secret dans le code)."""
import os
from pathlib import Path

SECRET_KEY = os.environ.get("BOUTIQUE_SECRET_KEY", "")
if len(SECRET_KEY) < 32:
    raise RuntimeError(
        "BOUTIQUE_SECRET_KEY absente ou trop courte (32 caractères minimum). "
        "Générez-en une : python -c 'import secrets; print(secrets.token_urlsafe(48))'"
    )

# Compte administrateur créé au démarrage s'il n'existe pas encore (facultatif)
ADMIN_EMAIL = os.environ.get("BOUTIQUE_ADMIN_EMAIL", "").strip().lower()
ADMIN_MOT_DE_PASSE = os.environ.get("BOUTIQUE_ADMIN_MOT_DE_PASSE", "")

# Cookie "Secure" seulement derrière HTTPS
HTTPS = os.environ.get("BOUTIQUE_HTTPS", "false").lower() == "true"

# La connexion PostgreSQL se règle par les variables standard PGHOST, PGUSER, PGPASSWORD...
POOL_MIN = int(os.environ.get("BOUTIQUE_POOL_MIN", "2"))
POOL_MAX = int(os.environ.get("BOUTIQUE_POOL_MAX", "10"))

# Dossier partagé avec Airflow : la boutique écrit dans entrantes/, Airflow déplace vers traitees/ ou rejetees/
# Vide : la boutique écrit encore le CSV elle-même (tests, lancement sans Kafka).
KAFKA_BOOTSTRAP = os.environ.get("KAFKA_BOOTSTRAP_SERVERS", "")

DOSSIER_DONNEES = Path(os.environ.get("BOUTIQUE_DOSSIER_DONNEES", "/opt/olist/donnees"))
DOSSIER_ENTRANTES = DOSSIER_DONNEES / "entrantes"
DOSSIER_REJETEES = DOSSIER_DONNEES / "rejetees"

LONGUEUR_MIN_MOT_DE_PASSE = 10
PRODUITS_PAR_PAGE = 24
CLIENTS_PAR_PAGE = 50
# Le panier vit dans le cookie de session (4 Ko max) : on borne sa taille.
PANIER_LIGNES_MAX = 40
QUANTITE_MAX = 99
COMMANDES_PAR_PAGE = 20
ECHEANCES_MAX = 10

# Limitation des tentatives de connexion ratées (fenêtre glissante, en mémoire)
FENETRE_ECHECS_S = 15 * 60
ECHECS_MAX_PAR_EMAIL = 5
ECHECS_MAX_PAR_IP = 100
