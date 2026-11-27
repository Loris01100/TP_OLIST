"""Catalogue : liste paginée par catégorie, recherche simple, fiche produit."""
import math
import unicodedata

from fastapi import APIRouter, Depends, HTTPException, Path, Query, Request
from fastapi.responses import RedirectResponse

from .. import config
from ..db import connexion_db
from ..gabarits import templates
from ..modeles import ID_OLIST

router = APIRouter()

# Fragments SQL constants : les valeurs saisies passent toujours en paramètres.
# Les produits Olist n'ont pas de nom : on cherche dans la catégorie (portugais ou anglais)
# et dans la référence du produit.
_FROM_FILTRE = """
    FROM produits p
    JOIN categories c ON c.categorie = p.categorie
    WHERE (%(categorie)s::text IS NULL OR p.categorie = %(categorie)s)
      AND (%(motif)s::text IS NULL
           OR replace(p.categorie, '_', ' ') ILIKE %(motif)s
           OR replace(c.categorie_en, '_', ' ') ILIKE %(motif)s
           OR p.id_produit LIKE %(motif)s)
"""


def _motif_recherche(q: str | None) -> str | None:
    if not q or not q.strip():
        return None
    terme = unicodedata.normalize("NFKD", q).encode("ascii", "ignore").decode("ascii")
    terme = " ".join(terme.lower().replace("_", " ").split())
    # % et _ sont des jokers de LIKE : on les échappe pour qu'ils soient pris tels quels
    terme = terme.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{terme}%"


@router.get("/")
def accueil():
    return RedirectResponse("/catalogue", status_code=303)


@router.get("/catalogue")
def catalogue(
    request: Request,
    categorie: str | None = Query(None, max_length=60),
    q: str | None = Query(None, max_length=100),
    page: int = Query(1, ge=1, le=100_000),
    conn=Depends(connexion_db),
):
    categorie = categorie or None
    if categorie and categorie not in request.app.state.noms_categories:
        raise HTTPException(404, "Catégorie inconnue.")

    params = {
        "categorie": categorie,
        "motif": _motif_recherche(q),
        "limite": config.PRODUITS_PAR_PAGE,
        "decalage": (page - 1) * config.PRODUITS_PAR_PAGE,
    }
    total = conn.execute("SELECT count(*) AS n" + _FROM_FILTRE, params).fetchone()["n"]
    produits = conn.execute(
        "SELECT p.id_produit, p.categorie, p.prix, p.poids_g"
        + _FROM_FILTRE
        + " ORDER BY p.id_produit LIMIT %(limite)s OFFSET %(decalage)s",
        params,
    ).fetchall()

    return templates.TemplateResponse(request, "catalogue.html", {
        "produits": produits,
        "categories": request.app.state.categories,
        "categorie": categorie,
        "q": q or "",
        "page": page,
        "nb_pages": max(1, math.ceil(total / config.PRODUITS_PAR_PAGE)),
        "total": total,
    })


@router.get("/produit/{id_produit}")
def fiche_produit(
    request: Request,
    id_produit: str = Path(pattern=ID_OLIST),
    conn=Depends(connexion_db),
):
    produit = conn.execute(
        """SELECT p.*, c.categorie_en
           FROM produits p JOIN categories c ON c.categorie = p.categorie
           WHERE p.id_produit = %s""",
        (id_produit,),
    ).fetchone()
    if produit is None:
        raise HTTPException(404, "Ce produit n'existe pas.")
    return templates.TemplateResponse(request, "produit.html", {"produit": produit})
