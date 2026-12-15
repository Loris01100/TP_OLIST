"""Fraîcheur du dashboard (demi-journée 3, étape 6) : délai entre le clic « Commander » et l'apparition
de la commande dans les « 20 dernières commandes » du dashboard administrateur.

À lancer pendant que le robot commande (``python src/robot_clients.py --commandes-par-minute 10``) :

    docker compose exec -e BOUTIQUE_ADMIN_EMAIL=… -e BOUTIQUE_ADMIN_MOT_DE_PASSE=… jupyter \\
        python src/mesurer_fraicheur.py --commandes 20

1. se connecte en administrateur et recharge le dashboard chaque seconde ;
2. note l'heure à laquelle chaque commande passée après le lancement apparaît dans le tableau ;
3. une fois ``--commandes`` commandes vues, décompose chaque délai avec les heures enregistrées par la
   chaîne : la boutique (``commandes_boutique.date_commande``, à la seconde, et l'heure du fichier), et
   Airflow (tables ``dag_run`` et ``task_instance`` de la base de métadonnées ``airflow``) ;
4. écrit le détail dans donnees/comptes_rendus/fraicheur.csv et affiche moyenne, minimum et maximum.
"""
from __future__ import annotations

import argparse
import csv
import os
import re
import statistics
import time
from datetime import datetime, timezone
from pathlib import Path

import psycopg2
import requests

RACINE = Path(__file__).resolve().parent.parent
DONNEES = Path(os.environ.get("BOUTIQUE_DOSSIER_DONNEES", RACINE / "donnees"))
_RE_COMMANDE = re.compile(r"<code>([0-9a-f]{8})</code>")

# Les étapes du délai, dans l'ordre : (nom, début, fin)
ETAPES = [
    ("boutique : clic -> fichier écrit", "clic", "fichier"),
    ("attente du créneau */2 min + lister_fichiers", "fichier", "dossier_liste"),
    ("démarrage des tâches traiter_fichier", "dossier_liste", "traiter_debut"),
    ("traiter_fichier : nettoyage + chargement", "traiter_debut", "traiter_fin"),
    ("déclenchement d'olist_etoile par l'asset", "traiter_fin", "etoile_debut"),
    ("olist_etoile : dimensions + faits validés", "etoile_debut", "faits_valides"),
    ("dashboard : rechargement (1 s)", "faits_valides", "vu"),
]


def maintenant() -> datetime:
    return datetime.now(timezone.utc)


def connecter_admin(url: str, email: str, mot_de_passe: str) -> requests.Session:
    s = requests.Session()
    r = s.post(f"{url}/admin/connexion", data={"email": email, "mot_de_passe": mot_de_passe}, timeout=15)
    if not (r.ok and r.url.rstrip("/").endswith("/admin")):
        raise SystemExit(f"connexion administrateur refusée ({r.status_code})")
    return s


def observer(session: requests.Session, url: str, olist, nb: int, depuis: datetime, delai_max: float) -> dict:
    """{id_commande: heure à laquelle elle est apparue sur le dashboard}, pour nb commandes passées après depuis."""
    deja_affichees = set(_RE_COMMANDE.findall(session.get(f"{url}/admin", timeout=15).text))
    vues: dict[str, datetime] = {}
    fin = time.monotonic() + delai_max
    while len(vues) < nb and time.monotonic() < fin:
        debut = time.monotonic()
        page = session.get(f"{url}/admin", timeout=15).text
        instant = maintenant()
        nouvelles = set(_RE_COMMANDE.findall(page)) - deja_affichees - {i[:8] for i in vues}
        if nouvelles:
            with olist.cursor() as cur:
                cur.execute("SELECT id_commande FROM commandes_boutique WHERE date_commande >= %s "
                            "AND left(id_commande, 8) = ANY(%s)", (depuis.replace(microsecond=0), list(nouvelles)))
                for (i,) in cur.fetchall():
                    vues.setdefault(i, instant)
                    print(f"  {len(vues):>2}/{nb}  {i[:8]} vue à {instant:%H:%M:%S}")
        time.sleep(max(0.0, 1.0 - (time.monotonic() - debut)))
    return vues


def horodatages(olist, airflow, vues: dict) -> list[dict]:
    """Pour chaque commande vue : les heures de chaque étape (clés de ETAPES)."""
    lignes = []
    for id_commande, vu in vues.items():
        with olist.cursor() as cur:
            cur.execute("SELECT date_commande, fichier FROM commandes_boutique WHERE id_commande = %s", (id_commande,))
            clic, nom_fichier = cur.fetchone()
        h = {"id_commande": id_commande, "clic": clic, "vu": vu}
        # os.replace garde la date de modification : celle de l'écriture par la boutique
        for chemin in (DONNEES / "traitees").glob(f"*/{nom_fichier}"):
            h["fichier"] = datetime.fromtimestamp(chemin.stat().st_mtime, timezone.utc)
        with airflow.cursor() as cur:
            cur.execute("""
                SELECT l.end_date, ti.start_date, ti.end_date
                FROM task_instance ti
                JOIN task_instance l ON l.dag_id = ti.dag_id AND l.run_id = ti.run_id AND l.task_id = 'lister_fichiers'
                WHERE ti.dag_id = 'olist_ingestion_commandes' AND ti.task_id = 'traiter_fichier'
                  AND ti.rendered_map_index = %s AND ti.state = 'success'
                ORDER BY ti.end_date LIMIT 1""", (nom_fichier,))
            r = cur.fetchone()
            if r:
                # dossier_liste : fin de lister_fichiers, le moment où le fichier a forcément été vu
                h["dossier_liste"], h["traiter_debut"], h["traiter_fin"] = r
                # La première exécution d'olist_etoile qui a lu la liste des commandes après le chargement ;
                # la commande est visible dès le COMMIT d'ajouter_faits (synchroniser_segments vient après).
                cur.execute("""
                    SELECT a.start_date, f.end_date
                    FROM task_instance a
                    JOIN task_instance f ON f.dag_id = a.dag_id AND f.run_id = a.run_id AND f.task_id = 'ajouter_faits'
                    WHERE a.dag_id = 'olist_etoile' AND a.task_id = 'ajouter_dimensions'
                      AND a.start_date >= %s AND f.state = 'success'
                    ORDER BY a.start_date LIMIT 1""", (h["traiter_fin"],))
                r = cur.fetchone()
                if r:
                    h["etoile_debut"], h["faits_valides"] = r
        lignes.append(h)
    return lignes


def secondes(h: dict, a: str, b: str):
    x, y = h.get(a), h.get(b)
    return round((y - x).total_seconds(), 2) if x and y else None


def resume(valeurs: list[float]) -> str:
    v = [x for x in valeurs if x is not None]
    if not v:
        return "—"
    return f"moy {statistics.mean(v):6.1f} s   min {min(v):6.1f} s   max {max(v):6.1f} s"


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--url", default=os.environ.get("BOUTIQUE_URL", "http://localhost:8000"))
    p.add_argument("--commandes", type=int, default=20, help="nombre de commandes à mesurer (défaut 20)")
    p.add_argument("--delai-max", type=float, default=1800, help="abandon après ce nombre de secondes")
    args = p.parse_args(argv)

    email, mdp = os.environ.get("BOUTIQUE_ADMIN_EMAIL"), os.environ.get("BOUTIQUE_ADMIN_MOT_DE_PASSE")
    if not (email and mdp):
        raise SystemExit("BOUTIQUE_ADMIN_EMAIL et BOUTIQUE_ADMIN_MOT_DE_PASSE sont nécessaires")
    olist = psycopg2.connect(os.environ.get("OLIST_DSN", ""))
    olist.autocommit = True
    airflow = psycopg2.connect(os.environ.get("AIRFLOW_DSN", "dbname=airflow"))
    airflow.autocommit = True

    session = connecter_admin(args.url.rstrip("/"), email, mdp)
    depuis = maintenant()
    print(f"Observation du dashboard depuis {depuis:%H:%M:%S} UTC ({args.commandes} commandes)…")
    vues = observer(session, args.url.rstrip("/"), olist, args.commandes, depuis, args.delai_max)
    time.sleep(5)  # que les dernières tâches Airflow aient leur end_date
    lignes = horodatages(olist, airflow, vues)

    sortie = DONNEES / "comptes_rendus" / "fraicheur.csv"
    sortie.parent.mkdir(parents=True, exist_ok=True)
    colonnes = ["id_commande", "clic", "total_s"] + [e[0] for e in ETAPES]
    with open(sortie, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(colonnes)
        for h in sorted(lignes, key=lambda h: h["clic"]):
            w.writerow([h["id_commande"], h["clic"].isoformat(), secondes(h, "clic", "vu")]
                       + [secondes(h, a, b) for _, a, b in ETAPES])

    print(f"\n{len(lignes)} commandes mesurées (détail : {sortie})")
    print(f"{'TOTAL clic -> dashboard':<46} {resume([secondes(h, 'clic', 'vu') for h in lignes])}")
    for nom, a, b in ETAPES:
        print(f"  {nom:<44} {resume([secondes(h, a, b) for h in lignes])}")
    print("(le clic est enregistré à la seconde près par la boutique : ±1 s sur la première étape et le total)")


if __name__ == "__main__":
    main()
