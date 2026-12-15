# Exercice 3 — commandes en temps réel

## Ce qui est en temps réel, et ce qui reste en batch

Le carnet de la demi-journée 3 le disait déjà : seuls les faits qui perdent leur valeur en quelques minutes passent par Kafka. Le chiffre d'affaires des 12 mois, le top des États, le retard de livraison et les segments RFM restent dans PostgreSQL, calculés par Airflow. Kafka et Flink ne portent que trois choses : le fil des commandes qui viennent d'être passées, le total de la minute en cours (par État et par segment), et l'alerte « panier supérieur à 1 000 R$ ».

## Événements

La boutique ne publie qu'un événement utile : `commande_validee`, topic `commandes`, 3 partitions, réplication 3, rétention 7 jours. La clé est `order_id` : une commande reste dans l'ordre dans sa partition, et São Paulo ne remplit pas une seule partition (une clé par État l'aurait fait).

Chaque message contient `id_evenement`, `type`, `version` (1) et `heure_evenement` en UTC, plus le minimum pour le CSV et pour la carte : ville, État, code postal, montant, lignes d'articles. Pas de nom, pas d'e-mail. En local, tout le réseau Docker peut lire le topic : il n'y a pas d'authentification. En production, ce topic serait réservé au rôle boutique (écriture) et aux jobs Flink et `ecrivain_csv` (lecture).

L'inscription et le panier ne sont pas publiés. Ils ne changent pas une décision d'administrateur dans la minute, et ils ajouteraient des données personnelles pour rien.

## Double écriture

Écrire le CSV et publier dans Kafka en même temps laisse une commande confirmée d'un côté et perdue de l'autre. La boutique publie donc seulement dans Kafka (`acks=all`, producteur idempotent). Si Kafka ne confirme pas, la transaction PostgreSQL du registre client est annulée et l'écran affiche une erreur.

`src/ecrivain_csv.py` écrit ensuite le fichier dans `donnees/entrantes/`, au format déjà lu par Airflow. Il ne commit son offset qu'après le `fsync` et le renommage : un plantage avant le commit fait relire le message. Le nom du fichier contient l'id de commande, donc la relecture remplace le même fichier. Un JSON illisible est recopié dans `commandes-invalides` puis commité, pour ne pas bloquer la file.

Flink fait l'équivalent tout seul : l'état et la position de lecture sont dans le point de contrôle (toutes les 10 s), et les topics de sortie sont écrits en exactly-once.

## Le job

`flink/job_temps_reel.sql`, lancé par `flink/lancer_job.sh` dans le JobManager.

- Source : topic `commandes`, heure de l'événement, filigrane à 30 secondes. La boutique écrit l'heure sans millisecondes (`2026-12-15T12:39:33Z`) : on la lit en texte puis `TO_TIMESTAMP`, sinon le champ reste nul et le sink s'arrête. Une commande en retard n'est écartée de sa minute que si le filigrane a déjà dépassé cette minute. Mesuré : la commande de 12:34 (55 R$) est entrée dans sa minute parce qu'elle est arrivée avant ; celle de 12:38 (77 R$), envoyée après, n'apparaît dans aucune minute. La commande avec 20 s de retard est comptée avec celle à l'heure (minute 12:39, 2 commandes, 32 R$). L'enrichissement, lui, garde aussi les retardataires : les quatre messages sont dans `commandes-enrichies`.
- Enrichissement : jointure de consultation (`FOR SYSTEM_TIME AS OF`) vers `client_geo` (position) et `segments_clients` (segment), cache 10 minutes et 10 000 lignes. `client_geo` est indexé par l'ancien `customer_id` de l'historique : une commande nouvelle de la boutique n'y est en général pas. Le segment, lui, est trouvé par `customer_unique_id`. Le cache peut donc afficher un segment vieux de 10 minutes. C'est acceptable : le modèle ne change qu'une fois par semaine, et on évite une requête Postgres par commande.
- Agrégat : fenêtre `TUMBLE` d'une minute, nombre de commandes, chiffre d'affaires et panier moyen, par État et par segment, topic `indicateurs-minute`.
- Alerte : montant supérieur à 1 000 R$, topic `alertes`.

Le dashboard admin lit ces trois topics en SSE (`/admin/flux`). Les tuiles du haut restent celles de `fait_ventes`. Chaque bloc dit d'où il vient.

## Flink, Kafka Streams, Spark, un consommateur Python

Flink SQL décrit le calcul (fenêtre, jointure, alerte) et garde les compteurs dans un état repris après panne grâce aux points de contrôle. La latence est de l'ordre de la fenêtre plus le checkpoint, ici environ une minute pour l'agrégat, quelques secondes pour le fil des commandes. Kafka Streams ferait le même travail dans le processus qui lit Kafka, sans cluster Flink : plus simple à exploiter pour un seul job, moins confortable le jour où le SQL et le dashboard grossissent. Spark Structured Streaming traite par micro-lots : le code ressemble à du batch, la latence se compte en secondes à dizaines de secondes, l'exploitation est celle d'un cluster Spark. Un consommateur Python (`ecrivain_csv`) suffit pour recopier un message dans un fichier, mais les fenêtres, le retard toléré et la reprise sans double compte y sont à écrire à la main, comme on l'a fait pour le CSV.
