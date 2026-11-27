"""Mots de passe, session et contrôle des droits (dépendances FastAPI)."""
from fastapi import Depends, HTTPException, Request
from pwdlib import PasswordHash

from .db import connexion_db

_hacheur = PasswordHash.recommended()  # Argon2id
# Sert à vérifier « pour rien » quand l'e-mail n'existe pas : même temps de réponse,
# donc on ne peut pas deviner quels e-mails ont un compte.
_HASH_FACTICE = _hacheur.hash("mot-de-passe-factice-pour-temps-constant")


def hacher(mot_de_passe: str) -> str:
    return _hacheur.hash(mot_de_passe)


def verifier(mot_de_passe: str, hash_enregistre: str | None) -> bool:
    if hash_enregistre is None:
        _hacheur.verify(mot_de_passe, _HASH_FACTICE)
        return False
    return _hacheur.verify(mot_de_passe, hash_enregistre)


def ouvrir_session(request: Request, compte: dict) -> None:
    """Repart d'une session vide à chaque connexion (pas de reprise d'un ancien état)."""
    request.session.clear()
    request.session.update({
        "id_compte": compte["id_compte"],
        "role": compte["role"],
        "nom": compte["nom"] or compte["email"],
        "panier": {},
    })


def suivant_sur(url: str | None, defaut: str) -> str:
    """N'accepte qu'un chemin local (évite la redirection vers un autre site)."""
    if url and url.startswith("/") and not url.startswith("//") and "\\" not in url:
        return url
    return defaut


def _compte_courant(request: Request, conn) -> dict:
    id_compte = request.session.get("id_compte")
    if id_compte is None:
        raise HTTPException(401, "Connectez-vous pour continuer.")
    compte = conn.execute(
        """SELECT id_compte, email, nom, role, id_personne, code_postal, ville, etat
           FROM comptes WHERE id_compte = %s""",
        (id_compte,),
    ).fetchone()
    if compte is None:  # compte supprimé entre-temps
        request.session.clear()
        raise HTTPException(401, "Connectez-vous pour continuer.")
    return compte


def client_connecte(request: Request, conn=Depends(connexion_db)) -> dict:
    compte = _compte_courant(request, conn)
    if compte["role"] != "client":
        raise HTTPException(403, "Cette page est réservée aux clients.")
    return compte


def admin_requis(request: Request, conn=Depends(connexion_db)) -> dict:
    compte = _compte_courant(request, conn)
    if compte["role"] != "admin":
        raise HTTPException(403, "Cette page est réservée aux administrateurs.")
    return compte
