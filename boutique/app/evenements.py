"""Publication des commandes dans Kafka. Kafka est la seule source du fichier CSV."""
import json
import logging
from datetime import datetime, timezone
from decimal import Decimal

from confluent_kafka import Producer

from . import config

log = logging.getLogger("boutique.kafka")

TOPIC_COMMANDES = "commandes"


class EchecPublication(RuntimeError):
    pass


def _producteur() -> Producer:
    if not config.KAFKA_BOOTSTRAP:
        raise EchecPublication("KAFKA_BOOTSTRAP_SERVERS n'est pas défini.")
    return Producer({
        "bootstrap.servers": config.KAFKA_BOOTSTRAP,
        "acks": "all",
        "enable.idempotence": True,
        "retries": 5,
        "linger.ms": 5,
    })


def publier_commande(*, id_commande: str, id_client: str, instant: datetime, compte: dict,
                     lignes: list[dict], fichier: str, type_paiement: str, echeances: int) -> None:
    """acks=all : sans confirmation des répliques, le client voit une erreur, pas une fausse commande."""
    montant = lignes[0]["payment_value"]
    evenement = {
        "id_evenement": id_commande,
        "type": "commande_validee",
        "version": 1,
        "heure_evenement": instant.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "order_id": id_commande,
        "customer_id": id_client,
        "customer_unique_id": compte["id_personne"],
        "customer_city": compte["ville"],
        "customer_state": compte["etat"],
        "customer_zip_code_prefix": compte["code_postal"],
        "montant": str(Decimal(montant)),
        "nb_articles": len(lignes),
        "type_paiement": type_paiement,
        "echeances": echeances,
        "fichier": fichier,
        "lignes": lignes,
    }
    erreurs: list[str] = []

    def accuse(err, _msg):
        if err is not None:
            erreurs.append(str(err))

    producteur = _producteur()
    producteur.produce(
        TOPIC_COMMANDES,
        key=id_commande.encode(),
        value=json.dumps(evenement).encode(),
        on_delivery=accuse,
    )
    restants = producteur.flush(10)
    if restants or erreurs:
        raise EchecPublication(erreurs[0] if erreurs else "Kafka n'a pas confirmé la commande.")
