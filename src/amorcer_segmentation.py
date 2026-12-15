"""Premier calcul complet des indicateurs et premier modèle de segmentation (demi-journée 1, étapes 6-7).

Les DAG ne font ensuite que de l'incrémental (olist_indicateurs_segments) ou du réentraînement.

    # connexion : variables PG* (conteneur jupyter) ou OLIST_DSN (URI libpq)
    python src/amorcer_segmentation.py explorer               # inertie / silhouette pour k = 2..10
    python src/amorcer_segmentation.py entrainer --k 5        # entraîne, décrit les segments (rien d'écrit)
    python src/amorcer_segmentation.py entrainer --k 5 --noms "A,B,C,D,E" --publier
"""
from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

import psycopg2

sys.path.insert(0, str(Path(__file__).resolve().parent))
import segmentation as s  # noqa: E402

RACINE = Path(__file__).resolve().parent.parent
MODELES = Path(os.environ.get("OLIST_MODELES_DIR", RACINE / "modeles"))
SCHEMA = RACINE / "sql" / "segments.sql"


def connexion():
    return psycopg2.connect(os.environ.get("OLIST_DSN", ""))


def preparer_indicateurs(conn):
    """Crée les tables et (re)calcule les indicateurs de toutes les personnes."""
    with conn, conn.cursor() as cur:
        cur.execute(SCHEMA.read_text())
        reference = s.date_reference_historique(cur)
        nb = s.calculer_indicateurs(cur, reference)
        print(f"indicateurs_clients : {nb} personnes (date de référence {reference:%Y-%m-%d %H:%M} UTC)")
    with conn.cursor() as cur:
        return s.lire_indicateurs(cur)


def main():
    p = argparse.ArgumentParser()
    p.add_argument("action", choices=["explorer", "entrainer"])
    p.add_argument("--k", type=int)
    p.add_argument("--noms", help="noms des segments, séparés par des virgules, dans l'ordre 0..k-1")
    p.add_argument("--publier", action="store_true",
                   help="enregistre et publie le modèle, puis segmente tout le monde")
    args = p.parse_args()

    conn = connexion()
    df = preparer_indicateurs(conn)
    if args.action == "explorer":
        print(s.explorer_k(df).round(3).to_string(index=False))
        return

    paquet = s.entrainer(df, args.k)
    segments = s.predire(paquet, df)
    print(s.decrire(df, segments).to_string())
    if not args.publier:
        return
    noms = [n.strip() for n in (args.noms or "").split(",") if n.strip()]
    if len(noms) != args.k:
        sys.exit(f"--noms doit donner {args.k} noms")
    paquet["noms_segments"] = dict(enumerate(noms))
    chemin = s.enregistrer(paquet, MODELES)
    with conn, conn.cursor() as cur:
        stats = s.ecrire_segments(cur, df.id_personne.tolist(), segments, paquet)
        cur.execute(s.SQL_SEGMENTS_DIM_CLIENT)  # le segment dans l'étoile, sans attendre olist_etoile
        # La file n'est pas vidée : ce qui y est arrivé pendant le calcul sera recalculé par le DAG.
        cur.execute("INSERT INTO mise_a_jour_donnees (traitement, date_maj) VALUES ('indicateurs_segments', now()) "
                    "ON CONFLICT (traitement) DO UPDATE SET date_maj = EXCLUDED.date_maj")
    print(f"modèle publié : {chemin.name} ; segments écrits : {stats}")


if __name__ == "__main__":
    main()
