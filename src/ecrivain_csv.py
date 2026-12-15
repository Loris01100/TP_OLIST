"""Lit les commandes validées dans Kafka et écrit le CSV qu'Airflow attend.

Le commit d'offset n'a lieu qu'après l'écriture du fichier : si le processus
tombe avant, le message sera relu. Le nom du fichier contient l'id de commande,
donc une relecture remplace le même fichier au lieu d'en créer un second.
Un message illisible part dans commandes-invalides et ne bloque pas la suite.
"""
import json
import logging
import os
import sys
from pathlib import Path

from confluent_kafka import Consumer, Producer

sys.path.insert(0, "/app")
from app.fichier_commande import COLONNES, ecrire_atomiquement  # noqa: E402

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("ecrivain")

BOOTSTRAP = os.environ.get("KAFKA_BOOTSTRAP_SERVERS", "kafka1:29092")
DOSSIER = Path(os.environ.get("BOUTIQUE_DOSSIER_DONNEES", "/opt/olist/donnees")) / "entrantes"


def _invalide(producteur: Producer, brut: bytes | None, raison: str) -> None:
    producteur.produce(
        "commandes-invalides",
        value=json.dumps({"raison": raison, "brut": (brut or b"").decode("utf-8", "replace")[:4000]}).encode(),
    )
    producteur.flush(10)


def main() -> None:
    consommateur = Consumer({
        "bootstrap.servers": BOOTSTRAP,
        "group.id": "ecrivain-csv",
        "enable.auto.commit": False,
        "auto.offset.reset": "earliest",
    })
    producteur = Producer({"bootstrap.servers": BOOTSTRAP, "acks": "all"})
    consommateur.subscribe(["commandes"])
    log.info("En attente de commandes, CSV dans %s", DOSSIER)
    try:
        while True:
            msg = consommateur.poll(1.0)
            if msg is None:
                continue
            if msg.error():
                log.error("Lecture Kafka : %s", msg.error())
                continue
            try:
                evenement = json.loads(msg.value())
                lignes = evenement["lignes"]
                fichier = evenement["fichier"]
                if not lignes or not fichier or evenement.get("type") != "commande_validee":
                    raise ValueError("événement incomplet")
                if set(lignes[0]) != set(COLONNES):
                    raise ValueError("colonnes CSV inattendues")
            except (ValueError, KeyError, TypeError, json.JSONDecodeError) as exc:
                log.warning("Message ignoré (%s)", exc)
                _invalide(producteur, msg.value(), str(exc))
                consommateur.commit(msg)
                continue
            # Même commande relue : même nom de fichier, l'écriture remplace.
            ecrire_atomiquement(DOSSIER, fichier, lignes)
            consommateur.commit(msg)
            log.info("CSV écrit : %s", fichier)
    finally:
        consommateur.close()


if __name__ == "__main__":
    main()
