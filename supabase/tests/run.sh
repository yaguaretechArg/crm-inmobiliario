#!/usr/bin/env bash
# Applies the migrations to a throwaway Postgres and runs the RLS tests.
#
#   supabase/tests/run.sh                     # starts a temporary local cluster (needs initdb/pg_ctl)
#   DATABASE_URL=postgres://... run.sh        # uses an empty database you provide (CI)
#
# Never point DATABASE_URL at a Supabase project: the stub creates auth/storage objects.
set -euo pipefail

here="$(cd "$(dirname "$0")" && pwd)"
migrations="$here/../migrations"

if [[ -z "${DATABASE_URL:-}" ]]; then
  bin="${PG_BIN:-$(dirname "$(command -v pg_ctl || ls /usr/lib/postgresql/*/bin/pg_ctl | tail -1)")}"
  tmp="$(mktemp -d)"
  trap '"$bin/pg_ctl" -D "$tmp/data" -m immediate stop >/dev/null 2>&1 || true; rm -rf "$tmp"' EXIT
  "$bin/initdb" -D "$tmp/data" -U postgres -A trust >/dev/null
  "$bin/pg_ctl" -D "$tmp/data" -o "-k $tmp -c listen_addresses=''" -l "$tmp/log" -w start >/dev/null
  DATABASE_URL="postgresql://postgres@/postgres?host=$tmp"
fi

psql() { command psql "$DATABASE_URL" -X -q -v ON_ERROR_STOP=1 "$@"; }

psql -f "$here/supabase_stub.sql"
for f in "$migrations"/*.sql; do
  echo "migration $(basename "$f")"
  psql -f "$f"
done
psql -tA -f "$here/rls_test.sql" 2>&1 | sed -e "s/^psql:[^ ]* NOTICE:  /  /" | grep -v "^$"
psql -f "$here/../demo/seed-rioclaro.sql"
psql -tA -f "$here/demo_seed_test.sql" 2>&1 | sed -e "s/^psql:[^ ]* NOTICE:  /  /" | grep -v "^$"
