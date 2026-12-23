-- SPDX-License-Identifier: MPL-2.0
-- Replication role, read rights and publication of the HR source for Debezium.
-- Idempotent; it sets the password of hr_cdc again on every run.
\set ON_ERROR_STOP on
\getenv cdc_password HR_SOURCE_CDC_PASSWORD
SELECT format('CREATE ROLE hr_cdc LOGIN REPLICATION PASSWORD %L', :'cdc_password')
WHERE NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'hr_cdc') \gexec
SELECT format('ALTER ROLE hr_cdc LOGIN REPLICATION PASSWORD %L', :'cdc_password') \gexec
GRANT SELECT ON ALL TABLES IN SCHEMA public TO hr_cdc;
ALTER DEFAULT PRIVILEGES FOR ROLE hr IN SCHEMA public GRANT SELECT ON TABLES TO hr_cdc;
SELECT 'CREATE PUBLICATION hr_cdc FOR ALL TABLES'
WHERE NOT EXISTS (SELECT FROM pg_publication WHERE pubname = 'hr_cdc') \gexec
