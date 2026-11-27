"""Espace administrateur.

`public` : la page de connexion dédiée (accessible sans être connecté).
`router` : tout le reste, protégé une fois pour toutes par admin_requis.
"""
import math

from fastapi import APIRouter, Depends, Form, Query, Request
from fastapi.responses import RedirectResponse

from .. import config
from ..db import connexion_db
from ..gabarits import templates
from ..securite import admin_requis, ouvrir_session, suivant_sur
from .comptes import authentifier, page_connexion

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
    compte = authentifier(conn, email, mot_de_passe, "admin")
    if compte is None:
        return page_connexion(request, admin=True, email=email, suivant=suivant,
                              erreur="E-mail ou mot de passe incorrect.", status_code=401)
    ouvrir_session(request, compte)
    return RedirectResponse(suivant_sur(suivant, "/admin"), status_code=303)


@router.post("/deconnexion")
def deconnexion_admin(request: Request):
    request.session.clear()
    return RedirectResponse("/admin/connexion", status_code=303)


@router.get("")
def dashboard(request: Request, admin=Depends(admin_requis), conn=Depends(connexion_db)):
    # Tableau de bord provisoire : les indicateurs du modèle en étoile arrivent à l'étape 4.
    chiffres = conn.execute(
        """SELECT (SELECT count(*) FROM comptes WHERE role = 'client') AS comptes_clients,
                  (SELECT count(*) FROM produits) AS produits,
                  (SELECT count(*) FROM commandes) AS commandes"""
    ).fetchone()
    return templates.TemplateResponse(request, "admin/dashboard.html", {"admin": admin, "chiffres": chiffres})


@router.get("/clients")
def clients(request: Request, page: int = Query(1, ge=1, le=100_000), conn=Depends(connexion_db)):
    total = conn.execute("SELECT count(*) AS n FROM comptes WHERE role = 'client'").fetchone()["n"]
    # Le segment viendra de segments_clients (DAG olist_indicateurs_segments) : colonne vide d'ici là.
    lignes = conn.execute(
        """SELECT id_compte, nom, email, ville, etat, date_inscription, NULL AS segment
           FROM comptes WHERE role = 'client'
           ORDER BY date_inscription DESC, id_compte DESC
           LIMIT %s OFFSET %s""",
        (config.CLIENTS_PAR_PAGE, (page - 1) * config.CLIENTS_PAR_PAGE),
    ).fetchall()
    return templates.TemplateResponse(request, "admin/clients.html", {
        "clients": lignes, "page": page, "total": total,
        "nb_pages": max(1, math.ceil(total / config.CLIENTS_PAR_PAGE)),
    })
