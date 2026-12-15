"""Boutique Olist : application FastAPI servie par uvicorn."""
import logging
from contextlib import asynccontextmanager
from pathlib import Path
from urllib.parse import quote, urlsplit

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import PlainTextResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.middleware.sessions import SessionMiddleware

from . import config
from .db import creer_pool
from .direct import demarrer as demarrer_direct
from .gabarits import templates
from .routes import admin, catalogue, commandes, comptes, panier
from .securite import hacher

log = logging.getLogger("boutique")


def creer_admin_initial(pool) -> None:
    if not (config.ADMIN_EMAIL and config.ADMIN_MOT_DE_PASSE):
        return
    if len(config.ADMIN_MOT_DE_PASSE) < config.LONGUEUR_MIN_MOT_DE_PASSE:
        raise RuntimeError("BOUTIQUE_ADMIN_MOT_DE_PASSE trop court.")
    with pool.connection() as conn:
        cree = conn.execute(
            """INSERT INTO comptes (email, mot_de_passe, role, nom) VALUES (%s, %s, 'admin', 'Administrateur')
               ON CONFLICT ((lower(email))) DO NOTHING RETURNING id_compte""",
            (config.ADMIN_EMAIL, hacher(config.ADMIN_MOT_DE_PASSE)),
        ).fetchone()
    if cree:
        log.warning("Compte administrateur %s créé.", config.ADMIN_EMAIL)


@asynccontextmanager
async def lifespan(app: FastAPI):
    pool = creer_pool()  # un seul pool pour toute la vie de l'application
    creer_admin_initial(pool)
    with pool.connection() as conn:
        app.state.categories = conn.execute(
            """SELECT c.categorie, c.categorie_en, count(p.id_produit) AS nb
               FROM categories c LEFT JOIN produits p ON p.categorie = c.categorie
               GROUP BY c.categorie, c.categorie_en HAVING count(p.id_produit) > 0
               ORDER BY c.categorie"""
        ).fetchall()
    app.state.noms_categories = {c["categorie"] for c in app.state.categories}
    app.state.pool = pool
    demarrer_direct()
    yield
    pool.close()


app = FastAPI(title="Boutique Olist", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)

app.add_middleware(
    SessionMiddleware,
    secret_key=config.SECRET_KEY,  # vient de l'environnement
    session_cookie="boutique_session",
    max_age=8 * 3600,
    same_site="lax",               # le cookie n'est pas envoyé par un formulaire d'un autre site
    https_only=config.HTTPS,
)  # Starlette pose toujours le cookie en HttpOnly

# En-têtes de sécurité, et refus des formulaires postés depuis un autre site (CSRF).
# SameSite=Lax suffit déjà dans les navigateurs récents ; ce contrôle en est une seconde ligne.
EN_TETES_SECURITE = {
    "Content-Security-Policy": "default-src 'self'; img-src 'self' data:; style-src 'self'; "
                               "form-action 'self'; frame-ancestors 'none'; base-uri 'none'",
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "same-origin",
}


@app.middleware("http")
async def securite_http(request: Request, call_next):
    if request.method == "POST":
        origine = request.headers.get("origin")
        if origine and urlsplit(origine).netloc != request.headers.get("host"):
            return PlainTextResponse("Formulaire refusé : envoyé depuis un autre site.", status_code=403)
    reponse = await call_next(request)
    for nom, valeur in EN_TETES_SECURITE.items():
        reponse.headers.setdefault(nom, valeur)
    return reponse


app.mount("/static", StaticFiles(directory=Path(__file__).parent / "static"), name="static")
app.include_router(catalogue.router)
app.include_router(comptes.router)
app.include_router(panier.router)
app.include_router(commandes.router)
app.include_router(admin.public)
app.include_router(admin.router)


@app.exception_handler(StarletteHTTPException)
async def erreur_http(request: Request, exc: StarletteHTTPException):
    if exc.status_code == 401:  # pas connecté : vers la bonne page de connexion
        page = "/admin/connexion" if request.url.path.startswith("/admin") else "/connexion"
        suivant = request.url.path if request.method == "GET" else ""
        return RedirectResponse(f"{page}?suivant={quote(suivant)}", status_code=303)
    message = exc.detail if exc.status_code != 404 or exc.detail != "Not Found" else "Page introuvable."
    return templates.TemplateResponse(
        request, "erreur.html", {"code": exc.status_code, "message": message}, status_code=exc.status_code
    )


@app.exception_handler(RequestValidationError)
async def erreur_validation(request: Request, exc: RequestValidationError):
    return templates.TemplateResponse(
        request, "erreur.html", {"code": 422, "message": "Données reçues invalides."}, status_code=422
    )
