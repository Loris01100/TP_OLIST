# Bilan : parties complétées (demi-journée 1 étape 5, demi-journée 3 étapes 4 à 6)

Ce document résume ce qui a été ajouté pour terminer les demi-journées 1 à 3. Le détail des décisions, des
justifications et des mesures est dans [CARNET](../Carnet.md), aux sections du même nom. La journée 4 (Kafka et
Flink) n'est pas traitée ici.

## Ce qui a été fait

| Partie du TP | Livrable | Fichiers |
|---|---|---|
| D1 étape 5 : données finales | schéma SQL des tables nettoyées et des rejets, chargement reproductible, modèle en étoile, contrôle du chiffre d'affaires | `sql/schema.sql`, `sql/etoile.sql`, `src/donnees_finales.py` |
| D3 étape 4 : réentraînement | DAG hebdomadaire avec comparaison, branche publier / garder, historique des modèles | `dags/olist_reentrainement.py`, `src/segmentation.py`, `sql/segments.sql` (`historique_modeles`) |
| D3 étape 5 : qualité | DAG toutes les 10 min, 8 contrôles, seuils dans des Variables Airflow | `dags/olist_qualite.py` |
| D3 étape 6 : fraîcheur | outil de mesure clic → dashboard et décomposition du délai | `src/mesurer_fraicheur.py`, `docs/fraicheur_mesure.csv` |
| Tests | renumérotation des segments, échantillon fixe, comparaison de modèles | `tests/test_segmentation.py` (66 tests au total, tous verts) |

Petites modifications associées :
- `dags/olist_ingestion_commandes.py` : `map_index_template`, chaque tâche dynamique porte le nom de son fichier ;
- `src/amorcer_segmentation.py` : recopie les segments dans `dim_client` dès l'amorçage ;
- `boutique/init.sql` : le message d'erreur renvoie vers `src/donnees_finales.py` ;
- `Dockerfile.airflow` et `Dockerfile.jupyter` : `scikit-learn==1.7.2` épinglé dans les deux images.

## Demi-journée 1, étape 5 : les données finales

- **Un script remplace le notebook perdu.** Le premier chargement avait été fait dans un notebook jamais
  versionné. `src/donnees_finales.py` refait tout en 40 s : CSV bruts → `nettoyer_tout` → tables finales +
  `rejets_<table>` (une transaction, `COPY`) → étoile → contrôle.
- **Validé contre la base en service.** On l'a lancé sur une base vide et comparé, table par table, à la base
  existante : 19 tables sur 19 identiques. Deux écarts voulus : les rejets gardent le texte brut du CSV, et le
  frais de port catalogue de 298 produits diffère d'un centime (médiane exacte en `Decimal` au lieu d'un
  flottant).
- **Choix des colonnes.** Le tableau colonne par colonne est dans le carnet. Colonnes écartées :
  - `review_id` ;
  - le titre des avis (vide à 88 %) ;
  - longueurs du nom et de la description, nombre de photos des produits.

  Geolocation est agrégée : un point médian par code postal, plus une table des villes.
- **Prix catalogue** = dernier prix pratiqué ; **frais de port** = médiane des frais payés.
- **Étoile** : `fait_ventes` au grain de l'article, 5 dimensions (date à São Paulo, client, produit, vendeur,
  paiement).
- **Contrôle** : 15 735 527,03 R$ et 112 101 lignes des deux côtés, au centime et à la ligne près.

## Demi-journée 3, étape 4 : le réentraînement

- Chaque lundi : nouvel entraînement avec le même k, **renumérotation** des segments sur l'ancien modèle
  (algorithme hongrois sur la table de contingence), puis comparaison :
  - silhouette sur un échantillon fixe (≈ 19 000 personnes) ;
  - taille des segments ;
  - part des clients qui changent de segment.
- **Règle** : le modèle est publié si sa silhouette est strictement meilleure et si moins de 30 % des clients
  changent de segment. Sinon, une alerte est écrite dans les journaux. Chaque modèle est enregistré daté dans
  `modeles/` et historisé dans `historique_modeles`.
- **Essais** :
  - **Données stables** : le modèle est refusé, il est identique (0,01 % de changements).
  - **Modèle « vieilli »** (entraîné sur les clients d'avant 2018) : le nouveau est bien meilleur (silhouette
    0,293 contre 0,111) mais déplace 40 % des clients. Il est refusé, et l'alerte demande une décision humaine.
  - **Relance avec un seuil de 50 %** : le modèle est publié, 94 999 clients sont resegmentés, l'historique de
    type 2 est mis à jour, et `olist_etoile` est déclenché par l'asset.

## Demi-journée 3, étape 5 : la qualité

Toutes les 10 minutes, une tâche par contrôle, puis un `bilan` qui écrit
`donnees/comptes_rendus/qualite.jsonl` et met l'exécution en échec si un contrôle échoue :

1. aucune commande de la boutique sans article ;
2. aucun montant négatif ;
3. aucun client sans position ;
4. paiements = articles pour les commandes récentes (tolérance 0,01 R$) ;
5. aucun fichier en attente depuis plus de 10 min ;
6. pas plus de 10 rejets par heure ;
7. chiffre d'affaires de l'étoile = celui des tables nettoyées ;
8. aucune ligne de fait sans dimension.

Les seuils se règlent par des Variables Airflow.

**Essai (robot à 10 commandes/min, ingestion suspendue de 08:26 à 08:41)** :

| Exécution de `olist_qualite` | Résultat |
|---|---|
| 08:30 | vert : les fichiers attendent depuis moins de 10 min |
| 08:40 | **rouge**, seul `fraicheur_entrantes` échoue : 47 fichiers en retard sur 142, le plus ancien depuis 14,6 min |
| 08:50 | vert à nouveau : le retard est rattrapé en une exécution, l'étoile est toujours égale aux tables (17 491 203,76 R$) |

À retenir :
- dans Airflow 3, suspendre un DAG fige aussi l'exécution déjà commencée (celle de 08:26 a duré 15 min) ;
- le contrôle `volume_rejets` n'a pas été franchi pendant l'essai : le robot ne produit pas de fichier
  invalide.

## Demi-journée 3, étape 6 : la fraîcheur du dashboard

Robot à 10 commandes par minute, 27 commandes mesurées entre le clic « Commander » et leur apparition dans
les 20 dernières commandes :

| | Moyenne | Min | Max |
|---|---|---|---|
| **Clic → visible sur le dashboard** | **64 s** | **16 s** | **126 s** |
| dont attente du créneau d'ingestion (toutes les 2 min) | 52 s | 3 s | 120 s |
| dont le reste (boutique, démarrage des tâches, nettoyage, chargement, étoile) | ≈ 12 s | | |

**80 % du délai est l'attente du créneau.** Le nettoyage d'un fichier ne prend que 29 ms. Le reste est de
l'orchestration : démarrage des processus et passage d'un DAG à l'autre.

**Acceptable ?** Oui pour tous les indicateurs de pilotage : chiffre d'affaires, panier moyen, retards, CA
mensuel, États, segments. **Non pour les « 20 dernières commandes »**, qui doivent montrer une commande en
direct (anomalie, démonstration). C'est le candidat au temps réel de la journée 4, avec éventuellement les
compteurs du jour.

## Pour rejouer

```
docker compose up -d
docker compose exec jupyter python src/donnees_finales.py --remplacer   # recharge complète (efface les commandes de la boutique)
docker compose exec jupyter python -m pytest -q
# Airflow (http://localhost:8081) : déclencher olist_reentrainement et olist_qualite à la main
docker compose exec jupyter python src/robot_clients.py --url http://boutique:8000 --commandes-par-minute 10 --duree 10
docker compose exec -e BOUTIQUE_ADMIN_EMAIL=… -e BOUTIQUE_ADMIN_MOT_DE_PASSE=… jupyter \
    python src/mesurer_fraicheur.py --url http://boutique:8000 --commandes 20
```

Après un `--remplacer`, il faut relancer `src/amorcer_segmentation.py` : indicateurs et segments sont à
recalculer.
