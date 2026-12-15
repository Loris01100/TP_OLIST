"""Passage de commande (fichier CSV pour Airflow) et historique du client."""
import logging
import math
import uuid
from datetime import datetime, timezone
from typing import Annotated

from fastapi import APIRouter, Depends, Form, Query, Request
from fastapi.responses import RedirectResponse

from .. import config
from ..db import connexion_db
from ..evenements import EchecPublication, publier_commande
from ..fichier_commande import construire_lignes, ecrire_atomiquement, nom_fichier
from ..gabarits import flash, templates
from ..modeles import Paiement
from ..securite import client_connecte

log = logging.getLogger("boutique.commandes")
router = APIRouter(dependencies=[Depends(client_connecte)])

# Statuts Olist -> libellés de l'historique
LIBELLES_STATUT = {
    "created": "créée", "approved": "validée", "invoiced": "facturée", "processing": "en préparation",
    "shipped": "expédiée", "delivered": "livrée", "canceled": "annulée", "unavailable": "indisponible",
}


@router.post("/commande")
def commander(
    request: Request,
    paiement: Annotated[Paiement, Form()],
    client=Depends(client_connecte),
    conn=Depends(connexion_db),
):
    panier = dict(request.session.get("panier", {}))
    if not panier:
        flash(request, "Votre panier est vide.", "erreur")
        return RedirectResponse("/panier", status_code=303)

    # Prix relus en base au moment de la commande (jamais ceux envoyés par le navigateur).
    # Les produits Olist n'ont pas de vendeur attitré : on prend celui qui l'a le plus vendu.
    produits = conn.execute(
        """SELECT p.id_produit, p.prix, p.frais_port,
                  (SELECT a.id_vendeur FROM articles a WHERE a.id_produit = p.id_produit
                   GROUP BY a.id_vendeur ORDER BY count(*) DESC, a.id_vendeur LIMIT 1) AS id_vendeur
           FROM produits p WHERE p.id_produit = ANY(%s)""",
        (list(panier),),
    ).fetchall()
    trouves = {p["id_produit"]: p for p in produits}
    if len(trouves) != len(panier) or any(p["id_vendeur"] is None for p in produits):
        request.session["panier"] = {k: v for k, v in panier.items() if k in trouves}
        flash(request, "Un produit de votre panier n'est plus disponible : vérifiez le panier.", "erreur")
        return RedirectResponse("/panier", status_code=303)

    articles = [{**trouves[i], "quantite": q} for i, q in panier.items()]
    id_commande, id_client = uuid.uuid4().hex, uuid.uuid4().hex  # format Olist : 32 hexadécimaux
    instant = datetime.now(timezone.utc).replace(microsecond=0)
    fichier = nom_fichier(id_commande, instant)
    lignes = construire_lignes(id_commande=id_commande, id_client=id_client, instant_utc=instant,
                               compte=client, articles=articles,
                               type_paiement=paiement.type_paiement, echeances=paiement.echeances)
    montant = lignes[0]["payment_value"]

    try:
        # Le registre et la publication sont dans la même transaction.
        # Si Kafka ne confirme pas, le registre est annulé : pas de fausse confirmation.
        # Le CSV n'est plus écrit ici : ecrivain_csv le produit depuis le topic.
        with conn.transaction():
            conn.execute(
                """INSERT INTO commandes_boutique (id_commande, id_compte, id_client, date_commande, fichier,
                                                   nb_articles, montant, type_paiement, echeances)
                   VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)""",
                (id_commande, client["id_compte"], id_client, instant, fichier, len(lignes), montant,
                 paiement.type_paiement, paiement.echeances),
            )
            if config.KAFKA_BOOTSTRAP:
                publier_commande(id_commande=id_commande, id_client=id_client, instant=instant,
                                 compte=client, lignes=lignes, fichier=fichier,
                                 type_paiement=paiement.type_paiement, echeances=paiement.echeances)
            else:
                ecrire_atomiquement(config.DOSSIER_ENTRANTES, fichier, lignes)
    except (OSError, EchecPublication):
        log.exception("Commande %s non publiée", id_commande)
        flash(request, "La commande n'a pas pu être enregistrée. Réessayez dans un instant.", "erreur")
        return RedirectResponse("/panier", status_code=303)

    request.session["panier"] = {}  # le panier a été commandé
    flash(request, f"Commande {id_commande[:8]} enregistrée ({len(lignes)} article(s)).", "succes")
    return RedirectResponse("/mes-commandes", status_code=303)


def statut_affiche(statut_charge: str | None, fichier: str) -> str:
    """Le statut vient de la table commandes, remplie par Airflow.

    Absente de la table : le fichier n'est pas encore chargé (« en cours de traitement »),
    sauf s'il a été mis de côté dans rejetees/.
    """
    if statut_charge is not None:
        return LIBELLES_STATUT.get(statut_charge, statut_charge)
    if (config.DOSSIER_REJETEES / fichier).exists():
        return "rejetée"
    return "en cours de traitement"


@router.get("/mes-commandes")
def historique(
    request: Request,
    page: int = Query(1, ge=1, le=100_000),
    client=Depends(client_connecte),
    conn=Depends(connexion_db),
):
    total = conn.execute("SELECT count(*) AS n FROM commandes_boutique WHERE id_compte = %s",
                         (client["id_compte"],)).fetchone()["n"]
    lignes = conn.execute(
        """SELECT cb.id_commande, cb.date_commande AT TIME ZONE 'America/Sao_Paulo' AS date_locale,
                  cb.fichier, cb.nb_articles, cb.montant, cb.type_paiement, cb.echeances, c.statut
           FROM commandes_boutique cb
           LEFT JOIN commandes c ON c.id_commande = cb.id_commande
           WHERE cb.id_compte = %s
           ORDER BY cb.date_commande DESC, cb.id_commande
           LIMIT %s OFFSET %s""",
        (client["id_compte"], config.COMMANDES_PAR_PAGE, (page - 1) * config.COMMANDES_PAR_PAGE),
    ).fetchall()
    for l in lignes:
        l["statut_affiche"] = statut_affiche(l["statut"], l["fichier"])
    return templates.TemplateResponse(request, "historique.html", {
        "commandes": lignes, "page": page, "total": total,
        "nb_pages": max(1, math.ceil(total / config.COMMANDES_PAR_PAGE)),
    })
