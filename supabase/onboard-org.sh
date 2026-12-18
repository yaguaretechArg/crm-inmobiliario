#!/usr/bin/env bash
# Onboards a real-estate agency in one step (organization, brand and logos, modules, first admin
# invited by email), loading the credentials without showing them: the database URL from AWS Secrets
# Manager and the project's secret key from the Supabase CLI. The work is api/src/crm_api/onboarding.py
# (its docstring lists every option). See supabase/README.md → Alta de una inmobiliaria.
#
#   supabase/onboard-org.sh --slug ejemplo --name "Inmobiliaria Ejemplo" --display-name Ejemplo \
#     --primary "#2F6F5E" --primary-ink "#FFFFFF" --country 595 --module ai_assistant \
#     --admin-email admin@example.com --admin-name "Nombre Apellido" [--logo logo.png] [--dry-run]
#
# Another project than the linked one (production), e.g. the test project:
#   PROJECT_REF=<ref> DB_SECRET_ID=crm-inmobiliario-pruebas/database-url supabase/onboard-org.sh ...
#
# It can run again with the same options to finish a run that failed halfway.
# Needs the Supabase CLI logged in and linked, the AWS profile below and uv.
set -euo pipefail

AWS_PROFILE_NAME="${AWS_PROFILE_NAME:-yaguaretech}"
AWS_REGION_NAME="${AWS_REGION_NAME:-sa-east-1}"
DB_SECRET_ID="${DB_SECRET_ID:-crm-inmobiliario/database-url}"

# Logo paths are relative to where the command runs; the Python part runs from api/.
ARGS=()
while [[ $# -gt 0 ]]; do
  case "$1" in
    --logo | --logo-on-dark)
      ARGS+=("$1" "$(python3 -c 'import os, sys; print(os.path.abspath(sys.argv[1]))' "${2:?$1 needs a file}")")
      shift 2
      ;;
    *)
      ARGS+=("$1")
      shift
      ;;
  esac
done

cd "$(dirname "$0")/.."
REF="${PROJECT_REF:-$(cat supabase/.temp/project-ref)}"

DATABASE_URL="$(aws secretsmanager get-secret-value --secret-id "$DB_SECRET_ID" \
  --profile "$AWS_PROFILE_NAME" --region "$AWS_REGION_NAME" --query SecretString --output text | cat)"
SUPABASE_SECRET_KEY="$(supabase projects api-keys --project-ref "$REF" --reveal -o json 2>/dev/null | python3 -c '
import sys, json
try:
    keys = json.load(sys.stdin)
except ValueError:
    keys = []
print(next((k.get("api_key", "") for k in keys if isinstance(k, dict) and k.get("type") == "secret"), ""))')"
SUPABASE_URL="https://$REF.supabase.co"

# Refuse rather than run half configured.
if [[ ! "$DATABASE_URL" =~ ^postgres(ql)?:// ]]; then
  echo "onboard-org: the secret $DB_SECRET_ID is not a Postgres URL; nothing was done." >&2
  exit 1
fi
if [[ ! "$SUPABASE_SECRET_KEY" =~ ^sb_secret_ ]]; then
  echo "onboard-org: no secret key for project $REF (supabase login?); nothing was done." >&2
  exit 1
fi
# The database and the project must be the same one: PROJECT_REF and DB_SECRET_ID are set apart, and
# changing only one would create the agency in one project and invite its admin in the other.
DB_REF="$(printf '%s' "$DATABASE_URL" | python3 -c '
import sys
from urllib.parse import urlsplit
user = urlsplit(sys.stdin.read().strip()).username or ""
print(user.split(".", 1)[1] if user.startswith("postgres.") else "")')"
if [[ "$DB_REF" != "$REF" ]]; then
  echo "onboard-org: the secret $DB_SECRET_ID is the database of project '${DB_REF:-?}', not of $REF; nothing was done." >&2
  exit 1
fi
echo "onboard-org: project $REF" >&2
export DATABASE_URL SUPABASE_URL SUPABASE_SECRET_KEY

cd api
exec uv run python -m crm_api.onboarding ${ARGS[@]+"${ARGS[@]}"}
