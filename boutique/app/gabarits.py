"""Gabarits Jinja, filtres d'affichage et messages flash."""
from decimal import Decimal
from pathlib import Path
from zoneinfo import ZoneInfo

from fastapi import Request
from fastapi.templating import Jinja2Templates

from . import config

templates = Jinja2Templates(directory=Path(__file__).parent / "templates")


def brl(valeur) -> str:
    """1234.5 -> 'R$ 1.234,50' (format brésilien)."""
    if valeur is None:
        return "—"
    texte = f"{Decimal(valeur):,.2f}"
    return "R$ " + texte.replace(",", " ").replace(".", ",").replace(" ", ".")


def lisible(categorie: str | None) -> str:
    return categorie.replace("_", " ").capitalize() if categorie else ""


def poids(grammes) -> str:
    if grammes is None:
        return "non renseigné"
    if grammes >= 1000:
        return f"{grammes / 1000:.2f} kg".replace(".", ",")
    return f"{grammes} g"


def flash(request: Request, texte: str, niveau: str = "info") -> None:
    # Réaffecter la clé : Starlette ne réécrit le cookie que si une clé de premier niveau change
    request.session["messages"] = [*request.session.get("messages", []), {"texte": texte, "niveau": niveau}]


def messages(request: Request) -> list[dict]:
    return request.session.pop("messages", [])


def nb_articles(request: Request) -> int:
    return sum(request.session.get("panier", {}).values())


templates.env.filters.update(brl=brl, lisible=lisible, poids=poids)
templates.env.globals.update(messages=messages, nb_articles=nb_articles, config=config,
                             fuseau=ZoneInfo("America/Sao_Paulo"))
