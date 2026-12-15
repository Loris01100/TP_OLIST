# Plan de mise en production du cluster Kafka

## Volume

L'historique compte 99 441 commandes sur 634 jours, soit environ 160 commandes par jour. Le pic est le Black Friday 2017 : 1 176 commandes le 24 novembre, puis 499, 391 et 380 les trois jours suivants. Un événement `commande_validee` pèse de l'ordre de 1 à 2 Ko (les lignes d'articles sont dans le message).

À ce débit, 7 jours de rétention et 3 répliques font moins d'un giga-octet même le jour du pic (1 176 × 2 Ko × 7 × 3 ≈ 50 Mo). Le cluster de formation est donc largement au-dessus du besoin historique. On le dimensionne quand même pour un pic dix fois plus fort (environ 12 000 commandes le jour J, ~500 Mo sur 7 jours répliqués), afin de ne pas retailler les disques le jour où la boutique dépasse le jeu Kaggle.

## Brokers

Trois brokers, comme en local : un peut tomber sans arrêter les écritures (`min.insync.replicas=2`). En production ils sont sur trois machines, trois zones si l'hébergeur en a. Les disques sont dédiés aux journaux (pas le disque du système). 512 Mo de tas par broker suffisent à ce volume ; on montera à 1 Go si le nombre de partitions dépasse la centaine.

Topics : `commandes` (3 partitions, clé `order_id`, rétention 7 jours, réplication 3), `commandes-enrichies`, `indicateurs-minute`, `alertes` sur le même modèle, `commandes-invalides` conservé 14 jours. Création automatique désactivée.

## Sécurité

TLS entre clients et brokers, et entre brokers. Authentification SASL. Droits par topic : la boutique écrit `commandes` et rien d'autre ; `ecrivain_csv` et Flink lisent `commandes` ; Flink écrit les trois topics de sortie ; le dashboard ne lit que ces trois-là. Les messages emportent la ville, l'État, le code postal et l'identifiant de personne, pas le nom ni l'e-mail. L'accès au topic vaut accès à ces données : il reste dans le réseau privé.

## Supervision

Lag des groupes `ecrivain-csv`, `flink-commandes` et `dashboard-admin` (Kafka UI ou l'équivalent). Un lag qui monte sur `ecrivain_csv` veut dire que des CSV n'arrivent plus à Airflow. L'interface Flink : points de contrôle en échec, filigrane en retard, contre-pression. Le bloc santé du dashboard reprend déjà le nombre de fichiers en attente et l'état du job.

## Ce qu'Olist y gagne

L'administrateur voit une commande anormale dans la minute, sans attendre le passage Airflow. Le fichier CSV, et donc tout le batch déjà écrit, ne change pas de format. Un broker ou le TaskManager peut redémarrer sans perdre la commande ni compter deux fois le chiffre de la minute.
