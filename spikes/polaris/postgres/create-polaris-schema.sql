-- SPDX-License-Identifier: MPL-2.0
-- Polaris does not create its schema itself. The JDBC URL sets no currentSchema, so Polaris uses its default schema name.
CREATE SCHEMA IF NOT EXISTS polaris_schema;
