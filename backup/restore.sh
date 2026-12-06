#!/usr/bin/env bash
# Restores a backup (backup/handler.py: the data, gzipped SQL) into a database whose schema is already
# there: a new Supabase project with the migrations applied (supabase db push), or a local stack.
#
#   aws s3 cp s3://<bucket>/<YYYY/MM/DD/crm-data-...sql.gz> . --profile yaguaretech
#   backup/restore.sh '<target database URL>' crm-data-...sql.gz
#
# Everything goes in one transaction with the triggers off (session_replication_role = replica, as
# Supabase documents for restoring data): the triggers would rewrite dates and authors, or refuse
# assignments to members who left. It refuses a target that already has clients or users: restoring
# on top of data would duplicate it or fail halfway. psql must be as new as the pg_dump that made the
# backup (17.6+), or it does not understand its \restrict lines.
set -euo pipefail

TARGET="${1:?usage: backup/restore.sh <target database URL> <backup .sql.gz>}"
FILE="${2:?backup file missing}"
[[ -f "$FILE" ]] || { echo "restore: $FILE not found" >&2; exit 1; }

existing="$(psql "$TARGET" -XtA -v ON_ERROR_STOP=1 -c \
  "select (select count(*) from public.clients) + (select count(*) from auth.users)")"
if [[ "$existing" != "0" ]]; then
  echo "restore: the target already has clients or users ($existing rows); nothing was restored." >&2
  exit 1
fi

# --output: the dump's own SELECTs (set_config) print rows; errors still go to stderr.
gunzip -c "$FILE" | psql "$TARGET" -X -q --single-transaction -v ON_ERROR_STOP=1 --output=/dev/null \
  -c "set session_replication_role = replica" -f -

psql "$TARGET" -XtA -F ' ' -c "
  select 'restored:',
         (select count(*) from auth.users) as users,
         (select count(*) from public.organizations) as organizations,
         (select count(*) from public.clients) as clients,
         (select count(*) from public.leads) as leads,
         (select count(*) from public.interactions) as interactions,
         (select count(*) from public.units) as units"
