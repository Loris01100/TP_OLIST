# Exercice 4 — performances

Le nom du fichier reprend la faute du sujet (`exerice4`). Les mesures chiffrées se font avec le cluster démarré : `src/bench_producteur.py` pour le producteur, Kafka UI (port 8083) pour le lag, l'interface Flink (port 8082) pour le débit et les points de contrôle. On ne remplit pas ici des chiffres qu'on n'a pas mesurés.

| Goulot | Comment on le voit | Piste | Compromis |
|---|---|---|---|
| Producteur | débit et p99 de `bench_producteur.py`, à comparer à `kafka-producer-perf-test.sh` | `acks=all` + `linger.ms=20` + lz4 pour la boutique | on perd un peu de latence d'envoi, on gagne le débit et on ne perd pas de message |
| Partition chaude | même charge avec une clé par État : la partition de SP reçoit le plus gros | clé = `order_id`, 3 partitions | l'ordre n'est garanti que par commande, ce qui suffit |
| Consommateurs Python | 1, puis 2, puis 3 `ecrivain_csv` dans le groupe `ecrivain-csv`, puis un 4e | s'arrêter au nombre de partitions (3) | un processus de plus ne reçoit rien et ne fait que du rééquilibrage |
| Flink | parallélisme 1, 2, 4 dans l'interface (4 slots) | rester à 1 tant que le débit du robot (30/min) est ridicule devant un slot | au-delà du nombre de partitions, des sous-tâches attendent |
| Fenêtre et checkpoint | filigrane 30 s, checkpoint 10 s : une commande de 5 min est ignorée, une de 30 s est comptée | garder 30 s et 10 s | fraîcheur de la minute contre exactitude ; exactly-once ajoute jusqu'à 10 s |
| Postgres | `EXPLAIN ANALYZE` des requêtes du dashboard (déjà ~75 ms sur l'étoile, noté au carnet) | ne pas recalculer ces requêtes à chaque commande | le temps réel ne remplace pas l'étoile |

## Pourquoi débit et latence ne montent pas ensemble

`linger.ms` et la compression remplissent des lots : le débit monte, chaque message attend le lot. `acks=all` attend deux répliques (`min.insync.replicas=2`) : un broker peut tomber, l'écriture est plus lente. Pour la boutique, on garde `acks=all`, l'idempotence et un linger de 5 ms : une commande perdue est pire qu'une commande confirmée 20 ms plus tard. Pour le job Flink, exactly-once et un checkpoint de 10 s : un chiffre d'affaires compté deux fois est pire qu'une minute affichée avec 10 s de retard.

## Huit pratiques

1. Désactiver la création automatique des topics : un nom mal tapé échoue au lieu de créer un journal vide.
2. `acks=all` et `min.insync.replicas=2` sur 3 répliques : un broker en panne, l'écriture continue ; deux brokers en panne, la boutique refuse la commande.
3. Clé = identifiant de commande, pas l'État : sinon la partition de São Paulo sature (le 24 novembre 2017, SP porte déjà le gros du pic de 1 176 commandes).
4. Commit d'offset seulement après l'effet de bord (le fichier CSV), et un nom de fichier déterministe.
5. Un topic à part pour les messages illisibles, pour qu'un poison message ne bloque pas `ecrivain_csv`.
6. Points de contrôle Flink et exactly-once vers Kafka : la reprise ne double pas les compteurs. C'est Flink qui s'en charge, là où le Python le fait à la main.
7. Cache de la jointure JDBC borné dans le temps : sinon chaque commande relit Postgres, et un cache infini servirait un segment périmé pour toujours.
8. Ne pas mettre en temps réel ce qui se décide à la journée (CA mensuel, retard de livraison, RFM). Le batch Airflow reste la source de ces blocs, le dashboard affiche les deux et dit lequel est lequel.
