-- SPDX-License-Identifier: MPL-2.0
-- One Flink job: the current state, the versions and the quarantine of the contracts.
SET 'pipeline.name' = 'hr-cdc-contract';

-- A person is known after one version that passes the rules of clean_persons (silver.py).
CREATE TEMPORARY VIEW known_person AS
SELECT DISTINCT REGEXP_REPLACE(payload.`after`.employee_id, '^\s+|\s+$', '') AS employee_key
FROM employee_event
WHERE payload.op <> 'd'
    AND REGEXP_REPLACE(payload.`after`.employee_id, '^\s+|\s+$', '') <> ''
    AND REGEXP_REPLACE(payload.`after`.achternaam, '^\s+|\s+$', '') <> ''
    AND REGEXP_REPLACE(payload.`after`.status, '^\s+|\s+$', '') IN ('A', 'U', 'T');

CREATE TEMPORARY VIEW contract_clean AS
SELECT
    kafka_partition,
    kafka_offset,
    payload.op AS op,
    TO_TIMESTAMP_LTZ(payload.`source`.ts_ms, 3) AS changed_at,
    COALESCE(payload.`after`.contract_id, payload.`before`.contract_id) AS contract_id,
    NULLIF(REGEXP_REPLACE(
        COALESCE(payload.`after`.contract_id, payload.`before`.contract_id), '^\s+|\s+$', ''), '') AS contract_key,
    payload.`after`.employee_id AS employee_id,
    NULLIF(REGEXP_REPLACE(payload.`after`.employee_id, '^\s+|\s+$', ''), '') AS employee_key,
    payload.`after`.org_unit_id AS org_unit_id,
    payload.`after`.kostenplaats AS kostenplaats,
    payload.`after`.contracttype AS contracttype,
    CASE REGEXP_REPLACE(payload.`after`.contracttype, '^\s+|\s+$', '')
        WHEN 'V' THEN 'permanent'
        WHEN 'vast' THEN 'permanent'
        WHEN 'T' THEN 'temporary_fixed'
        WHEN 'tijdelijk' THEN 'temporary_fixed'
    END AS employment_type,
    payload.`after`.fte AS fte,
    CAST(payload.`after`.fte AS DECIMAL(5, 4)) AS fte_value,
    TIMESTAMPADD(DAY, payload.`after`.startdatum, DATE '1970-01-01') AS startdatum,
    TIMESTAMPADD(DAY, payload.`after`.einddatum, DATE '1970-01-01') AS einddatum,
    payload.`after`.mutatiedatum AS mutatiedatum
FROM contract_event;

-- The first violated rule wins, in the order of EMPLOYMENT_RULE_ORDER (silver.py).
-- person_unknown comes last: only a version that passes the row rules reaches the link step.
-- The LEFT JOIN withdraws person_unknown when the person arrives later.
CREATE TEMPORARY VIEW contract_checked AS
SELECT
    c.*,
    CASE
        WHEN c.op = 'd' THEN CAST(NULL AS STRING)
        WHEN c.contract_key IS NULL THEN 'contract_id_missing'
        WHEN c.employment_type IS NULL THEN 'contract_type_unknown'
        WHEN c.fte_value IS NULL THEN 'fte_missing'
        WHEN c.fte_value <= 0 OR c.fte_value > 1.2 THEN 'fte_out_of_range'
        WHEN c.startdatum IS NULL THEN 'start_date_missing'
        WHEN c.einddatum < c.startdatum THEN 'end_before_start'
        WHEN c.employment_type = 'temporary_fixed' AND c.einddatum IS NULL THEN 'end_date_missing'
        WHEN p.employee_key IS NULL THEN 'person_unknown'
    END AS rejection_rule
FROM contract_clean AS c
LEFT JOIN known_person AS p ON c.employee_key = p.employee_key;

-- Every version with the events after it of the same key. All columns are in the GROUP BY, so a
-- version whose rule changes leaves its old group and the sink gets a DELETE for the old row.
CREATE TEMPORARY VIEW contract_judged AS
SELECT
    v.kafka_partition, v.kafka_offset, v.contract_id, v.contract_key, v.employee_id, v.employee_key,
    v.org_unit_id, v.kostenplaats, v.contracttype, v.employment_type, v.fte, v.fte_value,
    v.startdatum, v.einddatum, v.mutatiedatum, v.changed_at, v.rejection_rule,
    MIN(CASE WHEN n.op = 'd' OR n.rejection_rule IS NULL THEN n.changed_at END) AS valid_to,
    MIN(CASE WHEN n.op = 'd' THEN n.changed_at END) AS deleted_at,
    COUNT(n.kafka_offset) > 0 AS superseded
FROM (SELECT * FROM contract_checked WHERE op <> 'd') AS v
LEFT JOIN contract_checked AS n
    ON v.contract_key = n.contract_key AND n.kafka_offset > v.kafka_offset
GROUP BY
    v.kafka_partition, v.kafka_offset, v.contract_id, v.contract_key, v.employee_id, v.employee_key,
    v.org_unit_id, v.kostenplaats, v.contracttype, v.employment_type, v.fte, v.fte_value,
    v.startdatum, v.einddatum, v.mutatiedatum, v.changed_at, v.rejection_rule;

-- The planner cannot derive (partition, offset) as the key of contract_judged, so Flink 2.3 asks
-- for a conflict rule. DEDUPLICATE keeps the history of each key in state.
EXECUTE STATEMENT SET
BEGIN
INSERT INTO lake.hr_flink.contract_current
SELECT
    contract_id, employee_id, org_unit_id, kostenplaats, contracttype, fte,
    TIMESTAMPADD(DAY, startdatum, DATE '1970-01-01'),
    TIMESTAMPADD(DAY, einddatum, DATE '1970-01-01')
FROM contract_changelog;

INSERT INTO lake.hr_flink.contract_version
SELECT
    kafka_partition, kafka_offset, contract_key, employee_key, org_unit_id, kostenplaats, employment_type,
    fte_value, startdatum, einddatum, changed_at, valid_to, deleted_at
FROM contract_judged
WHERE rejection_rule IS NULL
ON CONFLICT DO DEDUPLICATE;

INSERT INTO lake.hr_flink.contract_rejected
SELECT
    kafka_partition, kafka_offset, contract_id, employee_id, org_unit_id, kostenplaats, contracttype,
    fte, startdatum, einddatum, mutatiedatum, rejection_rule, superseded
FROM contract_judged
WHERE rejection_rule IS NOT NULL
ON CONFLICT DO DEDUPLICATE;
END;
