// SPDX-License-Identifier: MPL-2.0
// Spike #226: the Iceberg tables in Trino and the reference date, read from the environment of the cube service.
'use strict';

const DATE_PATTERN = /^\d{4}-\d{2}-\d{2}$/;

/** Return CUBE_SPIKE_REFERENCE_DATE; throw an Error when it is not YYYY-MM-DD. */
function referenceDate() {
  const value = process.env.CUBE_SPIKE_REFERENCE_DATE;
  if (!DATE_PATTERN.test(value ?? '')) {
    throw new Error(`CUBE_SPIKE_REFERENCE_DATE must be YYYY-MM-DD, got '${value}'`);
  }
  return value;
}

/** Return the contract and organisation tables in the Iceberg catalog of Trino, and the filter on current rows. */
function tables() {
  return {
    contract: 'iceberg.gold.hr_contract',
    organisation: 'iceberg.gold.hr_organisation',
    current: (alias) => `${alias}.is_current`,
  };
}

module.exports = { referenceDate, tables };
