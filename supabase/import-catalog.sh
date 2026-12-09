#!/usr/bin/env bash
# Imports a surveyed catalog into an organization of the cloud project, with its photos, loading the
# credentials without showing them: the database URL from AWS Secrets Manager and the project's
# secret key from the Supabase CLI. The import itself is api/src/crm_api/catalog_import.py.
#
#   supabase/import-catalog.sh solari web/src/mocks/fixtures/solari.json web/public
#
# Another project than the linked one (production), e.g. the test project:
#   PROJECT_REF=<ref> DB_SECRET_ID=crm-inmobiliario-pruebas/database-url supabase/import-catalog.sh pruebas ...
#
# The organization must exist (supabase/README.md → Alta de una inmobiliaria). It can run again:
# it updates what the file describes and keeps the statuses agents set in the CRM.
# Needs the Supabase CLI logged in and linked, the AWS profile below and uv.
set -euo pipefail

ORG="${1:?usage: supabase/import-catalog.sh <org slug> <catalog.json> <photos folder>}"
CATALOG="$(realpath "${2:?catalog JSON missing}")"
PHOTOS="$(realpath "${3:?photos folder missing}")"

AWS_PROFILE_NAME="${AWS_PROFILE_NAME:-yaguaretech}"
AWS_REGION_NAME="${AWS_REGION_NAME:-sa-east-1}"
DB_SECRET_ID="${DB_SECRET_ID:-crm-inmobiliario/database-url}"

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

# Refuse rather than run half configured (the importer also checks, this names what is missing).
if [[ ! "$DATABASE_URL" =~ ^postgres(ql)?:// ]]; then
  echo "import-catalog: the secret $DB_SECRET_ID is not a Postgres URL; nothing was imported." >&2
  exit 1
fi
if [[ ! "$SUPABASE_SECRET_KEY" =~ ^sb_secret_ ]]; then
  echo "import-catalog: no secret key for project $REF (supabase login?); nothing was imported." >&2
  exit 1
fi
export DATABASE_URL SUPABASE_URL SUPABASE_SECRET_KEY

cd api
exec uv run python -m crm_api.catalog_import --org "$ORG" --catalog "$CATALOG" --photos "$PHOTOS"
