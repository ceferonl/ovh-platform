#!/bin/sh
# SPDX-License-Identifier: MPL-2.0
# Creates the databases of the catalog spike (#168) on the first start of spike-db.
# Zitadel creates its own tables in the zitadel database.
set -eu
for db in zitadel hr ducklake ods openmetadata; do
  psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname postgres -c "CREATE DATABASE $db"
done
