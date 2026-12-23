// SPDX-License-Identifier: MPL-2.0
// Spike #155: Cube configuration; the route picks the DuckDB or the Postgres driver.
'use strict';

const { route, duckdbInitSql } = require('./source');

module.exports = {
  driverFactory: () => (route() === 'b' ? { type: 'postgres' } : { type: 'duckdb', initSql: duckdbInitSql() }),
};
