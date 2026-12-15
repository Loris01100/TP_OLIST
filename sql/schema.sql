-- Données finales nettoyées (demi-journée 1, étape 5) et tables de rejets.
-- Exécuté par src/donnees_finales.py ; idempotent (IF NOT EXISTS), peut être relancé.
--
-- Conventions :
--   - identifiants Olist : char(32) (32 caractères hexadécimaux, comme ceux de la boutique) ;
--   - dates : timestamptz, en UTC (lues en heure de São Paulo par src/nettoyage.py) ;
--   - montants : numeric(10,2), jamais de flottant ;
--   - noms de colonnes en français ; la correspondance avec les fichiers Olist est dans CARNET.md.
--
-- La table client_geo (fournie, client_geo.sql) n'est pas créée ici.
SET client_min_messages = warning;

-- --------------------------------------------------------------------------- référentiels

-- product_category_name_translation, complétée des 2 catégories sans traduction et de sem_categoria
CREATE TABLE IF NOT EXISTS categories (
    categorie    varchar(60) PRIMARY KEY,
    categorie_en varchar(60) NOT NULL
);

-- Un point par préfixe de code postal : médiane des points de olist_geolocation (agrégation, étape 2).
-- Sert à placer sur la carte les clients et vendeurs qui n'ont pas de position propre.
CREATE TABLE IF NOT EXISTS codes_postaux (
    code_postal char(5)      PRIMARY KEY,
    ville       varchar(60),             -- ville la plus fréquente du préfixe
    etat        char(2)      NOT NULL,
    latitude    numeric(9,6) NOT NULL,
    longitude   numeric(9,6) NOT NULL
);

-- Villes connues (clients, vendeurs, geolocation) : la boutique refuse une ville absente de cette table.
CREATE TABLE IF NOT EXISTS villes (
    ville     varchar(60) NOT NULL,
    etat      char(2)     NOT NULL,
    latitude  numeric(9,6),                -- NULL : ville sans aucun point dans geolocation
    longitude numeric(9,6),
    PRIMARY KEY (ville, etat)
);

-- --------------------------------------------------------------------------- acteurs

-- Un client Olist = une commande (customer_id) ; la personne est id_personne (customer_unique_id).
CREATE TABLE IF NOT EXISTS clients (
    id_client   char(32)    PRIMARY KEY,   -- customer_id
    id_personne char(32)    NOT NULL,      -- customer_unique_id
    code_postal char(5)     NOT NULL,
    ville       varchar(60) NOT NULL,
    etat        char(2)     NOT NULL
);
CREATE INDEX IF NOT EXISTS clients_id_personne_idx ON clients (id_personne);

CREATE TABLE IF NOT EXISTS vendeurs (
    id_vendeur  char(32)    PRIMARY KEY,
    code_postal char(5)     NOT NULL,
    ville       varchar(60),               -- NULL : « ville » qui était un code postal ou un e-mail
    etat        char(2)     NOT NULL
);

-- Prix catalogue (choix de l'étape 5) : dernier prix pratiqué pour le produit, et médiane des frais de port.
CREATE TABLE IF NOT EXISTS produits (
    id_produit  char(32)       PRIMARY KEY,
    categorie   varchar(60)    NOT NULL REFERENCES categories (categorie),
    prix        numeric(10,2)  NOT NULL CHECK (prix > 0),
    frais_port  numeric(10,2)  NOT NULL CHECK (frais_port >= 0),
    poids_g     integer        CHECK (poids_g > 0),        -- NULL : mesure impossible effacée
    longueur_cm integer        CHECK (longueur_cm > 0),
    hauteur_cm  integer        CHECK (hauteur_cm > 0),
    largeur_cm  integer        CHECK (largeur_cm > 0)
);
CREATE INDEX IF NOT EXISTS produits_categorie_idx ON produits (categorie);

-- --------------------------------------------------------------------------- commandes

CREATE TABLE IF NOT EXISTS commandes (
    id_commande              char(32)    PRIMARY KEY,
    id_client                char(32)    NOT NULL REFERENCES clients (id_client),
    statut                   varchar(12) NOT NULL CHECK (statut IN ('created', 'approved', 'invoiced',
                                 'processing', 'shipped', 'delivered', 'canceled', 'unavailable')),
    date_achat               timestamptz NOT NULL,
    date_validation          timestamptz,
    date_remise_transporteur timestamptz,
    date_livraison           timestamptz,
    date_livraison_estimee   timestamptz
);
CREATE INDEX IF NOT EXISTS commandes_id_client_idx ON commandes (id_client);
CREATE INDEX IF NOT EXISTS commandes_date_achat_idx ON commandes (date_achat);  -- 20 dernières commandes

CREATE TABLE IF NOT EXISTS articles (
    id_commande            char(32)      NOT NULL REFERENCES commandes (id_commande),
    numero_article         smallint      NOT NULL CHECK (numero_article > 0),
    id_produit             char(32)      NOT NULL REFERENCES produits (id_produit),
    id_vendeur             char(32)      NOT NULL REFERENCES vendeurs (id_vendeur),
    date_limite_expedition timestamptz,
    prix                   numeric(10,2) NOT NULL CHECK (prix > 0),
    frais_port             numeric(10,2) NOT NULL CHECK (frais_port >= 0),
    PRIMARY KEY (id_commande, numero_article)
);
CREATE INDEX IF NOT EXISTS articles_id_produit_idx ON articles (id_produit);
CREATE INDEX IF NOT EXISTS articles_id_vendeur_idx ON articles (id_vendeur);

CREATE TABLE IF NOT EXISTS paiements (
    id_commande   char(32)      NOT NULL REFERENCES commandes (id_commande),
    sequence      smallint      NOT NULL CHECK (sequence > 0),
    type_paiement varchar(12)   NOT NULL CHECK (type_paiement IN ('credit_card', 'boleto', 'voucher', 'debit_card')),
    echeances     smallint      NOT NULL CHECK (echeances >= 1),
    montant       numeric(10,2) NOT NULL CHECK (montant >= 0),
    PRIMARY KEY (id_commande, sequence)
);

-- Un avis par commande : le plus récent (les autres sont dans rejets_avis).
CREATE TABLE IF NOT EXISTS avis (
    id_commande   char(32) PRIMARY KEY REFERENCES commandes (id_commande),
    note          smallint NOT NULL CHECK (note BETWEEN 1 AND 5),
    commentaire   text,
    date_creation timestamptz,
    date_reponse  timestamptz
);

-- --------------------------------------------------------------------------- rejets
-- Une table par fichier source : les lignes telles qu'elles étaient dans le CSV (tout en texte, pour voir
-- la valeur fautive), la raison donnée par src/nettoyage.py, la source et la date du rejet.

CREATE TABLE IF NOT EXISTS rejets_commandes (
    order_id text, customer_id text, order_status text, order_purchase_timestamp text,
    order_approved_at text, order_delivered_carrier_date text, order_delivered_customer_date text,
    order_estimated_delivery_date text,
    raison_rejet text NOT NULL, source text NOT NULL, date_rejet timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS rejets_articles (
    order_id text, order_item_id text, product_id text, seller_id text, shipping_limit_date text,
    price text, freight_value text,
    raison_rejet text NOT NULL, source text NOT NULL, date_rejet timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS rejets_paiements (
    order_id text, payment_sequential text, payment_type text, payment_installments text, payment_value text,
    raison_rejet text NOT NULL, source text NOT NULL, date_rejet timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS rejets_avis (
    review_id text, order_id text, review_score text, review_comment_title text, review_comment_message text,
    review_creation_date text, review_answer_timestamp text,
    raison_rejet text NOT NULL, source text NOT NULL, date_rejet timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS rejets_produits (
    product_id text, product_category_name text, product_name_lenght text, product_description_lenght text,
    product_photos_qty text, product_weight_g text, product_length_cm text, product_height_cm text,
    product_width_cm text,
    raison_rejet text NOT NULL, source text NOT NULL, date_rejet timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS rejets_categories (
    product_category_name text, product_category_name_english text,
    raison_rejet text NOT NULL, source text NOT NULL, date_rejet timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS rejets_clients (
    customer_id text, customer_unique_id text, customer_zip_code_prefix text, customer_city text,
    customer_state text,
    raison_rejet text NOT NULL, source text NOT NULL, date_rejet timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS rejets_vendeurs (
    seller_id text, seller_zip_code_prefix text, seller_city text, seller_state text,
    raison_rejet text NOT NULL, source text NOT NULL, date_rejet timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS rejets_geolocalisation (
    geolocation_zip_code_prefix text, geolocation_lat text, geolocation_lng text, geolocation_city text,
    geolocation_state text,
    raison_rejet text NOT NULL, source text NOT NULL, date_rejet timestamptz NOT NULL DEFAULT now()
);
