"""Panier, gardé dans la session tant que la commande n'est pas passée."""
from decimal import Decimal
from typing import Annotated

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import RedirectResponse

from .. import config
from ..db import connexion_db
from ..gabarits import flash, templates
from ..modeles import ID_OLIST, LignePanier
from ..securite import client_connecte

# Toutes les routes du panier exigent un client connecté
router = APIRouter(prefix="/panier", dependencies=[Depends(client_connecte)])


def _panier(request: Request) -> dict[str, int]:
    """Copie du panier {id_produit: quantité} stocké dans le cookie de session signé."""
    return dict(request.session.get("panier", {}))


def _enregistrer(request: Request, panier: dict[str, int]) -> None:
    # Toujours réaffecter : Starlette ne voit pas une modification faite à l'intérieur du dict
    request.session["panier"] = panier


def _verifier_produit(conn, id_produit: str) -> None:
    if not conn.execute("SELECT 1 FROM produits WHERE id_produit = %s", (id_produit,)).fetchone():
        raise HTTPException(404, "Ce produit n'existe pas.")


@router.get("")
def voir_panier(request: Request, conn=Depends(connexion_db)):
    panier = _panier(request)
    lignes, total_articles, total_port = [], Decimal(0), Decimal(0)
    if panier:
        produits = conn.execute(
            "SELECT id_produit, categorie, prix, frais_port FROM produits WHERE id_produit = ANY(%s)",
            (list(panier),),
        ).fetchall()
        trouves = {p["id_produit"]: p for p in produits}
        for id_produit in list(panier):
            if id_produit not in trouves:  # produit retiré du catalogue entre-temps
                del panier[id_produit]
                continue
            p, qte = trouves[id_produit], panier[id_produit]
            lignes.append({**p, "quantite": qte, "sous_total": (p["prix"] + p["frais_port"]) * qte})
            total_articles += p["prix"] * qte
            total_port += p["frais_port"] * qte
        _enregistrer(request, panier)
    return templates.TemplateResponse(request, "panier.html", {
        "lignes": lignes,
        "total_articles": total_articles,
        "total_port": total_port,
        "total": total_articles + total_port,
    })


@router.post("/ajouter")
def ajouter(request: Request, ligne: Annotated[LignePanier, Form()], conn=Depends(connexion_db)):
    if ligne.quantite < 1:
        raise HTTPException(400, "La quantité doit être au moins 1.")
    _verifier_produit(conn, ligne.id_produit)
    panier = _panier(request)
    if ligne.id_produit not in panier and len(panier) >= config.PANIER_LIGNES_MAX:
        flash(request, f"Le panier est limité à {config.PANIER_LIGNES_MAX} produits différents.", "erreur")
        return RedirectResponse("/panier", status_code=303)
    nouvelle = panier.get(ligne.id_produit, 0) + ligne.quantite
    if nouvelle > config.QUANTITE_MAX:
        flash(request, f"Quantité limitée à {config.QUANTITE_MAX} par produit.", "erreur")
    panier[ligne.id_produit] = min(nouvelle, config.QUANTITE_MAX)
    _enregistrer(request, panier)
    flash(request, "Produit ajouté au panier.", "succes")
    return RedirectResponse("/panier", status_code=303)


@router.post("/modifier")
def modifier(request: Request, ligne: Annotated[LignePanier, Form()]):
    panier = _panier(request)
    if ligne.id_produit not in panier:
        raise HTTPException(404, "Ce produit n'est pas dans votre panier.")
    if ligne.quantite == 0:
        del panier[ligne.id_produit]
    else:
        panier[ligne.id_produit] = ligne.quantite
    _enregistrer(request, panier)
    return RedirectResponse("/panier", status_code=303)


@router.post("/retirer")
def retirer(request: Request, id_produit: Annotated[str, Form(pattern=ID_OLIST)]):
    panier = _panier(request)
    panier.pop(id_produit, None)
    _enregistrer(request, panier)
    return RedirectResponse("/panier", status_code=303)
