-- Indicateurs par personne, segments et file de recalcul (demi-journée 1 étapes 6-7, demi-journée 3 étape 3).
-- Idempotent : exécuté par src/amorcer_segmentation.py, peut être relancé sans rien casser.
SET client_min_messages = warning;

-- Une ligne par personne (customer_unique_id d'Olist), calculée sur ses commandes non annulées
-- ayant au moins un article : le même périmètre que fait_ventes.
CREATE TABLE IF NOT EXISTS indicateurs_clients (
    id_personne            char(32) PRIMARY KEY,
    nb_commandes           integer        NOT NULL CHECK (nb_commandes > 0),
    montant_total          numeric(12, 2) NOT NULL CHECK (montant_total > 0),
    panier_moyen           numeric(12, 2) NOT NULL,
    nb_articles_moyen      numeric(6, 2)  NOT NULL,
    echeances_moyennes     numeric(5, 2),            -- NULL : aucune ligne de paiement
    note_moyenne           numeric(3, 2),            -- NULL : aucun avis
    date_premiere_commande timestamptz    NOT NULL,
    date_derniere_commande timestamptz    NOT NULL,
    recence_jours          integer        NOT NULL CHECK (recence_jours >= 0),
    date_reference         timestamptz    NOT NULL,  -- « aujourd'hui » du calcul de récence
    date_calcul            timestamptz    NOT NULL DEFAULT now()
);

-- Segment courant de chaque personne (lu par la boutique et par dim_client).
CREATE TABLE IF NOT EXISTS segments_clients (
    id_personne    char(32) PRIMARY KEY REFERENCES indicateurs_clients (id_personne),
    segment        smallint    NOT NULL,
    nom_segment    varchar(40) NOT NULL,
    version_modele varchar(30) NOT NULL,
    date_segment   timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS segments_clients_segment_idx ON segments_clients (segment);

-- Historique (type 2) : une ligne par période pendant laquelle une personne a eu un segment.
-- date_fin NULL = période en cours.
CREATE TABLE IF NOT EXISTS historique_segments (
    id_personne    char(32)    NOT NULL,
    date_debut     timestamptz NOT NULL,
    date_fin       timestamptz,
    segment        smallint    NOT NULL,
    nom_segment    varchar(40) NOT NULL,
    version_modele varchar(30) NOT NULL,
    PRIMARY KEY (id_personne, date_debut),
    CHECK (date_fin IS NULL OR date_fin > date_debut)
);
CREATE UNIQUE INDEX IF NOT EXISTS historique_segments_courant_idx
    ON historique_segments (id_personne) WHERE date_fin IS NULL;

-- File des personnes dont les indicateurs sont à recalculer. Alimentée par le DAG d'ingestion
-- dans la même transaction que la commande, vidée par olist_indicateurs_segments.
-- version : incrémentée à chaque nouvelle commande ; le DAG ne retire une personne que si la
-- version n'a pas bougé pendant son calcul (sinon une commande arrivée entre-temps serait oubliée).
CREATE TABLE IF NOT EXISTS personnes_a_recalculer (
    id_personne char(32)    PRIMARY KEY,
    version     integer     NOT NULL DEFAULT 1,
    depuis      timestamptz NOT NULL DEFAULT now()
);

-- Chaque modèle entraîné par olist_reentrainement (demi-journée 3, étape 4), publié ou non, avec ses scores.
-- Le modèle publié au moment du premier réentraînement y est inscrit avec la décision 'initial'.
-- Les scores sont ceux de la comparaison : mêmes personnes, échantillon fixe, même espace standardisé.
CREATE TABLE IF NOT EXISTS historique_modeles (
    version             varchar(30)  PRIMARY KEY,        -- = nom du fichier modeles/segmentation_<version>.joblib
    fichier             varchar(80)  NOT NULL,
    date_entrainement   timestamptz  NOT NULL,
    k                   smallint     NOT NULL,
    nb_clients          integer,
    silhouette          numeric(6,4),                    -- sur l'échantillon fixe
    inertie             double precision,
    tailles_segments    jsonb,                           -- {"nom du segment": part des clients}
    version_comparee    varchar(30),                     -- modèle publié au moment de la comparaison
    silhouette_comparee numeric(6,4),
    part_changement     numeric(6,4),                    -- part des clients qui changeraient de segment
    decision            varchar(8)   NOT NULL CHECK (decision IN ('initial', 'publié', 'refusé')),
    raison              text,
    date_decision       timestamptz  NOT NULL DEFAULT now()
);

-- Le segment dans la dimension client du modèle en étoile : écrasé (type 1), l'historique est
-- dans historique_segments (voir CARNET.md).
ALTER TABLE dim_client ADD COLUMN IF NOT EXISTS segment     smallint;
ALTER TABLE dim_client ADD COLUMN IF NOT EXISTS nom_segment varchar(40);
CREATE INDEX IF NOT EXISTS dim_client_id_personne_idx ON dim_client (id_personne);

-- Lecture seule pour la boutique (liste des clients avec leur segment)
DO $$ BEGIN
    IF EXISTS (SELECT FROM pg_roles WHERE rolname = 'boutique') THEN
        GRANT SELECT ON segments_clients TO boutique;
    END IF;
END $$;
