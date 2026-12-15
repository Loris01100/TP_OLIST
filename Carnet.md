# Décisions prises, justifications et indicateurs chiffrés

## Demi-journée 1 — Étape 2 : comprendre le jeu Olist

Tout le travail d'exploration est dans le notebook
[notebooks/01_comprendre_olist.ipynb](notebooks/01_comprendre_olist.ipynb). Ici, on raconte ce qu'on a
regardé, ce qu'on a trouvé et ce qu'on en retient pour la suite.

### Premier contact avec les fichiers

On a commencé simplement : ouvrir les 9 CSV avec `pd.read_csv` et regarder leur taille, leurs colonnes
et quelques lignes. Petite précaution dès le chargement : on lit les codes postaux en texte et pas en
nombre. Ce sont des identifiants, et en entier on perdrait le zéro du début (`01037` deviendrait `1037`).

Ce qui ressort tout de suite, c'est que `orders` est le centre de tout. Les autres tables tournent
autour :

| Fichier | Lignes | Ce qu'on y trouve |
|---|---:|---|
| orders | 99 441 | une ligne par commande, avec son statut et 5 dates |
| customers | 99 441 | le client de chaque commande |
| order_items | 112 650 | les articles de chaque commande (prix, frais de port) |
| order_payments | 103 886 | le ou les paiements d'une commande |
| order_reviews | 99 224 | l'avis laissé par le client (note de 1 à 5, commentaire) |
| products | 32 951 | le catalogue : catégorie, poids, dimensions |
| sellers | 3 095 | les vendeurs et leur localisation |
| geolocation | 1 000 163 | des points GPS par code postal |
| product_category_name_translation | 71 | la traduction des catégories en anglais |

geolocation nous a surpris par sa taille : un million de lignes, alors qu'il n'y a qu'environ 19 000
codes postaux différents. On y revient plus bas.

### Comment les tables sont liées

Pour chaque table, on a d'abord cherché sa clé, c'est-à-dire la colonne qui identifie une ligne de façon
unique. Ensuite on a vérifié que les liens entre tables tiennent vraiment, en mesurant la part des
identifiants qu'on retrouve de l'autre côté.

```
                    product_category_name_translation
                                 │ product_category_name
                                 ▼
 geolocation ─zip─ customers   products ◄─product_id─┐
     │               │ customer_id                   │
     │               ▼ (1 pour 1)                    │
     │            orders ──order_id (1 pour n)──► order_items ──seller_id──► sellers ─zip─ geolocation
     │               │
     │               ├──order_id (1 pour n)──► order_payments
     │               └──order_id (1 pour n)──► order_reviews
```

Bonne nouvelle : l'intégrité est presque parfaite. Tous les articles, paiements et avis pointent vers une
commande qui existe, et tous les articles vers un produit et un vendeur connus. Les seuls trous :

- 775 commandes n'ont aucun article. En regardant leur statut, on comprend pourquoi : ce sont presque
  toutes des commandes `unavailable` (603) ou `canceled` (164).
- 1 commande n'a pas de paiement.
- 768 commandes n'ont pas d'avis, ce qui est normal puisque l'avis est facultatif.
- 2 catégories n'ont pas de traduction : `pc_gamer` et `portateis_cozinha_e_preparadores_de_alimentos`.
- Environ 0,3 % des codes postaux clients et vendeurs n'existent pas dans geolocation.

En creusant, on est tombés sur quatre pièges qui vont conditionner tout le reste.

**1. `customer_id` ne désigne pas une personne.** On pensait au départ que c'était l'identifiant du
client, mais il y en a exactement un par commande. La vraie personne, c'est `customer_unique_id` :
96 096 personnes pour 99 441 commandes. 2 997 personnes ont commandé plusieurs fois, dont une 17 fois.
Si on avait fait le RFM sur `customer_id`, tout le monde aurait eu une fréquence de 1. On travaillera
donc sur `customer_unique_id`.

**2. Un même avis peut être rattaché à plusieurs commandes.** `review_id` apparaît 814 fois en double,
toujours avec la même note. La vraie clé est donc le couple (`review_id`, `order_id`).

**3. geolocation n'a pas de clé.** Il y a en moyenne 53 points par code postal, et 261 831 lignes sont
des copies exactes d'autres lignes. Si on la joignait telle quelle aux clients, chaque client serait
démultiplié.

**4. Les jointures directes dupliquent les lignes.** 9 803 commandes ont plusieurs articles, 2 961 ont
plusieurs paiements, 547 ont plusieurs avis. Si on joint orders, items et payments d'un coup, une commande
à 3 articles et 2 paiements devient 6 lignes, et le chiffre d'affaires est faux. La solution : résumer
chaque table avant de la joindre (voir plus bas).

### Ce qui compte dans les colonnes

On a ensuite passé les colonnes une par une, en se demandant à chaque fois quelle information est
vraiment utile et ce qui cloche.

**Les commandes (orders)**

Le statut est essentiel : 97 % des commandes sont `delivered`, le reste est annulé, indisponible ou
encore en cours. Une commande annulée n'est pas une vente, donc il faudra choisir ce qu'on compte comme
vente réelle.

Les dates ne sont pas très parlantes en elles-mêmes, mais on peut en tirer ce qui intéresse vraiment la
direction : le délai de livraison (environ 10 jours en médiane) et le retard (8 % des commandes livrées
arrivent après la date promise). On s'attend à ce que le retard joue sur la satisfaction.

Les données couvrent de septembre 2016 à octobre 2018. Attention cependant : 2016 ne compte que
329 commandes, et septembre–octobre 2018 seulement 20. Le début et la fin de l'extraction sont presque
vides, ce qui faussera les courbes mensuelles si on n'y fait pas attention.

Côté incohérences, on a trouvé 166 commandes confiées au transporteur avant même d'avoir été achetées,
23 livrées avant d'être remises au transporteur, 8 marquées « livrées » sans date de livraison, et
6 non livrées qui ont pourtant une date de livraison. Les dates manquantes (environ 3 000 au total)
concernent surtout des commandes pas encore livrées, donc elles sont logiques.

**Les articles (order_items)**

C'est là que se trouve l'argent : `price` (de 0,85 à 6 735 R$, 75 R$ en médiane) et `freight_value`
(les frais de port). On a d'abord cru que `order_item_id` était une quantité, mais c'est en fait un
numéro de ligne. Acheter trois fois le même produit donne trois lignes (on a compté 10 225 répétitions).
La quantité se retrouve donc en comptant les lignes.

**Les paiements (order_payments)**

Trois paiements sur quatre se font par carte de crédit, environ un sur cinq par boleto, le reste en bon
d'achat ou carte de débit. 3 paiements ont un type `not_defined`. Les échéances vont de 1 à 24, sauf
2 paiements à 0 échéance, ce qui n'a pas de sens. 9 paiements valent 0 R$, ce sont souvent des bons
d'achat.

On a aussi vérifié que ce que le client paie correspond au prix des articles plus le port. C'est le cas
presque partout, sauf pour 249 commandes où l'écart dépasse 1 R$, probablement à cause des intérêts du
paiement en plusieurs fois ou des bons d'achat. Il faudra donc choisir une seule source pour les montants.

**Les avis (order_reviews)**

La note (moyenne 4,1 sur 5) est l'information qui nous intéresse : c'est la satisfaction. Les
commentaires sont souvent vides (88 % sans titre, 59 % sans message), ce qui est normal puisqu'ils sont
facultatifs. Pour le clustering, le texte ne nous servira pas, mais savoir si le client a pris le temps
de commenter peut être intéressant. Détail étrange : 74 avis sont datés d'avant l'achat.

**Les produits (products)**

610 produits n'ont pas de catégorie. Pour ces mêmes produits, la longueur du nom, celle de la
description et le nombre de photos manquent aussi : ce sont visiblement des fiches incomplètes.
2 produits n'ont pas de dimensions et 4 pèsent 0 g, ce qui est impossible. Les colonnes
`product_name_lenght` et `product_description_lenght` (avec la faute d'origine) décrivent la fiche
produit plutôt que le produit lui-même ; on doute qu'elles servent.

**Les clients et vendeurs**

Les clients viennent des 27 États du Brésil, les vendeurs de 23 États seulement. Les noms de ville des
vendeurs sont un vrai fouillis : `sao paulo / sao paulo`, `sao paulo - sp`, `sbc/sp`, `lages - sc`, et
même un code postal (`04482255`) saisi à la place de la ville. Il faudra les normaliser : minuscules,
sans accents, sans le « / État » à la fin.

**La géolocalisation (geolocation)**

En plus des doublons, 42 points tombent hors du Brésil (jusqu'en Europe ou en Asie d'après les
coordonnées), et une même ville peut être écrite de deux façons (`sao paulo` / `são paulo`). Comme on
dispose déjà de la table `client_geo` qui donne une position par client, geolocation ne nous servira
plus que pour placer les vendeurs.

### Garder l'essentiel : agréger avant de joindre

Pour éviter le piège des lignes dupliquées, on résume chaque table « fille » avec
`groupby(...).agg(...)` pour n'avoir plus qu'une ligne par commande (ou par code postal). Ensuite on
joint avec `validate="one_to_one"`, ce qui fait planter pandas si une jointure duplique des lignes. C'est
un bon garde-fou.

Concrètement :

- **Articles → par commande** : nombre d'articles, nombre de produits différents, nombre de vendeurs,
  total des prix, total du port.
- **Paiements → par commande** : montant payé, nombre de paiements, nombre maximal d'échéances, et le
  moyen de paiement principal (celui qui porte le plus gros montant).
- **Avis → par commande** : note moyenne, nombre d'avis, et si le client a laissé un commentaire.
- **geolocation → par code postal** : on garde la médiane des points situés au Brésil, moins sensible
  aux points aberrants qu'une moyenne. On passe d'un million de lignes à environ 19 000.
- **Commandes → par personne** (`customer_unique_id`) : récence, fréquence, montant total, panier moyen,
  note moyenne. C'est le point de départ du RFM de l'étape 6.

Après toutes ces jointures, on a bien toujours 99 441 commandes, ce qui confirme qu'aucune ligne n'a été
dupliquée.

On a fait un premier essai à l'échelle de la personne, sur les commandes livrées (93 358 personnes) :
la dernière commande remonte en médiane à 218 jours, le montant total médian est de 108 R$ et la note
moyenne de 4,2. Mais la fréquence moyenne est de 1,03 : presque tout le monde n'a commandé qu'une seule
fois. Elle ne permettra donc pas de bien séparer les clients, et il faudra ajouter d'autres indicateurs
(satisfaction, retards subis, catégories achetées, paiement en plusieurs fois…).

### Ce qu'on retient pour la suite

- On raisonne sur `customer_unique_id` dès qu'on parle de clients.
- On agrège toujours avant de joindre, et on vérifie que le chiffre d'affaires reste le même avant et
  après.
- Il faut décider ce qu'est une vente. Notre piste : les commandes `delivered`, peut-être aussi
  `shipped` et `invoiced`.
- Il faut choisir une source pour les montants. Notre piste : `payment_value` pour le RFM, parce que
  c'est ce que le client a vraiment payé, et `price + freight_value` pour le chiffre d'affaires par
  produit ou par vendeur.
- La liste des problèmes à traiter dans l'audit et le nettoyage est déjà longue : dates incohérentes,
  échéances à 0, produits à 0 g ou sans catégorie, catégories non traduites, villes mal écrites, doublons
  et points hors Brésil dans geolocation, avis en double, une commande sans paiement et des commandes sans
  article.

## Demi-journée 1 — Étape 3 : l'audit de qualité

Tout le détail est dans [notebooks/02_audit_qualite.ipynb](notebooks/02_audit_qualite.ipynb). Le principe : **on mesure,
on ne corrige rien**. Chaque contrôle passe par une petite fonction `constat(...)` qui l'enregistre dans un
registre ; à la fin, un seul tableau récapitule les 121 contrôles lancés, dont 71 trouvent au moins une ligne
concernée. On garde aussi les contrôles à 0 : savoir qu'il n'y a ni doublon de `order_id` ni article orphelin, c'est
aussi une information.

Pour les valeurs aberrantes, on utilise la règle de Tukey avec un seuil large (Q1 − 3·IQR, Q3 + 3·IQR) : on cherche
des valeurs *extrêmes*, pas simplement grandes. Mais une valeur extrême n'est pas forcément fausse (un frigo pèse
plus de 6,7 kg), d'où des contrôles « métier » à côté : poids nul, densité impossible, échéances à 0…

### Vue d'ensemble

Nombre de contrôles ayant trouvé un problème, par fichier et par famille :

| Fichier | Manquants | Doublons | Temporel | Entre fichiers | Aberrants |
|---|---:|---:|---:|---:|---:|
| orders | 6 | 0 | 6 | 4 | 2 |
| order_items | 0 | 0 | 1 | 1 | 4 |
| payments | 0 | 1 | — | 2 | 4 |
| reviews | 2 | 3 | 2 | 1 | 1 |
| products | 8 | 0 | — | 1 | 6 |
| customers | 0 | 2 | 1 | 1 | 1 |
| sellers | 0 | 0 | — | 2 | 2 |
| geolocation | 0 | 2 | — | 2 | 3 |
| translation | 0 | 0 | — | 0 | 0 |

« — » : la table n'a pas de date, la famille ne s'applique pas. La table `client_geo` (PostgreSQL) a aussi été
contrôlée : 99 441 lignes, aucune valeur manquante, aucun doublon, chaque `customer_id` retrouvé dans les deux
sens et toutes les positions au Brésil. Rien à signaler.

### orders

- **Manquants** : 160 dates de validation, 1 783 dates de remise au transporteur et 2 965 dates de livraison
  manquent. En croisant avec le statut, presque tout est logique (une commande annulée ou en cours n'a pas de date de
  livraison). Restent anormales les commandes `delivered` sans date de validation (14), sans remise transporteur (2)
  ou sans date de livraison (8).
- **Doublons** : aucun. `order_id` et `customer_id` sont uniques.
- **Temporel** : c'est la table la plus touchée.
  - 1 359 commandes sont remises au transporteur *avant* d'être validées (médiane : 17 h d'avance, jusqu'à 171 jours) ;
  - 166 sont remises au transporteur avant même l'achat ;
  - 23 sont livrées avant la remise au transporteur ;
  - 6 ont une date de livraison sans être `delivered` ;
  - 1 723 sont toujours « en cours » (`shipped`, `invoiced`, `processing`…) plus de 60 jours avant la fin de
    l'extraction : elles ne seront jamais livrées, ce sont en pratique des commandes perdues ou abandonnées ;
  - 349 commandes tombent dans des mois quasi vides (2016-09, 2016-10, 2016-12, 2018-09, 2018-10).

  Aucune commande n'est validée ou livrée avant l'achat, ni avec une date estimée antérieure à l'achat.
- **Entre fichiers** : 775 commandes sans article, 1 sans paiement, 768 sans avis. Parmi les commandes sans article,
  1 est pourtant `shipped` : c'est la seule vraiment incohérente, les autres sont annulées ou indisponibles.
- **Aberrants** : 306 livraisons prennent plus de 60 jours (jusqu'à 210) et 81 validations arrivent plus d'une semaine
  après l'achat (jusqu'à 188 jours).

### order_items

- **Manquants / doublons** : aucun, et la numérotation `order_item_id` va bien de 1 à n sans trou.
- **Temporel** : 12 articles ont une date limite d'expédition plus de 60 jours après l'achat (jusqu'à presque 3 ans).
- **Entre fichiers** : toutes les clés se retrouvent. En revanche, 549 articles appartiennent à des commandes
  `canceled` ou `unavailable` : ils ne doivent pas compter dans le chiffre d'affaires.
- **Aberrants** : aucun prix nul ou négatif. 4 074 prix dépassent 420 R$ (max 6 735 R$) et 5 538 frais de port dépassent
  45 R$ (max 410 R$) : ce sont des produits chers ou lourds, pas des erreurs. Plus parlant : 383 articles ont des
  frais de port à 0 (livraison offerte ?) et 4 124 coûtent moins cher que leur port.

### payments

- **Manquants / doublons** : aucun sur la clé (`order_id`, `payment_sequential`). Mais 80 commandes ont une
  numérotation avec des trous (souvent un seul paiement numéroté 2, sans paiement 1).
- **Entre fichiers** : 249 commandes ont un total payé qui diffère de plus de 1 R$ du prix + port (de −52 à
  +183 R$) ; 830 paiements concernent des commandes sans article.
- **Aberrants** : 3 types `not_defined`, 2 paiements à 0 échéance, 9 paiements à 0 R$. 4 046 paiements dépassent
  517 R$ (max 13 664 R$), cohérent avec les gros paniers. Aucun paiement en plusieurs fois hors carte de crédit :
  les échéances sont donc fiables.

### reviews

- **Manquants** : 88 % sans titre, 59 % sans message, ce qui est normal (champs facultatifs).
- **Doublons** : aucune ligne en double, et le couple (`review_id`, `order_id`) est bien unique. Mais 814 `review_id`
  sont partagés par plusieurs commandes, et 551 commandes ont plusieurs avis, dont **202 avec des notes
  différentes** : il faudra choisir laquelle garder (la plus récente, ou la moyenne).
- **Temporel** : 64 avis sont créés avant le jour de l'achat (l'étape 2 en comptait 74 en comparant à l'heure près,
  alors que la date de création est toujours à minuit) ; 5 127 avis sont créés avant la livraison effective, ce qui
  s'explique sans doute par l'envoi du questionnaire à la date *estimée*. Aucune réponse n'est antérieure au
  questionnaire.
- **Entre fichiers** : 1 206 avis portent sur des commandes annulées ou indisponibles (note moyenne 1,7 contre 4,1 ailleurs :
  l'avis porte alors sur l'annulation et non sur le produit).
- **Aberrants** : toutes les notes sont entre 1 et 5 ; 682 réponses arrivent plus de 30 jours après le
  questionnaire (jusqu'à 519 jours).

### products

- **Manquants** : les 610 produits sans catégorie sont aussi sans longueur de nom, de description ni nombre de
  photos : ce sont des fiches incomplètes. Les dimensions manquent pour 2 produits (dont 1 qui n'a aucune
  information du tout).
- **Doublons** : aucun.
- **Entre fichiers** : 13 produits ont une catégorie sans traduction (`pc_gamer`,
  `portateis_cozinha_e_preparadores_de_alimentos`). Tous les produits ont été vendus au moins une fois.
- **Aberrants** : 4 produits pèsent 0 g, et 18 ont une densité supérieure à 10 g/cm³ (plus lourds que du fer à volume
  égal, jusqu'à 85 g/cm³) : poids ou dimensions faux. Les 3 073 poids au-dessus de 6,7 kg et les dimensions qui
  dépassent un mètre sont plausibles (meubles, électroménager).

### customers

- **Manquants / doublons** : aucun. `customer_unique_id` se répète, c'est voulu (clients fidèles), mais 250 personnes
  ont plusieurs codes postaux et 39 apparaissent dans plusieurs États (déménagement ou livraison à une autre adresse).
- **Temporel** : 292 commandes sont passées par la même personne à la même seconde qu'une autre : vraisemblablement un
  panier découpé en plusieurs commandes. Pour la fréquence du RFM, il faudra décider si cela compte pour un ou
  plusieurs achats.
- **Entre fichiers** : chaque `customer_id` a sa commande et sa position dans `client_geo` ; 278 codes postaux sont
  absents de geolocation (sans conséquence puisqu'on utilise `client_geo`). L'État déclaré correspond toujours à
  celui du code postal.
- **Aberrants** : codes postaux tous à 5 chiffres, États tous valides, une seule ville mal saisie.

### sellers

- **Manquants / doublons** : aucun.
- **Entre fichiers** : tous les vendeurs ont vendu. 7 codes postaux sont absents de geolocation (vendeurs qu'on ne
  pourra pas placer sur une carte) et 35 vendeurs déclarent un État différent de celui de leur code postal.
- **Aberrants** : 26 villes mal saisies (`sao paulo - sp`, `sbc/sp`, `04482255`,
  `novo hamburgo, rio grande do sul, brasil`…). Une fois normalisées, 17 villes s'avèrent écrites de plusieurs façons
  (`sao paulo` sous 4 formes).

### geolocation

- **Manquants** : aucun.
- **Doublons** : 261 831 lignes entièrement dupliquées (26 %), et 94,5 % des préfixes ont plusieurs points (jusqu'à
  1 146). La table n'a pas de clé.
- **Entre fichiers** : 8 préfixes sont rattachés à plusieurs États ; 4 099 préfixes (22 %) ne servent à aucun client
  ni vendeur.
- **Aberrants** : 42 points hors du Brésil, 1 186 points à plus de 50 km de la médiane de leur préfixe (jusqu'à
  9 534 km), et 45 % des préfixes ont plusieurs orthographes de ville (`embu-guacu` / `embu-guaçu` / `embu guaçu`).

### translation

Rien à signaler : pas de manquant, pas de doublon, toutes les catégories traduites sont utilisées. Le seul problème
est du côté de products (2 catégories absentes du dictionnaire).

### Ce qu'on retient pour le nettoyage

Les problèmes ne se valent pas. On les classe en trois groupes pour l'étape 4 :

1. **Erreurs à corriger ou rejeter** : dates dans le désordre (166 + 1 359 + 23), statuts contradictoires avec les
   dates (8 + 6 + 1), échéances à 0, type `not_defined`, poids à 0 g ou densité impossible, points hors Brésil,
   villes mal saisies.
2. **Faits métier à filtrer selon l'usage** : commandes annulées / indisponibles et leurs articles, paiements et avis ;
   commandes bloquées « en cours » ; mois quasi vides au début et à la fin.
3. **Particularités normales à gérer sans rejeter** : commentaires vides, avis multiples par commande, écarts payé /
   facturé, frais de port nuls, produits lourds ou chers, doublons de geolocation (résolus par l'agrégation par
   préfixe de l'étape 2).

## Demi-journée 1 — Étape 4 : les règles de nettoyage

Les règles sont dans le module [src/nettoyage.py](src/nettoyage.py), pas dans un notebook. Le notebook
[notebooks/03_nettoyage.ipynb](notebooks/03_nettoyage.ipynb) ne fait que les appeler et mesurer leur effet. Les tests
sont dans [tests/test_nettoyage.py](tests/test_nettoyage.py) (`docker compose exec jupyter python -m pytest`, 62 tests).

### Comment le module est construit

- **Une fonction par table** : `nettoyer_commandes`, `nettoyer_articles`, `nettoyer_paiements`, `nettoyer_avis`,
  `nettoyer_produits`, `nettoyer_clients`, `nettoyer_vendeurs`, `nettoyer_geolocalisation`, `nettoyer_traductions`.
  Chacune prend le DataFrame brut et renvoie `(propre, rejets)`. `rejets` contient les lignes **telles qu'elles
  étaient en entrée** (on voit la valeur fautive) avec une colonne `raison_rejet`. Une ligne qui enfreint plusieurs
  règles porte la raison de la première.
- **Rejeter ou corriger.** On rejette une ligne quand elle est inutilisable (identifiant faux, montant illisible,
  type inconnu). Quand seule une valeur est fausse et que le reste de la ligne est bon, on corrige cette valeur
  (souvent en la vidant) et on garde la ligne. Le nombre de corrections par règle est dans `propre.attrs["corrections"]`
  et dans les journaux : Airflow pourra le reprendre dans son compte rendu.
- **Aucune lecture ni écriture de fichier** dans ces fonctions. Les contrôles entre tables passent par des paramètres
  facultatifs (`nettoyer_articles(df, ids_commandes=..., ids_produits=..., ids_vendeurs=...)`) : pour l'historique, on
  donne les identifiants des tables propres ; pour un CSV de la boutique, Airflow donnera ceux de la base.
  `nettoyer_tout(bruts)` enchaîne les 9 tables dans le bon ordre.
- **Les colonnes attendues sont vérifiées** : s'il en manque une, la fonction lève une erreur claire au lieu de
  produire des données fausses. C'est ce qui fera rejeter un CSV mal formé.
- **Les types** : dates lues en heure de São Paulo puis converties en UTC (`datetime64[us, UTC]`) ; montants en
  `Decimal` arrondis au centime (pas de flottant, pour coller au `NUMERIC(10,2)` de PostgreSQL) ; compteurs en
  entiers (`Int64`, qui accepte les valeurs manquantes) ; identifiants et codes postaux en texte.

Deux détails sur les dates. Le Brésil avait une heure d'été jusqu'en 2019 : on ne peut donc pas simplement ajouter
3 heures. Une heure qui n'existe pas (le passage à l'heure d'été se faisait à minuit, minuit devenait 1 h) est décalée
vers l'avant. Une heure qui existe deux fois (au retour à l'heure d'hiver) est lue comme heure d'hiver. Et une date
qui a déjà un fuseau, par exemple une donnée propre relue, est seulement ramenée en UTC : c'est ce qui rend la
conversion idempotente.

### Les règles, problème par problème

| Table | Problème (audit) | Règle | Justification | Effet sur Olist |
|---|---|---|---|---|
| toutes | identifiant qui n'est pas un id Olist | rejet si ce ne sont pas 32 caractères hexadécimaux | la clé est inutilisable, et la boutique doit produire le même format | 0 |
| toutes | clé en double | rejet de la 2ᵉ occurrence et des suivantes, **parmi les lignes valides** | une ligne invalide ne doit pas chasser la bonne ; protège aussi contre un CSV recopié | 0 (hors avis et geolocation) |
| orders | statut inconnu, date d'achat absente | rejet | sans date d'achat, ni récence ni courbe mensuelle | 0 |
| orders | remise au transporteur avant l'achat | date de remise vidée (NaT) | impossible ; la commande reste réelle, seule cette date est fausse | 166 |
| orders | livrée avant la remise au transporteur | date de remise vidée | la date de livraison, vue par le client, sert aux délais et aux retards : on la garde et on sacrifie la moins utile | 23 |
| orders | autre date (validation, livraison, estimation) avant l'achat | date vidée | même raisonnement ; aucune dans Olist mais la règle protège les CSV de la boutique | 0 |
| order_items | prix nul, négatif ou illisible ; port négatif ou illisible | rejet | un article sans prix fausse le chiffre d'affaires | 0 |
| order_items | article d'une commande, d'un produit ou d'un vendeur inconnu | rejet | clé étrangère cassée | 0 |
| payments | type `not_defined` | rejet | les 3 cas valent 0 R$ et portent sur des commandes annulées : aucune information perdue | 3 |
| payments | 0 échéance | remplacé par 1 | payer « en 0 fois » veut dire payer comptant | 2 |
| payments | montant négatif, plusieurs échéances hors carte | rejet | impossible ; aucun cas dans Olist, mais la boutique n'autorise les échéances que par carte | 0 |
| reviews | plusieurs avis pour une commande (202 avec des notes différentes) | on garde le plus récent, les autres sont rejetés | c'est le dernier avis du client ; une moyenne inventerait une note qu'il n'a jamais donnée | 551 |
| reviews | note hors de 1 à 5 ou non entière ; commentaire fait d'espaces | rejet ; commentaire vidé | — | 0 |
| products | catégorie manquante | `sem_categoria` | le catalogue de la boutique est organisé par catégorie : il faut une case pour ces produits | 610 |
| products | poids ou dimension ≤ 0 | valeur vidée | un produit de 0 g n'existe pas ; vider vaut mieux qu'inventer | 4 |
| products | densité > 10 g/cm³ (plus que l'acier) | poids **et** dimensions vidés | on ne sait pas laquelle des quatre valeurs est fausse | 18 |
| products | — | aucun produit n'est rejeté pour ses mesures | rejeter le produit rendrait orphelins les articles qui le citent | — |
| translation | 2 catégories sans traduction | traductions ajoutées, plus `sem_categoria` → `uncategorized` | toutes les catégories doivent pouvoir s'afficher | +3 lignes |
| customers, sellers | villes mal saisies | minuscules, sans accents, sans le « / État » ou « - État » final, sans parenthèse ; `sp` → `sao paulo`, `sbc` → `sao bernardo do campo` | une ville = une seule écriture, sinon les regroupements par ville se dispersent | 34 villes réécrites |
| sellers | « ville » qui est un code postal ou un e-mail | ville vidée, vendeur gardé | le vendeur existe, seule la ville est perdue (le code postal le situe encore) | 2 |
| customers, sellers, geolocation | code postal lu comme nombre | texte sur 5 chiffres, zéro initial remis | `1037` et `01037` sont le même préfixe | 0 (lus en texte) |
| customers, sellers, geolocation | État hors des 27 | rejet | la boutique valide l'État sur la même liste | 0 |
| geolocation | points hors du Brésil | rejet (boîte lat −33,75..5,27, lng −73,99..−28,84) | — | 31 |
| geolocation | lignes en double | rejet, **après** normalisation des villes | `sao paulo` et `são paulo` au même endroit sont le même point | 279 669 |

Bilan : aucune commande, aucun article, aucun client ni produit n'est rejeté. Les seuls rejets sont 3 paiements à
0 R$, 551 avis en surnombre et des points de geolocation. Le chiffre d'affaires est le même avant et après :
15 843 553,24 R$ côté articles (prix + port), 16 008 872,12 R$ côté paiements.

**Correction de l'audit sur les points hors du Brésil.** L'audit en comptait 42 avec une boîte qui s'arrêtait à la
longitude −34. Or 11 de ces points sont à Fernando de Noronha (préfixe 53990, Pernambouc), une île brésilienne à
350 km des côtes. On a élargi la boîte jusqu'à −28,84 pour les garder : il reste 31 vrais points aberrants.

### Ce qu'on a choisi de ne pas toucher

- **Les 1 359 remises au transporteur avant la validation** (médiane : 17 h). On les avait classées en erreurs, mais
  en regardant de plus près, c'est surtout la validation du paiement qui est enregistrée en retard. Nos délais se
  calculent depuis l'achat, pas depuis la validation : on garde les deux dates telles quelles.
- **Les 6 commandes annulées qui ont une date de livraison.** Livrée puis annulée, c'est plausible (retour,
  remboursement). Le statut suffit pour les écarter des ventes.
- **Les dates manquantes logiques** (une commande non livrée n'a pas de date de livraison), les 8 commandes
  `delivered` sans date de livraison (elles ne compteront pas dans les délais), les écarts payé / facturé, les frais de
  port nuls, les produits lourds ou chers, les avis créés avant la livraison : ce sont des particularités normales.
- **Les points de geolocation éloignés de leur préfixe** : la médiane par préfixe, calculée à l'étape 5, les absorbe.
  Les rejeter ici aurait déplacé la médiane et rendu la règle non idempotente.

Les **filtres métier** (commandes annulées ou indisponibles et leurs articles, commandes bloquées « en cours »,
mois quasi vides du début et de la fin) ne sont pas du nettoyage : ces données sont justes, c'est l'usage qui
décide de les compter ou non. On les traite à l'étape 5, au moment de choisir les données finales.

### Idempotence

Relancer `nettoyer_tout` sur les données propres ne rejette rien, ne corrige rien et rend exactement les mêmes
DataFrames (`pd.testing.assert_frame_equal` sur les 9 tables, dans le notebook). Un test pytest le vérifie aussi pour
chaque fonction. Cela tient à la façon dont les règles sont écrites : une date vidée ne déclenche plus la règle, une
ville normalisée reste la même, une date déjà en UTC n'est pas décalée une seconde fois. Le nettoyage complet prend
environ 7 s (1,4 million de lignes, dont 1 million pour geolocation).

## Demi-journée 1 — Étape 5 : choisir les données finales

Tout le chargement est fait par [src/donnees_finales.py](src/donnees_finales.py), en une commande :

```
docker compose exec jupyter python src/donnees_finales.py [--remplacer]
```

1. lecture des 9 CSV en texte, puis `nettoyage.nettoyer_tout` (aucune règle dans le script) ;
2. construction des tables finales : renommage, colonnes gardées, et les trois agrégations décrites plus bas ;
3. schéma [sql/schema.sql](sql/schema.sql), puis tables nettoyées et `rejets_<table>` chargées par `COPY` dans
   **une seule transaction** ;
4. modèle en étoile [sql/etoile.sql](sql/etoile.sql) (création et remplissage) ;
5. contrôle : le chiffre d'affaires de `fait_ventes` doit être celui des tables nettoyées.

Durée : 40 à 47 s. Le script refuse de charger si `commandes` n'est pas vide. `--remplacer` vide d'abord les
tables nettoyées, les rejets et l'étoile.

> Le premier chargement avait été fait dans un notebook qui n'a jamais été versionné. Ce script le remplace.
> On l'a validé en le lançant sur une base vide (`olist_verif`) et en comparant chaque table, ligne à ligne, à
> la base en service (hors commandes de la boutique). Les 19 tables sont identiques, à deux détails près.
> Les rejets gardent maintenant le texte brut du CSV (`0.00` au lieu de `0.0`). Et 298 produits ont un frais
> de port catalogue différent d'un centime : l'ancien calcul prenait la médiane en flottant (14,865 devenait
> 14,8649… puis 14,86), le script la calcule exactement en `Decimal` (14,87).

### Colonne par colonne

| Table source | Colonne | Gardée ? | Sous quelle forme | Usage | Justification |
|---|---|---|---|---|---|
| orders | order_id | oui | `commandes.id_commande` char(32) | B, D, C | clé |
| orders | customer_id | oui | `commandes.id_client` | B, D, C | lien vers le client, donc vers la personne |
| orders | order_status | oui | `statut` | B, D, C | filtre des ventes (annulées et indisponibles exclues) ; historique du client |
| orders | order_purchase_timestamp | oui | `date_achat` timestamptz UTC | B, D, C | récence, courbe mensuelle, 20 dernières commandes |
| orders | order_approved_at | oui | `date_validation` | D | peu utilisée, gardée pour d'éventuels délais de paiement |
| orders | order_delivered_carrier_date | oui | `date_remise_transporteur` | D | délai vendeur |
| orders | order_delivered_customer_date | oui | `date_livraison` | D | délai de livraison, retard |
| orders | order_estimated_delivery_date | oui | `date_livraison_estimee` | D | retard = livrée après le jour promis |
| order_items | order_id, order_item_id | oui | `articles.(id_commande, numero_article)` | B, D | clé composée : le grain de `fait_ventes` |
| order_items | product_id, seller_id | oui | `id_produit`, `id_vendeur` | B, D | catégorie vendue, vendeur affecté aux commandes de la boutique |
| order_items | shipping_limit_date | oui | `date_limite_expedition` | — | gardée (coût nul), aucun usage pour l'instant |
| order_items | price, freight_value | oui | `prix`, `frais_port` numeric(10,2) | B, D, C | chiffre d'affaires (prix + port), montant par client, **prix catalogue** |
| payments | les 5 colonnes | oui | `paiements` (`sequence`, `type_paiement`, `echeances`, `montant`) | D, C | moyen de paiement (`dim_paiement`), échéances moyennes du clustering |
| reviews | review_id | **non** | — | — | identifiant technique ; un seul avis gardé par commande, la clé devient `id_commande` |
| reviews | order_id | oui | `avis.id_commande` (clé) | D, C | — |
| reviews | review_score | oui | `note` 1 à 5 | D, C | satisfaction : note moyenne du clustering, `note_avis` des faits |
| reviews | review_comment_title | **non** | — | — | vide à 88,3 % ; quand il existe, 2 mots en médiane (« Ótimo », « Recomendo »). C'est le message qui porte l'information (seuls 1 737 avis ont un titre sans message) |
| reviews | review_comment_message | oui | `commentaire` | — | gardé pour une analyse de texte ultérieure ; pas d'usage aujourd'hui |
| reviews | review_creation_date, review_answer_timestamp | oui | `date_creation`, `date_reponse` | — | permettent de choisir l'avis le plus récent |
| products | product_id | oui | `produits.id_produit` | B, D | clé |
| products | product_category_name | oui | `categorie` (FK `categories`) | B, D | catalogue par catégorie, ventes par catégorie |
| products | product_name_lenght, product_description_lenght | **non** | — | — | longueur d'un texte qu'on n'a pas : aucune information pour la boutique ni l'analyse |
| products | product_photos_qty | **non** | — | — | la boutique affiche une photo factice |
| products | product_weight_g | oui | `poids_g` | B, D | fiche produit (le sujet demande le poids) |
| products | length / height / width | oui | `longueur_cm`, `hauteur_cm`, `largeur_cm` | B | fiche produit ; servent au contrôle de densité |
| products | *(dérivée)* | ajoutée | `prix` = dernier prix pratiqué | B | voir ci-dessous |
| products | *(dérivée)* | ajoutée | `frais_port` = médiane des frais payés | B | voir ci-dessous |
| customers | customer_id, customer_unique_id | oui | `clients.id_client`, `id_personne` | B, D, C | le clustering se fait par personne (`id_personne`) |
| customers | zip_code_prefix, city, state | oui | `code_postal`, `ville`, `etat` | B, D | inscription validée sur les mêmes listes, carte, CA par État |
| sellers | les 4 colonnes | oui | `vendeurs` | B, D | vendeur des articles, `dim_vendeur` |
| geolocation | les 5 colonnes | **agrégées** | `codes_postaux` (un point par préfixe) et `villes` | B, D | 1 million de points pour 19 011 préfixes : on garde la médiane |
| translation | les 2 colonnes | oui | `categories.(categorie, categorie_en)` | B, D | affichage des catégories ; 3 lignes ajoutées par le nettoyage |
| client_geo (fournie) | customer_id, latitude, longitude | oui, telle quelle | jointe dans `dim_client` | D | position exacte des clients historiques sur la carte |

B = boutique, D = dashboard, C = clustering.

### Les trois agrégations

- **Prix catalogue** (`produits.prix`) : le **dernier prix** auquel le produit a été vendu. Un même produit a
  été vendu à plusieurs prix (promotions, hausses) : le dernier est le plus proche d'un « prix du jour ». La
  moyenne ou la médiane inventerait un prix jamais pratiqué. Les 32 951 produits ont été vendus au moins une
  fois : aucun n'est sans prix.
- **Frais de port catalogue** (`produits.frais_port`) : la **médiane** des frais payés pour ce produit. Les
  frais dépendent de la distance entre l'acheteur et le vendeur : il n'y a pas de « dernier » frais pertinent,
  la médiane donne une valeur typique et ignore les envois très lointains.
- **Un point par code postal** (`codes_postaux`, 19 011 lignes) : la médiane de la latitude et de la longitude
  des points du préfixe (insensible aux points mal placés que l'audit avait trouvés), la ville et l'État les
  plus fréquents (à égalité, le premier par ordre alphabétique). Il sert de position aux vendeurs et aux
  clients de la boutique, qui ne sont pas dans `client_geo`.
- **Villes** (`villes`, 6 453 lignes) : toutes les paires (ville, État) citées par un client, un vendeur ou un
  point de geolocation, avec la médiane de leurs points (127 villes n'en ont aucun). La boutique refuse à
  l'inscription une ville absente de cette table.

### Le schéma et les rejets

Les tables nettoyées (`sql/schema.sql`) gardent la forme des fichiers Olist, avec des noms français, des clés
primaires et des clés étrangères : `articles → commandes, produits, vendeurs`, `commandes → clients`,
`paiements → commandes`, `avis → commandes`, `produits → categories`. Il n'y a pas de clé étrangère
`clients.code_postal → codes_postaux` : 279 préfixes de clients n'ont aucun point de geolocation.

Les lignes rejetées par le nettoyage sont gardées dans une table par fichier, **telles qu'elles étaient dans le
CSV** (tout en texte), avec `raison_rejet`, `source` (`olist_kaggle`) et `date_rejet` :

| Table | Lignes | Raison |
|---|---|---|
| `rejets_paiements` | 3 | type de paiement inconnu (`not_defined`, 0 R$) |
| `rejets_avis` | 551 | avis plus ancien pour la même commande |
| `rejets_geolocalisation` | 279 700 | point en double (279 669), point hors du Brésil (31) |
| les 6 autres | 0 | — |

### Le modèle en étoile

```
                          dim_date
                (cle_date AAAAMMJJ, annee_mois,
                 trimestre, jour_semaine, week-end)
                             │
  dim_client ────────┐       │       ┌──────── dim_produit
  (cle_client,       │       │       │         (cle_produit, categorie,
   id_personne,      ▼       ▼       ▼          categorie_en, poids_g)
   ville, etat,   ┌───────────────────────┐
   lat, lng,      │      fait_ventes      │
   segment)       │ grain : 1 article     │
                  │ (id_commande,         │
                  │  numero_article)      │
                  │ prix, frais_port,     │
                  │ montant, statut,      │
                  │ delai_livraison,      │
                  │ en_retard, note_avis  │
                  └───────────────────────┘
  dim_vendeur ───────┘               └──────── dim_paiement
  (cle_vendeur, ville,                         (type_principal,
   etat, lat, lng)                              paiement_echelonne)
```

- **Grain** : un article d'une commande ni annulée ni indisponible. C'est le grain le plus fin qui porte un
  montant, et toutes les questions du dashboard (CA, panier moyen, catégories, retards) s'y agrègent.
- **Clés de substitution** entières (`cle_client`…) : la table de faits reste étroite, et une dimension pourra
  évoluer sans toucher aux identifiants Olist. `cle_date` est le jour au format AAAAMMJJ, lisible tel quel.
- **Dates** : le jour d'achat **à São Paulo** (celui que voit le client et l'équipe), pas le jour UTC.
- **`dim_paiement`** : 10 lignes (5 types, dont « aucun », × échelonné ou non). Le type d'une commande est
  celui de son plus gros paiement.
- **Montant** = prix + port, calculé une fois au chargement.

**Contrôle du chiffre d'affaires** (sur l'historique Olist, base vide rechargée par le script) :

| Calcul | Chiffre d'affaires | Lignes |
|---|---|---|
| `SELECT sum(montant) FROM fait_ventes` | 15 735 527,03 R$ | 112 101 |
| `articles ⋈ commandes`, statut ni `canceled` ni `unavailable`, Σ (prix + port) | 15 735 527,03 R$ | 112 101 |

Identiques, au centime et à la ligne : le grain est respecté et aucune jointure ne duplique ni ne perd de
ligne. L'écart avec les 15 843 553,24 R$ de l'étape 4 (108 026,21 R$, 549 articles) correspond aux articles des
commandes annulées ou indisponibles, exclus des ventes par choix. Le DAG `olist_qualite` refait ce contrôle
toutes les 10 minutes (demi-journée 3, étape 5).

## Demi-journée 2 — Étape 2 : inscription, connexion, catalogue, panier

Le service `boutique` (FastAPI + uvicorn, gabarits Jinja) est dans `boutique/`, sur le port 8000.

- **Mots de passe** : hachés en Argon2id (`pwdlib`), 10 caractères minimum, 128 maximum (pour qu'un mot de
  passe géant ne bloque pas le serveur pendant le hachage).
- **Session** : cookie signé (`SessionMiddleware`), HttpOnly, SameSite=Lax, valable 8 h. La clé vient de
  `BOUTIQUE_SECRET_KEY` dans `.env`, et l'application refuse de démarrer si elle fait moins de 32 caractères.
- **Validation** : modèles Pydantic. La ville et l'État passent par les **mêmes fonctions que le nettoyage**
  (`nettoyage.normaliser_ville`, `nettoyage.ETATS_BR`), puis la ville doit exister dans cet État dans la table
  `villes`. Le message dit où elle existe si l'État est faux (« Elle existe dans : AC, SP »). Le CEP est
  accepté sur 5 ou 8 chiffres ; on ne garde que le préfixe à 5 chiffres, comme Olist.
- **Catalogue** : table `produits` avec le prix de l'étape 5, 24 produits par page (1 373 pages). Les produits
  Olist n'ont pas de nom : la recherche porte sur la catégorie (portugais ou anglais, sans accents) et sur la
  référence.
- **Panier** : dans la session, limité à 40 produits différents et 99 exemplaires par produit, pour tenir
  dans un cookie de 4 Ko.
- **SQL** : requêtes toujours paramétrées ; un pool de connexions (`psycopg_pool`) ouvert au démarrage.
- **Droits** : dépendances `client_connecte` et `admin_requis` ; toutes les routes d'administration sont
  dans un `APIRouter` qui déclare `admin_requis`. Un administrateur ne peut pas se connecter par la page
  client, ni un client par la page d'administration.

Piège rencontré : Starlette 1.x ne réécrit le cookie que si une clé de premier niveau de la session est
réaffectée. Modifier `session["panier"][produit]` sur place ne faisait rien. On réaffecte toujours
`session["panier"] = panier`.

## Demi-journée 2 — Étape 3 : la commande et son fichier CSV

Format décrit dans [docs/format_csv_commande.md](docs/format_csv_commande.md) : un fichier à plat, une ligne
par unité achetée, avec les colonnes des fichiers Olist et les dates en heure de São Paulo. On a vérifié qu'un
fichier de la boutique passe dans `nettoyer_commandes`, `nettoyer_clients`, `nettoyer_articles` et
`nettoyer_paiements` **sans aucun rejet**, et que la date d'achat revient en UTC à l'heure exacte du nom du
fichier (test `test_fichier_accepte_par_le_nettoyage`).

Choix faits pour reconstruire la commande dans notre modèle :
- `customer_id` est neuf à chaque commande et `customer_unique_id` est l'`id_personne` du compte, comme dans
  Olist : une personne, plusieurs `customer_id`.
- Le vendeur d'un article est celui qui a le plus vendu ce produit dans l'historique (`produits` n'a pas de
  vendeur).
- Le statut est `approved` : le paiement est simulé. Avec `created`, les nouvelles commandes seraient exclues
  de `fait_ventes`, comme les 5 commandes `created` de l'historique, et n'apparaîtraient jamais sur le dashboard.

**Comment la boutique sait qu'une commande est « en cours de traitement ».** La boutique tient son propre
registre, `commandes_boutique` (`id_commande`, compte, fichier, montant, paiement). Ce n'est pas une table
d'analyse. L'historique fait une **jointure externe** entre ce registre et la table `commandes`, que seul
Airflow remplit :
- la commande est dans `commandes` : on affiche son vrai statut (validée, expédiée, livrée…) ;
- elle n'y est pas et son fichier est dans `donnees/rejetees/` : « rejetée » ;
- sinon : « en cours de traitement ».

Pourquoi ce choix plutôt que regarder si le fichier est encore dans `entrantes/` : c'est la base qui fait foi.
Entre le déplacement du fichier et la fin du chargement, la commande n'est pas encore lisible, donc elle doit
rester « en cours ». La boutique n'a pas non plus besoin d'écrire dans une table d'Airflow.

Ordre des écritures : on insère dans le registre, on écrit le fichier (temporaire puis `os.replace`), puis on
valide la transaction. Si l'écriture du fichier échoue, l'insertion est annulée. Il reste un cas : le fichier
est écrit mais le `COMMIT` échoue. Airflow chargera alors une commande que le client ne voit pas dans son
historique. Ce cas est rare, et il vaut mieux qu'une commande qui n'apparaît pas encore dans l'historique.

## Demi-journée 2 — Étape 4 : l'espace administrateur et son dashboard

Tous les indicateurs sont calculés sur `fait_ventes` et ses dimensions. La page s'affiche en **~320 ms** :
mise à jour 17 ms, 20 dernières commandes 1 ms, chiffres clés 49 ms, CA par mois 177 ms, CA par État 52 ms.
Ces temps restent sous la seconde, donc pas de table d'agrégats pour l'instant ; ce sera la piste si le
volume grossit, et le DAG des indicateurs pourrait la rafraîchir.

Pour les 20 dernières commandes, on choisit d'abord les 20 commandes les plus récentes par l'index sur
`commandes.date_achat`, puis on agrège leurs lignes de faits. Sinon il faudrait regrouper et trier 112 000
lignes de faits. `fait_ventes` n'a pas l'heure (seulement `cle_date`) : l'heure d'achat vient de `commandes`.

| Élément | Question métier | Décision qu'il aide à prendre |
|---|---|---|
| Heure de mise à jour (en haut) | Les chiffres que je regarde sont-ils à jour ? | Faire confiance au dashboard ou attendre ; repérer une chaîne en panne (une heure qui n'avance plus). Lue dans `mise_a_jour_donnees`, que les DAG rempliront ; à défaut, la date de la dernière vente. |
| Les 20 dernières commandes | Que se vend-il en ce moment, où, et comment est-ce payé ? | Réagir vite à une anomalie (commande énorme, région inhabituelle, rafale de boletos) ; vérifier qu'une commande passée est bien arrivée. |
| Chiffre d'affaires, nombre de commandes, panier moyen | Combien vend-on, et combien par commande ? | Fixer et suivre des objectifs ; juger une promotion (le panier moyen monte-t-il ?). |
| Part d'articles livrés en retard | Tient-on la promesse de livraison ? | Relancer les vendeurs ou les transporteurs, revoir la date estimée affichée. |
| CA des 12 derniers mois | Les ventes montent-elles ou baissent-elles ? Y a-t-il une saison ? | Prévoir les stocks et les campagnes ; repérer un mois anormal. |
| Top 10 des États | Où sont nos clients ? | Où concentrer le marketing et la logistique ; où ouvrir un entrepôt. |

**EXPLAIN ANALYZE : chiffre d'affaires par mois et par État** (même résultat des deux côtés :
15 735 527,03 R$, commandes hors `canceled`, `unavailable` et `created`). Temps médian sur 5 exécutions, cache
chaud :

| Requête | Temps | Plan |
|---|---|---|
| Tables nettoyées : `commandes` ⋈ `articles` ⋈ `clients`, mois calculé par `to_char(date_achat AT TIME ZONE 'America/Sao_Paulo')` | **≈ 230 ms** | deux jointures par hachage, puis un **tri sur disque** (external merge, 2 × 1,9 Mo) des 112 000 lignes avant le regroupement |
| Modèle en étoile : `fait_ventes` ⋈ `dim_date` ⋈ `dim_client`, mois lu dans `dim_date.annee_mois` | **≈ 75 ms** | jointures par hachage puis regroupement en mémoire (HashAggregate, 465 Ko), sans tri |

Le modèle en étoile est 3 fois plus rapide :
- le mois est déjà calculé dans `dim_date`, alors que l'autre requête appelle `to_char` avec un changement de
  fuseau sur chaque ligne ;
- la table de faits est étroite (des clés entières et des montants), là où les tables nettoyées portent des
  clés texte de 32 caractères ;
- le montant est déjà calculé (`montant` = prix + port), et le filtre des statuts a été appliqué une fois
  pour toutes au chargement.

## Demi-journée 2 — Étape 5 : le robot de trafic et les tests de sécurité

`src/robot_clients.py` (bibliothèque `requests`, une session par client) inscrit les clients, se connecte,
parcourt le catalogue, remplit le panier et commande, uniquement par HTTP.

```bash
python src/robot_clients.py --clients 20 --commandes-par-minute 5 [--duree 15] [--commandes 50]
                            [--part-anormaux 0.05] [--graine 42] [--url http://localhost:8000]
```

Tirages réalistes, à partir des CSV bruts de `data/` :
- **ville** : celle d'un client Olist tiré au hasard, donc pondérée comme dans le jeu (São Paulo en tête) ;
- **catégorie** : fréquence des catégories dans `order_items` ;
- **nombre de produits et quantité** : distribution des commandes Olist ;
- **paiement et échéances** : distribution des paiements Olist (carte de débit comptée comme carte en 1 fois,
  `not_defined` ignoré).

Comportements anormaux (part réglable) :
- **gros panier** : 40 produits × 20 à 99 exemplaires, soit jusqu'à 3 960 lignes dans le fichier ;
- **ville inconnue** : la boutique doit refuser l'inscription. Le robot compte une anomalie si elle accepte ;
- **panier abandonné** : panier rempli, puis déconnexion.

Essai : 5 clients, 15 commandes à 60/min avec 40 % d'anomalies. Résultat : 15 commandes, 2 gros paniers
(2 440 et 3 240 lignes), 3 paniers abandonnés, 1 ville inconnue refusée, aucune erreur. `POST /commande`
répond en 26 ms en moyenne et 81 ms au pire.

**Tests de sécurité** : automatisés dans `tests/test_boutique_http.py` (36 tests, lancés par
`docker compose exec jupyter pytest tests/`).

| Test | Constat avant | Correction |
|---|---|---|
| Injection SQL dans la connexion (`' OR '1'='1' --`) et dans la recherche (`%' OR 1=1 --`) | refusée : requêtes paramétrées | — ; en plus, `%` et `_` sont échappés dans le `LIKE` de la recherche |
| XSS : nom `<script>alert(1)</script>` | échappé par Jinja (menu, liste des clients) | ajout d'une **Content-Security-Policy** stricte (pas de script, pas de style en ligne), `X-Frame-Options: DENY`, `nosniff` |
| Cookie de session modifié ou forgé avec `role: admin` | rejeté : signature invalide | — |
| Prix modifié par le navigateur (`price=0.01` dans le formulaire) | ignoré : prix relus en base à la commande | — |
| Quantité négative, énorme ou non numérique ; produit inexistant | 422 / 404 | — |
| Accès croisé : un client voit-il les commandes d'un autre ? | non : l'historique filtre sur le compte de la session | — |
| Client sur `/admin`, admin sur `/panier`, admin par la page client | 403 / 401 | — |
| Redirection après connexion vers `//site-pirate.example` | refusée : on n'accepte qu'un chemin local | — |
| **Force brute** sur un mot de passe | **aucune limite** | 5 échecs par e-mail (100 par adresse IP) en 15 min : réponse 429, même avec le bon mot de passe |
| **CSRF** : formulaire posté depuis un autre site | bloqué par SameSite=Lax dans les navigateurs récents seulement | refus (403) de tout POST dont l'en-tête `Origin` n'est pas la boutique |
| **Droits en base** : que peut faire la boutique si elle est compromise ? | elle se connectait avec `olist`, **propriétaire de toutes les tables** | rôle PostgreSQL `boutique` créé par `boutique-init-db` : lecture des tables d'analyse, lecture + insertion dans `comptes` et `commandes_boutique`, rien d'autre (test : `DELETE`, `UPDATE`, `DROP`, `CREATE` refusés) |
| Énumération des comptes à la connexion | même message et même temps de réponse (hachage factice si l'e-mail n'existe pas) | — |
| Documentation de l'API (`/docs`, `/openapi.json`) | désactivée | — |

Limites connues, non corrigées :
- **Session après déconnexion** : un cookie signé copié avant la déconnexion reste valable jusqu'à son
  expiration (8 h), car le serveur ne garde pas de liste des sessions. Il faudrait des sessions côté serveur
  ou un compteur de version par compte.
- **Limiteur en mémoire** : il est remis à zéro au redémarrage et ne fonctionne qu'avec un seul processus
  uvicorn.
- **Pas de HTTPS** en local : le cookie n'a pas l'attribut `Secure` (`BOUTIQUE_HTTPS=true` l'active).
- **Inscriptions** : aucune limite de débit. Le robot en dépend ; en production, il faudrait un captcha ou une
  limite.

## Demi-journée 3 — Étape 2 : le DAG d'ingestion des commandes

`dags/olist_ingestion_commandes.py` : toutes les 2 minutes (`*/2 * * * *`), `catchup=False`,
`max_active_runs=1`.

```
lister_fichiers ──► traiter_fichier.expand(nom=…) ──► compte_rendu (trigger_rule=all_done)
```

- **lister_fichiers** : les fichiers de `donnees/entrantes/`, sauf ceux qui commencent par `.` ou finissent par
  `.tmp` (écriture en cours côté boutique). Tri alphabétique = ordre chronologique, au plus `lot_max` fichiers
  (paramètre, 500 par défaut).
- **traiter_fichier** (une tâche par fichier, 8 en parallèle au plus) :
  1. contrôles de forme : nom `commande_<AAAAMMJJ>T<HHMMSS>Z_<order_id>.csv`, CSV lisible et non vide,
     exactement les 22 colonnes, `order_id` unique et identique à celui du nom ;
  2. chaque table est reconstruite (ses colonnes, dédoublonnées), puis passe dans **la même fonction** que
     l'historique : `nettoyer_commandes`, `nettoyer_clients`, `nettoyer_articles` (avec les `product_id` et
     `seller_id` connus en base), `nettoyer_paiements`. Le DAG ne contient aucune règle de nettoyage ;
  3. une seule ligne rejetée par le nettoyage et tout le fichier est refusé. Dernier contrôle :
     paiement = Σ (prix + port), au centime près ;
  4. chargement de `clients`, `commandes`, `articles`, `paiements` dans **une transaction** ;
  5. puis seulement, déplacement vers `traitees/AAAA-MM-JJ/` (date de la commande). Un fichier invalide part
     dans `rejetees/` avec `<fichier>.raison.txt`.
- **compte_rendu** : fichiers en attente, traités, rejetés, en échec, lignes chargées, durée de l'exécution.
  Écrit dans le journal de la tâche et ajouté à `donnees/comptes_rendus/ingestion_commandes.jsonl`. Met aussi
  à jour `mise_a_jour_donnees` (`ingestion_commandes`). `all_done` : il tourne même si une tâche a échoué ou
  s'il n'y avait aucun fichier.

**Idempotence** : chaque `INSERT` se termine par `ON CONFLICT (<clé primaire>) DO NOTHING`. Le nombre de lignes
chargées compte les lignes vraiment ajoutées (`rowcount`) : un fichier recopié donne « traité, 0 ligne ».
**Atomicité** : `with conn:` de psycopg2 fait COMMIT si tout passe, ROLLBACK sinon. Le fichier ne bouge qu'après
le COMMIT. Une erreur de base laisse le fichier dans `entrantes/`, et la tâche est relancée (2 essais).

### Essai

Robot à 5 commandes/min pendant 6 min, plus des fichiers anormaux déposés à la main :

| Fichier envoyé | Résultat | Raison écrite |
|---|---|---|
| colonne `payment_value` supprimée | rejeté | `colonnes incorrectes : manquantes ['payment_value'], en trop []` |
| un prix à `-10.00` | rejeté | `articles : prix nul ou négatif (1 ligne)` |
| `product_id` inexistant | rejeté | `articles : produit inconnu (1 ligne)` |
| `payment_value` à 1.00 | rejeté | `montant payé 1.00 différent de Σ(prix + port) = 56.63` |
| État `XX` | rejeté | `client : État inconnu (1 ligne)` |
| statut `teleportee` | rejeté | `commande : statut inconnu (1 ligne)` |
| `order_id` différent de celui du nom | rejeté | `order_id [...] différent de celui du nom de fichier (...)` |
| fichier vide | rejeté | `fichier vide` |
| `notes_a_moi.txt` | rejeté | `nom de fichier inattendu` |
| `.commande_en_cours.csv.tmp` | ignoré, laissé dans `entrantes/` | — |
| copie d'un fichier déjà chargé | traité, 0 ligne ajoutée | toujours 1 article et 1 paiement pour cette commande |

Les fichiers disparaissent de `entrantes/` en 2 minutes au plus. L'historique du client passe de « en cours de
traitement » à « validée » à l'exécution suivante. Une exécution de 21 fichiers (12 bons, 9 rejetés) a pris
8,5 s.

### Questions

**Airflow arrêté une heure.** La boutique n'en dépend pas : elle continue d'écrire ses fichiers (environ 300 à
5 commandes/min) et les clients voient « en cours de traitement ». Au redémarrage, `catchup=False` ne lance
pas 30 exécutions de retard mais une seule. Cela suffit, car la tâche ne regarde pas la date logique : elle
prend **tout ce qui est dans le dossier**. Rien n'est perdu, il y a seulement du retard. Si Airflow s'arrête
au milieu d'un fichier, la transaction est annulée et le fichier reste dans `entrantes/`. S'il s'arrête entre
le COMMIT et le déplacement, le fichier est rejoué, et `ON CONFLICT` évite le doublon.

**Deux exécutions en même temps.** `max_active_runs=1` l'empêche. Si cela arrivait quand même (deux
schedulers, lancement manuel par un autre DAG…), les deux listeraient les mêmes fichiers. La base resterait
juste : la clé primaire fait attendre le second `INSERT`, puis `DO NOTHING`. En revanche, le second
`os.replace` échouerait (fichier déjà déplacé), et les comptes rendus compteraient le fichier deux fois. Pour
le rendre sûr, il faudrait que chaque exécution « réserve » ses fichiers en les déplaçant d'abord dans un
dossier `en_cours/<run_id>/` : le renommage étant atomique, un seul gagne.

**50 000 fichiers.** `.expand` est limité à `max_map_length = 1024` tâches : sans limite, la tâche échouerait.
D'où `lot_max` (500) : le retard est absorbé par lots, les plus anciens d'abord. Mais une tâche Airflow par
fichier coûte cher (un processus, une connexion, des écritures dans la base d'Airflow : de l'ordre de la
seconde par tâche). À 500 fichiers toutes les 2 minutes, il faudrait plus de 3 h. Lister le dossier, lui, reste
rapide (`os.scandir` : quelques ms pour 50 000 noms). Pour tenir ce volume, il faudrait étendre sur des **lots**
(une tâche pour 500 fichiers, une connexion, `execute_values` ou `COPY`), et non sur des fichiers. On peut
aussi passer à un déclenchement par événement (Asset, capteur) plutôt qu'à un intervalle fixe.

## Demi-journée 1 — Étapes 6 et 7 (rattrapage) : indicateurs par client et premier clustering

Prérequis du DAG des segments, qui n'avait pas encore été fait. Tout le calcul est dans `src/segmentation.py`,
partagé par l'amorçage, le DAG incrémental et le futur réentraînement. Les tables sont dans `sql/segments.sql`.

```
python src/amorcer_segmentation.py explorer                       # k = 2..10
python src/amorcer_segmentation.py entrainer --k 6 --publier --noms "…"
```

Le script se lance **dans le conteneur Airflow**, avec `OLIST_DSN="$AIRFLOW_CONN_OLIST_POSTGRES"`. Le
conteneur jupyter a scikit-learn 1.9.1, Airflow a 1.7.2. Un modèle joblib n'est garanti que pour la version
qui l'a écrit : on entraîne donc là où l'on fera les `predict`.
(Depuis l'étape 4 de la demi-journée 3, `scikit-learn==1.7.2` est épinglé dans les deux images.)

**`indicateurs_clients`** (une ligne par personne, `id_personne` = `customer_unique_id`) : 94 993 personnes.
Le périmètre est celui de `fait_ventes` : commandes ni annulées ni indisponibles, avec au moins un article.
Les 1 122 autres personnes, qui n'ont que des commandes annulées, n'ont ni indicateurs ni segment.

| Indicateur | Calcul | Dans le modèle |
|---|---|---|
| `recence_jours` | jours entre la dernière commande et la date de référence, au moins 0 | log1p |
| `nb_commandes` | commandes valides | log1p |
| `montant_total` | Σ (prix + port) | log1p |
| `panier_moyen` | montant total / commandes | non (redondant : 97 % n'ont qu'une commande) |
| `nb_articles_moyen` | articles par commande | log1p |
| `echeances_moyennes` | nombre d'échéances moyen (paiement) | log1p, médiane si absent |
| `note_moyenne` | note des avis | telle quelle, médiane si absente |

**Date de référence** : 2018-09-03, la dernière commande valide du jeu Olist. Elle est enregistrée avec le
modèle. Les commandes de la boutique (2026) donnent une récence de 0. Si la référence était `now()`, la
récence des 95 000 personnes changerait chaque jour : on ne pourrait plus recalculer seulement les clients
touchés. Faire avancer la référence est le travail du réentraînement (étape 4).

**Choix de k** (StandardScaler puis KMeans, `n_init=10`, `random_state=42`, silhouette sur un échantillon fixe
de 20 000 personnes) :

| k | 2 | 3 | 4 | 5 | **6** | 7 | 8 | 9 | 10 |
|---|---|---|---|---|---|---|---|---|---|
| silhouette | 0,260 | 0,268 | 0,276 | 0,288 | **0,297** | 0,248 | 0,248 | 0,252 | 0,255 |
| inertie (milliers) | 471 | 385 | 326 | 268 | **226** | 208 | 195 | 183 | 172 |

On retient **k = 6** : c'est la meilleure silhouette, et l'inertie baisse beaucoup moins après (coude). k = 6
est aussi le premier découpage qui isole les clients récents, le segment le plus utile pour agir.

| Segment | Part | Récence (j) | Commandes | Montant total | Articles | Échéances | Note |
|---|---|---|---|---|---|---|---|
| 0 Récents | 14,4 % | 46 | 1,00 | 122 | 1,02 | 2,1 | 4,61 |
| 1 Gros paniers à crédit | 21,0 % | 276 | 1,00 | 289 | 1,00 | 6,1 | 4,59 |
| 2 Petits paniers comptant | 40,0 % | 292 | 1,00 | 90 | 1,00 | 1,4 | 4,62 |
| 3 Fidèles | 3,0 % | 225 | 2,12 | 308 | 1,20 | 3,3 | 4,17 |
| 4 Mécontents | 12,5 % | 253 | 1,00 | 154 | 1,00 | 2,8 | 1,50 |
| 5 Paniers multi-articles | 9,1 % | 250 | 1,00 | 255 | 2,43 | 3,5 | 3,56 |

Le paquet `modeles/segmentation_<version>.joblib` contient le scaler, le KMeans, les médianes d'imputation,
la date de référence et les noms des segments. `modeles/modele_courant.json` désigne le modèle publié : il
est réécrit par un renommage atomique, et c'est lui que lisent les DAG.

## Demi-journée 3 — Étape 3 : le DAG des indicateurs et des segments

```
olist_ingestion_commandes ──traiter_fichier──► [commandes] ──► olist_indicateurs_segments ──► [segments]
                                                    │                                            │
                                                    └──────────────► olist_etoile ◄──────────────┘
```

Les deux assets sont déclarés dans `dags/olist_assets.py`. L'URI du sujet, `postgres://olist/commandes`, est
**refusée** à l'import : le provider Postgres exige `postgres://hôte:port/base/schéma/table`. On utilise donc
`postgres://postgres:5432/olist/public/commandes`.

- `traiter_fichier` a `outlets=[COMMANDES]`, avec en `extra` le fichier et le nombre de lignes. Chaque tâche
  qui réussit met à jour l'asset, y compris pour un fichier rejeté (la tâche réussit). Le DAG des segments
  trouve alors une file vide et s'arrête tout de suite.
- `olist_indicateurs_segments` : `schedule=[COMMANDES]`, `max_active_runs=1`.
- `olist_etoile` : `schedule=(COMMANDES | SEGMENTS)`. Il tourne pour les nouvelles commandes, et une deuxième
  fois quand les segments ont changé, pour les recopier dans `dim_client`.

### Seulement les clients touchés : la file `personnes_a_recalculer`

L'asset dit « les commandes ont changé », mais pas pour qui. Les `extra` des événements pourraient le dire.
Ils se perdent pourtant si le DAG échoue ou est en pause, et il faudrait les fusionner. On a préféré une
**file en base**. Dans la même transaction que la commande, l'ingestion fait
`INSERT INTO personnes_a_recalculer … ON CONFLICT DO UPDATE SET version = version + 1`.

1. `lire_file` (`@task.short_circuit`) lit les couples (personne, version). Si la file est vide, la suite est
   sautée et l'asset `segments` n'est pas mis à jour.
2. `calculer_indicateurs` refait le calcul SQL de `segmentation.py`, filtré sur ces personnes
   (`id_personne = ANY(…)`), puis fait un upsert dans `indicateurs_clients`. Il ne touche jamais les 95 000.
3. `attribuer_segments` charge le modèle publié et sa standardisation, fait `predict` sans réentraîner, met à
   jour `segments_clients` et `historique_segments`, puis retire les personnes de la file **si leur version
   n'a pas bougé**. Enfin il met à jour `mise_a_jour_donnees('indicateurs_segments')`, l'heure affichée en
   haut du dashboard. Tout cela se fait dans une transaction.

La version évite de perdre une commande arrivée pendant le calcul : sa personne garde une version plus grande,
reste dans la file et sera recalculée au passage suivant. Si le DAG échoue, rien n'est retiré de la file : le
passage suivant reprend tout.

### Le modèle en étoile : `olist_etoile`

`ajouter_dimensions` ──► `ajouter_faits` ──► `synchroniser_segments`

- **Nouvelles lignes seulement** : une anti-jointure sur la clé primaire de `fait_ventes` donne les articles de
  commandes valides absents des faits. La liste des commandes est figée par la première tâche : une commande
  qui arrive pendant l'exécution sera traitée par la suivante, que son propre événement déclenche. L'`INSERT`
  se termine par `ON CONFLICT (id_commande, numero_article) DO NOTHING` : relancer le DAG ne crée aucun
  doublon (relancé à vide : 0 ligne).
- Mêmes règles que le chargement initial, vérifiées sur les 112 101 lignes existantes :
  - date = jour d'achat à São Paulo ;
  - montant = prix + port ;
  - en retard = jour de livraison > jour estimé (heure locale) ;
  - paiement = type du plus gros montant, échelonné si plus d'une échéance.

  Les clients de la boutique n'ont pas de géolocalisation propre : on prend le centre de leur code postal.

**Pourquoi les dimensions d'abord ?** Un fait ne contient pas `id_client` mais `cle_client`, la clé de
substitution de `dim_client`. Elle n'existe qu'une fois la ligne de dimension insérée. Les clés étrangères de
`fait_ventes` refuseraient un fait sans dimension, et une jointure interne le perdrait en silence. Par
sécurité, `ajouter_faits` échoue s'il reste un article de la liste non chargé.

**Quand le segment change, que devient `dim_client` ?** Il y a deux choix :

- **Type 1 (écraser)** : `dim_client.segment` porte le segment *actuel*. Le chiffre d'affaires par segment du
  mois dernier est alors recalculé avec les segments d'aujourd'hui. Si 500 personnes sont passées de
  « Récents » à « Fidèles », leurs achats du mois dernier comptent pour « Fidèles ». Le même rapport sur le
  même mois donne donc un résultat différent d'un jour à l'autre, et plus encore après un réentraînement, où
  les numéros changent.
- **Type 2 (historiser)** : une ligne par période de validité, avec `date_debut` et `date_fin`. Les ventes du
  mois dernier restent attribuées au segment qu'avait le client *au moment de l'achat*. Les rapports passés
  ne bougent plus.

Choix retenu : **type 1 dans `dim_client`, et l'historique de type 2 à côté, dans `historique_segments`**
(personne, segment, version du modèle, `date_debut`, `date_fin`). Le dashboard affiche la répartition
actuelle, la question la plus fréquente. Pour un rapport « tel qu'il était », on joint
`fait_ventes → dim_client.id_personne → historique_segments` sur la date d'achat. Mettre le type 2 dans
`dim_client` aurait été mal adapté ici : une ligne de `dim_client` est un `customer_id` Olist, donc **une
commande**, alors que le segment se rapporte à la personne. Il aurait fallu dupliquer toutes les lignes d'une
personne à chaque changement.

### Essai

1. **Rattrapage** : un lancement manuel de `olist_etoile` ajoute les 36 lignes de faits des commandes déjà
   chargées par la boutique.
2. **Robot** : 6 nouveaux clients et 30 commandes en 6 minutes, à 5 commandes par minute.

| Vérification | Résultat |
|---|---|
| Déclenchement par asset | ingestion à 11:26:00 → `olist_indicateurs_segments` et `olist_etoile` (`asset_triggered__…`), tout est fini à 11:26:21 |
| Recalcul limité aux clients touchés | 6 personnes de plus dans `indicateurs_clients` (94 993 → 94 999), file vide à la fin |
| Les 6 clients du robot | commandes toutes dans `fait_ventes`, récence 0, segment « Fidèles » (3 à 6 commandes chacun) dans `segments_clients` et `dim_client` |
| Changement de segment | un client est passé « Récents » (1re commande) → « Fidèles » (2e) : une période close et une ouverte dans `historique_segments` |
| Délai commande → segment | 57 s en moyenne (17 s à 99 s), pour la dernière commande de chaque client |
| Contrôle du chiffre d'affaires | `fait_ventes` = tables nettoyées = 15 750 063,64 |
| Relance de `olist_etoile` | 112 170 lignes avant et après, même chiffre d'affaires : pas de doublon |
| Heure en haut du dashboard | `mise_a_jour_donnees` : `ingestion_commandes` 11:32:07, `indicateurs_segments` 11:32:10, `etoile` 11:32:14 |

La liste des clients de l'espace administrateur affiche maintenant le segment (`LEFT JOIN segments_clients`).
Le droit de lecture est accordé à la boutique dans `boutique/init.sql`.

### Questions

**Le lien entre les DAG dans l'interface.** Il se voit dans *Assets* : `…/public/commandes` a pour producteur
`olist_ingestion_commandes.traiter_fichier` et pour consommateurs `olist_indicateurs_segments` et
`olist_etoile`. `…/public/segments_clients` va de `olist_indicateurs_segments` vers `olist_etoile`. Dans la
liste des exécutions, les DAG consommateurs ont des `run_id` en `asset_triggered__…`, et leur
planification affiche l'asset au lieu d'un cron.

Chaque fichier traité met à jour l'asset, donc un lot de plusieurs fichiers peut déclencher plusieurs
exécutions de suite. `max_active_runs=1` les met en file, et les suivantes trouvent peu ou rien à faire.

**Un nouveau client du robot apparaît-il sur la carte avec un segment ?** Côté données, oui, et en moins de
deux minutes. Son `dim_client` a une latitude et une longitude (centre de son code postal) et son segment.
Les 6 clients de l'essai sont tous dans ce cas. Le dashboard actuel n'a toutefois pas encore de carte : il
montre le chiffre d'affaires par État. La carte reste à faire (journée 4).

Le client n'apparaît qu'**après sa première commande chargée**. Un compte inscrit qui n'a pas commandé n'a ni
indicateurs, ni segment, ni ligne dans `dim_client`. Il apparaît sans segment (« — ») dans la liste des
clients. C'est aussi le cas des 1 122 personnes historiques qui n'ont que des commandes annulées.

## Demi-journée 3 — Étape 4 : le DAG de réentraînement

`dags/olist_reentrainement.py` : chaque lundi à 3 h UTC (`0 3 * * 1`), `catchup=False`, une exécution à la
fois. Paramètres pour un lancement manuel : `graine` (42) et `seuil_changement` (0,30).

```
reentrainer ──► comparer ──► decider (@task.branch) ──┬──► publier ───────┐
                                                      └──► garder_ancien ─┴──► historiser
```

1. **reentrainer** : recalcule `indicateurs_clients` pour **toutes** les personnes, entraîne un KMeans avec le
   **même k** que le modèle publié, le renumérote (voir plus bas) et l'enregistre, daté, dans
   `modeles/segmentation_<version>.joblib`, **sans le publier**.
2. **comparer** : sur les mêmes personnes,
   - **silhouette sur un échantillon fixe** : les personnes dont l'identifiant (hexadécimal) vaut 0 modulo 5,
     soit environ 19 000. La règle ne dépend que de l'identifiant : d'une semaine à l'autre, ce sont les mêmes
     personnes, plus les nouvelles qui la vérifient. Les deux silhouettes sont calculées dans le **même
     espace** (indicateurs standardisés par le nouveau modèle) : seule la partition change ;
   - **taille de chaque segment**, avant et après ;
   - **part des clients qui changeraient de segment**.
3. **decider** : publié si la silhouette du nouveau est **strictement meilleure** ET si **moins de 30 %** des
   clients changent de segment ; sinon l'ancien est gardé.
4. **publier** : resegmente tout le monde (`segments_clients`, `historique_segments`) dans une transaction,
   puis seulement fait pointer `modeles/modele_courant.json` vers le nouveau fichier (écriture atomique). Si
   l'écriture en base échoue, les DAG gardent l'ancien modèle, cohérent avec `segments_clients`. La tâche met
   à jour l'asset `segments`, ce qui déclenche `olist_etoile` et recopie les segments dans `dim_client`.
   **garder_ancien** écrit une alerte (`WARNING ALERTE réentraînement : modèle … REFUSÉ, … reste en service`)
   dans les journaux.
5. **historiser** (`none_failed_min_one_success`, pour tourner après l'une ou l'autre branche) : une ligne par
   modèle dans `historique_modeles` (version, fichier, k, silhouette, inertie, tailles des segments en JSON,
   modèle comparé, part de changement, décision et raison). Le modèle en service, s'il n'y est pas encore
   (publié par l'amorçage), est inscrit avec la décision `initial`.

**Renuméroter les segments.** KMeans numérote ses groupes au hasard : réentraîné, il peut appeler « 2 » le
groupe qui s'appelait « 4 ». Sans précaution, la comparaison compterait comme « changements » des clients qui
n'ont pas bougé, et le marketing verrait ses segments changer de nom. On associe donc chaque nouveau groupe à
l'ancien groupe avec lequel il partage le plus de clients : c'est une affectation optimale sur la table de
contingence (algorithme hongrois, `scipy.optimize.linear_sum_assignment`). Puis on permute les centres du
nouveau modèle : son `predict` rend directement les anciens numéros, et il reprend leurs noms.

**Même date de référence.** La récence est calculée par rapport au « aujourd'hui » du modèle publié
(17/10/2018, la dernière commande Olist). Les commandes de la boutique datent de 2026. Si l'on prenait
aujourd'hui comme référence, tous les clients historiques auraient plus de 2 900 jours de récence, et la
variable n'aurait plus de sens. Les commandes de la boutique ont donc une récence de 0.

### Essai

| Lancement | Modèle comparé | Silhouette nouveau / ancien | Clients qui changent | Décision |
|---|---|---|---|---|
| 1. planifié (créneau du lundi rattrapé au démarrage) | v20261127 (amorçage) | 0,2932 / 0,2932 | 0,02 % | **refusé** : pas strictement meilleur |
| 2. manuel, `graine` = 7 | v20261127 | 0,2932 / 0,2932 | 0,01 % | **refusé** |
| 3. manuel, après publication à la main d'un modèle « vieilli » | v…_vieilli | 0,2932 / **0,1105** | **40,2 %** | **refusé** : trop de changements |
| 4. manuel, `seuil_changement` = 0,5 | v…_vieilli | 0,2932 / 0,1105 | 40,2 % | **publié** |

- **1 et 2** : les données ont à peine bougé (61 commandes de la boutique sur 95 000 personnes) et KMeans
  (`n_init=10`) retombe sur la même solution, quelle que soit la graine. La renumérotation fonctionne : les
  tailles des segments sont identiques, nom par nom, au dixième de point près. Avec une règle « au moins aussi
  bon », chaque semaine aurait publié un modèle identique, et le changement de version aurait réécrit 95 000
  lignes d'historique pour rien. D'où le « strictement meilleur ».
- **3** : pour tester la branche de publication, on a simulé un modèle vieilli : un KMeans entraîné seulement
  sur les 42 644 personnes dont la dernière commande date d'avant 2018, publié à la main. Le modèle réentraîné
  est bien meilleur (silhouette × 2,7), mais 40 % des clients changeraient de segment : la règle le refuse. Un
  modèle très vieilli ne peut donc jamais être remplacé automatiquement : la règle protège la stabilité, et
  l'alerte demande une décision humaine.
- **4** : c'est cette décision humaine. On relance à la main avec un seuil de 50 %. Le modèle est publié :
  94 999 personnes resegmentées, 94 999 périodes d'historique fermées puis rouvertes (189 999 lignes dans
  `historique_segments`), puis `olist_etoile` est déclenché par l'asset et met à jour `dim_client`.

Durées : `reentrainer` 16 s (dont le recalcul complet des indicateurs), `comparer` 15 s (deux silhouettes sur
19 000 points), `publier` 9 s.

**Piège : les versions de scikit-learn.** Un premier modèle « vieilli » avait été entraîné dans le conteneur
jupyter (scikit-learn 1.9.1), alors qu'Airflow a la 1.7.2. Un modèle sérialisé par joblib n'est garanti que
pour la version qui l'a produit. On l'a refait dans le conteneur Airflow, puis épinglé `scikit-learn==1.7.2`
dans `Dockerfile.airflow` et `Dockerfile.jupyter`.

### Questions

**Pourquoi ne pas réentraîner à chaque nouvelle commande ?**
- **Coût** : il faut recalculer les indicateurs de 95 000 personnes et un KMeans à 10 initialisations, soit environ 30 s. Avec une
  commande toutes les 6 s au rythme du robot, le calcul ne finirait jamais.
- **Inutile** : une commande sur 100 000 ne change pas la structure des groupes (essais 1 et 2 : 0,01 % de
  clients déplacés). Pour un client, `olist_indicateurs_segments` suffit : il recalcule ses indicateurs et lui
  attribue un segment avec `predict`, en quelques secondes.
- **Instable** : un modèle réentraîné en continu « suit » le bruit des dernières commandes. Un segment se
  définit par ses centres, et l'équipe a besoin qu'ils restent fixes.

**Que verrait l'équipe marketing si les numéros de segments changeaient chaque jour ?** Elle ne pourrait plus
rien suivre. Une campagne ciblant le « segment 3 » toucherait d'autres clients d'un jour à l'autre. Un
tableau « CA par segment » comparerait des groupes différents sous le même nom. Et les clients recevraient
des messages contradictoires (une offre « fidélité » puis une offre « premier achat »). C'est pourquoi :
- le modèle n'est réentraîné qu'une fois par semaine ;
- ses segments sont **renumérotés** sur l'ancien modèle (mêmes numéros, mêmes noms) ;
- il n'est publié que s'il déplace moins de 30 % des clients ;
- chaque changement est daté dans `historique_segments`, avec la version du modèle.

## Demi-journée 3 — Étape 5 : le DAG de qualité

`dags/olist_qualite.py` : toutes les 10 minutes (`*/10 * * * *`), `catchup=False`, une exécution à la fois.
Il y a **une tâche par contrôle**, pour que la grille montre en rouge celui qui échoue (avec des exemples dans
son journal), puis une tâche `bilan` (`all_done`). `bilan` écrit le compte rendu dans
`donnees/comptes_rendus/qualite.jsonl` et **échoue si un contrôle a échoué** : l'exécution entière est alors
rouge. Sans ce dernier échec, un `bilan` vert en bout de DAG aurait suffi à rendre l'exécution verte, car Airflow
juge une exécution sur ses tâches finales.

| Tâche | Contrôle | Seuil |
|---|---|---|
| `commandes_sans_article` | aucune commande de la boutique (ni annulée ni indisponible) sans article | 0 |
| `montants_negatifs` | prix > 0, port ≥ 0, paiements ≥ 0 dans `articles`, `paiements`, `produits`, `fait_ventes` | 0 |
| `clients_sans_position` | tout `dim_client` a une latitude et une longitude | 0 |
| `paiements_egaux_articles` | commandes des dernières 24 h : Σ paiements = Σ (prix + port) | tolérance 0,01 R$ |
| `fraicheur_entrantes` | aucun fichier dans `entrantes/` depuis plus de 10 min | 0 fichier |
| `volume_rejets` | fichiers rejetés dans la dernière heure | 10 |
| `etoile_chiffre_affaires` | CA et nombre de lignes de `fait_ventes` = ceux des tables nettoyées | égalité exacte |
| `etoile_orphelins` | aucune ligne de faits sans sa date, son client, son produit, son vendeur, son paiement | 0 |

Les seuils sont des **Variables Airflow**, avec une valeur par défaut si elles n'existent pas :
`olist_qualite_seuil_rejets_heure` (10), `olist_qualite_tolerance_paiement` (0,01),
`olist_qualite_fenetre_recente_heures` (24), `olist_qualite_attente_max_minutes` (10). On les change dans
*Admin → Variables*, sans redéployer.

Choix faits :
- **Commandes sans article** : l'historique Olist en contient 8 qui ne sont ni annulées ni indisponibles
  (5 `created`, 2 `invoiced`, 1 `shipped`). Ce sont des faits connus de l'audit. Le contrôle porte sur les
  commandes postérieures à 2019, celles de la boutique, sinon il serait rouge en permanence.
- **Paiements = articles** sur les commandes récentes seulement : l'historique a des écarts normaux (intérêts
  des paiements échelonnés, voir l'audit). La tolérance est la même qu'à l'ingestion (0,01 R$).
- **Fraîcheur** : l'âge d'un fichier est sa date de modification. La boutique l'écrit juste avant le
  `os.replace` qui le rend visible, c'est donc l'heure d'arrivée dans `entrantes/`.
- **Volume de rejets** : on compte les `<fichier>.raison.txt` écrits dans l'heure, pas les CSV. Un CSV déplacé
  par `os.replace` garde l'heure à laquelle la boutique l'a écrit, pas celle du rejet.
- **Chiffre d'affaires de l'étoile** : juste après une ingestion, `olist_etoile` met quelques secondes à
  ajouter les faits, et le contrôle verrait un écart qui n'en est pas un. Cette tâche a donc 2 nouveaux essais
  à une minute d'intervalle avant d'échouer. Les autres contrôles échouent tout de suite
  (`AirflowFailException`) : une donnée fausse ne se corrigera pas en réessayant.

### Essai : l'ingestion arrêtée 15 minutes

Le robot tourne à 10 commandes par minute. Le DAG d'ingestion est suspendu (`airflow dags pause`) de
**08:26:01 à 08:41:01**. Le créneau de la suspension est choisi pour qu'une exécution de qualité (à :x0) tombe
entre la 10ᵉ et la 15ᵉ minute.

| Exécution de `olist_qualite` | Résultat |
|---|---|
| 08:20 | vert |
| 08:30 | **vert** : les fichiers n'attendent que depuis 4 min au plus |
| 08:40 | **rouge** : seul `fraicheur_entrantes` échoue. `fraicheur_entrantes : 47 > 0`, 142 fichiers en attente, le plus ancien depuis 14,6 min (`commande_20261215T082522Z_….csv`). Les 7 autres contrôles sont verts, dont le CA de l'étoile (16 607 070,30 R$ = 16 607 070,30 R$, 116 914 lignes) |
| 08:50 | **vert à nouveau** : 18 fichiers en attente, le plus ancien depuis 1,9 min ; CA de l'étoile = tables (17 491 203,76 R$, 121 972 lignes) ; 349 commandes récentes avec paiements = articles |

Le contrôle détecte donc l'arrêt sans fausse alarme sur les autres. À la reprise, une seule exécution
d'ingestion a rattrapé les 142 fichiers (`catchup=False`, et la tâche prend tout le dossier).

**Observation** : suspendre un DAG dans Airflow 3 fige aussi l'exécution **déjà commencée**. Celle de 08:26
avait listé ses 18 fichiers à 08:26:02, une seconde avant la suspension. Ses tâches `traiter_fichier` n'ont
démarré qu'à la reprise : durée de l'exécution 911,5 s, contre une dizaine d'habitude. C'est pourquoi des
fichiers de 08:25 attendaient encore à 08:40. Aucun fichier n'a été perdu ni chargé deux fois : 18 traités,
0 en échec, puis CA de l'étoile égal à celui des tables.

**Non exercé pendant l'essai** : `volume_rejets` est resté à 0. Les comportements anormaux du robot sont
refusés par la boutique elle-même (ville inconnue), ils ne produisent donc pas de fichier rejeté. Le seuil n'a
pas été franchi ; pour le voir rouge, il faut déposer des fichiers invalides à la main, comme à l'étape 2.

## Demi-journée 3 — Étape 6 : mesurer la fraîcheur du dashboard

Outil : [src/mesurer_fraicheur.py](src/mesurer_fraicheur.py), lancé pendant que le robot commande à 10 commandes
par minute :

```
python src/robot_clients.py --url http://boutique:8000 --commandes-par-minute 10 --duree 50
python src/mesurer_fraicheur.py --url http://boutique:8000 --commandes 20      # identifiants admin en variables d'environnement
```

Il se connecte en administrateur, recharge le dashboard chaque seconde et note l'heure à laquelle chaque
nouvelle commande apparaît dans les « 20 dernières commandes ». Le clic « Commander » est l'heure
`commandes_boutique.date_commande` enregistrée par la boutique (à la seconde). Pour décomposer le délai, il lit
les heures enregistrées par la chaîne :
- heure d'écriture du fichier (`os.replace` la conserve) ;
- `task_instance` d'Airflow : fin de `lister_fichiers`, début et fin de la tâche `traiter_fichier` de **ce
  fichier** (retrouvée grâce au `map_index_template` ajouté à l'ingestion, qui donne à chaque tâche dynamique
  le nom de son fichier) ;
- début de `ajouter_dimensions` et fin de `ajouter_faits` de la première exécution d'`olist_etoile` qui suit.

Le détail est dans `donnees/comptes_rendus/fraicheur.csv` (copie : [docs/fraicheur_mesure.csv](docs/fraicheur_mesure.csv)).

### Résultat (27 commandes, 15/12/2026 08:15 à 08:18 UTC, 3 exécutions d'ingestion)

| Étape | Moyenne | Min | Max |
|---|---|---|---|
| **Total : clic → visible sur le dashboard** | **64,0 s** | **16,2 s** | **126,5 s** |
| 1. boutique : clic → fichier écrit | 0,5 s | 0,0 s | 1,0 s |
| 2. attente du créneau `*/2` + `lister_fichiers` | 52,0 s | 2,9 s | 119,9 s |
| 3. démarrage des tâches `traiter_fichier` | 3,7 s | 0,2 s | 7,8 s |
| 4. `traiter_fichier` : lecture, nettoyage, chargement, déplacement | 2,9 s | 1,7 s | 6,2 s |
| 5. déclenchement d'`olist_etoile` par l'asset | 1,8 s | 0,4 s | 3,8 s |
| 6. `olist_etoile` : dimensions + faits validés | 3,0 s | 1,8 s | 3,1 s |
| 7. rechargement du dashboard (toutes les secondes) | 0,1 s | −4,2 s | 1,1 s |

Une première mesure, juste après le démarrage du robot (20 commandes, dont 19 traitées dans un même lot), a
donné 73,1 s en moyenne, 9,2 s au minimum et 129,3 s au maximum.

Le total est exact à ±1 s (le clic est enregistré à la seconde près). Les étapes intermédiaires le sont à
quelques secondes près : Airflow enregistre la fin d'une tâche **après** son COMMIT (déplacement du fichier,
événement d'asset, XCom). Une exécution d'`olist_etoile` peut donc avoir pris la commande alors que
`traiter_fichier` n'était pas encore « fini », d'où les −4,2 s de la dernière ligne.

### D'où vient le délai

- **L'attente du créneau domine : 52 s sur 64 en moyenne** (80 %). Le DAG tourne toutes les 2 minutes : une
  commande attend entre 0 et 120 s le passage suivant, 60 s en moyenne. C'est ce qui fait l'écart entre le
  minimum (16 s, commande arrivée juste avant le passage) et le maximum (126 s, juste après).
- **Le reste est fixe, environ 12 s** : la boutique (0,5 s), le démarrage des tâches Airflow (3,7 s : chaque
  tâche est un processus, et 8 au plus tournent en parallèle, d'où jusqu'à 7,8 s pour les derniers fichiers d'un
  lot), le nettoyage et le chargement (2,9 s, alors que lire et nettoyer un fichier prend 29 ms, mesuré sur 50
  fichiers : le reste est le démarrage de la tâche et l'écriture en base), le déclenchement par l'asset (1,8 s), puis l'étoile (3 s pour trois tâches).
- Le travail utile (lire et nettoyer le fichier : 29 ms, insérer quelques lignes) pèse moins d'une seconde. Tout le reste est de
  l'**orchestration** : attendre un créneau, démarrer des processus, passer d'un DAG à l'autre.

Pour descendre sous la minute avec Airflow, on pourrait planifier toutes les minutes (moyenne ≈ 30 + 12 s),
ou déclencher l'ingestion par un événement (capteur de fichier, asset). On resterait de toute façon à une
dizaine de secondes de frais fixes, sans jamais atteindre la seconde.

### Ce délai est-il acceptable ? (reprise des éléments de la demi-journée 2, étape 4)

| Élément du dashboard | Décision qu'il aide à prendre | 1 à 2 min de retard : acceptable ? |
|---|---|---|
| Heure de mise à jour | faire confiance aux chiffres, voir une panne | **oui**, c'est justement elle qui affiche le retard |
| 20 dernières commandes | réagir vite à une anomalie, voir arriver une commande | **non** : c'est l'élément « en direct ». Une commande anormale (panier énorme, fraude) doit être vue en secondes, et la démonstration de la soutenance montre une commande qui apparaît en direct. **Candidat au temps réel (journée 4)** |
| Chiffre d'affaires, nombre de commandes, panier moyen | objectifs, effet d'une promotion | **oui** pour le pilotage, qui se fait à l'heure ou à la journée. Un compteur du jour en direct serait un plus (suivre une promotion qui démarre) : candidat secondaire au temps réel |
| Part d'articles livrés en retard | relancer vendeurs et transporteurs | **oui** : les livraisons se comptent en jours |
| CA des 12 derniers mois | saisonnalité, stocks | **oui** : une mise à jour par jour suffirait |
| Top 10 des États | marketing, logistique | **oui** : la répartition ne bouge pas en 2 minutes |
| Segment des clients (liste des clients) | ciblage marketing | **oui** : le segment est attribué en 2 minutes et le modèle ne change qu'une fois par semaine |

En résumé, seuls les éléments « ce qui se passe maintenant » ont besoin du temps réel : les dernières commandes,
et à la rigueur les compteurs du jour. Tout le reste peut rester en batch. Ce sera le point de départ de la
journée 4 : Kafka et Flink pour les premiers, Airflow pour les seconds.

## Journée 4 — Kafka et Flink

On a branché la décision ci-dessus, sans refaire le batch.

- Trois brokers (`kafka1`, `kafka2`, `kafka3`), mode KRaft, chacun broker et contrôleur. Réplication 3, `min.insync.replicas` 2, création automatique des topics coupée. Kafka UI sur le port 8083 (8080 est déjà pris par un autre projet). Les topics sont créés par `kafka/creer_topics.sh`.
- La boutique publie `commande_validee` dans `commandes` (`acks=all`, producteur idempotent) et n'écrit plus le CSV elle-même. Si Kafka ne confirme pas, la commande est refusée au client.
- `ecrivain_csv` écrit le CSV dans `donnees/entrantes/` et ne commit son offset qu'après. Même commande relue : même nom de fichier. Message illisible : topic `commandes-invalides`.
- Flink (interface sur le port 8082) lit `commandes`, joint `client_geo` et `segments_clients`, écrit le fil enrichi, le total par minute et les alertes au-dessus de 1 000 R$. Points de contrôle toutes les 10 s, filigrane de 30 s. Lancement : `docker compose exec jobmanager bash /opt/olist/flink/lancer_job.sh`.
- Le dashboard garde les tuiles PostgreSQL et ajoute un bloc « En direct » (SSE) qui dit sa source.

Le détail des choix est dans `docs/exercice3.md`, les compromis de performance dans `docs/exerice4.md`, le passage en production dans `docs/plan_cluster_kafka.md`.

Manipulations faites sur le cluster, topic `essai` (6 partitions, 3 répliques). Le quorum montre 3 votants, leader contrôleur 3.

1. `kafka-topics.sh --describe` : chaque partition a un leader (1, 2 ou 3) et un ISR de 3 (`1,2,3`).
2. Trois messages de clé `sp` sont sortis partition 0, offsets 0, 1 et 2. La clé `rj` est sortie partition 5. Même clé, même partition.
3. Deux consommateurs du groupe `groupe-a` se sont partagé les partitions 3 et 3. Un groupe `groupe-b` a relu les 10 messages depuis le début, y compris ceux déjà lus par `groupe-a`. Après l'arrêt d'un des deux, le survivant s'est retrouvé avec les 6 partitions.
4. Groupe arrêté, 3 messages de clé `lag` : la partition 5 affiche un lag de 3, les autres 0. `--reset-offsets --to-earliest` a remis les offsets à 0, et la relecture a repris au premier message (`sp`).
5. Arrêt d'un broker : noté plus bas, avec les pannes.
6. Écrire dans `ce-topic-nexiste-pas` répond `UNKNOWN_TOPIC_OR_PARTITION` et le topic n'apparaît pas dans la liste. Un mauvais nom ne crée pas un journal vide.

Mesures, le 15 décembre.

Producteur, 100 000 messages, topic `bench`, 3 partitions, 3 répliques. Le disque compte les trois copies.

| acks | linger | compression | msg/s | médiane | p99 | disque |
|---|---|---|---|---|---|---|
| 0 | 0 | none | 208 190 | 1,8 ms | 322 ms | 12 432 Ko |
| 1 | 0 | none | 127 986 | 181 ms | 594 ms | 12 228 Ko |
| all | 0 | none | 174 297 | 520 ms | 543 ms | 10 440 Ko |
| all | 20 | none | 109 019 | 526 ms | 893 ms | 10 440 Ko |
| all | 20 | lz4 | 122 355 | 576 ms | 785 ms | 2 592 Ko |
| all | 20 | zstd | 82 033 | 697 ms | 1 199 ms | 1 872 Ko |

`kafka-producer-perf-test.sh` (`acks=all`, linger 20, lz4, 15 octets) : 93 197 msg/s, moyenne 347 ms, médiane 356 ms, p99 795 ms. Le tableau Python est plus haut en débit parce que le callback compte vite ; l'ordre des lignes est le même : `acks=0` est le plus rapide et le moins sûr, zstd est le plus petit et le plus lent.

Clé `SP` : les 100 000 messages sur la partition 0 (174 000 msg/s). Clé unique : 33 453 / 33 323 / 33 224 (177 000 msg/s). Même débit ici. Une clé par État laisserait São Paulo seul sur une partition.

Robot, 12 commandes à 30 par minute : `POST /commande` moyen 542 ms, max 558 ms. Les 12 sont dans le topic `commandes`, le lag de `ecrivain-csv` est 0, et il y a 12 CSV. Flink reste `RUNNING`.

Retard. La commande datée de 12:34 (55 R$) est entrée dans sa minute, elle était arrivée avant le filigrane. Celle de 12:38 (77 R$), envoyée après, n'est dans aucune minute. Celle avec 20 s de retard est avec la commande à l'heure : minute 12:39, 2 commandes, 32 R$. Les quatre messages, retard compris, sont dans `commandes-enrichies`. L'un d'eux est apparu 2,9 s après l'écriture.

Point de contrôle vu dans l'interface : 95 ms, 11 Ko. TaskManager coupé : le job passe `RESTARTING` au bout de 27 s, `RUNNING` à 52 s, 16 points de contrôle restaurés.

Broker 3 coupé : au bout de 11 s, les partitions dont il était leader (2 et 5) ont le leader 1, et l'ISR n'a plus que 2 brokers. Environ 6 s après son retour, l'ISR est de nouveau complet. Écriture `acks=all` : elle passe avec un broker arrêté, elle expire (`Message timed out`) quand il n'en reste qu'un. La boutique refuserait alors la commande, elle ne la confirmerait pas à vide.
