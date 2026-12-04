#!/usr/bin/env bash
set -euo pipefail
kit="$(cd "$(dirname "$0")/.." && pwd)"
tmp="$(mktemp -d)"
trap 'rm -rf "$tmp"' EXIT
# Load functions without executing the dispatcher.
FG_KIT_LIBRARY=1 source "$kit/deploy.sh"
kit_init
POSTGRES_PASSWORD="test"
JWT_SECRET_KEY="test"
LAN_BIND_IP="127.0.0.1"
LAN_PORT="8080"
export POSTGRES_PASSWORD JWT_SECRET_KEY LAN_BIND_IP LAN_PORT
head_file="$tmp/head"
log="$tmp/calls"
dump="$tmp/backup.dump"
printf 'dump' > "$dump"
db_head() { cat "$head_file"; }
spawn_podman() {
  printf '%s\n' "$*" >> "$log"
  if [[ "$*" == *' downgrade '* ]]; then
    [ "${downgrade_ok:-1}" = 1 ] || return 1
    printf old > "$head_file"
  fi
}
restore_redeploy_db() {
  printf 'restore %s\n' "$1" >> "$log"
  [ "${restore_ok:-1}" = 1 ] || return 1
  printf old > "$head_file"
}
: > "$log"; printf old > "$head_file"
rollback_database old "$dump"
[ ! -s "$log" ] || { echo 'unchanged head performed recovery' >&2; exit 1; }
: > "$log"; printf new > "$head_file"; downgrade_ok=1
rollback_database old "$dump"
grep -q 'downgrade old' "$log"
if grep -q '^restore ' "$log"; then exit 1; fi
: > "$log"; printf new > "$head_file"; downgrade_ok=0
rollback_database old "$dump"
grep -q 'downgrade old' "$log"
grep -q '^restore ' "$log"
: > "$log"; printf new > "$head_file"; restore_ok=0
if rollback_database old "$dump"; then echo 'failed recovery succeeded' >&2; exit 1; fi
unset FAMILY_RECORD_INTERESTS_ENABLED || :
: > "$log"
run_api
grep -q 'FAMILY_RECORD_INTERESTS_ENABLED=false' "$log"
FAMILY_RECORD_INTERESTS_ENABLED=true run_api
grep -q 'FAMILY_RECORD_INTERESTS_ENABLED=true' "$log"
grep -q 'LOOKUP_PROVIDER=off' "$log"
grep -q 'LOOKUP_PREMIUM_REQUIRED=false' "$log"
: > "$log"
LOOKUP_PROVIDER=estate LOOKUP_ESTATE_SEARCH_URL=http://search.example:8888/search \
  LOOKUP_PREMIUM_REQUIRED=true run_api
grep -q 'LOOKUP_PROVIDER=estate' "$log"
grep -q 'LOOKUP_ESTATE_SEARCH_URL=http://search.example:8888/search' "$log"
grep -q 'LOOKUP_PREMIUM_REQUIRED=true' "$log"
if grep -q 'BRAVE_SEARCH_API_KEY' "$log"; then exit 1; fi
echo 'rollback and flag tests passed'
