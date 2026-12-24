#!/usr/bin/env bash
# Deploys the API only if the checks pass on exactly what goes out: lint, types and the whole test
# suite, tenant isolation included (tests/test_tenant_isolation.py). Any failure stops the deploy.
#
#   api/deploy.sh pruebas      # stack crm-inmobiliario-api-pruebas, from origin/stage
#   api/deploy.sh produccion   # stack crm-inmobiliario-api, from origin/main
#   api/deploy.sh pruebas --parameter-overrides DatabaseUrlVersion=2   # extra arguments go to sam deploy
#
# Run it from a checkout (or a worktree) sitting on that branch, with nothing uncommitted. Needs uv,
# SAM CLI, Docker and a local Postgres for the tests (initdb/pg_ctl; PG_BIN if not in the PATH).
set -euo pipefail

usage() {
  echo "Uso: $0 pruebas|produccion [argumentos de sam deploy]" >&2
  exit 2
}

[ $# -ge 1 ] || usage
case "$1" in
  pruebas) branch=stage; config=pruebas ;;
  produccion) branch=main; config=default ;;
  *) usage ;;
esac
shift

cd "$(dirname "$0")"

git fetch -q origin "$branch"
if [ -n "$(git status --porcelain -- . ../supabase ../docs/api)" ]; then
  echo "Hay cambios sin commitear en api/, supabase/ o docs/api/: no se despliega." >&2
  exit 1
fi
if [ "$(git rev-parse HEAD)" != "$(git rev-parse "origin/$branch")" ]; then
  echo "HEAD no es origin/$branch: se despliega solo lo que está mergeado en $branch." >&2
  exit 1
fi

uv sync --frozen
uv run ruff check .
uv run ruff format --check .
uv run mypy
if ! uv run pytest -q -W error; then
  echo "Fallaron los tests (el aislamiento entre organizaciones es parte de ellos): no se despliega." >&2
  exit 1
fi

uv export --frozen --no-dev --no-hashes --no-emit-project -o src/requirements.txt
sam build --use-container
sam deploy --config-env "$config" --profile yaguaretech ${1+"$@"}
