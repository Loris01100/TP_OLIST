"""Tests des fonctions de réentraînement de src/segmentation.py (données fabriquées, sans base)."""
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
import segmentation as s  # noqa: E402


@pytest.fixture(scope="module")
def indicateurs() -> pd.DataFrame:
    """Trois groupes bien séparés de 200 personnes, avec les colonnes que lit le modèle."""
    rng = np.random.default_rng(0)
    groupes = []
    for centre in ([5, 1, 50, 1, 1, 5], [300, 1, 500, 3, 8, 4], [100, 4, 2000, 1, 2, 1]):
        g = pd.DataFrame(rng.normal(centre, np.abs(centre) * 0.05 + 0.1, size=(200, 6)),
                         columns=list(s.VARIABLES)).clip(lower=0.1)
        groupes.append(g)
    df = pd.concat(groupes, ignore_index=True)
    df["note_moyenne"] = df.note_moyenne.clip(1, 5)
    df.insert(0, "id_personne", [rng.bytes(16).hex() for _ in range(len(df))])  # comme uuid4().hex
    df["date_reference"] = pd.Timestamp("2018-10-17", tz="UTC")
    return df


def test_renumeroter_rend_les_numeros_et_noms_de_l_ancien(indicateurs):
    ancien = s.entrainer(indicateurs, 3, graine=1)
    ancien["noms_segments"] = {0: "A", 1: "B", 2: "C"}
    nouveau = s.entrainer(indicateurs, 3, graine=2)
    # On force une numérotation différente : rotation des centres du nouveau modèle
    m = nouveau["modele"]
    m.cluster_centers_ = np.roll(m.cluster_centers_, 1, axis=0)
    m.labels_ = (m.labels_ + 1) % 3
    assert (s.predire(ancien, indicateurs) != s.predire(nouveau, indicateurs)).mean() > 0.5

    s.renumeroter(nouveau, ancien, indicateurs)
    assert (s.predire(ancien, indicateurs) == s.predire(nouveau, indicateurs)).all()
    assert nouveau["noms_segments"] == {0: "A", 1: "B", 2: "C"}
    assert nouveau["modele"].labels_.dtype == m.labels_.dtype


def test_renumeroter_refuse_un_autre_k(indicateurs):
    with pytest.raises(ValueError):
        s.renumeroter(s.entrainer(indicateurs, 2), s.entrainer(indicateurs, 3), indicateurs)


def test_echantillon_fixe_ne_depend_que_de_l_identifiant(indicateurs):
    masque = s.echantillon_fixe(indicateurs.id_personne)
    melange = indicateurs.sample(frac=1, random_state=3)
    masque_melange = s.echantillon_fixe(melange.id_personne)
    assert set(indicateurs.id_personne[masque]) == set(melange.id_personne[masque_melange])
    assert 0.1 < masque.mean() < 0.3  # environ une personne sur 5


def test_comparer_meme_modele(indicateurs):
    paquet = s.entrainer(indicateurs, 3)
    scores = s.comparer(paquet, paquet, indicateurs)
    assert scores["part_changement"] == 0
    assert scores["silhouette_ancien"] == scores["silhouette_nouveau"] > 0.5  # groupes bien séparés
    assert scores["tailles_ancien"] == scores["tailles_nouveau"]
    assert abs(sum(scores["tailles_nouveau"].values()) - 1) < 1e-3  # parts arrondies à 4 décimales
