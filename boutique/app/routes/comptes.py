"""Inscription, connexion et déconnexion des clients."""
import uuid

import psycopg
from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import RedirectResponse
from pydantic import ValidationError

from .. import limiteur
from ..db import connexion_db
from ..gabarits import flash, templates
from ..modeles import ETATS, Connexion, Inscription, erreurs_en_francais
from ..securite import hacher, ouvrir_session, suivant_sur, verifier

router = APIRouter()

CHAMPS_INSCRIPTION = ("nom", "email", "mot_de_passe", "confirmation", "code_postal", "ville", "etat")


def _page_inscription(request, valeurs=None, erreurs=None, status_code=200):
    valeurs = {k: v for k, v in (valeurs or {}).items() if k not in ("mot_de_passe", "confirmation")}
    return templates.TemplateResponse(
        request, "inscription.html",
        {"valeurs": valeurs, "erreurs": erreurs or {}, "etats": ETATS},
        status_code=status_code,
    )


@router.get("/inscription")
def formulaire_inscription(request: Request):
    return _page_inscription(request)


@router.post("/inscription")
def inscription(
    request: Request,
    nom: str = Form(""),
    email: str = Form(""),
    mot_de_passe: str = Form(""),
    confirmation: str = Form(""),
    code_postal: str = Form(""),
    ville: str = Form(""),
    etat: str = Form(""),
    conn=Depends(connexion_db),
):
    saisie = dict(nom=nom, email=email, mot_de_passe=mot_de_passe, confirmation=confirmation,
                  code_postal=code_postal, ville=ville, etat=etat)
    try:
        donnees = Inscription(**saisie)
    except ValidationError as exc:
        return _page_inscription(request, saisie, erreurs_en_francais(exc), 400)

    # Ville reconnue : elle doit exister dans cet État dans la table villes (issue de geolocation)
    existe = conn.execute(
        "SELECT 1 FROM villes WHERE ville = %s AND etat = %s", (donnees.ville, donnees.etat)
    ).fetchone()
    if not existe:
        autres = [r["etat"] for r in conn.execute(
            "SELECT etat FROM villes WHERE ville = %s ORDER BY etat", (donnees.ville,)
        )]
        if autres:
            message = (f"« {donnees.ville} » n'est pas une ville connue de l'État {donnees.etat}. "
                       f"Elle existe dans : {', '.join(autres)}.")
        else:
            message = f"Ville « {donnees.ville} » inconnue au Brésil : vérifiez l'orthographe."
        return _page_inscription(request, saisie, {"ville": message}, 400)

    erreur_email = {"email": "un compte existe déjà avec cette adresse"}
    if conn.execute("SELECT 1 FROM comptes WHERE lower(email) = %s", (donnees.email,)).fetchone():
        return _page_inscription(request, saisie, erreur_email, 400)

    try:
        with conn.transaction():  # point de sauvegarde : un échec n'empoisonne pas la connexion
            compte = conn.execute(
                """INSERT INTO comptes (email, mot_de_passe, role, nom, id_personne, code_postal, ville, etat)
                   VALUES (%s, %s, 'client', %s, %s, %s, %s, %s)
                   RETURNING id_compte, email, nom, role""",
                (donnees.email, hacher(donnees.mot_de_passe), donnees.nom, uuid.uuid4().hex,
                 donnees.code_postal, donnees.ville, donnees.etat),
            ).fetchone()
    except psycopg.errors.UniqueViolation:  # deux inscriptions simultanées avec le même e-mail
        return _page_inscription(request, saisie, erreur_email, 400)

    ouvrir_session(request, compte)
    flash(request, f"Bienvenue {compte['nom']} ! Votre compte est créé.", "succes")
    return RedirectResponse("/catalogue", status_code=303)


def page_connexion(request, *, admin: bool, email="", erreur=None, suivant="", status_code=200):
    return templates.TemplateResponse(
        request, "connexion.html",
        {"admin": admin, "email": email, "erreur": erreur, "suivant": suivant},
        status_code=status_code,
    )


class EchecConnexion(Exception):
    def __init__(self, message: str, status_code: int):
        self.message, self.status_code = message, status_code


def authentifier(request: Request, conn, email: str, mot_de_passe: str, role: str) -> dict:
    """Renvoie le compte si l'e-mail, le mot de passe et le rôle conviennent.

    Lève EchecConnexion sinon, avec un message qui ne dit pas si l'e-mail existe.
    Après trop d'échecs pour un même e-mail (ou une même adresse IP), on refuse pendant
    un quart d'heure, même avec le bon mot de passe.
    """
    cle_email = email.strip().lower()
    cle_ip = request.client.host if request.client else "?"
    if limiteur.par_email.bloque(cle_email) or limiteur.par_ip.bloque(cle_ip):
        raise EchecConnexion("Trop de tentatives ratées : réessayez dans 15 minutes.", 429)
    compte = None
    try:
        donnees = Connexion(email=email, mot_de_passe=mot_de_passe)
    except ValidationError:
        donnees = None
    if donnees is not None:
        compte = conn.execute(
            "SELECT id_compte, email, nom, role, mot_de_passe FROM comptes WHERE lower(email) = %s",
            (donnees.email,),
        ).fetchone()
        ok = verifier(donnees.mot_de_passe, compte["mot_de_passe"] if compte else None)
        if not ok or compte["role"] != role:
            compte = None
    if compte is None:
        limiteur.par_email.echec(cle_email)
        limiteur.par_ip.echec(cle_ip)
        raise EchecConnexion("E-mail ou mot de passe incorrect.", 401)
    limiteur.par_email.oublier(cle_email)
    return compte


@router.get("/connexion")
def formulaire_connexion(request: Request, suivant: str = ""):
    return page_connexion(request, admin=False, suivant=suivant)


@router.post("/connexion")
def connexion(
    request: Request,
    email: str = Form(""),
    mot_de_passe: str = Form(""),
    suivant: str = Form(""),
    conn=Depends(connexion_db),
):
    try:
        compte = authentifier(request, conn, email, mot_de_passe, "client")
    except EchecConnexion as e:
        return page_connexion(request, admin=False, email=email, suivant=suivant,
                              erreur=e.message, status_code=e.status_code)
    ouvrir_session(request, compte)
    return RedirectResponse(suivant_sur(suivant, "/catalogue"), status_code=303)


@router.post("/deconnexion")
def deconnexion(request: Request):
    request.session.clear()  # le panier non commandé part avec la session
    return RedirectResponse("/catalogue", status_code=303)
