// SPDX-License-Identifier: MPL-2.0
// Spike #226: active employees and FTE per organisational unit, rolled up the hierarchy, through Trino.
// The SQL is the model of spike #155 (spikes/cube-core/cube/model/workforce.js) on the Iceberg tables.
'use strict';

const { referenceDate, tables } = require('../source');

const { contract, organisation, current } = tables();
const ref = referenceDate();

const ACTIVE_CONTRACTS_SQL =
  `SELECT c.contract_id, c.employee_id, c.org_unit_id, c.fte ` +
  `FROM ${contract} c ` +
  `JOIN ${organisation} o ON o.org_unit_id = c.org_unit_id AND ${current('o')} ` +
  `WHERE ${current('c')} AND c.start_date <= DATE '${ref}' ` +
  `AND (c.end_date IS NULL OR c.end_date >= DATE '${ref}') AND c.fte > 0`;

const ORG_UNIT_ANCESTORS_SQL =
  `WITH RECURSIVE ancestors (org_unit_id, ancestor_org_unit_id) AS (` +
  `SELECT u.org_unit_id, u.org_unit_id FROM ${organisation} u WHERE ${current('u')} ` +
  `UNION ALL ` +
  `SELECT a.org_unit_id, u.parent_org_unit_id FROM ancestors a ` +
  `JOIN ${organisation} u ON u.org_unit_id = a.ancestor_org_unit_id AND ${current('u')} ` +
  `WHERE u.parent_org_unit_id IS NOT NULL) ` +
  `SELECT org_unit_id, ancestor_org_unit_id, org_unit_id || '>' || ancestor_org_unit_id AS pair_id ` +
  `FROM ancestors`;

cube('active_contracts', {
  sql: ACTIVE_CONTRACTS_SQL,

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
  sql: ORG_UNIT_ANCESTORS_SQL,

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
