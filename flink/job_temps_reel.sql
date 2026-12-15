-- Job continu : commandes Kafka -> enrichissement JDBC -> indicateurs, carte, alertes.
-- Le mot de passe est remplacé au lancement (flink/lancer_job.sh). Ne pas le commiter.
-- Filigrane : 30 s. Une commande en retard n'est jetée que si le filigrane a déjà
-- dépassé sa minute. Une commande avec 20 s de retard est encore comptée.
-- Cache JDBC : 10 min. Le segment peut avoir 10 min de retard, les lectures Postgres restent rares.
-- Livraison vers Kafka : exactly-once, alignée sur les points de contrôle (10 s).

SET 'execution.checkpointing.interval' = '10s';
SET 'execution.checkpointing.mode' = 'EXACTLY_ONCE';
SET 'parallelism.default' = '1';
-- Le client soumet le job et rend la main. Le job continue dans le cluster.
SET 'table.dml-sync' = 'false';
-- Une partition sans message ne doit pas figer le filigrane des autres.
SET 'table.exec.source.idle-timeout' = '10s';

CREATE TABLE commandes (
    id_evenement STRING,
    type STRING,
    version INT,
    -- La boutique écrit 2026-12-15T12:39:33Z, sans millisecondes.
    -- TIMESTAMP(3) + ISO-8601 laissait le champ nul, et le sink plantait.
    heure_evenement STRING,
    ts AS TO_TIMESTAMP(heure_evenement, 'yyyy-MM-dd''T''HH:mm:ssX'),
    order_id STRING,
    customer_id STRING,
    customer_unique_id STRING,
    customer_city STRING,
    customer_state STRING,
    montant STRING,
    nb_articles INT,
    type_paiement STRING,
    -- Lookup JDBC : ligne courante de la dimension, lue au moment du traitement.
    proc_time AS PROCTIME(),
    WATERMARK FOR ts AS ts - INTERVAL '30' SECOND
) WITH (
    'connector' = 'kafka',
    'topic' = 'commandes',
    'properties.bootstrap.servers' = 'kafka1:29092,kafka2:29092,kafka3:29092',
    'properties.group.id' = 'flink-commandes',
    'scan.startup.mode' = 'earliest-offset',
    'format' = 'json',
    'json.timestamp-format.standard' = 'ISO-8601',
    'json.ignore-parse-errors' = 'true'
);

CREATE TABLE client_geo (
    customer_id STRING,
    latitude DECIMAL(9, 6),
    longitude DECIMAL(9, 6),
    PRIMARY KEY (customer_id) NOT ENFORCED
) WITH (
    'connector' = 'jdbc',
    'url' = 'jdbc:postgresql://postgres:5432/olist',
    'table-name' = 'client_geo',
    'username' = 'olist',
    'password' = '__POSTGRES_PASSWORD__',
    'lookup.cache' = 'PARTIAL',
    'lookup.partial-cache.max-rows' = '10000',
    'lookup.partial-cache.expire-after-write' = '10 min'
);

CREATE TABLE segments_clients (
    id_personne STRING,
    segment SMALLINT,
    nom_segment STRING,
    PRIMARY KEY (id_personne) NOT ENFORCED
) WITH (
    'connector' = 'jdbc',
    'url' = 'jdbc:postgresql://postgres:5432/olist',
    'table-name' = 'segments_clients',
    'username' = 'olist',
    'password' = '__POSTGRES_PASSWORD__',
    'lookup.cache' = 'PARTIAL',
    'lookup.partial-cache.max-rows' = '10000',
    'lookup.partial-cache.expire-after-write' = '10 min'
);

CREATE TABLE commandes_enrichies (
    order_id STRING,
    heure_evenement TIMESTAMP(3),
    customer_state STRING,
    customer_city STRING,
    montant STRING,
    latitude DECIMAL(9, 6),
    longitude DECIMAL(9, 6),
    nom_segment STRING
) WITH (
    'connector' = 'kafka',
    'topic' = 'commandes-enrichies',
    'properties.bootstrap.servers' = 'kafka1:29092,kafka2:29092,kafka3:29092',
    'format' = 'json',
    'json.timestamp-format.standard' = 'ISO-8601',
    'sink.delivery-guarantee' = 'exactly-once',
    'sink.transactional-id-prefix' = 'enrichies',
    'properties.transaction.timeout.ms' = '600000'
);

CREATE TABLE commandes_enrichies_in (
    order_id STRING,
    heure_evenement TIMESTAMP(3),
    customer_state STRING,
    customer_city STRING,
    montant STRING,
    latitude DECIMAL(9, 6),
    longitude DECIMAL(9, 6),
    nom_segment STRING,
    WATERMARK FOR heure_evenement AS heure_evenement - INTERVAL '30' SECOND
) WITH (
    'connector' = 'kafka',
    'topic' = 'commandes-enrichies',
    'properties.bootstrap.servers' = 'kafka1:29092,kafka2:29092,kafka3:29092',
    'properties.group.id' = 'flink-indicateurs',
    'scan.startup.mode' = 'earliest-offset',
    'format' = 'json',
    'json.timestamp-format.standard' = 'ISO-8601'
);

CREATE TABLE indicateurs_minute (
    debut_fenetre TIMESTAMP(3),
    fin_fenetre TIMESTAMP(3),
    etat STRING,
    segment STRING,
    nb_commandes BIGINT,
    chiffre_affaires DECIMAL(14, 2),
    panier_moyen DECIMAL(14, 2)
) WITH (
    'connector' = 'kafka',
    'topic' = 'indicateurs-minute',
    'properties.bootstrap.servers' = 'kafka1:29092,kafka2:29092,kafka3:29092',
    'format' = 'json',
    'json.timestamp-format.standard' = 'ISO-8601',
    'sink.delivery-guarantee' = 'exactly-once',
    'sink.transactional-id-prefix' = 'indicateurs',
    'properties.transaction.timeout.ms' = '600000'
);

CREATE TABLE alertes (
    order_id STRING,
    heure_evenement TIMESTAMP(3),
    customer_state STRING,
    montant STRING
) WITH (
    'connector' = 'kafka',
    'topic' = 'alertes',
    'properties.bootstrap.servers' = 'kafka1:29092,kafka2:29092,kafka3:29092',
    'format' = 'json',
    'json.timestamp-format.standard' = 'ISO-8601',
    'sink.delivery-guarantee' = 'exactly-once',
    'sink.transactional-id-prefix' = 'alertes',
    'properties.transaction.timeout.ms' = '600000'
);

EXECUTE STATEMENT SET
BEGIN
    INSERT INTO commandes_enrichies
    SELECT c.order_id, c.ts, c.customer_state, c.customer_city, c.montant,
           g.latitude, g.longitude, s.nom_segment
    FROM commandes AS c
    LEFT JOIN client_geo FOR SYSTEM_TIME AS OF c.proc_time AS g
        ON g.customer_id = c.customer_id
    LEFT JOIN segments_clients FOR SYSTEM_TIME AS OF c.proc_time AS s
        ON s.id_personne = c.customer_unique_id
    WHERE c.ts IS NOT NULL;

    INSERT INTO indicateurs_minute
    SELECT window_start, window_end, customer_state, COALESCE(nom_segment, 'inconnu'),
           COUNT(*), SUM(CAST(montant AS DECIMAL(14, 2))), AVG(CAST(montant AS DECIMAL(14, 2)))
    FROM TABLE(TUMBLE(TABLE commandes_enrichies_in, DESCRIPTOR(heure_evenement), INTERVAL '1' MINUTE))
    GROUP BY window_start, window_end, customer_state, COALESCE(nom_segment, 'inconnu');

    -- 1 000 R$ : au-dessus du gros des paniers Olist (médiane ~100 R$, jour chargé compris).
    INSERT INTO alertes
    SELECT order_id, ts, customer_state, montant
    FROM commandes
    WHERE ts IS NOT NULL AND CAST(montant AS DECIMAL(12, 2)) > 1000;
END;
