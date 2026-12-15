# Exercice 4 — performances

Le nom du fichier reprend la faute du sujet (`exerice4`). Mesures du 15 décembre, sur le cluster local (3 brokers). `src/bench_producteur.py` envoie 100 000 messages sur le topic `bench` (3 partitions, réplication 3). Le disque est la somme des trois répliques.

| acks | linger.ms | compression | Débit (msg/s) | Médiane (ms) | p99 (ms) | Disque (Ko) |
|---|---|---|---|---|---|---|
| 0 | 0 | none | 208 190 | 1,8 | 322 | 12 432 |
| 1 | 0 | none | 127 986 | 181 | 594 | 12 228 |
| all | 0 | none | 174 297 | 520 | 543 | 10 440 |
| all | 20 | none | 109 019 | 526 | 893 | 10 440 |
| all | 20 | lz4 | 122 355 | 576 | 785 | 2 592 |
| all | 20 | zstd | 82 033 | 697 | 1 199 | 1 872 |

L'outil officiel `kafka-producer-perf-test.sh`, même topic, `acks=all`, linger 20, lz4, messages de 15 octets : 93 197 msg/s, moyenne 347 ms, médiane 356 ms, p99 795 ms.

Ces médianes sont celles d'un flot de 100 000 messages. Une commande isolée de la boutique n'attend pas une demi-seconde côté Kafka : le robot, à 30 commandes par minute, mesure 542 ms en moyenne pour `POST /commande` (max 558 ms), et un message enrichi est sorti en 2,9 s.

Clé `SP` sur 100 000 messages : 100 000 / 0 / 0 sur les trois partitions, 174 000 msg/s. Clé différente à chaque message : 33 453 / 33 323 / 33 224, 177 000 msg/s. Le débit ne bouge pas à ce volume. Le coût est ailleurs : une seule partition, donc un seul leader et un seul consommateur du groupe, porte tout. C'est ce qui arriverait avec une clé par État, São Paulo en tête.

| Goulot | Ce qu'on a mesuré | Piste gardée | Compromis |
|---|---|---|---|
| Producteur | lz4 : 2 592 Ko au lieu de 10 440 Ko, 122 355 msg/s contre 109 019 sans compression (acks=all, linger 20) | `acks=all`, linger 5 ms, pas de compression sur la boutique : une commande à la fois, le lot ne sert à rien | zstd est plus petit (1 872 Ko) mais plus lent (82 033 msg/s, p99 1,2 s) |
| Partition chaude | clé `SP` : 100 000 / 0 / 0. Clé unique : environ 33 000 par partition. Débit identique, ~175 000 msg/s | clé = `order_id` | l'ordre n'est garanti que par commande |
| Consommateurs | à 30 commandes/min, un seul `ecrivain_csv` a un lag de 0. Sur le topic `essai`, deux consommateurs se partagent les partitions ; quand l'un s'arrête, l'autre prend les six | un processus, le topic `commandes` n'a que 3 partitions | un quatrième processus ne recevrait rien |
| Flink | le job tourne à parallélisme 1, 4 slots libres. À 30 commandes/min le lag reste 0. Un point de contrôle : 95 ms, 11 Ko | rester à 1 | on n'a pas relancé le job à 2 puis à 4 : le robot ne sature pas un slot |
| Fenêtre | commande à 20 s de retard comptée (minute 12:39, 2 commandes). Commande de 5 min comptée seulement si elle arrive avant le filigrane ; après, elle disparaît de l'agrégat | filigrane 30 s, checkpoint 10 s | une minute juste plutôt qu'une minute affichée trop tôt |
| Postgres | les tuiles du dashboard restent sur l'étoile (~75 ms, déjà noté au carnet) | ne pas les recalculer à chaque commande | le temps réel ne remplace pas le batch |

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
