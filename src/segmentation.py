"""Indicateurs par personne et segmentation KMeans.

Le module est partagé par l'amorçage (premier calcul complet et premier modèle) et par les DAG
Airflow (recalcul incrémental, réentraînement) : les indicateurs, leur transformation et
l'attribution d'un segment ne sont écrits qu'ici.

Pas de connexion ouverte ici : les fonctions reçoivent un curseur psycopg2 ou des DataFrames.
"""
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

import joblib
import numpy as np
import pandas as pd
from sklearn.cluster import KMeans
from sklearn.metrics import silhouette_score
from sklearn.preprocessing import StandardScaler

# Mêmes commandes que fait_ventes : non annulées, non indisponibles, avec au moins un article.
STATUTS_EXCLUS = ("canceled", "unavailable")

# Indicateurs utilisés par le modèle, et transformation appliquée à chacun avant standardisation.
# log1p : distributions très asymétriques (beaucoup de petits paniers, quelques très gros).
VARIABLES = {
    "recence_jours": np.log1p,
    "nb_commandes": np.log1p,
    "montant_total": np.log1p,
    "nb_articles_moyen": np.log1p,
    "echeances_moyennes": np.log1p,
    "note_moyenne": None,
}

COLONNES_INDICATEURS = [
    "id_personne", "nb_commandes", "montant_total", "panier_moyen", "nb_articles_moyen",
    "echeances_moyennes", "note_moyenne", "date_premiere_commande", "date_derniere_commande",
    "recence_jours", "date_reference",
]

# %(tous)s = TRUE : toutes les personnes ; sinon celles de %(ids)s.
SQL_INDICATEURS = f"""
WITH cmd AS (
    SELECT cl.id_personne, c.id_commande, c.date_achat
    FROM commandes c
    JOIN clients cl ON cl.id_client = c.id_client
    WHERE c.statut NOT IN {STATUTS_EXCLUS}
      AND (%(tous)s OR cl.id_personne = ANY(%(ids)s))
), art AS (
    SELECT a.id_commande, sum(a.prix + a.frais_port) AS montant, count(*) AS nb_articles
    FROM articles a JOIN cmd USING (id_commande)
    GROUP BY a.id_commande
), pai AS (
    SELECT p.id_commande, max(p.echeances) AS echeances
    FROM paiements p JOIN cmd USING (id_commande)
    GROUP BY p.id_commande
)
SELECT cmd.id_personne,
       count(*)                                    AS nb_commandes,
       sum(art.montant)                            AS montant_total,
       round(sum(art.montant) / count(*), 2)       AS panier_moyen,
       round(avg(art.nb_articles), 2)              AS nb_articles_moyen,
       round(avg(pai.echeances), 2)                AS echeances_moyennes,
       round(avg(av.note), 2)                      AS note_moyenne,
       min(cmd.date_achat)                         AS date_premiere_commande,
       max(cmd.date_achat)                         AS date_derniere_commande,
       greatest(0, floor(extract(epoch FROM %(reference)s::timestamptz - max(cmd.date_achat)) / 86400))::int
                                                   AS recence_jours,
       %(reference)s::timestamptz                  AS date_reference
FROM cmd
JOIN art USING (id_commande)            -- une commande sans article n'a rien rapporté
LEFT JOIN pai USING (id_commande)
LEFT JOIN avis av USING (id_commande)
GROUP BY cmd.id_personne
"""

SQL_UPSERT_INDICATEURS = f"""
INSERT INTO indicateurs_clients ({', '.join(COLONNES_INDICATEURS)}, date_calcul)
VALUES ({', '.join(['%s'] * len(COLONNES_INDICATEURS))}, now())
ON CONFLICT (id_personne) DO UPDATE SET
    {', '.join(f'{c} = EXCLUDED.{c}' for c in COLONNES_INDICATEURS[1:])}, date_calcul = now()
"""


def date_reference_historique(cur) -> datetime:
    """La date la plus récente du jeu Olist (avant la boutique) : le « aujourd'hui » de la récence."""
    cur.execute(f"SELECT max(date_achat) FROM commandes WHERE statut NOT IN {STATUTS_EXCLUS} "
                "AND date_achat < '2019-01-01'")
    return cur.fetchone()[0]


def calculer_indicateurs(cur, reference: datetime, ids: list[str] | None = None) -> int:
    """Recalcule et écrit indicateurs_clients pour ``ids`` (toutes les personnes si None).

    Renvoie le nombre de personnes écrites. Idempotent : relancer donne le même résultat.
    """
    cur.execute(SQL_INDICATEURS, {"tous": ids is None, "ids": ids or [], "reference": reference})
    lignes = cur.fetchall()
    if lignes:
        from psycopg2.extras import execute_batch
        execute_batch(cur, SQL_UPSERT_INDICATEURS, lignes, page_size=1000)
    return len(lignes)


def lire_indicateurs(cur, ids: list[str] | None = None) -> pd.DataFrame:
    cur.execute(f"SELECT {', '.join(COLONNES_INDICATEURS)} FROM indicateurs_clients "
                "WHERE %(tous)s OR id_personne = ANY(%(ids)s) ORDER BY id_personne",
                {"tous": ids is None, "ids": ids or []})
    df = pd.DataFrame(cur.fetchall(), columns=COLONNES_INDICATEURS)
    for c in VARIABLES:
        df[c] = pd.to_numeric(df[c], errors="coerce").astype(float)
    return df


# --------------------------------------------------------------------------- modèle


def variables_modele(df: pd.DataFrame, valeurs_manquantes: dict[str, float]) -> np.ndarray:
    """Indicateurs -> matrice transformée (avant standardisation).

    ``valeurs_manquantes`` (médianes de l'entraînement, enregistrées avec le modèle) remplace
    les NULL : pas d'avis, pas de paiement.
    """
    colonnes = []
    for nom, transformation in VARIABLES.items():
        x = df[nom].astype(float).fillna(valeurs_manquantes[nom]).to_numpy()
        colonnes.append(transformation(x) if transformation else x)
    return np.column_stack(colonnes)


def explorer_k(df: pd.DataFrame, ks=range(2, 11), taille_echantillon=20_000, graine=42) -> pd.DataFrame:
    """Inertie et silhouette (sur un échantillon fixe) pour chaque k."""
    manquantes = {c: float(df[c].median()) for c in VARIABLES}
    X = StandardScaler().fit_transform(variables_modele(df, manquantes))
    rng = np.random.default_rng(graine)
    echantillon = rng.choice(len(X), size=min(taille_echantillon, len(X)), replace=False)
    resultats = []
    for k in ks:
        km = KMeans(n_clusters=k, n_init=10, random_state=graine).fit(X)
        tailles = np.bincount(km.labels_, minlength=k) / len(X)
        resultats.append({"k": k, "inertie": km.inertia_,
                          "silhouette": silhouette_score(X[echantillon], km.labels_[echantillon]),
                          "plus_petit_segment": tailles.min()})
    return pd.DataFrame(resultats)


def entrainer(df: pd.DataFrame, k: int, graine: int = 42) -> dict:
    """Entraîne standardisation + KMeans. Renvoie le « paquet » enregistré dans modeles/."""
    manquantes = {c: float(df[c].median()) for c in VARIABLES}
    scaler = StandardScaler().fit(variables_modele(df, manquantes))
    modele = KMeans(n_clusters=k, n_init=10, random_state=graine).fit(
        scaler.transform(variables_modele(df, manquantes)))
    maintenant = datetime.now(timezone.utc)
    return {
        "version": f"v{maintenant:%Y%m%dT%H%M%S}",
        "date_entrainement": maintenant,
        "date_reference": df.date_reference.max().to_pydatetime() if len(df) else None,
        "variables": list(VARIABLES),
        "valeurs_manquantes": manquantes,
        "scaler": scaler,
        "modele": modele,
        "noms_segments": {i: f"segment {i}" for i in range(k)},  # à nommer après description
    }


def echantillon_fixe(ids: pd.Series, une_sur: int = 5) -> np.ndarray:
    """Masque des personnes de l'échantillon de comparaison : celles dont l'identifiant (hexadécimal)
    vaut 0 modulo ``une_sur``. La règle ne dépend que de l'identifiant : d'une semaine à l'autre, ce
    sont les mêmes personnes (plus les nouvelles qui la vérifient), quel que soit l'ordre des lignes."""
    return (ids.str[:8].map(lambda h: int(h, 16)) % une_sur == 0).to_numpy()


def renumeroter(nouveau: dict, ancien: dict, df: pd.DataFrame) -> dict:
    """Donne aux segments du nouveau modèle les numéros (et les noms) des segments de l'ancien.

    KMeans numérote ses groupes au hasard : sans cela, un réentraînement pourrait appeler « 2 » ce qui
    était « 4 ». On associe chaque nouveau groupe à l'ancien groupe avec lequel il partage le plus de
    clients (affectation optimale, algorithme hongrois, sur la table de contingence), puis on permute
    les centres : ``predict`` rend alors directement les anciens numéros.
    """
    from scipy.optimize import linear_sum_assignment

    k = nouveau["modele"].n_clusters
    if ancien["modele"].n_clusters != k:
        raise ValueError("renumérotation impossible : les deux modèles n'ont pas le même k")
    contingence = np.zeros((k, k), dtype=int)  # [nouveau, ancien]
    np.add.at(contingence, (predire(nouveau, df), predire(ancien, df)), 1)
    lignes, colonnes = linear_sum_assignment(contingence, maximize=True)
    vers_ancien = np.empty(k, dtype=int)  # vers_ancien[nouveau numéro] = ancien numéro
    vers_ancien[lignes] = colonnes

    modele = nouveau["modele"]
    centres = np.empty_like(modele.cluster_centers_)
    centres[vers_ancien] = modele.cluster_centers_
    modele.cluster_centers_ = centres
    modele.labels_ = vers_ancien[modele.labels_].astype(modele.labels_.dtype)
    nouveau["noms_segments"] = dict(ancien["noms_segments"])
    return nouveau


def comparer(ancien: dict, nouveau: dict, df: pd.DataFrame, une_sur: int = 5) -> dict:
    """Scores des deux modèles sur les mêmes personnes.

    - silhouette sur l'échantillon fixe, calculée pour les deux partitions dans le MÊME espace
      (les indicateurs standardisés par le nouveau modèle) : seules les partitions diffèrent ;
    - taille de chaque segment (part des clients) ;
    - part des clients qui changeraient de segment (après renumérotation).
    """
    X = nouveau["scaler"].transform(variables_modele(df, nouveau["valeurs_manquantes"]))
    s_ancien, s_nouveau = predire(ancien, df), predire(nouveau, df)
    masque = echantillon_fixe(df.id_personne, une_sur)
    k = nouveau["modele"].n_clusters

    def tailles(seg):
        return {ancien["noms_segments"][i]: round(float(x), 4)
                for i, x in enumerate(np.bincount(seg, minlength=k) / len(seg))}

    return {
        "nb_clients": int(len(df)),
        "taille_echantillon": int(masque.sum()),
        "silhouette_ancien": float(silhouette_score(X[masque], s_ancien[masque])),
        "silhouette_nouveau": float(silhouette_score(X[masque], s_nouveau[masque])),
        "inertie_nouveau": float(nouveau["modele"].inertia_),
        "tailles_ancien": tailles(s_ancien),
        "tailles_nouveau": tailles(s_nouveau),
        "part_changement": float((s_ancien != s_nouveau).mean()),
    }


def predire(paquet: dict, df: pd.DataFrame) -> np.ndarray:
    """Segment de chaque ligne de ``df`` (predict, sans réentraîner)."""
    if df.empty:
        return np.array([], dtype=int)
    X = paquet["scaler"].transform(variables_modele(df, paquet["valeurs_manquantes"]))
    return paquet["modele"].predict(X)


def decrire(df: pd.DataFrame, segments: np.ndarray) -> pd.DataFrame:
    """Moyenne des indicateurs et taille de chaque segment."""
    d = df.assign(segment=segments)
    desc = d.groupby("segment")[list(VARIABLES) + ["panier_moyen"]].mean().round(2)
    desc.insert(0, "part_clients", (d.segment.value_counts(normalize=True).sort_index() * 100).round(1))
    return desc


# --------------------------------------------------------------------------- fichiers


FICHIER_COURANT = "modele_courant.json"


def enregistrer(paquet: dict, dossier: Path, publier: bool = True) -> Path:
    """Enregistre le paquet sous son nom daté ; ``publier`` en fait le modèle utilisé par les DAG."""
    dossier.mkdir(parents=True, exist_ok=True)
    chemin = dossier / f"segmentation_{paquet['version']}.joblib"
    joblib.dump(paquet, chemin)
    if publier:
        publier_fichier(dossier, paquet["version"], chemin.name)
    return chemin


def publier_fichier(dossier: Path, version: str, fichier: str) -> None:
    """Fait d'un modèle déjà enregistré le modèle courant (celui que lisent les DAG)."""
    tmp = dossier / f".{FICHIER_COURANT}.tmp"
    tmp.write_text(json.dumps({"version": version, "fichier": fichier}) + "\n")
    tmp.replace(dossier / FICHIER_COURANT)  # atomique : un DAG ne lit jamais un pointeur à moitié écrit


def charger_fichier(dossier: Path, fichier: str) -> dict:
    """Un modèle enregistré par nos soins dans modeles/ (joblib exécute du code : jamais d'ailleurs)."""
    if Path(fichier).name != fichier:
        raise ValueError(f"nom de fichier attendu, pas un chemin : {fichier!r}")
    return joblib.load(dossier / fichier)


def charger_courant(dossier: Path) -> dict:
    """Le modèle publié (fichier de modeles/ écrit par nos soins uniquement : joblib exécute du code)."""
    pointeur = json.loads((dossier / FICHIER_COURANT).read_text())
    return joblib.load(dossier / pointeur["fichier"])


# --------------------------------------------------------------------------- écriture des segments

# Segment courant recopié dans la dimension client du modèle en étoile (type 1, écrasé).
SQL_SEGMENTS_DIM_CLIENT = """
UPDATE dim_client d SET segment = s.segment, nom_segment = s.nom_segment
FROM segments_clients s
WHERE s.id_personne = d.id_personne
  AND (d.segment IS DISTINCT FROM s.segment OR d.nom_segment IS DISTINCT FROM s.nom_segment)
"""


def ecrire_segments(cur, ids: list[str], segments: np.ndarray, paquet: dict) -> dict:
    """Met à jour segments_clients (segment courant) et historique_segments (type 2).

    Renvoie le nombre de nouveaux clients segmentés et de changements de segment.
    """
    if not ids:
        return {"nouveaux": 0, "changements": 0, "inchanges": 0}
    lignes = [(i, int(s), paquet["noms_segments"][int(s)], paquet["version"]) for i, s in zip(ids, segments)]
    cur.execute("CREATE TEMP TABLE IF NOT EXISTS _segments_calcules "
                "(id_personne char(32), segment smallint, nom_segment varchar(40), version_modele varchar(30)) "
                "ON COMMIT DROP")
    from psycopg2.extras import execute_values
    execute_values(cur, "INSERT INTO _segments_calcules VALUES %s", lignes, page_size=1000)

    cur.execute("""
        SELECT count(*) FILTER (WHERE s.id_personne IS NULL),
               count(*) FILTER (WHERE s.segment <> n.segment OR s.version_modele <> n.version_modele),
               count(*) FILTER (WHERE s.segment = n.segment AND s.version_modele = n.version_modele)
        FROM _segments_calcules n LEFT JOIN segments_clients s USING (id_personne)""")
    nouveaux, changements, inchanges = cur.fetchone()

    # Historique : on ferme la période en cours si le segment (ou le modèle) change, puis on ouvre la nouvelle.
    cur.execute("""
        UPDATE historique_segments h SET date_fin = now()
        FROM _segments_calcules n
        WHERE h.id_personne = n.id_personne AND h.date_fin IS NULL
          AND (h.segment <> n.segment OR h.version_modele <> n.version_modele)""")
    cur.execute("""
        INSERT INTO historique_segments (id_personne, date_debut, segment, nom_segment, version_modele)
        SELECT n.id_personne, now(), n.segment, n.nom_segment, n.version_modele
        FROM _segments_calcules n
        WHERE NOT EXISTS (SELECT 1 FROM historique_segments h
                          WHERE h.id_personne = n.id_personne AND h.date_fin IS NULL)""")
    cur.execute("""
        INSERT INTO segments_clients (id_personne, segment, nom_segment, version_modele, date_segment)
        SELECT id_personne, segment, nom_segment, version_modele, now() FROM _segments_calcules
        ON CONFLICT (id_personne) DO UPDATE SET
            segment = EXCLUDED.segment, nom_segment = EXCLUDED.nom_segment,
            version_modele = EXCLUDED.version_modele, date_segment = EXCLUDED.date_segment""")
    cur.execute("DROP TABLE _segments_calcules")
    return {"nouveaux": nouveaux, "changements": changements, "inchanges": inchanges}
