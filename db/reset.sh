#!/bin/sh
# Runs inside the db container (see scripts/seed_db.py). Keeps shell quoting out of the caller.
set -eu
exec psql -X -q -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$POSTGRES_DB" -f /sql/reset.sql
