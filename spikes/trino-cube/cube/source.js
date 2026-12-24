// SPDX-License-Identifier: MPL-2.0
// Spike #226: the Iceberg tables in Trino, the reference dates and the SQL of the workforce cubes.
// The values come from the environment of the cube service.
'use strict';

const DATE_PATTERN = /^\d{4}-\d{2}-\d{2}$/;
// A timestamp in UTC as Python writes it with isoformat(sep=" "), with or without +00:00.
const TIMESTAMP_PATTERN = /^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}(\.\d{1,6})?(\+00:00)?$/;
const CONTRACT_TABLE = 'iceberg.gold.hr_contract';
const ORGANISATION_TABLE = 'iceberg.gold.hr_organisation';

/** Return the environment variable `name`; throw an Error when it does not match the pattern. */
function checkedEnv(name, pattern, format) {
  const value = process.env[name];
  if (!pattern.test(value ?? '')) {
    throw new Error(`${name} must be ${format}, got '${value}'`);
  }
  return value;
}

/** Return CUBE_SPIKE_REFERENCE_DATE; throw an Error when it is not YYYY-MM-DD. */
function referenceDate() {
  return checkedEnv('CUBE_SPIKE_REFERENCE_DATE', DATE_PATTERN, 'YYYY-MM-DD');
}

/** Return TRINO_SPIKE_HISTORY_DATE; throw an Error when it is not YYYY-MM-DD. */
function historyDate() {
  return checkedEnv('TRINO_SPIKE_HISTORY_DATE', DATE_PATTERN, 'YYYY-MM-DD');
}

/** Return TRINO_SPIKE_SNAPSHOT_AT; throw an Error when it is not YYYY-MM-DD HH:MM:SS[.ffffff][+00:00]. */
function snapshotAt() {
  return checkedEnv('TRINO_SPIKE_SNAPSHOT_AT', TIMESTAMP_PATTERN, 'YYYY-MM-DD HH:MM:SS[.ffffff][+00:00]');
}

/** Return the contract and organisation tables in the Iceberg catalog of Trino, and the filter on current rows. */
function tables() {
  return {
    contract: CONTRACT_TABLE,
    organisation: ORGANISATION_TABLE,
    current: (alias) => `${alias}.is_current`,
  };
}

/** Return the tables as they were at TRINO_SPIKE_SNAPSHOT_AT, through Iceberg time travel. */
function snapshotTables() {
  const travel = `FOR TIMESTAMP AS OF TIMESTAMP '${snapshotAt()}'`;
  return { ...tables(), contract: `${CONTRACT_TABLE} ${travel}`, organisation: `${ORGANISATION_TABLE} ${travel}` };
}

/**
 * Return the current tables with a validity filter in place of is_current.
 * `valid(alias)` gives the SQL condition that the row of `alias` was valid at the history moment.
 */
function historyTables(valid) {
  return { ...tables(), current: valid };
}

/** Return the SQL condition that the row of `alias` was valid at midnight UTC of the date `value`. */
function validAt(alias, value) {
  const moment = `with_timezone(CAST(CAST(${value} AS DATE) AS TIMESTAMP(6)), 'UTC')`;
  return `${alias}.valid_from <= ${moment} AND (${alias}.valid_to IS NULL OR ${alias}.valid_to > ${moment})`;
}

/** Return the SQL of the contracts that are active on the date `ref`, a SQL expression of type DATE. */
function activeContractsSql({ contract, organisation, current }, ref) {
  return (
    `SELECT c.contract_id, c.employee_id, c.org_unit_id, c.fte, ${ref} AS reference_date ` +
    `FROM ${contract} c ` +
    `JOIN ${organisation} o ON o.org_unit_id = c.org_unit_id AND ${current('o')} ` +
    `WHERE ${current('c')} AND c.start_date <= ${ref} ` +
    `AND (c.end_date IS NULL OR c.end_date >= ${ref}) AND c.fte > 0`
  );
}

/** Return the SQL of every unit with each of its ancestors, itself included. */
function orgUnitAncestorsSql({ organisation, current }) {
  return (
    `WITH RECURSIVE ancestors (org_unit_id, ancestor_org_unit_id) AS (` +
    `SELECT u.org_unit_id, u.org_unit_id FROM ${organisation} u WHERE ${current('u')} ` +
    `UNION ALL ` +
    `SELECT a.org_unit_id, u.parent_org_unit_id FROM ancestors a ` +
    `JOIN ${organisation} u ON u.org_unit_id = a.ancestor_org_unit_id AND ${current('u')} ` +
    `WHERE u.parent_org_unit_id IS NOT NULL) ` +
    `SELECT org_unit_id, ancestor_org_unit_id, org_unit_id || '>' || ancestor_org_unit_id AS pair_id ` +
    `FROM ancestors`
  );
}

module.exports = {
  activeContractsSql,
  historyDate,
  historyTables,
  orgUnitAncestorsSql,
  referenceDate,
  snapshotTables,
  tables,
  validAt,
};
