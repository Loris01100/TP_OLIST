-- Exécuté par le service boutique-init-db (en tant que propriétaire "olist") à chaque démarrage.
-- Idempotent : peut être relancé sans rien casser.
\set ON_ERROR_STOP on
SET client_min_messages = warning;  -- pas de NOTICE « already exists, skipping » à chaque démarrage

-- La boutique lit les tables d'analyse : elles doivent avoir été chargées avant (demi-journée 1, étape 5).
DO $$
DECLARE manquantes text;
BEGIN
    SELECT string_agg(t, ', ') INTO manquantes
    FROM unnest(ARRAY['produits', 'categories', 'villes', 'articles', 'commandes', 'fait_ventes',
                      'dim_client', 'dim_date', 'dim_produit', 'dim_paiement', 'dim_vendeur']) AS t
    WHERE to_regclass('public.' || t) IS NULL;
    IF manquantes IS NOT NULL THEN
        RAISE EXCEPTION 'Tables d''analyse absentes de la base olist : %', manquantes
            USING HINT = 'Chargez d''abord les données nettoyées et le modèle en étoile '
                         '(docker compose exec jupyter python src/donnees_finales.py), '
                         'puis relancez : docker compose up -d boutique';
    END IF;
END $$;

-- Rôle de connexion de la boutique : droits minimaux (voir la fin du fichier)
SELECT 'CREATE ROLE boutique LOGIN'
WHERE NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'boutique')\gexec
ALTER ROLE boutique WITH LOGIN PASSWORD :'mdp_boutique';

-- Comptes de la boutique (clients et administrateurs)
CREATE TABLE IF NOT EXISTS comptes (
    id_compte        serial PRIMARY KEY,
    email            varchar(254) NOT NULL,
    mot_de_passe     text NOT NULL,          -- hash Argon2, jamais le mot de passe en clair
    role             varchar(6) NOT NULL DEFAULT 'client' CHECK (role IN ('client', 'admin')),
    nom              varchar(100),
    id_personne      char(32) UNIQUE,        -- équivalent de customer_unique_id d'Olist
    code_postal      char(5),                -- préfixe à 5 chiffres, comme Olist
    ville            varchar(60),            -- normalisée par nettoyage.normaliser_ville
    etat             char(2),
    date_inscription timestamptz NOT NULL DEFAULT now(),
    CHECK (role = 'admin' OR (nom IS NOT NULL AND id_personne IS NOT NULL
                              AND code_postal IS NOT NULL AND ville IS NOT NULL AND etat IS NOT NULL))
);
CREATE UNIQUE INDEX IF NOT EXISTS comptes_email_key ON comptes (lower(email));

-- Registre des commandes émises par la boutique (un fichier CSV chacune).
-- Ce n'est pas une table d'analyse : il sert à l'historique du client et à savoir
-- si le fichier a déjà été chargé par Airflow (jointure avec la table commandes).
CREATE TABLE IF NOT EXISTS commandes_boutique (
    id_commande   char(32) PRIMARY KEY,
    id_compte     integer NOT NULL REFERENCES comptes (id_compte),
    id_client     char(32) NOT NULL UNIQUE,  -- customer_id d'Olist : un par commande
    date_commande timestamptz NOT NULL,
    fichier       varchar(120) NOT NULL UNIQUE,
    nb_articles   integer NOT NULL CHECK (nb_articles > 0),
    montant       numeric(12, 2) NOT NULL CHECK (montant > 0),
    type_paiement varchar(12) NOT NULL CHECK (type_paiement IN ('credit_card', 'boleto', 'voucher')),
    echeances     smallint NOT NULL CHECK (echeances BETWEEN 1 AND 10)
);
CREATE INDEX IF NOT EXISTS commandes_boutique_compte_idx ON commandes_boutique (id_compte, date_commande DESC);

-- Heure de la dernière mise à jour des données, écrite par les DAG Airflow et lue par le dashboard
CREATE TABLE IF NOT EXISTS mise_a_jour_donnees (
    traitement varchar(60) PRIMARY KEY,
    date_maj   timestamptz NOT NULL
);

-- Droits minimaux : lecture des tables d'analyse, lecture + insertion dans les siennes.
-- Pas d'UPDATE, pas de DELETE, pas de création de table.
REVOKE ALL ON ALL TABLES IN SCHEMA public FROM boutique;
GRANT USAGE ON SCHEMA public TO boutique;
GRANT SELECT ON produits, categories, villes, articles, commandes,
                fait_ventes, dim_client, dim_date, dim_produit, dim_paiement, dim_vendeur,
                mise_a_jour_donnees
      TO boutique;
GRANT SELECT, INSERT ON comptes, commandes_boutique TO boutique;
-- Segments : table créée par sql/segments.sql (src/amorcer_segmentation.py), peut-être pas encore là.
DO $$ BEGIN
    IF to_regclass('public.segments_clients') IS NOT NULL THEN
        GRANT SELECT ON segments_clients TO boutique;
    END IF;
END $$;
GRANT USAGE ON SEQUENCE comptes_id_compte_seq TO boutique;
