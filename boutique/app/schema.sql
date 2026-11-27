-- Tables propres à la boutique. Les tables d'analyse (produits, villes...) ne sont que lues.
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

-- E-mail unique sans tenir compte de la casse
CREATE UNIQUE INDEX IF NOT EXISTS comptes_email_key ON comptes (lower(email));
