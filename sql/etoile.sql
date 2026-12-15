-- Modèle en étoile du dashboard (demi-journée 1, étape 5) : création et chargement complet.
-- Exécuté par src/donnees_finales.py après sql/schema.sql et le chargement des tables nettoyées.
-- Idempotent : CREATE … IF NOT EXISTS et INSERT … ON CONFLICT DO NOTHING ; relancé, il n'ajoute que ce qui manque.
-- Le chargement incrémental (nouvelles commandes de la boutique) est fait par le DAG olist_etoile,
-- avec les mêmes règles.
--
--                         dim_date
--                            │ cle_date
--   dim_client ── cle_client ┼ cle_produit ── dim_produit
--                       fait_ventes
--   dim_vendeur ─ cle_vendeur┼ cle_paiement ─ dim_paiement
--
-- Grain de fait_ventes : un article d'une commande (id_commande, numero_article), pour les commandes
-- ni annulées ni indisponibles. Montant = prix + frais de port.
SET client_min_messages = warning;

-- --------------------------------------------------------------------------- dimensions

-- Calendrier en heure de São Paulo (jour d'achat vu par le client), de 2016 à 2030.
CREATE TABLE IF NOT EXISTS dim_date (
    cle_date     integer    PRIMARY KEY,        -- AAAAMMJJ : lisible et triable
    date_jour    date       NOT NULL UNIQUE,
    annee        smallint   NOT NULL,
    trimestre    smallint   NOT NULL,
    mois         smallint   NOT NULL,
    annee_mois   char(7)    NOT NULL,           -- 'AAAA-MM' : regroupement mensuel sans to_char
    jour         smallint   NOT NULL,
    jour_semaine smallint   NOT NULL,           -- 1 = lundi … 7 = dimanche (ISO)
    est_weekend  boolean    NOT NULL
);

-- Un client par commande (customer_id), comme la table clients : la personne est id_personne.
-- Segment écrasé à chaque changement (type 1) ; l'historique est dans historique_segments (sql/segments.sql).
CREATE TABLE IF NOT EXISTS dim_client (
    cle_client  serial       PRIMARY KEY,
    id_client   char(32)     NOT NULL UNIQUE,
    id_personne char(32)     NOT NULL,
    ville       varchar(60)  NOT NULL,
    etat        char(2)      NOT NULL,
    latitude    numeric(9,6),                    -- client_geo, sinon centre du code postal
    longitude   numeric(9,6),
    segment     smallint,
    nom_segment varchar(40)
);
CREATE INDEX IF NOT EXISTS dim_client_id_personne_idx ON dim_client (id_personne);

CREATE TABLE IF NOT EXISTS dim_produit (
    cle_produit  serial      PRIMARY KEY,
    id_produit   char(32)    NOT NULL UNIQUE,
    categorie    varchar(60) NOT NULL,
    categorie_en varchar(60) NOT NULL,
    poids_g      integer
);

CREATE TABLE IF NOT EXISTS dim_vendeur (
    cle_vendeur serial       PRIMARY KEY,
    id_vendeur  char(32)     NOT NULL UNIQUE,
    ville       varchar(60),
    etat        char(2)      NOT NULL,
    latitude    numeric(9,6),
    longitude   numeric(9,6)
);

-- Moyen de paiement de la commande : type du plus gros montant (« aucun » sans paiement), échelonné ou non.
CREATE TABLE IF NOT EXISTS dim_paiement (
    cle_paiement       serial      PRIMARY KEY,
    type_principal     varchar(12) NOT NULL,
    paiement_echelonne boolean     NOT NULL,
    UNIQUE (type_principal, paiement_echelonne)
);

-- --------------------------------------------------------------------------- faits

CREATE TABLE IF NOT EXISTS fait_ventes (
    id_commande           char(32)      NOT NULL,
    numero_article        smallint      NOT NULL,
    cle_date              integer       NOT NULL REFERENCES dim_date (cle_date),
    cle_client            integer       NOT NULL REFERENCES dim_client (cle_client),
    cle_produit           integer       NOT NULL REFERENCES dim_produit (cle_produit),
    cle_vendeur           integer       NOT NULL REFERENCES dim_vendeur (cle_vendeur),
    cle_paiement          integer       NOT NULL REFERENCES dim_paiement (cle_paiement),
    statut                varchar(12)   NOT NULL,
    prix                  numeric(10,2) NOT NULL,
    frais_port            numeric(10,2) NOT NULL,
    montant               numeric(10,2) NOT NULL,   -- prix + frais_port
    delai_livraison_jours numeric(6,2),             -- NULL : pas encore livrée
    en_retard             boolean,                  -- livrée après le jour estimé
    note_avis             smallint,
    PRIMARY KEY (id_commande, numero_article)       -- le grain : relancer ne duplique rien
);
CREATE INDEX IF NOT EXISTS fait_ventes_cle_date_idx    ON fait_ventes (cle_date);
CREATE INDEX IF NOT EXISTS fait_ventes_cle_client_idx  ON fait_ventes (cle_client);
CREATE INDEX IF NOT EXISTS fait_ventes_cle_produit_idx ON fait_ventes (cle_produit);
CREATE INDEX IF NOT EXISTS fait_ventes_cle_vendeur_idx ON fait_ventes (cle_vendeur);

-- --------------------------------------------------------------------------- chargement
-- Les dimensions d'abord : un fait référence leurs clés de substitution.

INSERT INTO dim_date (cle_date, date_jour, annee, trimestre, mois, annee_mois, jour, jour_semaine, est_weekend)
SELECT to_char(j, 'YYYYMMDD')::int, j, extract(year FROM j), extract(quarter FROM j), extract(month FROM j),
       to_char(j, 'YYYY-MM'), extract(day FROM j), extract(isodow FROM j), extract(isodow FROM j) >= 6
FROM generate_series(date '2016-01-01', date '2030-12-31', interval '1 day') AS g(j)
ON CONFLICT DO NOTHING;

INSERT INTO dim_paiement (type_principal, paiement_echelonne)
SELECT t, e
FROM unnest(ARRAY['aucun', 'boleto', 'credit_card', 'debit_card', 'voucher']) AS t
CROSS JOIN (VALUES (false), (true)) AS v(e)
ORDER BY t, e
ON CONFLICT DO NOTHING;

INSERT INTO dim_client (id_client, id_personne, ville, etat, latitude, longitude)
SELECT cl.id_client, cl.id_personne, cl.ville, cl.etat,
       coalesce(g.latitude, cp.latitude), coalesce(g.longitude, cp.longitude)
FROM clients cl
LEFT JOIN client_geo g ON g.customer_id = cl.id_client
LEFT JOIN codes_postaux cp ON cp.code_postal = cl.code_postal
ORDER BY cl.id_client
ON CONFLICT (id_client) DO NOTHING;

INSERT INTO dim_produit (id_produit, categorie, categorie_en, poids_g)
SELECT p.id_produit, p.categorie, c.categorie_en, p.poids_g
FROM produits p JOIN categories c USING (categorie)
ORDER BY p.id_produit
ON CONFLICT (id_produit) DO NOTHING;

INSERT INTO dim_vendeur (id_vendeur, ville, etat, latitude, longitude)
SELECT v.id_vendeur, v.ville, v.etat, cp.latitude, cp.longitude
FROM vendeurs v LEFT JOIN codes_postaux cp USING (code_postal)
ORDER BY v.id_vendeur
ON CONFLICT (id_vendeur) DO NOTHING;

WITH pai AS (
    SELECT id_commande, (array_agg(type_paiement ORDER BY montant DESC, sequence))[1] AS type_principal,
           max(echeances) > 1 AS echelonne
    FROM paiements
    GROUP BY id_commande
)
INSERT INTO fait_ventes (id_commande, numero_article, cle_date, cle_client, cle_produit, cle_vendeur,
                         cle_paiement, statut, prix, frais_port, montant, delai_livraison_jours,
                         en_retard, note_avis)
SELECT a.id_commande, a.numero_article,
       to_char(c.date_achat AT TIME ZONE 'America/Sao_Paulo', 'YYYYMMDD')::int,
       dc.cle_client, dp.cle_produit, dv.cle_vendeur, dpa.cle_paiement, c.statut,
       a.prix, a.frais_port, a.prix + a.frais_port,
       round((extract(epoch FROM c.date_livraison - c.date_achat) / 86400)::numeric, 2),
       (c.date_livraison AT TIME ZONE 'America/Sao_Paulo')::date
           > (c.date_livraison_estimee AT TIME ZONE 'America/Sao_Paulo')::date,
       av.note
FROM articles a
JOIN commandes c USING (id_commande)
JOIN dim_client dc ON dc.id_client = c.id_client
JOIN dim_produit dp ON dp.id_produit = a.id_produit
JOIN dim_vendeur dv ON dv.id_vendeur = a.id_vendeur
LEFT JOIN pai ON pai.id_commande = a.id_commande
JOIN dim_paiement dpa ON dpa.type_principal = coalesce(pai.type_principal, 'aucun')
                     AND dpa.paiement_echelonne = coalesce(pai.echelonne, false)
LEFT JOIN avis av ON av.id_commande = a.id_commande
WHERE c.statut NOT IN ('canceled', 'unavailable')
ON CONFLICT (id_commande, numero_article) DO NOTHING;

ANALYZE dim_date, dim_client, dim_produit, dim_vendeur, dim_paiement, fait_ventes;
