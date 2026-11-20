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
