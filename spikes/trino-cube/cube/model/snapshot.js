// SPDX-License-Identifier: MPL-2.0
// Spike #226: the workforce figures on TRINO_SPIKE_HISTORY_DATE, from the Iceberg snapshot at TRINO_SPIKE_SNAPSHOT_AT.
'use strict';

const { activeContractsSql, historyDate, orgUnitAncestorsSql, snapshotTables } = require('../source');

const snapshot = snapshotTables();

cube('active_contracts_snapshot', {
  sql: activeContractsSql(snapshot, `DATE '${historyDate()}'`),

  joins: {
    org_unit_ancestors_snapshot: {
      relationship: 'one_to_many',
      sql: `${CUBE}.org_unit_id = ${org_unit_ancestors_snapshot}.org_unit_id`,
    },
  },

  dimensions: {
    contract_id: { sql: 'contract_id', type: 'string', primary_key: true },
  },

  measures: {
    active_employees: { sql: 'employee_id', type: 'count_distinct' },
    total_fte: { sql: 'fte', type: 'sum' },
  },
});

cube('org_unit_ancestors_snapshot', {
  sql: orgUnitAncestorsSql(snapshot),

  dimensions: {
    pair_id: { sql: 'pair_id', type: 'string', primary_key: true },
    ancestor_org_unit_id: { sql: 'ancestor_org_unit_id', type: 'string' },
  },
});

view('workforce_snapshot', {
  cubes: [
    { join_path: active_contracts_snapshot, includes: ['active_employees', 'total_fte'] },
    {
      join_path: active_contracts_snapshot.org_unit_ancestors_snapshot,
      includes: [{ name: 'ancestor_org_unit_id', alias: 'org_unit_id' }],
    },
  ],
});
