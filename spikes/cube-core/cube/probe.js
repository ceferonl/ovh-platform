// SPDX-License-Identifier: MPL-2.0
// Spike #155: run the initSql of the route as the DuckDB driver of Cube does, and print one JSON line.
'use strict';

const { DuckDBInstance } = require('@duckdb/node-api');
const { duckdbInitSql } = require('./source');

const MASK = '***';

/** Replace the reader password, plain and quote-doubled, by ***. */
function redact(text) {
  const password = process.env.CUBE_SPIKE_PG_READER_PASSWORD;
  if (!password) {
    return text;
  }
  return text.replaceAll(password.replaceAll("'", "''"), MASK).replaceAll(password, MASK);
}

/** Return the first value of the first row of a query, or null without rows. */
async function scalar(connection, sql) {
  const rows = (await connection.runAndReadAll(sql)).getRows();
  return rows.length > 0 ? rows[0][0] : null;
}

async function main() {
  const instance = await DuckDBInstance.create(':memory:');
  const connection = await instance.connect();
  // Same call as DuckDBDriver.ts v1.8.46, lines 139 and 216.
  const execAsync = (sql) => connection.run(sql);
  const result = { duckdb_version: null, ducklake_version: null, attach_ok: false, error: null, contract_rows: null };
  try {
    await execAsync(duckdbInitSql());
    result.attach_ok = true;
  } catch (e) {
    result.error = redact(String(e?.message ?? e));
  }
  result.duckdb_version = await scalar(connection, 'SELECT version()');
  result.ducklake_version = await scalar(
    connection,
    "SELECT extension_version FROM duckdb_extensions() WHERE extension_name = 'ducklake' AND loaded",
  );
  if (result.attach_ok) {
    result.contract_rows = Number(await scalar(connection, 'SELECT count(*) FROM ducklake.gold.hr_contract'));
  }
  connection.closeSync();
  instance.closeSync();
  process.stdout.write(`${JSON.stringify(result)}\n`);
}

main().catch((e) => {
  process.stderr.write(`${redact(String(e?.stack ?? e))}\n`);
  process.exit(1);
});
