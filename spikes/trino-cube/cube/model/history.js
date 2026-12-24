// SPDX-License-Identifier: MPL-2.0
// Spike #226: the workforce figures on the date of the filter on as_of, from the validity of the history rows.
// Each FILTER_PARAMS callback gets the positional marker '?', never the value itself. The Trino driver
// inlines the value later as an escaped string literal, and CAST(... AS DATE) makes Trino refuse any value
// that is no date. Without a filter on as_of the SQL is no valid Trino SQL, so the query fails.
'use strict';

const { activeContractsSql, historyTables, orgUnitAncestorsSql, validAt } = require('../source');

cube('active_contracts_history', {
  sql: `${activeContractsSql(
    historyTables((alias) => FILTER_PARAMS.active_contracts_history.as_of.filter((value) => validAt(alias, value))),
    FILTER_PARAMS.active_contracts_history.as_of.filter((value) => `CAST(${value} AS DATE)`),
  )}`,

  joins: {
    org_unit_ancestors_history: {
      relationship: 'one_to_many',
      sql: `${CUBE}.org_unit_id = ${org_unit_ancestors_history}.org_unit_id`,
    },
  },

  dimensions: {
    contract_id: { sql: 'contract_id', type: 'string', primary_key: true },
    as_of: { sql: 'CAST(reference_date AS VARCHAR)', type: 'string' },
  },

  measures: {
    active_employees: { sql: 'employee_id', type: 'count_distinct' },
    total_fte: { sql: 'fte', type: 'sum' },
  },
});

cube('org_unit_ancestors_history', {
  sql: `${orgUnitAncestorsSql(
    historyTables((alias) => FILTER_PARAMS.active_contracts_history.as_of.filter((value) => validAt(alias, value))),
  )}`,

  dimensions: {
    pair_id: { sql: 'pair_id', type: 'string', primary_key: true },
    ancestor_org_unit_id: { sql: 'ancestor_org_unit_id', type: 'string' },
  },
});

view('workforce_history', {
  cubes: [
    { join_path: active_contracts_history, includes: ['active_employees', 'total_fte', 'as_of'] },
    {
      join_path: active_contracts_history.org_unit_ancestors_history,
      includes: [{ name: 'ancestor_org_unit_id', alias: 'org_unit_id' }],
    },
  ],
});
