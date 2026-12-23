-- SPDX-License-Identifier: MPL-2.0
-- The two HR source tables of the spike. The DDL follows projects/hhs-hr/src/seed/source.py,
-- without NOT NULL on the columns that a rule must be able to find empty.
CREATE TABLE employee (
    employee_id text PRIMARY KEY,
    voornaam text,
    tussenvoegsel text,
    achternaam text,
    status text,
    mutatiedatum timestamptz NOT NULL
);
CREATE TABLE contract (
    contract_id text PRIMARY KEY,
    employee_id text,
    org_unit_id text,
    kostenplaats text,
    contracttype text,
    fte numeric(5,4),
    startdatum date,
    einddatum date,
    mutatiedatum timestamptz NOT NULL
);
-- Flink's debezium-json format rejects an update without the full old row.
ALTER TABLE employee REPLICA IDENTITY FULL;
ALTER TABLE contract REPLICA IDENTITY FULL;
CREATE PUBLICATION hr_cdc FOR ALL TABLES;
