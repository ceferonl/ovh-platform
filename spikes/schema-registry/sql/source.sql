-- SPDX-License-Identifier: MPL-2.0
-- The two HR source tables of spike #166. The DDL follows projects/hhs-hr/src/seed/source.py.
-- contract.kostenplaats is NOT NULL, so a schema change can remove a required column.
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
    kostenplaats text NOT NULL,
    contracttype text,
    fte numeric(5,4),
    startdatum date,
    einddatum date,
    mutatiedatum timestamptz NOT NULL
);
INSERT INTO employee VALUES
    ('E001', 'Anna', NULL, 'Voorbeeld', 'active', '2026-01-05 09:00:00+00'),
    ('E002', 'Bram', 'de', 'Proef', 'active', '2026-01-06 09:00:00+00'),
    ('E003', 'Carla', NULL, 'Test', 'inactive', '2026-01-07 09:00:00+00');
INSERT INTO contract VALUES
    ('C001', 'E001', 'OU-1', 'KP-100', 'permanent', 1.0000, '2024-09-01', NULL, '2026-01-05 09:00:00+00'),
    ('C002', 'E002', 'OU-2', 'KP-200', 'temporary', 0.6000, '2025-02-01', '2026-08-01', '2026-01-06 09:00:00+00'),
    ('C003', 'E003', 'OU-1', 'KP-100', 'permanent', 0.8000, '2023-05-15', '2026-03-01', '2026-01-07 09:00:00+00');
CREATE PUBLICATION hr_cdc_inline FOR ALL TABLES;
CREATE PUBLICATION hr_cdc_registry FOR ALL TABLES;
CREATE PUBLICATION hr_cdc_registry_break FOR TABLE contract;
