"""Limite les tentatives de connexion ratées (contre le « brute force » des mots de passe).

Fenêtre glissante en mémoire : suffisant pour un seul processus uvicorn. Avec plusieurs
processus ou serveurs, il faudrait un stockage partagé (table PostgreSQL, Redis).
"""
import threading
import time
from collections import defaultdict, deque

from . import config


class Limiteur:
    def __init__(self, fenetre_s: float, maximum: int):
        self.fenetre_s, self.maximum = fenetre_s, maximum
        self._echecs: dict[str, deque] = defaultdict(deque)
        self._verrou = threading.Lock()

    def _purger(self, cle: str, maintenant: float) -> deque:
        file = self._echecs[cle]
        while file and maintenant - file[0] > self.fenetre_s:
            file.popleft()
        return file

    def bloque(self, cle: str) -> bool:
        with self._verrou:
            return len(self._purger(cle, time.monotonic())) >= self.maximum

    def echec(self, cle: str) -> None:
        with self._verrou:
            maintenant = time.monotonic()
            self._purger(cle, maintenant).append(maintenant)

    def oublier(self, cle: str) -> None:
        with self._verrou:
            self._echecs.pop(cle, None)


par_email = Limiteur(config.FENETRE_ECHECS_S, config.ECHECS_MAX_PAR_EMAIL)
par_ip = Limiteur(config.FENETRE_ECHECS_S, config.ECHECS_MAX_PAR_IP)
