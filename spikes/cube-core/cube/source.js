// SPDX-License-Identifier: MPL-2.0
// Spike #155: the source of each route, read from the environment of the cube service.
'use strict';

const ROUTES = new Set(['a1', 'a2', 'b']);
const CATALOGS = { a1: 'lake11', a2: 'lake10' };
const DATE_PATTERN = /^\d{4}-\d{2}-\d{2}$/;

/** Return the route from CUBE_SPIKE_ROUTE; throw an Error for any other value. */
function route() {
  const value = process.env.CUBE_SPIKE_ROUTE;
  if (!ROUTES.has(value)) {
    throw new Error(`CUBE_SPIKE_ROUTE must be a1, a2 or b, got '${value}'`);
  }
  return value;
}

/** Return CUBE_SPIKE_REFERENCE_DATE; throw an Error when it is not YYYY-MM-DD. */
function referenceDate() {
  const value = process.env.CUBE_SPIKE_REFERENCE_DATE;
  if (!DATE_PATTERN.test(value ?? '')) {
    throw new Error(`CUBE_SPIKE_REFERENCE_DATE must be YYYY-MM-DD, got '${value}'`);
  }
  return value;
}

/** Return the contract and organisation tables of the route, and the filter on current rows. */
function tables() {
  if (route() === 'b') {
    return { contract: 'public.hr_contract', organisation: 'public.hr_organisation', current: () => 'TRUE' };
  }
  return {
    contract: 'ducklake.gold.hr_contract',
    organisation: 'ducklake.gold.hr_organisation',
    current: (alias) => `${alias}.is_current`,
  };
}

/** Return the DuckLake catalog database of a DuckLake route; throw an Error for route b. */
function catalogDatabase() {
  const database = CATALOGS[route()];
  if (database === undefined) {
    throw new Error(`route '${route()}' has no DuckLake catalog`);
  }
  return database;
}

/** Return the reader password from CUBE_SPIKE_PG_READER_PASSWORD; throw an Error when it is empty. */
function readerPassword() {
  const value = process.env.CUBE_SPIKE_PG_READER_PASSWORD;
  if (!value) {
    throw new Error('CUBE_SPIKE_PG_READER_PASSWORD is empty');
  }
  return value;
}

/** Return the initSql that attaches the catalog of the route as its reader role, READ_ONLY. */
function duckdbInitSql() {
  const database = catalogDatabase();
  const password = readerPassword().replaceAll("'", "''");
  return [
    'INSTALL ducklake',
    'LOAD ducklake',
    'INSTALL postgres',
    'LOAD postgres',
    `CREATE SECRET (TYPE postgres, HOST 'postgres', PORT 5432, DATABASE '${database}', ` +
      `USER '${database}_reader', PASSWORD '${password}')`,
    `ATTACH 'ducklake:postgres:dbname=${database}' AS ducklake ` +
      `(DATA_PATH '/data/${database}', OVERRIDE_DATA_PATH TRUE, READ_ONLY)`,
  ].join(';\n');
}

module.exports = { route, referenceDate, tables, catalogDatabase, duckdbInitSql };
