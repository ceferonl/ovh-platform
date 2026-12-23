-- SPDX-License-Identifier: MPL-2.0
-- The Lakekeeper catalog and the Kafka tables. The S3 key comes from the environment.
CREATE CATALOG lake WITH (
    'type' = 'iceberg',
    'catalog-type' = 'rest',
    'uri' = 'http://lakekeeper:8181/catalog',
    'warehouse' = 'flink',
    'io-impl' = 'org.apache.iceberg.aws.s3.S3FileIO',
    's3.endpoint' = 'http://silo:9000',
    's3.path-style-access' = 'true'
);

-- Changelog of the current state: Flink sees inserts, updates and deletes on the key.
CREATE TEMPORARY TABLE contract_changelog (
    contract_id STRING NOT NULL,
    employee_id STRING,
    org_unit_id STRING,
    kostenplaats STRING,
    contracttype STRING,
    fte DECIMAL(5, 4),
    startdatum INT,
    einddatum INT,
    mutatiedatum STRING,
    PRIMARY KEY (contract_id) NOT ENFORCED
) WITH (
    'connector' = 'kafka',
    'topic' = 'hr-cdc.public.contract',
    'properties.bootstrap.servers' = 'kafka:9092',
    'properties.group.id' = 'flink-contract-changelog',
    'scan.startup.mode' = 'earliest-offset',
    'format' = 'debezium-json',
    'debezium-json.schema-include' = 'true'
);

-- The same topic as an append-only log: every message stays one row.
CREATE TEMPORARY TABLE contract_event (
    payload ROW<
        op STRING,
        `before` ROW<contract_id STRING>,
        `after` ROW<
            contract_id STRING, employee_id STRING, org_unit_id STRING, kostenplaats STRING,
            contracttype STRING, fte STRING, startdatum INT, einddatum INT, mutatiedatum STRING
        >,
        `source` ROW<ts_ms BIGINT>
    >,
    kafka_partition INT NOT NULL METADATA FROM 'partition' VIRTUAL,
    kafka_offset BIGINT NOT NULL METADATA FROM 'offset' VIRTUAL
) WITH (
    'connector' = 'kafka',
    'topic' = 'hr-cdc.public.contract',
    'properties.bootstrap.servers' = 'kafka:9092',
    'properties.group.id' = 'flink-contract-event',
    'scan.startup.mode' = 'earliest-offset',
    'format' = 'json'
);

CREATE TEMPORARY TABLE employee_event (
    payload ROW<
        op STRING,
        `after` ROW<employee_id STRING, achternaam STRING, status STRING>
    >
) WITH (
    'connector' = 'kafka',
    'topic' = 'hr-cdc.public.employee',
    'properties.bootstrap.servers' = 'kafka:9092',
    'properties.group.id' = 'flink-employee-event',
    'scan.startup.mode' = 'earliest-offset',
    'format' = 'json'
);

CREATE DATABASE IF NOT EXISTS lake.hr_flink;

CREATE TABLE IF NOT EXISTS lake.hr_flink.contract_current (
    contract_id STRING NOT NULL,
    employee_id STRING,
    org_unit_id STRING,
    kostenplaats STRING,
    contracttype STRING,
    fte DECIMAL(5, 4),
    startdatum DATE,
    einddatum DATE,
    PRIMARY KEY (contract_id) NOT ENFORCED
) WITH ('format-version' = '2', 'write.upsert.enabled' = 'true');

CREATE TABLE IF NOT EXISTS lake.hr_flink.contract_version (
    kafka_partition INT NOT NULL,
    kafka_offset BIGINT NOT NULL,
    contract_id STRING,
    employee_id STRING,
    org_unit_id STRING,
    kostenplaats STRING,
    employment_type STRING,
    fte DECIMAL(5, 4),
    startdatum DATE,
    einddatum DATE,
    valid_from TIMESTAMP_LTZ(6),
    valid_to TIMESTAMP_LTZ(6),
    deleted_at TIMESTAMP_LTZ(6),
    PRIMARY KEY (kafka_partition, kafka_offset) NOT ENFORCED
) WITH ('format-version' = '2', 'write.upsert.enabled' = 'true');

CREATE TABLE IF NOT EXISTS lake.hr_flink.contract_rejected (
    kafka_partition INT NOT NULL,
    kafka_offset BIGINT NOT NULL,
    contract_id STRING,
    employee_id STRING,
    org_unit_id STRING,
    kostenplaats STRING,
    contracttype STRING,
    fte STRING,
    startdatum DATE,
    einddatum DATE,
    mutatiedatum STRING,
    rejection_rule STRING,
    superseded BOOLEAN,
    PRIMARY KEY (kafka_partition, kafka_offset) NOT ENFORCED
) WITH ('format-version' = '2', 'write.upsert.enabled' = 'true');
