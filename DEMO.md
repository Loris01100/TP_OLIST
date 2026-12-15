# Démonstration de la soutenance

La démo dure 5 minutes. Un client s'inscrit et commande. La commande apparaît en direct sur le dashboard administrateur. Quelques minutes plus tard, Airflow l'a intégrée et le client a un segment.

Tout se lance depuis la racine du dépôt. Faire la partie « La veille » au moins une fois. Le jour J, commencer 20 minutes avant de passer.

## Adresses

| Service | Adresse | Sert à |
|---|---|---|
| Boutique | http://localhost:8000 | inscription, panier, commande, `/mes-commandes` |
| Admin | http://localhost:8000/admin/connexion | dashboard (`/admin`), clients et segments (`/admin/clients`) |
| Airflow | http://localhost:8081 | les 5 DAG, l'ingestion toutes les 2 min |
| Flink | http://localhost:8082 | le job temps réel, les checkpoints |
| Kafka UI | http://localhost:8083 | les topics, les messages, le lag des groupes |

## La veille : vérifier que tout est en place

1. **Docker a au moins 12 Go de mémoire.** C'est ce que demande la pile complète.
2. **Le fichier `.env` est rempli.** Il contient :
   - `POSTGRES_PASSWORD` ;
   - `AIRFLOW_UID` (le résultat de `id -u`) ;
   - `BOUTIQUE_SECRET_KEY` (au moins 32 caractères) ;
   - `BOUTIQUE_DB_PASSWORD` ;
   - `BOUTIQUE_ADMIN_EMAIL` et `BOUTIQUE_ADMIN_MOT_DE_PASSE`, pour le compte admin.
3. **Les CSV Olist sont dans `data/`.** Le robot en a besoin.
4. **Construire et démarrer.** Le premier build télécharge les connecteurs Flink.
   ```bash
   docker compose up -d --build
   ```
5. **Si la base est vide** (volume neuf), charger les données puis le premier modèle :
   ```bash
   # client_geo.sql, chargé une fois (demi-journée 1, étape 1)
   docker compose exec -T postgres psql -U olist -d olist < client_geo.sql
   # Tables nettoyées, rejets et modèle en étoile (≈ 40 s)
   docker compose exec jupyter python src/donnees_finales.py
   # Indicateurs et premier modèle, dans le conteneur Airflow (même scikit-learn que les DAG)
   docker compose exec airflow bash -c 'OLIST_DSN="$AIRFLOW_CONN_OLIST_POSTGRES" python /opt/airflow/src/amorcer_segmentation.py entrainer --k 6 --publier --noms "Récents,Gros paniers à crédit,Petits paniers comptant,Fidèles,Mécontents,Paniers multi-articles"'
   ```
   Si `amorcer_segmentation.py explorer` donne un autre ordre de segments, adapter `--noms`.
6. **Faire une répétition complète** de la partie « La démo », chronomètre en main.

## Le jour J : démarrer la pile

```bash
docker compose up -d
docker compose ps
```

Attendre que :
- `kafka-init`, `boutique-init-db` et `airflow-init-db` soient `Exited (0)`. Ce sont des tâches lancées une fois ;
- `postgres`, `kafka1`, `kafka2`, `kafka3` et `airflow` soient `(healthy)` ;
- les autres services soient `Up`.

Compter 1 à 2 minutes, et plus pour Airflow.

Vérifier Kafka : il doit y avoir 3 votants et un leader, et les 5 topics.

```bash
docker compose exec kafka1 /opt/kafka/bin/kafka-metadata-quorum.sh --bootstrap-server localhost:29092 describe --status
docker compose exec kafka1 /opt/kafka/bin/kafka-topics.sh --bootstrap-server localhost:29092 --list
# attendu : alertes, commandes, commandes-enrichies, commandes-invalides, indicateurs-minute
```

## Le jour J : lancer le job Flink

Le job ne survit pas à un `docker compose down` : il faut le relancer à chaque démarrage.

```bash
docker compose exec jobmanager bash /opt/olist/flink/lancer_job.sh
```

Ouvrir ensuite http://localhost:8082 › *Running Jobs*. Un job doit être `RUNNING`.

- **Ne pas lancer le script deux fois** : on aurait deux jobs et des doublons. En cas de doute, annuler le job en trop dans l'interface (*Cancel Job*).
- **Le job relit `commandes` depuis le début** (`earliest-offset`). Le lancer avant d'ouvrir le dashboard, pour que la relecture soit finie.

## Le jour J : vérifier le reste de la chaîne

```bash
# ecrivain_csv doit écrire « En attente de commandes »
docker compose logs --tail 5 ecrivain-csv
# la boutique a démarré sans erreur (et a créé le compte admin au premier démarrage)
docker compose logs --tail 20 boutique
```

Dans Airflow (http://localhost:8081), vérifier :
- que les 5 DAG sont actifs (pas en pause) : `olist_ingestion_commandes`, `olist_indicateurs_segments`, `olist_etoile`, `olist_reentrainement` et `olist_qualite` ;
- que la dernière exécution de `olist_ingestion_commandes` est verte.

Faire ensuite **une commande de test** de bout en bout, sans robot. Elle doit apparaître dans le bloc « En direct » en quelques secondes, puis dans `/mes-commandes` au statut « validée » dans les 2 minutes.

## Onglets à ouvrir avant de passer

1. La boutique, déconnectée, sur la page d'inscription.
2. Le dashboard admin (`/admin`), connecté, défilé jusqu'au bloc « En direct ». Le bloc santé doit afficher « Flink 1 job(s) en cours ».
3. Airflow, sur le DAG `olist_ingestion_commandes` (vue *Grid*).
4. La liste des clients admin (`/admin/clients`).
5. En secours : Kafka UI, sur le topic `commandes` › *Messages*, et Flink, sur le job.

Préparer à l'avance l'e-mail, le mot de passe (10 caractères minimum) et une ville valide, par exemple `sao paulo` / `SP`.

### Robot de trafic (facultatif)

Le robot fait « vivre » le dashboard. Il faut le garder lent pendant la démo : à 30 commandes par minute, la commande du client défile hors de l'écran en moins d'une minute.

```bash
docker compose exec jupyter python src/robot_clients.py --url http://boutique:8000 --clients 10 --commandes-par-minute 5
```

L'arrêter avec Ctrl+C.

## La démo (5 minutes)

| Temps | Action | Ce qu'on montre et ce qu'on dit |
|---|---|---|
| 0:00 | Onglet boutique : inscription d'un nouveau client | Ville et État validés par les mêmes règles que le nettoyage |
| 0:45 | Catalogue → ajouter 2 ou 3 produits → panier → choisir le paiement → **Commander** | La boutique publie `commande_validee` dans Kafka (`acks=all`). Si Kafka ne confirme pas, le client voit une erreur |
| 1:15 | Onglet dashboard admin, sans recharger | La commande apparaît dans le bloc « En direct » : ville, montant, segment. Le segment est « inconnu » : ce client n'a encore jamais été intégré |
| 1:45 | *(facultatif)* Commander un panier de plus de 1 000 R$ | Le compteur d'alertes monte : c'est la règle de détection de Flink |
| 2:00 | Onglet Airflow | `olist_ingestion_commandes` passe toutes les 2 min : `traiter_fichier` charge le CSV écrit par `ecrivain_csv`. Les assets déclenchent ensuite `olist_indicateurs_segments` et `olist_etoile` |
| 3:00 | Onglet boutique › `/mes-commandes` | Le statut passe de « en cours de traitement » à « validée » |
| 3:30 | Onglet `/admin/clients` | Le nouveau client a maintenant un segment |
| 4:00 | Dashboard, recharger la page | La commande est dans les « 20 dernières commandes », côté batch, et l'heure de mise à jour a avancé |
| 4:30 | Conclure | Le temps réel arrive en quelques secondes, le batch en moins de 2 minutes. Chaque bloc dit sa source |

Les tests de la demi-journée 3 donnent 57 s en moyenne entre la commande et le segment, et 99 s au pire. En attendant Airflow, commenter Kafka UI : le message est dans le topic `commandes`, et le lag du groupe `ecrivain-csv` est à 0.

## Si quelque chose ne marche pas

| Symptôme | Cause probable | Que faire |
|---|---|---|
| « La commande n'a pas pu être enregistrée » | Kafka ne répond pas (moins de 2 brokers en vie) | `docker compose ps`, puis `docker compose up -d kafka1 kafka2 kafka3` |
| Rien dans « En direct » | job Flink absent ou en échec | interface 8082 ; relancer `lancer_job.sh` |
| « En direct » vide alors que le job tourne | les sorties exactly-once ne sont visibles qu'au checkpoint (≤ 10 s) ; la page a été ouverte avant le job | attendre 10 s ; recharger le dashboard |
| La commande reste « en cours de traitement » | `ecrivain-csv` arrêté, ou ingestion en pause | `docker compose logs ecrivain-csv` ; vérifier que `donnees/entrantes/` se vide ; dans Airflow, *Trigger* le DAG d'ingestion à la main |
| Le client n'a pas de segment | `olist_indicateurs_segments` n'a pas encore tourné | il suit l'ingestion par asset ; attendre une exécution de plus |
| Bloc santé « Flink injoignable » | le JobManager redémarre | `docker compose restart jobmanager taskmanager`, puis relancer le job |

**Plan B** : si la pile ne répond pas le jour J, présenter avec les slides de la journée 4. Montrer aussi les captures de la répétition. Faire ces captures la veille : dashboard « En direct », Airflow, `/admin/clients`.

## À éviter juste avant la démo

- **Ne pas lancer `src/bench_producteur.py`.** Il écrit 100 000 messages factices dans `commandes`. `ecrivain_csv` les rejetterait vers `commandes-invalides`, et Flink les relirait.
- **Ne pas lancer `docker compose down -v`.** Cela efface la base, les topics et les checkpoints.
- **Ne pas lancer `src/donnees_finales.py --remplacer`.** Cela efface les commandes de la boutique.

## Après la démo

```bash
docker compose down        # arrête tout, garde les volumes (base, topics)
```
