// SPDX-License-Identifier: MPL-2.0
// Spike #226: active employees and FTE per organisational unit, rolled up the hierarchy, through Trino.
// The SQL is the model of spike #155 (spikes/cube-core/cube/model/workforce.js) on the Iceberg tables.
'use strict';

const { activeContractsSql, orgUnitAncestorsSql, referenceDate, tables } = require('../source');

const current = tables();

cube('active_contracts', {
  sql: activeContractsSql(current, `DATE '${referenceDate()}'`),

  joins: {
    org_unit_ancestors: {
      relationship: 'one_to_many',
      sql: `${CUBE}.org_unit_id = ${org_unit_ancestors}.org_unit_id`,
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

cube('org_unit_ancestors', {
  sql: orgUnitAncestorsSql(current),

  dimensions: {
    pair_id: { sql: 'pair_id', type: 'string', primary_key: true },
    ancestor_org_unit_id: { sql: 'ancestor_org_unit_id', type: 'string' },
  },
});

view('workforce', {
  cubes: [
    { join_path: active_contracts, includes: ['active_employees', 'total_fte'] },
    {
      join_path: active_contracts.org_unit_ancestors,
      includes: [{ name: 'ancestor_org_unit_id', alias: 'org_unit_id' }],
    },
  ],
});
