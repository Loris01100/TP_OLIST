# Format du fichier CSV d'une commande

La boutique n'écrit pas dans les tables d'analyse. Chaque commande validée produit **un fichier CSV** dans
`donnees/entrantes/`, que le DAG d'ingestion d'Airflow ramasse, nettoie avec `src/nettoyage.py` puis charge.

Code : [`boutique/app/fichier_commande.py`](../boutique/app/fichier_commande.py).

## Nom du fichier

```
commande_<AAAAMMJJ>T<HHMMSS>Z_<order_id>.csv
commande_20261127T093417Z_ab7e78a586ae425c9721585719dddc53.csv
```

- L'heure est l'**heure UTC** de la validation (suffixe `Z`), à la seconde.
- `order_id` : 32 caractères hexadécimaux en minuscules (`uuid.uuid4().hex`), comme Olist.
- Les fichiers sont donc triés dans l'ordre chronologique par un simple tri alphabétique.

## Écriture atomique

1. Le fichier est écrit sous un nom temporaire **caché** dans le même dossier : `.commande_…csv.tmp`.
2. `flush()` puis `os.fsync()` : les données sont sur le disque.
3. `os.replace(temporaire, final)` : le renommage est atomique sur un même système de fichiers. Le fichier
   final apparaît d'un coup, complet.

Le DAG d'ingestion **ignore tout nom qui commence par `.` ou finit par `.tmp`**. Si la boutique plante pendant
l'écriture, il ne reste qu'un fichier temporaire, jamais un CSV tronqué.

## Structure : un fichier « à plat »

- Encodage UTF-8, séparateur `,`, fin de ligne `\n`, une ligne d'en-tête, guillemets seulement si nécessaire.
- **Une ligne par unité achetée**, comme dans `olist_order_items_dataset.csv`. Un produit acheté 3 fois donne
  3 lignes, `order_item_id` 1, 2 et 3. Il n'y a pas de colonne « quantité ».
- Les colonnes de la commande, du client et du paiement sont **répétées** sur chaque ligne.
- Les noms de colonnes sont **ceux des fichiers Olist**. On reconstruit chaque table en prenant ses colonnes
  et en dédoublonnant, puis on applique la même fonction de nettoyage que pour l'historique :

| Table cible | Colonnes à prendre | Dédoublonner | Fonction |
|---|---|---|---|
| commandes | `nettoyage.COLONNES_COMMANDES` | oui (1 ligne) | `nettoyer_commandes` |
| clients | `customer_id`, `customer_unique_id`, `customer_zip_code_prefix`, `customer_city`, `customer_state` | oui (1 ligne) | `nettoyer_clients` |
| articles | `nettoyage.COLONNES_ARTICLES` | non | `nettoyer_articles` |
| paiements | `nettoyage.COLONNES_PAIEMENTS` | oui (1 ligne) | `nettoyer_paiements` |

À lire avec `pd.read_csv(fichier, dtype=str, keep_default_na=False)`, comme les fichiers bruts : le code
postal `01310` garde son zéro, et les dates vides restent des chaînes vides.

## Colonnes

Les dates sont écrites comme dans Olist : `AAAA-MM-JJ HH:MM:SS`, **heure locale de São Paulo**, sans fuseau.
`nettoyage.en_utc` les ramène en UTC (`order_purchase_timestamp` redevient l'heure du nom du fichier).

| # | Colonne | Type | Sens |
|---|---|---|---|
| 1 | `order_id` | texte, 32 hex | Identifiant de la commande. Identique sur toutes les lignes et dans le nom du fichier. |
| 2 | `customer_id` | texte, 32 hex | Identifiant client **propre à cette commande**, comme dans Olist (un `customer_id` par commande). Généré par la boutique. |
| 3 | `order_status` | texte | Toujours `approved` : le paiement est simulé et accepté immédiatement, y compris le boleto. Les statuts suivants (`shipped`, `delivered`…) ne viennent pas de la boutique. |
| 4 | `order_purchase_timestamp` | date-heure | Clic sur « Commander ». |
| 5 | `order_approved_at` | date-heure | Validation du paiement, égale à l'achat. |
| 6 | `order_delivered_carrier_date` | date-heure, vide | Remise au transporteur : inconnue au moment de la commande. |
| 7 | `order_delivered_customer_date` | date-heure, vide | Livraison : inconnue au moment de la commande. |
| 8 | `order_estimated_delivery_date` | date-heure | Achat + 23 jours (médiane Olist). |
| 9 | `customer_unique_id` | texte, 32 hex | La **personne** : `comptes.id_personne`, stable d'une commande à l'autre. Sert à calculer les indicateurs et les segments par client. |
| 10 | `customer_zip_code_prefix` | texte, 5 chiffres | Préfixe du CEP saisi à l'inscription. Zéro initial conservé. |
| 11 | `customer_city` | texte | Ville, déjà normalisée par `normaliser_ville` et reconnue dans `villes` à l'inscription. |
| 12 | `customer_state` | texte, 2 lettres | État (un des 27). |
| 13 | `order_item_id` | entier ≥ 1 | Numéro de l'article dans la commande : 1, 2, 3… |
| 14 | `product_id` | texte, 32 hex | Produit (table `produits`). |
| 15 | `seller_id` | texte, 32 hex | Vendeur. Les produits Olist n'ont pas de vendeur attitré : la boutique prend celui qui a le plus vendu ce produit dans l'historique (`articles`). |
| 16 | `shipping_limit_date` | date-heure | Date limite d'expédition par le vendeur : achat + 6 jours (médiane Olist). |
| 17 | `price` | décimal, 2 chiffres, point | Prix unitaire, lu dans `produits.prix` au moment de la commande (jamais envoyé par le navigateur). |
| 18 | `freight_value` | décimal, 2 chiffres, point | Frais de port de cette unité, lus dans `produits.frais_port`. |
| 19 | `payment_sequential` | entier | Toujours `1` : un seul paiement par commande dans la boutique. |
| 20 | `payment_type` | texte | `credit_card`, `boleto` ou `voucher` (bon d'achat). |
| 21 | `payment_installments` | entier 1–10 | Nombre d'échéances : 1 à 10 pour la carte, toujours 1 pour boleto et bon d'achat. |
| 22 | `payment_value` | décimal, 2 chiffres, point | Montant payé, égal à **Σ (price + freight_value)** sur toutes les lignes du fichier. |

## Contrôles qu'Airflow peut faire avant de charger

- l'en-tête contient exactement ces 22 colonnes ;
- `order_id` est le même sur toutes les lignes et correspond au nom du fichier ;
- `(order_id, order_item_id)` est unique ;
- `payment_value` est égal à la somme des `price + freight_value` (tolérance d'un centime) ;
- `product_id` et `seller_id` existent dans `produits` et `vendeurs`.

## Exemple

```csv
order_id,customer_id,order_status,order_purchase_timestamp,order_approved_at,order_delivered_carrier_date,order_delivered_customer_date,order_estimated_delivery_date,customer_unique_id,customer_zip_code_prefix,customer_city,customer_state,order_item_id,product_id,seller_id,shipping_limit_date,price,freight_value,payment_sequential,payment_type,payment_installments,payment_value
ab7e78a586ae425c9721585719dddc53,1317b7ce7f3b4da79c5b44545c02755f,approved,2026-11-27 06:34:17,2026-11-27 06:34:17,,,2026-12-20 06:34:17,7a0cf97e894e4ae09b2d93986093070f,01310,sao paulo,SP,1,00066f42aeeb9f3007548bb9d3f33c38,5670f4db5b62c43d542e1b2d56b0cf7c,2026-12-03 06:34:17,101.65,18.59,1,credit_card,3,384.31
ab7e78a586ae425c9721585719dddc53,1317b7ce7f3b4da79c5b44545c02755f,approved,2026-11-27 06:34:17,2026-11-27 06:34:17,,,2026-12-20 06:34:17,7a0cf97e894e4ae09b2d93986093070f,01310,sao paulo,SP,2,00066f42aeeb9f3007548bb9d3f33c38,5670f4db5b62c43d542e1b2d56b0cf7c,2026-12-03 06:34:17,101.65,18.59,1,credit_card,3,384.31
ab7e78a586ae425c9721585719dddc53,1317b7ce7f3b4da79c5b44545c02755f,approved,2026-11-27 06:34:17,2026-11-27 06:34:17,,,2026-12-20 06:34:17,7a0cf97e894e4ae09b2d93986093070f,01310,sao paulo,SP,3,00088930e925c41fd95ebfe695fd2655,7142540dd4c91e2237acb7e911c4eba2,2026-12-03 06:34:17,129.90,13.93,1,credit_card,3,384.31
```
