# Présentation : qui dit quoi

On change d'orateur toutes les 5 slides. La présentation dure 25 minutes pour 34 slides, soit environ 45 secondes par slide. La procédure technique de la démo est dans [DEMO.md](DEMO.md).

| Orateur | Slides |
|---|---|
| **Orateur 1** · [Nom 1] | 1–5 · 16–20 · 31–34 |
| **Orateur 2** · [Nom 2] | 6–10 · 21–25 |
| **Orateur 3** · [Nom 3] | 11–15 · 26–30 |

Les notes ci-dessous sont des mots-clés, pas un texte à lire.

---

## Orateur 1 · slides 1 à 5

**1. Titre : OLIST**
- présenter l'équipe
- sujet : boutique Olist → dashboard temps réel
- 4 séquences : données, boutique, Airflow, Kafka/Flink

**2. Sommaire**
- 3 demi-journées + journée 4
- démo puis conclusion

**3. DJ1 · Étapes 1-2 : environnement et jeu Olist**
- docker-compose : postgres 16 + jupyter
- secrets dans `.env`, jamais commités
- client_geo : 99 441 lignes
- orders au centre, 9 fichiers
- agréger avant de joindre
- `customer_unique_id`, 1,03 commande/personne

**4. DJ1 · Étape 3 : audit de qualité**
- mesurer avant de corriger
- 121 contrôles, 71 en défaut
- 5 familles : manquantes, doublons, temporel, entre fichiers, aberrantes
- 3 traitements : corriger / filtrer / garder

**5. DJ1 · Étape 4 : règles de nettoyage**
- `src/nettoyage.py`, une fonction par table → (propre, rejets)
- rejeter vs corriger
- dates São Paulo → UTC, Decimal
- 62 tests, 7 s pour 1,4 M lignes
- idempotent, réutilisé par Airflow

## Orateur 2 · slides 6 à 10

**6. DJ1 · Étape 5 : données finales**
- tables de rejets + raison
- prix catalogue = dernier prix
- étoile : `fait_ventes` + 5 dimensions
- contrôle : 15 735 527,03 R$, au centime

**7. DJ1 · Étapes 6-7 : indicateurs et clustering**
- 94 993 personnes
- date de référence 03/09/2018, pas `now()`
- log1p, panier moyen écarté
- KMeans k = 2 à 10 → k = 6 (silhouette 0,297)
- 6 segments nommés, modèle joblib

**8. DJ2 · Étapes 1-2 : pages, comptes, boutique**
- 3 profils : visiteur, client, admin
- FastAPI + Jinja, port 8000
- Argon2id, cookie signé HttpOnly
- validation ville/État = règles du nettoyage

**9. DJ2 · Étape 3 : commande en CSV**
- panier → commande → registre → CSV
- écriture atomique (`.tmp` puis `os.replace`)
- statut « en cours » = jointure registre / commandes

**10. DJ2 · Étape 4 : dashboard admin**
- EXPLAIN ANALYZE : 230 → 75 ms avec l'étoile
- 20 dernières commandes, heure de mise à jour
- chaque élément = question métier + décision

## Orateur 3 · slides 11 à 15

**11. DJ2 · Étape 5 : robot et sécurité**
- robot par HTTP, tirages réalistes + anomalies
- 26 ms par commande, 36 tests
- SQLi, XSS, cookie forgé, force brute → 429, CSRF → 403
- limite : cookie valable 8 h

**12. DJ3 · Étape 1 : Airflow dans le compose**
- standalone, port 8081, LocalExecutor
- métadonnées dans Postgres
- 5 DAG, notions : DAG, tâche, asset, expand…

**13. DJ3 · Étape 2 : DAG d'ingestion**
- toutes les 2 min, `max_active_runs` = 1
- lister → `traiter_fichier.expand` → compte rendu
- idempotent (ON CONFLICT), atomique
- fichiers anormaux → `rejetees/` + raison

**14. DJ3 · Étape 3 : indicateurs et segments**
- déclenché par asset
- recalcule seulement les clients touchés
- dimensions avant les faits, SCD type 1 + historique
- 57 s de la commande au segment

**15. DJ3 · Étape 4 : réentraînement**
- lundi 3 h, même k
- comparer → décider → publier ou garder
- règle : silhouette meilleure ET < 30 % de changements
- pas à chaque commande : segments instables

## Orateur 1 · slides 16 à 20

**16. DJ3 · Étape 5 : DAG qualité**
- toutes les 10 min, 8 contrôles
- essai : ingestion suspendue 15 min → rouge → vert
- seuils en Variables

**17. DJ3 · Étape 6 : fraîcheur**
- 64 s en moyenne (16 à 126 s)
- 80 % = attente du créneau `*/2`
- OK pour le pilotage, pas pour le fil des commandes → journée 4

**18. J4 · Étape 1 : notions**
- Postgres = état, Kafka = événements, Flink = calcul continu, Airflow = orchestration
- topic, partition, offset, ISR, lag, fenêtre, filigrane, checkpoint

**19. J4 · Étape 2 : compose Kafka et Flink**
- 3 brokers KRaft, réplication 3, `min.insync.replicas` 2
- auto-création coupée
- Kafka UI 8083, Flink 8082, 4 slots
- connecteurs Kafka, JDBC, Postgres

**20. J4 · Étape 2 : manipulations en ligne de commande**
- 6 partitions × 3 répliques
- même clé → même partition
- groupes de consommateurs, lag, reset offsets
- broker arrêté → nouveau leader
- topic absent → échec

## Orateur 2 · slides 21 à 25

**21. J4 · Étape 3 : temps réel ou batch**
- critère : la valeur baisse-t-elle vite ?
- temps réel : fil des commandes, alertes > 1 000 R$, totaux par minute
- batch : CA, saison, segments
- restitution : choix contesté

**22. J4 · Étape 3 : événements**
- un seul : `commande_validee`
- clé `order_id`, 3 partitions, 7 jours
- id, type, version, heure UTC
- pas de nom ni d'e-mail

**23. J4 · Étape 4 : Kafka, source unique**
- fin de la double écriture
- boutique → Kafka (acks=all, idempotence)
- Flink → SSE → dashboard
- `ecrivain_csv` → CSV → Airflow inchangé

**24. J4 · Étape 4 : job Flink, ni perte ni doublon**
- source → enrichir → agréger → détecter → tenir
- filigrane 30 s, cache 10 min, TUMBLE 1 min
- commit après le fichier, topic des invalides
- checkpoints 10 s, exactly-once
- SSE `/admin/flux`

**25. J4 · Étape 5 : surveiller et pannes**
- lag, contre-pression, checkpoints
- TaskManager arrêté → reprise
- 1 broker arrêté → OK
- 2 brokers arrêtés → refus (voulu)

## Orateur 3 · slides 26 à 30

**26. J4 · Étape 5 : latence et débit**
- 64 s → [x] s
- filigrane et checkpoint : latence vs exactitude
- boutique : sûreté avant débit

**27. J4 · Étape 5 : banc producteur**
- 100 000 messages
- acks 0 / 1 / all, linger, compression
- débit, médiane, p99
- retenu : acks=all + idempotence

**28. J4 · Étape 5 : parallélisme**
- SP = 42 % → partition chaude si clé = État
- parallélisme Flink 1 suffit
- 4e consommateur inutile (3 partitions)

**29. J4 · Étape 5 : optimiser les requêtes**
- EXPLAIN Flink et Postgres
- cache de jointure, mini-lots, TTL de l'état
- jointure de consultation plutôt qu'entre flux

**30. J4 · Étape 5 : 8 bonnes pratiques**
- auto-création coupée, acks=all, clé `order_id`
- commit après effet, topic des invalides
- exactly-once, cache borné, batch quand ça suffit

## Orateur 1 · slides 31 à 34

**31. J4 · Étape 6 : plan de cluster**
- 160 commandes/j, pic 1 176 (Black Friday)
- ≈ 50 Mo sur 7 j, prévu ×10
- 3 brokers, sécurité, supervision

**32. Démonstration** : voir la section suivante.

**33. Conclusion**
- construit : données → boutique → Airflow → Kafka/Flink
- retenu : une seule source, mesurer avant d'optimiser
- 64 s → [x] s
- limites et suite

**34. Obrigado**
- questions

---

## Démo (5 min) · slide 32

Préparation : pile démarrée et job Flink `RUNNING`. Les onglets sont ouverts : boutique, `/admin`, Airflow, `/admin/clients`.

1. **Inscription** : un nouveau client, ville `sao paulo` / `SP`.
2. **Commande** : 2 ou 3 produits → panier → paiement → *Commander*.
3. **Dashboard admin, sans recharger** : la commande apparaît dans « En direct », segment « inconnu ».
4. *(facultatif)* **Panier > 1 000 R$** : le compteur d'alertes monte.
5. **Airflow** : `olist_ingestion_commandes` charge le CSV, puis les assets déclenchent les segments et l'étoile.
6. **`/mes-commandes`** : le statut passe de « en cours » à « validée ».
7. **`/admin/clients`** : le client a un segment.
8. **Dashboard, recharger** : la commande est dans les 20 dernières, côté batch.
9. **Conclure** : temps réel en secondes, batch en moins de 2 min.

En attendant Airflow (≈ 1 min), montrer Kafka UI : le message est dans le topic `commandes`, le lag est à 0.
