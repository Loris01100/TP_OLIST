# Présentation : qui dit quoi

Le diaporama est [Soutenance_Olist_20min.pptx](Soutenance_Olist_20min.pptx) : 20 slides pour 20 minutes. On change d'orateur toutes les 5 slides. La démo prend 4 minutes, il reste donc environ 45 secondes par slide. La procédure technique de la démo est dans [DEMO.md](DEMO.md).

| Orateur | Slides |
|---|---|
| **Orateur 1** · Loris | 1–5 · 16–20 |
| **Orateur 2** · Eduardo | 6–10 |
| **Orateur 3** · Julien | 11–15 |

| Partie | Slides | Temps |
|---|---|---|
| Introduction | 1–2 | 1 min |
| Données | 3–4 | 2 min |
| Boutique | 5–7 | 3 min |
| Airflow | 8–10 | 3 min |
| Kafka et Flink | 11–17 | 6 min |
| Démo | 18 | 4 min |
| Conclusion | 19–20 | 1 min |

Les notes ci-dessous sont des mots-clés, pas un texte à lire. Les 14 slides retirées restent dans [Soutenance_Olist_screens.pptx](Soutenance_Olist_screens.pptx) ; leurs chiffres sont résumés à la fin, pour les questions.

---

## Orateur 1 (Loris) · slides 1 à 5

**1. Titre : OLIST**
- présenter l'équipe
- sujet : boutique Olist → dashboard temps réel
- 4 séquences : données, boutique, Airflow, Kafka/Flink

**2. Sommaire**
- 3 demi-journées + journée 4
- démo puis conclusion

**3. DJ1 · Étape 3 : audit de qualité**
- mesurer avant de corriger
- 121 contrôles, 71 en défaut
- 5 familles : manquantes, doublons, temporel, entre fichiers, aberrantes
- 3 traitements : corriger / filtrer / garder
- dire en une phrase : les règles de nettoyage (`src/nettoyage.py`) sont écrites une fois et réutilisées par Airflow

**4. DJ1 · Étapes 6-7 : indicateurs et clustering**
- 94 993 personnes
- date de référence 03/09/2018, pas `now()`
- log1p, panier moyen écarté
- KMeans k = 2 à 10 → k = 6 (silhouette 0,297)
- 6 segments nommés, modèle joblib

**5. DJ2 · Étapes 1-2 : pages, comptes, boutique**
- 3 profils : visiteur, client, admin
- FastAPI + Jinja, port 8000
- Argon2id, cookie signé HttpOnly
- validation ville/État = règles du nettoyage
- une commande = un fichier CSV déposé pour Airflow (écriture atomique)

## Orateur 2 (Eduardo) · slides 6 à 10

**6. DJ2 · Étape 4 : dashboard admin** *(capture)*
- montrer la capture : tuiles, 20 dernières commandes, heure de mise à jour
- EXPLAIN ANALYZE : 230 → 75 ms avec l'étoile
- chaque élément = question métier + décision

**7. DJ2 · Étape 5 : robot et sécurité**
- robot par HTTP, tirages réalistes + anomalies
- 26 ms par commande, 36 tests
- SQLi, XSS, cookie forgé, force brute → 429, CSRF → 403
- limite : cookie valable 8 h

**8. DJ3 · Étape 2 : DAG d'ingestion** *(capture Airflow)*
- toutes les 2 min, `max_active_runs` = 1
- lister → `traiter_fichier.expand` → compte rendu
- capture : 12 commandes du robot, une tâche chacune
- idempotent (ON CONFLICT), atomique
- fichiers anormaux → `rejetees/` + raison

**9. DJ3 · Étape 4 : réentraînement** *(capture du graphe)*
- lundi 3 h, même k
- comparer → décider → publier ou garder
- règle : silhouette meilleure ET < 30 % de changements
- essai : modèle « vieilli », 40 % de changements → refusé
- pas à chaque commande : segments instables

**10. DJ3 · Étape 6 : fraîcheur**
- 64 s en moyenne (16 à 126 s)
- 80 % = attente du créneau `*/2`
- OK pour le pilotage, pas pour le fil des commandes → journée 4

## Orateur 3 (Julien) · slides 11 à 15

**11. J4 · Étape 2 : le cluster Kafka** *(capture Kafka UI)*
- 3 brokers KRaft, réplication 3, `min.insync.replicas` 2, auto-création coupée
- capture : 3 brokers, toutes les répliques synchronisées
- clé `sp` → toujours partition 0, dans l'ordre
- broker coupé : nouveau leader en 11 s, rien de perdu
- topic absent → erreur, rien de créé

**12. J4 · Étape 3 : temps réel ou batch**
- critère : la valeur baisse-t-elle vite ?
- temps réel : fil des commandes, alertes > 1 000 R$, totaux par minute
- batch : CA, saison, segments
- objection attendue : CA du jour en temps réel ? → non, décision au jour, étoile en 75 ms

**13. J4 · Étape 4 : Kafka, source unique**
- fin de la double écriture
- un seul événement : `commande_validee`, clé `order_id`
- boutique → Kafka (acks=all, idempotence)
- Flink → SSE → dashboard
- `ecrivain_csv` → CSV → Airflow inchangé

**14. J4 · Étape 4 : job Flink**
- source → enrichir → agréger → détecter → tenir
- filigrane 30 s, cache 10 min, TUMBLE 1 min
- correctif : heure lue en texte → `TO_TIMESTAMP` (sinon nulle, le sink plantait)
- commit après le fichier, topic des invalides
- checkpoints 10 s, exactly-once

**15. J4 · Étape 5 : surveiller et pannes**
- lag, contre-pression, checkpoints
- TaskManager coupé → RUNNING en 52 s, 16 checkpoints restaurés
- broker 3 coupé → leader 1 en 11 s, écriture OK
- 2 brokers coupés → `Message timed out`, refus (voulu)

## Orateur 1 (Loris) · slides 16 à 20

**16. J4 · Étape 5 : latence et débit** *(capture Flink)*
- 64 s → 2,9 s
- capture : 543 checkpoints réussis, 0 échec
- boutique : sûreté avant débit (acks=all) ; Flink : exactly-once

**17. J4 · Étape 5 : 8 bonnes pratiques**
- auto-création coupée, acks=all, clé `order_id`
- commit après effet, topic des invalides
- exactly-once, cache borné, batch quand ça suffit
- citer la mesure de chaque carte

**18. Démonstration** : voir la section suivante.

**19. Conclusion**
- construit : données → boutique → Airflow → Kafka/Flink
- retenu : une seule source, mesurer avant d'optimiser
- 64 s → 2,9 s (commande → événement enrichi)
- limites : robot pas au max, parallélisme 2 et 4 non mesurés, client_geo sans les nouveaux clients

**20. Merci · questions**
- questions

---

## Démo (4 min) · slide 18

Préparation : pile démarrée et job Flink `RUNNING`. Les onglets sont ouverts : boutique, `/admin`, Airflow, `/admin/clients`.

1. **Inscription** : un nouveau client, ville `sao paulo` / `SP`.
2. **Commande** : 2 ou 3 produits → panier → paiement → *Commander*.
3. **Dashboard admin, sans recharger** : la commande apparaît dans « En direct », segment « inconnu ».
4. **Airflow** : `olist_ingestion_commandes` charge le CSV, puis les assets déclenchent les segments et l'étoile.
5. **`/admin/clients`** : le client a un segment.
6. **Conclure** : temps réel en secondes, batch en moins de 2 min.

En attendant Airflow (≈ 1 min), montrer Kafka UI : le message est dans le topic `commandes`, le lag est à 0.

Si le temps manque, passer l'alerte > 1 000 R$, `/mes-commandes` et le rechargement du dashboard.

---

## Si le jury demande (slides retirées)

- **Environnement** : postgres 16 + jupyter, secrets dans `.env` ; `customer_unique_id`, 1,03 commande par personne.
- **Nettoyage** : une fonction par table → (propre, rejets) ; 62 tests, 7 s pour 1,4 M lignes ; idempotent.
- **Données finales** : étoile `fait_ventes` + 5 dimensions ; contrôle 15 735 527,03 R$ au centime.
- **Commande en CSV** : `.tmp` puis `os.replace` ; statut « en cours » = jointure registre / commandes.
- **Airflow** : standalone, port 8081, LocalExecutor, métadonnées dans Postgres, 5 DAG.
- **Segments** : déclenchés par asset, seulement les clients touchés, 57 s de la commande au segment.
- **DAG qualité** : 8 contrôles toutes les 10 min ; ingestion suspendue 15 min → rouge puis vert.
- **Topics** : 3 partitions, 3 répliques, 7 jours ; invalides 14 jours ; ni nom ni e-mail dans les messages.
- **Banc producteur** : acks=0 208 000 msg/s ; acks=all 174 000 ; lz4 divise le disque par 4 ; perf-test officiel 93 197 msg/s.
- **Parallélisme** : SP = 42 % des clients → partition chaude si clé = État ; parallélisme Flink 1 suffit.
- **Requêtes** : index sur les 20 dernières commandes 200 → 11,5 ms ; consultations → 0,07 ms.
- **Plan de cluster** : 160 commandes/jour, pic 1 176 (Black Friday), ≈ 50 Mo sur 7 jours, prévu ×10.
