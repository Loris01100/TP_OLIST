"""Un seul consommateur Kafka alimente le flux SSE du dashboard."""
import json
import logging
import threading
import time
from collections import deque

from . import config

log = logging.getLogger("boutique.direct")

_file: deque[tuple[int, dict]] = deque(maxlen=50)
_condition = threading.Condition()
_demarre = False
_numero = 0

TOPICS = ("commandes-enrichies", "indicateurs-minute", "alertes")


def demarrer() -> None:
    global _demarre
    if _demarre or not config.KAFKA_BOOTSTRAP:
        return
    _demarre = True
    threading.Thread(target=_boucle, name="direct-kafka", daemon=True).start()


def _boucle() -> None:
    global _numero
    from confluent_kafka import Consumer

    while True:
        consommateur = Consumer({
            "bootstrap.servers": config.KAFKA_BOOTSTRAP,
            "group.id": "dashboard-admin",
            "auto.offset.reset": "latest",
            "enable.auto.commit": True,
        })
        try:
            consommateur.subscribe(list(TOPICS))
            while True:
                msg = consommateur.poll(1.0)
                if msg is None or msg.error():
                    continue
                try:
                    donnees = json.loads(msg.value())
                except json.JSONDecodeError:
                    continue
                with _condition:
                    _numero += 1
                    _file.append((_numero, {"topic": msg.topic(), "donnees": donnees}))
                    _condition.notify_all()
        except Exception:
            log.exception("Lecture du flux direct interrompue, nouvel essai")
            time.sleep(5)
        finally:
            consommateur.close()


def suivre():
    """Générateur SSE. Un commentaire toutes les 15 s garde la connexion ouverte."""
    vu = 0
    while True:
        with _condition:
            _condition.wait(timeout=15)
            neufs = [evenement for numero, evenement in _file if numero > vu]
            if neufs:
                vu = max(numero for numero, _evenement in _file)
        if not neufs:
            yield ": ping\n\n"
            continue
        for evenement in neufs:
            yield f"event: {evenement['topic']}\ndata: {json.dumps(evenement['donnees'])}\n\n"
