"""Robot de trafic : des clients simulés qui s'inscrivent, se connectent, remplissent un panier
et commandent, en HTTP, en passant par la boutique (une session `requests` par client).

Les choix suivent les fréquences du jeu Olist (fichiers bruts de data/) :
  - la ville, le code postal et l'État d'un client sont ceux d'un client Olist tiré au hasard ;
  - la catégorie d'un article suit la fréquence des catégories vendues ;
  - le nombre de produits différents et la quantité de chacun suivent ceux des commandes Olist ;
  - le moyen de paiement et le nombre d'échéances suivent ceux des paiements Olist.

Une part des actions est anormale, pour tester la chaîne plus tard :
  - gros_panier      : 40 produits différents (le maximum de la boutique) en grande quantité ;
  - ville_inconnue   : inscription avec une ville qui n'existe pas (la boutique doit refuser) ;
  - panier_abandonne : panier rempli puis déconnexion sans commander.

Exemples :
    python src/robot_clients.py --clients 20 --commandes-par-minute 5
    python src/robot_clients.py --commandes-par-minute 10 --duree 15 --part-anormaux 0.1
    python src/robot_clients.py --commandes 50 --commandes-par-minute 60 --graine 42
"""
from __future__ import annotations

import argparse
import csv
import logging
import random
import re
import secrets
import sys
import time
import uuid
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from pathlib import Path

import requests

log = logging.getLogger("robot")

RACINE = Path(__file__).resolve().parent.parent
DOMAINE_EMAIL = "exemple.com.br"  # les comptes du robot : robot.<hex>@exemple.com.br
TYPES_BOUTIQUE = {"credit_card", "boleto", "voucher"}
PANIER_LIGNES_MAX = 40            # limite de la boutique (cookie de session)
ECHEANCES_MAX = 10
_RE_PRODUIT = re.compile(r'href="/produit/([0-9a-f]{32})"')
_RE_PAGES = re.compile(r"Page \d+ / (\d+)")


# --------------------------------------------------------------------------- fréquences Olist


class Tirage:
    """Tirage pondéré dans un Counter."""

    def __init__(self, compteur: Counter):
        self.valeurs = list(compteur)
        self.poids = [compteur[v] for v in self.valeurs]

    def tirer(self, rng: random.Random):
        return rng.choices(self.valeurs, weights=self.poids, k=1)[0]


def _lire(nom: str, dossier: Path):
    with open(dossier / nom, newline="", encoding="utf-8") as f:
        yield from csv.DictReader(f)


@dataclass
class Frequences:
    clients: list[tuple[str, str, str]]  # (code postal, ville, État), un par client Olist
    categories: Tirage
    nb_produits: Tirage                  # produits différents par commande
    quantite: Tirage                     # exemplaires d'un même produit dans une commande
    paiement: Tirage
    echeances: Tirage                    # pour la carte

    @classmethod
    def depuis_olist(cls, dossier: Path) -> "Frequences":
        clients = [(r["customer_zip_code_prefix"].zfill(5), r["customer_city"], r["customer_state"])
                   for r in _lire("olist_customers_dataset.csv", dossier)]

        categorie_produit = {r["product_id"]: r["product_category_name"]
                             for r in _lire("olist_products_dataset.csv", dossier)}
        categories, exemplaires = Counter(), Counter()
        for r in _lire("olist_order_items_dataset.csv", dossier):
            if categorie_produit.get(r["product_id"]):
                categories[categorie_produit[r["product_id"]]] += 1
            exemplaires[(r["order_id"], r["product_id"])] += 1
        par_commande = Counter(order_id for order_id, _ in exemplaires)

        paiements, echeances = Counter(), Counter()
        for r in _lire("olist_order_payments_dataset.csv", dossier):
            if r["payment_sequential"] != "1":
                continue
            # La boutique ne propose pas la carte de débit : on la compte comme une carte en 1 fois.
            type_ = "credit_card" if r["payment_type"] == "debit_card" else r["payment_type"]
            if type_ not in TYPES_BOUTIQUE:
                continue  # not_defined
            paiements[type_] += 1
            if type_ == "credit_card":
                echeances[min(max(int(r["payment_installments"] or 1), 1), ECHEANCES_MAX)] += 1

        return cls(clients=clients, categories=Tirage(categories),
                   nb_produits=Tirage(Counter(par_commande.values())),
                   quantite=Tirage(Counter(exemplaires.values())),
                   paiement=Tirage(paiements), echeances=Tirage(echeances))


# --------------------------------------------------------------------------- un client simulé


class RefusBoutique(Exception):
    """La boutique a refusé l'action (réponse attendue pour les comportements anormaux)."""


@dataclass
class Client:
    email: str
    mot_de_passe: str
    ville: str
    etat: str
    session: requests.Session = field(default_factory=requests.Session)
    connecte: bool = False


class Robot:
    def __init__(self, url: str, freq: Frequences, rng: random.Random, timeout: float = 15):
        self.url, self.freq, self.rng, self.timeout = url.rstrip("/"), freq, rng, timeout
        self.pages_categorie: dict[str, int] = {}
        self.stats: Counter = Counter()
        self.delais: list[float] = []

    def _post(self, client: Client, chemin: str, donnees: dict) -> requests.Response:
        return client.session.post(self.url + chemin, data=donnees, timeout=self.timeout)

    def _get(self, client: Client, chemin: str, **params) -> requests.Response:
        return client.session.get(self.url + chemin, params=params, timeout=self.timeout)

    # --- comptes

    def inscrire(self, ville_inconnue: bool = False) -> Client:
        for _ in range(5):  # quelques villes Olist sont absentes de la géolocalisation : on retire
            cp, ville, etat = self.rng.choice(self.freq.clients)
            if ville_inconnue:
                ville = f"Cidade Fantasma {self.rng.randint(1, 999)}"
            client = Client(email=f"robot.{uuid.uuid4().hex[:12]}@{DOMAINE_EMAIL}",
                            mot_de_passe=secrets.token_urlsafe(12), ville=ville, etat=etat)
            r = self._post(client, "/inscription", {
                "nom": f"Robot {client.email[6:12]}", "email": client.email,
                "mot_de_passe": client.mot_de_passe, "confirmation": client.mot_de_passe,
                "code_postal": cp, "ville": ville, "etat": etat,
            })
            if r.ok and r.url.endswith("/catalogue"):
                client.connecte = True
                self.stats["inscriptions"] += 1
                return client
            if ville_inconnue:
                self.stats["ville_inconnue refusée"] += 1
                raise RefusBoutique(f"ville « {ville} » refusée ({r.status_code})")
            self.stats["inscriptions refusées (ville Olist inconnue)"] += 1
        raise RuntimeError("inscription impossible après 5 essais")

    def connecter(self, client: Client) -> None:
        if client.connecte:
            return
        r = self._post(client, "/connexion", {"email": client.email, "mot_de_passe": client.mot_de_passe})
        if not (r.ok and "/connexion" not in r.url):
            raise RuntimeError(f"connexion refusée pour {client.email} ({r.status_code})")
        client.connecte = True
        self.stats["connexions"] += 1

    def deconnecter(self, client: Client) -> None:
        self._post(client, "/deconnexion", {})
        client.connecte = False

    # --- catalogue et panier

    def produit_au_hasard(self, client: Client) -> str | None:
        categorie = self.freq.categories.tirer(self.rng)
        nb_pages = self.pages_categorie.get(categorie)
        page = self.rng.randint(1, nb_pages) if nb_pages else 1
        r = self._get(client, "/catalogue", categorie=categorie, page=page)
        if r.status_code == 404:  # catégorie absente du catalogue nettoyé
            return None
        r.raise_for_status()
        if nb_pages is None:
            m = _RE_PAGES.search(r.text)
            self.pages_categorie[categorie] = int(m.group(1)) if m else 1
        produits = _RE_PRODUIT.findall(r.text)
        if not produits:
            return None
        produit = self.rng.choice(produits)
        self._get(client, f"/produit/{produit}")  # un vrai client regarde la fiche
        return produit

    def remplir_panier(self, client: Client, nb_produits: int, quantite=None) -> int:
        ajoutes = 0
        for _ in range(nb_produits * 3):  # quelques essais de plus si une catégorie est vide
            if ajoutes >= nb_produits:
                break
            produit = self.produit_au_hasard(client)
            if produit is None:
                continue
            q = quantite if quantite is not None else self.freq.quantite.tirer(self.rng)
            r = self._post(client, "/panier/ajouter", {"id_produit": produit, "quantite": q})
            if r.status_code == 200:
                ajoutes += 1
        return ajoutes

    def commander(self, client: Client) -> None:
        type_ = self.freq.paiement.tirer(self.rng)
        echeances = self.freq.echeances.tirer(self.rng) if type_ == "credit_card" else 1
        debut = time.perf_counter()
        r = self._post(client, "/commande", {"type_paiement": type_, "echeances": echeances})
        self.delais.append(time.perf_counter() - debut)
        m = re.search(r"Commande ([0-9a-f]{8}) enregistrée", r.text)
        if not (r.ok and r.url.endswith("/mes-commandes") and m):
            raise RuntimeError(f"commande refusée ({r.status_code})")
        self.stats["commandes"] += 1
        self.stats[f"paiement {type_}"] += 1
        log.info("commande %s : %s, %s (%s)", m.group(1), client.ville, client.etat, type_)

    # --- scénarios

    def scenario_normal(self, client: Client) -> None:
        self.connecter(client)
        if self.remplir_panier(client, self.freq.nb_produits.tirer(self.rng)):
            self.commander(client)

    def scenario_gros_panier(self, client: Client) -> None:
        self.connecter(client)
        self.remplir_panier(client, PANIER_LIGNES_MAX, quantite=self.rng.randint(20, 99))
        self.commander(client)
        self.stats["anormal gros_panier"] += 1

    def scenario_panier_abandonne(self, client: Client) -> None:
        self.connecter(client)
        self.remplir_panier(client, self.rng.randint(1, 3))
        self.deconnecter(client)  # le panier part avec la session
        self.stats["anormal panier_abandonne"] += 1


# --------------------------------------------------------------------------- boucle principale


def lancer(args) -> Counter:
    rng = random.Random(args.graine)
    freq = Frequences.depuis_olist(Path(args.donnees))
    robot = Robot(args.url, freq, rng)
    log.info("Inscription de %d clients…", args.clients)
    clients = [robot.inscrire() for _ in range(args.clients)]

    intervalle = 60.0 / args.commandes_par_minute
    fin = time.monotonic() + args.duree * 60 if args.duree else None
    prochaine = time.monotonic()
    actions = 0
    try:
        while (fin is None or time.monotonic() < fin) and (args.commandes is None or robot.stats["commandes"] < args.commandes):
            client = rng.choice(clients)
            try:
                if rng.random() < args.part_anormaux:
                    anomalie = rng.choice(["gros_panier", "ville_inconnue", "panier_abandonne"])
                    if anomalie == "ville_inconnue":
                        try:
                            robot.inscrire(ville_inconnue=True)
                            log.error("ville inconnue ACCEPTÉE par la boutique")
                            robot.stats["ville_inconnue acceptée (anomalie !)"] += 1
                        except RefusBoutique as e:
                            log.info("attendu : %s", e)
                    else:
                        getattr(robot, f"scenario_{anomalie}")(client)
                else:
                    robot.scenario_normal(client)
            except (requests.RequestException, RuntimeError) as e:
                robot.stats["erreurs"] += 1
                log.warning("erreur : %s", e)
                client.connecte = False  # on se reconnectera au prochain tour
            actions += 1
            if actions % 20 == 0:
                log.info("bilan intermédiaire : %s", dict(robot.stats))
            # Cadence fixe avec un peu de hasard (±30 %) pour ne pas arriver tous en même temps
            prochaine += intervalle * rng.uniform(0.7, 1.3)
            time.sleep(max(0.0, prochaine - time.monotonic()))
    except KeyboardInterrupt:
        log.info("Arrêt demandé.")
    if robot.delais:
        log.info("temps de réponse de POST /commande : moyen %.0f ms, max %.0f ms",
                 1000 * sum(robot.delais) / len(robot.delais), 1000 * max(robot.delais))
    log.info("bilan : %s", dict(robot.stats))
    return robot.stats


def analyser_arguments(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--url", default="http://localhost:8000", help="adresse de la boutique")
    p.add_argument("--clients", type=int, default=20, help="nombre de clients simulés (défaut 20)")
    p.add_argument("--commandes-par-minute", type=float, default=5, help="cadence (défaut 5)")
    p.add_argument("--duree", type=float, default=0, help="durée en minutes (0 = jusqu'à Ctrl+C)")
    p.add_argument("--commandes", type=int, default=None, help="s'arrêter après ce nombre de commandes")
    p.add_argument("--part-anormaux", type=float, default=0.05, help="part des actions anormales (défaut 0,05)")
    p.add_argument("--graine", type=int, default=None, help="graine du hasard, pour rejouer un scénario")
    p.add_argument("--donnees", default=str(RACINE / "data"), help="dossier des CSV Olist bruts")
    args = p.parse_args(argv)
    if args.clients < 1 or args.commandes_par_minute <= 0 or not 0 <= args.part_anormaux <= 1:
        p.error("--clients ≥ 1, --commandes-par-minute > 0 et 0 ≤ --part-anormaux ≤ 1")
    return args


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s", datefmt="%H:%M:%S")
    stats = lancer(analyser_arguments())
    sys.exit(1 if stats["erreurs"] or stats["ville_inconnue acceptée (anomalie !)"] else 0)
