"""Modèles Pydantic des données reçues par la boutique."""
import re
from typing import Literal

from nettoyage import ETATS_BR, normaliser_ville  # mêmes règles que pour l'historique
from pydantic import BaseModel, EmailStr, Field, ValidationError, ValidationInfo, field_validator

from . import config

ETATS = sorted(ETATS_BR)
ID_OLIST = r"^[0-9a-f]{32}$"


class Inscription(BaseModel):
    nom: str = Field(min_length=2, max_length=100)
    email: EmailStr = Field(max_length=254)
    mot_de_passe: str = Field(min_length=config.LONGUEUR_MIN_MOT_DE_PASSE, max_length=128)
    confirmation: str
    code_postal: str
    ville: str = Field(min_length=1, max_length=60)
    etat: str

    @field_validator("nom", mode="before")
    @classmethod
    def nom_propre(cls, v: str) -> str:
        return re.sub(r"\s+", " ", str(v)).strip()

    @field_validator("email", mode="before")
    @classmethod
    def email_minuscules(cls, v: str) -> str:
        return str(v).strip().lower()

    @field_validator("etat")
    @classmethod
    def etat_bresilien(cls, v: str) -> str:
        v = v.strip().upper()
        if v not in ETATS_BR:
            raise ValueError("choisissez l'un des 27 États brésiliens")
        return v

    @field_validator("code_postal")
    @classmethod
    def cep(cls, v: str) -> str:
        chiffres = re.sub(r"[\s.-]", "", v)
        if not re.fullmatch(r"\d{5}(\d{3})?", chiffres):
            raise ValueError("5 ou 8 chiffres attendus (CEP), par exemple 01310-100")
        return chiffres[:5]  # Olist ne garde que le préfixe

    @field_validator("ville")
    @classmethod
    def ville_normalisee(cls, v: str) -> str:
        ville = normaliser_ville(v)
        if ville is None:
            raise ValueError("ce n'est pas un nom de ville")
        return ville

    @field_validator("confirmation")
    @classmethod
    def mots_de_passe_identiques(cls, v: str, info: ValidationInfo) -> str:
        if "mot_de_passe" in info.data and v != info.data["mot_de_passe"]:
            raise ValueError("les deux mots de passe ne sont pas identiques")
        return v


class Connexion(BaseModel):
    email: str = Field(min_length=3, max_length=254)
    mot_de_passe: str = Field(min_length=1, max_length=128)

    @field_validator("email", mode="before")
    @classmethod
    def email_minuscules(cls, v: str) -> str:
        return str(v).strip().lower()


class LignePanier(BaseModel):
    id_produit: str = Field(pattern=ID_OLIST)
    quantite: int = Field(ge=0, le=config.QUANTITE_MAX)


_MESSAGES = {
    "string_too_short": "au moins {min_length} caractères",
    "string_too_long": "au plus {max_length} caractères",
    "missing": "champ obligatoire",
}


def erreurs_en_francais(exc: ValidationError) -> dict[str, str]:
    """Transforme les erreurs Pydantic en {champ: message lisible}."""
    erreurs: dict[str, str] = {}
    for e in exc.errors():
        champ = str(e["loc"][0]) if e["loc"] else "formulaire"
        if champ == "email" and e["type"] == "value_error":
            message = "adresse e-mail invalide"
        elif e["type"] in _MESSAGES:
            message = _MESSAGES[e["type"]].format(**e.get("ctx", {}))
        else:
            message = e["msg"].removeprefix("Value error, ")
        erreurs.setdefault(champ, message)
    return erreurs


class Paiement(BaseModel):
    """Choix du paiement : carte en 1 à 10 échéances, boleto ou bon d'achat (voucher)."""
    type_paiement: Literal["credit_card", "boleto", "voucher"]
    echeances: int = Field(1, ge=1, le=config.ECHEANCES_MAX)

    @field_validator("echeances")
    @classmethod
    def une_seule_hors_carte(cls, v: int, info: ValidationInfo) -> int:
        # boleto et bon d'achat se règlent en une fois (comme dans Olist)
        return v if info.data.get("type_paiement") == "credit_card" else 1
