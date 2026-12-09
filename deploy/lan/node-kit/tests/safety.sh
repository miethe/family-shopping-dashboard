#!/usr/bin/env bash
set -euo pipefail
kit="$(cd "$(dirname "$0")/.." && pwd)/deploy.sh"
tmp="$(mktemp -d)"
trap 'rm -rf "$tmp"' EXIT
export HOME="$tmp/home" PATH="$tmp/bin:$PATH" PODMAN_LOG="$tmp/podman.log"
mkdir -p "$HOME" "$tmp/bin"
cat > "$tmp/bin/podman" <<'STUB'
#!/usr/bin/env bash
printf '%s\n' "$*" >> "$PODMAN_LOG"
STUB
chmod +x "$tmp/bin/podman"
count=0
ok() { count=$((count + 1)); }
# Sourcing must neither change state nor dispatch, even with arguments.
if bash -c 'source "$1" status' _ "$kit" >"$tmp/out" 2>&1; then exit 1; else [ "$?" -eq 2 ]; fi
[ "$(wc -l < "$tmp/out" | tr -d ' ')" = 1 ]; [ ! -e "$PODMAN_LOG" ]; ok
bash -c 'set +e; POD=original; FG_KIT_LIBRARY=1 source "$1" status; [ "$POD" = original ] && declare -F kit_init >/dev/null && [ ! -e "$PODMAN_LOG" ]' _ "$kit"; ok
FG_POD=scratch "$kit" status > /dev/null
[ "$(wc -l < "$PODMAN_LOG" | tr -d ' ')" = 2 ]; grep -q 'name=\^scratch\$' "$PODMAN_LOG"; ok
for bad in '-bad' 'A' 'bad_name' 'abcdefghijklmnopqrstuvwxyz01234567890123456'; do
  : > "$PODMAN_LOG"
  if FG_POD="$bad" "$kit" status >"$tmp/out" 2>&1; then exit 1; else [ "$?" -eq 2 ]; fi
  [ ! -s "$PODMAN_LOG" ]
done; ok
conf="$HOME/.config/family-gifting"; mkdir -p "$conf"
lookup_defaults=$'LOOKUP_PROVIDER=off\nLOOKUP_ESTATE_SEARCH_URL=\nLOOKUP_PREMIUM_REQUIRED=false'
[ "$("$kit" flags)" = $'FAMILY_RECORD_INTERESTS_ENABLED=false\nCATALOG_MARKS_ENABLED=false'$'\n'"$lookup_defaults" ]; ok
printf 'FAMILY_RECORD_INTERESTS_ENABLED=true\n' > "$conf/env"
[ "$("$kit" flags)" = $'FAMILY_RECORD_INTERESTS_ENABLED=true\nCATALOG_MARKS_ENABLED=false'$'\n'"$lookup_defaults" ]; ok
printf 'FAMILY_RECORD_INTERESTS_ENABLED=false\n' > "$conf/flags.env"
[ "$("$kit" flags)" = $'FAMILY_RECORD_INTERESTS_ENABLED=false\nCATALOG_MARKS_ENABLED=false'$'\n'"$lookup_defaults" ]; ok
for line in 'OTHER=true' 'FAMILY_RECORD_INTERESTS_ENABLED=yes' 'CATALOG_MARKS_ENABLED=yes' 'echo bad'; do
  printf '%s\n' "$line" > "$conf/flags.env"
  if "$kit" flags >"$tmp/out" 2>&1; then exit 1; else [ "$?" -eq 2 ]; fi
  [ "$(wc -l < "$tmp/out" | tr -d ' ')" = 1 ]
done; ok
printf 'FAMILY_RECORD_INTERESTS_ENABLED=false\n' > "$conf/flags.env"
# Observe the rename and check the old destination remains intact until that step.
cat > "$tmp/bin/mv" <<'STUB'
#!/usr/bin/env bash
[ "$(cat "$3")" = 'FAMILY_RECORD_INTERESTS_ENABLED=false' ] || exit 1
[ "$(cat "$2")" = 'FAMILY_RECORD_INTERESTS_ENABLED=true' ] || exit 1
[ "$(stat -c %a "$2" 2>/dev/null || stat -f %Lp "$2")" = 644 ] || exit 1
exec /bin/mv "$@"
STUB
chmod +x "$tmp/bin/mv"
: > "$PODMAN_LOG"
"$kit" flag set FAMILY_RECORD_INTERESTS_ENABLED true
[ "$(cat "$conf/flags.env")" = 'FAMILY_RECORD_INTERESTS_ENABLED=true' ]; [ ! -s "$PODMAN_LOG" ]; ok
rm "$tmp/bin/mv"
"$kit" flag set CATALOG_MARKS_ENABLED true
[ "$("$kit" flags)" = $'FAMILY_RECORD_INTERESTS_ENABLED=true\nCATALOG_MARKS_ENABLED=true'$'\n'"$lookup_defaults" ]; ok
"$kit" flag set FAMILY_RECORD_INTERESTS_ENABLED false
[ "$("$kit" flags)" = $'FAMILY_RECORD_INTERESTS_ENABLED=false\nCATALOG_MARKS_ENABLED=true'$'\n'"$lookup_defaults" ]; ok
for provider in estate brave off; do
  "$kit" flag set LOOKUP_PROVIDER "$provider"
  "$kit" flags | grep -Fx "LOOKUP_PROVIDER=$provider" >/dev/null
done; ok
for endpoint in 'http://search.example:8888/search' 'https://[::1]:8443' 'http://10.1.2.3:80'; do
  "$kit" flag set LOOKUP_ESTATE_SEARCH_URL "$endpoint"
  "$kit" flags | grep -Fx "LOOKUP_ESTATE_SEARCH_URL=$endpoint" >/dev/null
done; ok
"$kit" flag set LOOKUP_PREMIUM_REQUIRED true
"$kit" flags | grep -Fx 'LOOKUP_PREMIUM_REQUIRED=true' >/dev/null
ok
cp "$conf/flags.env" "$tmp/flags-before"
for bad in 'ftp://search.example:8888/search' 'http://:8888/search' 'http://search.example/search' \
  'http://search.example:0/search' 'http://search.example:65536/search' 'http://search.example:8888/other' \
  'http://search.example:8888/search/extra' 'http://search.example:8888/search?format=json' \
  'http://user@search.example:8888/search' 'http://search.example:8888/search;true'; do
  if "$kit" flag set LOOKUP_ESTATE_SEARCH_URL "$bad" >"$tmp/out" 2>&1; then exit 1; else [ "$?" -eq 2 ]; fi
  cmp "$conf/flags.env" "$tmp/flags-before"
done; ok
for bad_key in LOOKUP_PROVIDERS BRAVE_SEARCH_API_KEY; do
  if "$kit" flag set "$bad_key" estate >"$tmp/out" 2>&1; then exit 1; else [ "$?" -eq 2 ]; fi
  cmp "$conf/flags.env" "$tmp/flags-before"
done
if "$kit" flag set LOOKUP_PROVIDER auto >"$tmp/out" 2>&1; then exit 1; else [ "$?" -eq 2 ]; fi
cmp "$conf/flags.env" "$tmp/flags-before"; ok
[ ! -s "$PODMAN_LOG" ]; ok
printf 'safety tests passed: %s cases\n' "$count"
