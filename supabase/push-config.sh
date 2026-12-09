#!/usr/bin/env bash
# Pushes supabase/config.toml to the cloud project, with the SMTP credentials loaded from AWS Secrets
# Manager. Use this instead of `supabase config push`: without SUPABASE_SMTP_USER the CLI uploads the
# literal "env(SUPABASE_SMTP_USER)" as the SMTP user and the auth emails stop going out.
#
#   supabase/push-config.sh                    # production: shows the diff, then asks before pushing
#   supabase/push-config.sh --yes              # pushes without asking (after you reviewed the diff)
#   supabase/push-config.sh pruebas [--yes]    # the test project ([remotes.pruebas] in config.toml)
#
# Needs the Supabase CLI logged in and linked (supabase/README.md) and the AWS profile below.
set -euo pipefail

AWS_PROFILE_NAME="${AWS_PROFILE_NAME:-yaguaretech}"
AWS_REGION_NAME="${AWS_REGION_NAME:-sa-east-1}"
SECRET_ID="${SMTP_SECRET_ID:-crm-inmobiliario/ses-smtp}"

cd "$(dirname "$0")/.."

# Which cloud project: production (the linked one) or another [remotes.<name>] of config.toml.
TARGET=()
if [[ "${1:-}" != "" && "${1:-}" != -* ]]; then
  ENV_NAME="$1"
  shift
  # awk, not tomllib: macOS ships Python 3.9 (tomllib is 3.11+) and bash 3.2.
  REF="$(awk -v section="[remotes.$ENV_NAME]" '
    $0 == section { inside = 1; next }
    /^\[/ { inside = 0 }
    inside && $1 == "project_id" { gsub(/"/, "", $3); print $3; exit }' supabase/config.toml)"
  if [[ -z "$REF" ]]; then
    echo "push-config: no [remotes.$ENV_NAME] with a project_id in supabase/config.toml; nothing was pushed." >&2
    exit 1
  fi
  [[ "$ENV_NAME" == "production" ]] || TARGET=("--remote=$REF")
fi

secret="$(aws secretsmanager get-secret-value --secret-id "$SECRET_ID" \
  --profile "$AWS_PROFILE_NAME" --region "$AWS_REGION_NAME" --query SecretString --output text | cat)"
# Prints the field, or nothing when the secret is not the expected JSON (checked right below).
field() {
  printf '%s' "$secret" | python3 -c "
import sys, json
try:
    value = json.load(sys.stdin).get('$1')
except (ValueError, AttributeError):
    value = None
print(value if isinstance(value, str) else '')"
}
SUPABASE_SMTP_USER="$(field username)"
SUPABASE_SMTP_PASS="$(field password)"
unset secret

# Refuse rather than push a broken SMTP configuration.
if [[ ! "$SUPABASE_SMTP_USER" =~ ^AKIA[A-Z0-9]{16}$ || -z "$SUPABASE_SMTP_PASS" ]]; then
  echo "push-config: the secret $SECRET_ID has no valid SMTP username/password; nothing was pushed." >&2
  exit 1
fi
export SUPABASE_SMTP_USER SUPABASE_SMTP_PASS

# ${A[@]+"${A[@]}"}: an empty array under set -u is "unbound" in bash 3.2 (macOS).
supabase config diff ${TARGET[@]+"${TARGET[@]}"}
supabase config push ${TARGET[@]+"${TARGET[@]}"} "$@"
