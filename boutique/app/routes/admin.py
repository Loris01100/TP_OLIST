"""Espace administrateur.

`public` : la page de connexion dédiée (accessible sans être connecté).
`router` : tout le reste, protégé une fois pour toutes par admin_requis.
"""
import json
import math
import time
import urllib.request

from fastapi import APIRouter, Depends, Form, Query, Request
from fastapi.responses import RedirectResponse, StreamingResponse

from .. import config
from ..db import connexion_db
from ..gabarits import templates
from ..securite import admin_requis, ouvrir_session, suivant_sur
from .comptes import EchecConnexion, authentifier, page_connexion

public = APIRouter(prefix="/admin")
router = APIRouter(prefix="/admin", dependencies=[Depends(admin_requis)])


@public.get("/connexion")
def formulaire_connexion_admin(request: Request, suivant: str = ""):
    return page_connexion(request, admin=True, suivant=suivant)


@public.post("/connexion")
def connexion_admin(
    request: Request,
    email: str = Form(""),
    mot_de_passe: str = Form(""),
    suivant: str = Form(""),
    conn=Depends(connexion_db),
):
    try:
        compte = authentifier(request, conn, email, mot_de_passe, "admin")
    except EchecConnexion as e:
        return page_connexion(request, admin=True, email=email, suivant=suivant,
                              erreur=e.message, status_code=e.status_code)
    ouvrir_session(request, compte)
    return RedirectResponse(suivant_sur(suivant, "/admin"), status_code=303)


@router.post("/deconnexion")
def deconnexion_admin(request: Request):
    request.session.clear()
    return RedirectResponse("/admin/connexion", status_code=303)


# Indicateurs calculés sur le modèle en étoile (fait_ventes et ses dimensions),
# jamais sur les tables de la boutique. Une ligne de fait = un article ; montant = prix + port.
SQL_MAJ = """
    SELECT (SELECT max(date_maj) FROM mise_a_jour_donnees) AS date_maj,
           (SELECT max(d.date_jour) FROM fait_ventes f JOIN dim_date d ON d.cle_date = f.cle_date) AS dernier_jour
"""
SQL_DERNIERES = """
    WITH dernieres AS (            -- index sur commandes.date_achat : on ne trie pas 100 000 lignes
        SELECT c.id_commande, c.date_achat
        FROM commandes c
        WHERE EXISTS (SELECT 1 FROM fait_ventes f WHERE f.id_commande = c.id_commande)
        ORDER BY c.date_achat DESC, c.id_commande
        LIMIT 20
    )
    SELECT d.id_commande, d.date_achat AT TIME ZONE 'America/Sao_Paulo' AS date_locale,
           min(f.statut) AS statut, min(dc.ville) AS ville, min(dc.etat) AS etat,
           min(dp.type_principal) AS paiement, count(*) AS nb_articles, sum(f.montant) AS montant
    FROM dernieres d
    JOIN fait_ventes f ON f.id_commande = d.id_commande
    JOIN dim_client dc ON dc.cle_client = f.cle_client
    JOIN dim_paiement dp ON dp.cle_paiement = f.cle_paiement
    GROUP BY d.id_commande, d.date_achat
    ORDER BY d.date_achat DESC, d.id_commande
"""
SQL_CHIFFRES = """
    SELECT count(DISTINCT id_commande) AS commandes, sum(montant) AS ca,
           sum(montant) / nullif(count(DISTINCT id_commande), 0) AS panier_moyen,
           avg(en_retard::int) FILTER (WHERE en_retard IS NOT NULL) AS part_retard
    FROM fait_ventes
"""
SQL_CA_MOIS = """
    SELECT d.annee_mois, sum(f.montant) AS ca, count(DISTINCT f.id_commande) AS commandes
    FROM fait_ventes f JOIN dim_date d ON d.cle_date = f.cle_date
    GROUP BY d.annee_mois ORDER BY d.annee_mois DESC LIMIT 12
"""
SQL_CA_ETAT = """
    SELECT dc.etat, sum(f.montant) AS ca
    FROM fait_ventes f JOIN dim_client dc ON dc.cle_client = f.cle_client
    GROUP BY dc.etat ORDER BY ca DESC LIMIT 10
"""


@router.get("")
def dashboard(request: Request, admin=Depends(admin_requis), conn=Depends(connexion_db)):
    debut = time.perf_counter()
    maj = conn.execute(SQL_MAJ).fetchone()
    dernieres = conn.execute(SQL_DERNIERES).fetchall()
    chiffres = conn.execute(SQL_CHIFFRES).fetchone()
    ca_mois = list(reversed(conn.execute(SQL_CA_MOIS).fetchall()))
    ca_etat = conn.execute(SQL_CA_ETAT).fetchall()
    duree_ms = (time.perf_counter() - debut) * 1000
    return templates.TemplateResponse(request, "admin/dashboard.html", {
        "admin": admin, "maj": maj, "dernieres": dernieres, "chiffres": chiffres,
        "ca_mois": ca_mois, "ca_mois_max": max((m["ca"] for m in ca_mois), default=1),
        "ca_etat": ca_etat, "ca_etat_max": max((e["ca"] for e in ca_etat), default=1),
        "duree_ms": duree_ms,
        "sante": sante_plateforme(),
    })


def sante_plateforme() -> dict:
    """Fichiers encore en attente, job Flink, lag du groupe qui écrit les CSV."""
    en_attente = len(list(config.DOSSIER_ENTRANTES.glob("commande_*.csv"))) if config.DOSSIER_ENTRANTES.exists() else 0
    flink = "inconnu"
    try:
        with urllib.request.urlopen("http://jobmanager:8081/jobs/overview", timeout=2) as rep:
            jobs = json.load(rep).get("jobs", [])
        flink = f"{sum(1 for j in jobs if j.get('state') == 'RUNNING')} job(s) en cours"
    except OSError:
        flink = "injoignable"
    return {"fichiers": en_attente, "flink": flink}


@router.get("/flux")
def flux_direct(request: Request):
    """Server-Sent Events : le navigateur reçoit les commandes enrichies sans recharger."""
    from ..direct import suivre

    return StreamingResponse(suivre(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@router.get("/clients")
def clients(request: Request, page: int = Query(1, ge=1, le=100_000), conn=Depends(connexion_db)):
    total = conn.execute("SELECT count(*) AS n FROM comptes WHERE role = 'client'").fetchone()["n"]
    # Segment écrit par le DAG olist_indicateurs_segments ; vide tant que la 1re commande n'est pas chargée.
    lignes = conn.execute(
        """SELECT c.id_compte, c.nom, c.email, c.ville, c.etat, c.date_inscription, s.nom_segment AS segment
           FROM comptes c LEFT JOIN segments_clients s ON s.id_personne = c.id_personne
           WHERE c.role = 'client'
           ORDER BY c.date_inscription DESC, c.id_compte DESC
           LIMIT %s OFFSET %s""",
        (config.CLIENTS_PAR_PAGE, (page - 1) * config.CLIENTS_PAR_PAGE),
    ).fetchall()
    return templates.TemplateResponse(request, "admin/clients.html", {
        "clients": lignes, "page": page, "total": total,
        "nb_pages": max(1, math.ceil(total / config.CLIENTS_PAR_PAGE)),
    })
