#!/usr/bin/env bash
# Family Gifting - household instance on rocket-fedora (LAN only). Runs ON the node.
# Repo copy of the node kit (this dir): run `deploy.sh install-units` from here so the node runs this copy. deploy/lan/podman-pod.sh is the simpler rehearsal launcher.
# Run this copy on the node; do not keep a divergent hand-edited copy.
#
#   deploy.sh init-secrets            create ~/.config/family-gifting/env (0600) once; never prints values
#   deploy.sh build <git-sha>         fetch + build images for that exact commit (no restart)
#   deploy.sh up                      create pod/volumes/containers if absent (first deploy)
#   deploy.sh redeploy <git-sha>      backup -> build -> replace api+web containers -> health
#   deploy.sh backup [label]          pg_dump (custom format) + uploads tar to node-local disk
#   deploy.sh restore-test [--require-nightly-today] [dump]  restore the newest nightly (or given) dump into a throwaway container, compare head + counts with the dump-time sidecar, write restore-test.status
#   deploy.sh offnode-copy [--dry-run] [--require-nightly-today]  copy new dumps + uploads tars to the dir declared in ~/.config/family-gifting/offnode.env, with retention
#   deploy.sh install-units           install systemd --user units (pod start at boot, nightly backup)
#   deploy.sh status | health
#
# Everything is addressed BY NAME (pod "family-gifting", containers "family-gifting-*",
# volumes "family-gifting-pgdata"/"family-gifting-uploads"). No wildcard or unfiltered podman verb.
# Data is household data: `redeploy` always takes a labelled backup first.
if [ "${BASH_SOURCE[0]}" != "$0" ] && [ "${FG_KIT_LIBRARY:-0}" != 1 ]; then
  echo "deploy.sh cannot be sourced without FG_KIT_LIBRARY=1" >&2
  return 2
fi

# Call explicitly after loading as a library; sourcing defines functions only.
kit_init() {
  POD="${FG_POD:-family-gifting}"
  [[ "$POD" =~ ^[a-z0-9][a-z0-9-]{0,40}$ ]] || { echo "invalid FG_POD" >&2; return 2; }
  ROOT="${FG_ROOT:-$HOME/family-gifting}"
  SRC="$ROOT/src"
  BACKUPS="$ROOT/backups"
  RESTORE_STATUS="$ROOT/restore-test.status"
  OFFNODE_STATUS="$ROOT/offnode.status"
  CONF_DIR="$HOME/.config/family-gifting"
  ENV_FILE="$CONF_DIR/env"
  FLAGS_FILE="$CONF_DIR/flags.env"
  OFFNODE_CONF="$CONF_DIR/offnode.env"
  FLAG_NAMES=(
    FAMILY_RECORD_INTERESTS_ENABLED CATALOG_MARKS_ENABLED
    LOOKUP_PROVIDER LOOKUP_ESTATE_SEARCH_URL LOOKUP_PREMIUM_REQUIRED
  )
  REPO_URL="https://github.com/miethe/family-shopping-dashboard.git"
  PGVOL="${POD}-pgdata"
  UPVOL="${POD}-uploads"
  PG_IMAGE=docker.io/library/postgres:16-alpine
  NGINX_IMAGE=docker.io/library/nginx:stable-alpine
  KEEP_NIGHTLY="${FG_KEEP_NIGHTLY:-14}"
  HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
}

valid_flag_value() {
  local endpoint='^https?://([a-zA-Z0-9]([a-zA-Z0-9.-]*[a-zA-Z0-9])?|\[[0-9a-fA-F:.]+\]):([0-9]{1,5})(/search)?$'
  case "$1" in
    FAMILY_RECORD_INTERESTS_ENABLED|CATALOG_MARKS_ENABLED|LOOKUP_PREMIUM_REQUIRED)
      [[ "$2" == true || "$2" == false ]] ;;
    LOOKUP_PROVIDER) [[ "$2" == estate || "$2" == brave || "$2" == off ]] ;;
    LOOKUP_ESTATE_SEARCH_URL)
      [[ "$2" =~ $endpoint ]] && (( 10#${BASH_REMATCH[3]} >= 1 && 10#${BASH_REMATCH[3]} <= 65535 )) ;;
    *) return 1 ;;
  esac
}

load_flags() {
  local line key value
  FAMILY_RECORD_INTERESTS_ENABLED="${FAMILY_RECORD_INTERESTS_ENABLED:-false}"
  CATALOG_MARKS_ENABLED="${CATALOG_MARKS_ENABLED:-false}"
  LOOKUP_PROVIDER="${LOOKUP_PROVIDER:-off}"
  LOOKUP_ESTATE_SEARCH_URL="${LOOKUP_ESTATE_SEARCH_URL:-}"
  LOOKUP_PREMIUM_REQUIRED="${LOOKUP_PREMIUM_REQUIRED:-false}"
  if [ -f "$FLAGS_FILE" ]; then
    while IFS= read -r line || [ -n "$line" ]; do
      if [[ "$line" != *=* ]]; then echo "invalid flags file line" >&2; return 2; fi
      key="${line%%=*}"; value="${line#*=}"
      if ! valid_flag_value "$key" "$value"; then
        echo "invalid flags file line" >&2; return 2
      fi
      printf -v "$key" '%s' "$value"
    done < "$FLAGS_FILE"
  fi
  for key in "${FLAG_NAMES[@]}"; do
    if [ "$key" = LOOKUP_ESTATE_SEARCH_URL ] && [ -z "${!key}" ]; then
      continue
    fi
    valid_flag_value "$key" "${!key}" || { echo "invalid flag value" >&2; return 2; }
    export "$key"
  done
}

flag_usage() {
  echo "usage: flag set FLAG VALUE (see node-kit README)" >&2
  return 2
}

load_flag_config() {
  # Secrets retain their existing shell-env format; the flags file is never sourced.
  if [ -f "$ENV_FILE" ]; then set -a; . "$ENV_FILE"; set +a; fi
  load_flags
}

do_flag_set() {
  if [ "$#" -ne 2 ] || ! valid_flag_value "$1" "$2"; then flag_usage; return 2; fi
  # Refuse to overwrite an invalid file, preserving operator input for correction.
  load_flags || return
  mkdir -p "$CONF_DIR" || return
  local tmp line
  tmp="$(mktemp "$CONF_DIR/.flags.env.XXXXXXXX")" || return
  if ! {
    if [ -f "$FLAGS_FILE" ]; then
      while IFS= read -r line || [ -n "$line" ]; do
        if [ "${line%%=*}" != "$1" ]; then printf '%s\n' "$line"; fi
      done < "$FLAGS_FILE"
    fi
    printf '%s=%s\n' "$1" "$2"
  } > "$tmp" || ! chmod 0644 "$tmp" || ! mv -f "$tmp" "$FLAGS_FILE"; then
    rm -f "$tmp"; return 1
  fi
}

load_env() {
  [ -f "$ENV_FILE" ] || { echo "missing $ENV_FILE - run: $0 init-secrets" >&2; exit 2; }
  unset BRAVE_SEARCH_API_KEY
  set -a; . "$ENV_FILE"; set +a
  load_flags || return
  : "${LAN_BIND_IP:?}" "${LAN_PORT:?}" "${POSTGRES_PASSWORD:?}" "${JWT_SECRET_KEY:?}"
}

# The parent retains the lock; Podman and any processes it starts must not.
podman() {
  if [ "${WATCHDOG_MODE:-0}" = 1 ]; then
    timeout -k 2 15 "$(type -P podman)" "$@" 9>&-
  else
    command podman "$@" 9>&-
  fi
}

# Service-owned cgroups can kill conmon and fuse-overlayfs after this script exits.
in_service() {
  [ -r "${FG_CGROUP_FILE:-/proc/self/cgroup}" ] || return 2
  awk -F/ '{for (i=1; i<=NF; i++) if ($i ~ /\.service$/ && $i !~ /^user@[0-9]+\.service$/) found=1} END {exit !found}' "${FG_CGROUP_FILE:-/proc/self/cgroup}"
}

spawn_podman() {
  if in_service; then
    if ! command -v systemd-run >/dev/null 2>&1; then
      echo "ERROR: systemd service cgroup hazard: systemd-run unavailable; refusing unsafe container launch" >&2
      return 1
    fi
    local rc=0
    if [ "${WATCHDOG_MODE:-0}" = 1 ]; then
      timeout -k 2 15 systemd-run --user --scope --quiet --collect -- "$(type -P podman)" "$@" 9>&- || rc=$?
    else
      systemd-run --user --scope --quiet --collect -- "$(type -P podman)" "$@" 9>&- || rc=$?
    fi
    if [ "$rc" -ne 0 ]; then
      echo "ERROR: scoped podman launch failed ($rc); service cgroup cleanup hazard; no unsafe fallback" >&2
      return "$rc"
    fi
  else
    local detection_rc=$?
    if [ "$detection_rc" -ne 1 ]; then
      echo "ERROR: cannot inspect cgroup; refusing unsafe container launch" >&2
      return 1
    fi
    podman "$@"
  fi
}

warn_service() {
  if in_service; then
    echo "WARNING: systemd service cgroup cleanup can kill container helpers; scoped launches are in use" >&2
  else
    local detection_rc=$?
    if [ "$detection_rc" -ne 1 ]; then echo "ERROR: cannot inspect cgroup; refusing unsafe container launch" >&2; return 1; fi
  fi
}

# 0 alive, 1 confirmed failure, 2 timeout/unknown.
exec_liveness() {
  local name rc
  for name in "${POD}-api" "${POD}-web"; do
    rc=0; timeout -k 2 15 "$(type -P podman)" exec "$name" true 9>&- >/dev/null 2>&1 || rc=$?
    case "$rc" in 0) ;; 124|137) return 2 ;; *) return 1 ;; esac
  done
}

pg() { podman exec "${POD}-postgres" "$@"; }

probe() {
  curl --max-time 5 -fsS "http://${LAN_BIND_IP}:${LAN_PORT}/health" >/dev/null 2>&1 &&
    curl --max-time 5 -fsS -o /dev/null "http://${LAN_BIND_IP}:${LAN_PORT}/login" >/dev/null 2>&1
}

health() {
  load_env
  for _ in $(seq 1 90); do
    if probe; then
      echo "healthy: http://${LAN_BIND_IP}:${LAN_PORT}/"; return 0
    fi
    sleep 2
  done
  echo "health check did not pass" >&2; return 1
}

run_api() {
  local -a brave_env=()
  if [[ "${LOOKUP_PROVIDER:-off}" == brave && -n "${BRAVE_SEARCH_API_KEY:-}" ]]; then
    brave_env=(-e BRAVE_SEARCH_API_KEY)
  fi
  spawn_podman run -d --pod "$POD" --name "${POD}-api" --restart unless-stopped \
    --memory 768m --cpus 1.5 --pids-limit 512 \
    -e "DATABASE_URL=postgresql+psycopg://gifting:${POSTGRES_PASSWORD}@postgres:5432/family_gifting" \
    -e "JWT_SECRET_KEY=${JWT_SECRET_KEY}" -e "CORS_ORIGINS=http://${LAN_BIND_IP}:${LAN_PORT}" \
    -e PUBLIC_API_URL= -e UPLOAD_DIR=/tmp/uploads \
    -e "LOOKUP_PROVIDER=${LOOKUP_PROVIDER:-off}" \
    -e "LOOKUP_ESTATE_SEARCH_URL=${LOOKUP_ESTATE_SEARCH_URL:-}" \
    -e "LOOKUP_PREMIUM_REQUIRED=${LOOKUP_PREMIUM_REQUIRED:-false}" \
    "${brave_env[@]}" \
    -e CATALOG_MARKS_DIR=/tmp/uploads/catalog-marks \
    -e "CATALOG_MARKS_ENABLED=${CATALOG_MARKS_ENABLED:-false}" \
    -e "FAMILY_RECORD_INTERESTS_ENABLED=${FAMILY_RECORD_INTERESTS_ENABLED:-false}" \
    -e "APPLE_HOUSEHOLD_EMAILS=${APPLE_HOUSEHOLD_EMAILS:-}" -e "HOUSEHOLD_EMAILS=${HOUSEHOLD_EMAILS:-}" \
    -e "HOUSEHOLD_OWNER_USER_ID=${HOUSEHOLD_OWNER_USER_ID:-}" \
    -e UVICORN_HOST=127.0.0.1 -e FORWARDED_ALLOW_IPS=127.0.0.1 \
    -v "${UPVOL}:/tmp/uploads" "localhost/${POD}-api:current" >/dev/null
}

run_web() {
  # podman sets HOSTNAME to the pod name, so Next would bind only the pod IP without the override
  spawn_podman run -d --pod "$POD" --name "${POD}-web" --restart unless-stopped \
    --memory 512m --cpus 1.0 --pids-limit 256 \
    "localhost/${POD}-web:current" sh -c 'HOSTNAME=0.0.0.0 exec node server.js' >/dev/null
}

run_gateway() {
  spawn_podman run -d --pod "$POD" --name "${POD}-gateway" \
    --restart unless-stopped --memory 64m --cpus 0.5 \
    -v "$ROOT/nginx.conf:/etc/nginx/conf.d/default.conf:ro,Z" "$NGINX_IMAGE" >/dev/null
}

container_state() { podman inspect --format '{{.State.Status}}' "$1" 2>/dev/null; }

sustained_health() {
  local i name
  for i in 1 2 3; do
    probe || return 1
    [ "$i" -eq 3 ] || sleep 10
  done
  for name in "${POD}-api" "${POD}-web" "${POD}-gateway"; do
    [ "$(container_state "$name")" = running ] || return 1
  done
  exec_liveness
}

watch_status() {
  { printf "timestamp=%s\nstate=%s\nlast_action=%s\n" "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "$1" "$2"; watch_receipts; } > "$ROOT/watchdog.status.tmp"
  mv "$ROOT/watchdog.status.tmp" "$ROOT/watchdog.status"
}

watch_log() {
  printf '%s %s\n' "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "$*" >> "$ROOT/watchdog.log"
  tail -n 500 "$ROOT/watchdog.log" > "$ROOT/watchdog.log.tmp"
  mv "$ROOT/watchdog.log.tmp" "$ROOT/watchdog.log"
}

# Return 2 when a state read cannot establish an answer.
watch_unknown() {
  watch_log "WATCHDOG UNKNOWN $1"
  watch_status unknown "$1"
  return 2
}

watch_probe() {
  local rc
  for path in health login; do
    if curl --max-time 5 -fsS "http://${LAN_BIND_IP}:${LAN_PORT}/$path" >/dev/null 2>&1; then :
    else
      rc=$?
      case "$rc" in 28|124|137) return 2 ;; *) return 1 ;; esac
    fi
  done
}

watch_state() {
  local name="$1" out rc err="$ROOT/watchdog.inspect.err"
  if out="$(podman inspect --format '{{.State.Status}}' "$name" 2>"$err")"; then
    case "$out" in running|exited|stopped|created) printf '%s' "$out" ;; *) return 2 ;; esac
  else
    rc=$?
    if [ "$rc" -ne 124 ] && [ "$rc" -ne 137 ] && grep -Eqi 'no such (container|object)' "$err"; then
      printf '%s' missing
    else
      return 2
    fi
  fi
}

recreate() {
  local name="$1" state="$2"
  watch_log "recreate $name"
  watch_status recovering "recreate $name"
  if [ "$state" != missing ]; then
    podman rm -f "$name" >/dev/null 2>&1 || return 1
  fi
  case "$name" in
    "${POD}-api") run_api ;;
    "${POD}-web") run_web ;;
    "${POD}-gateway") run_gateway ;;
  esac >/dev/null
}

do_watchdog() {
  local failures=0 rc=0 name state pid i
  local -a names states broken
  mkdir -p "$ROOT"
  exec 9>"$ROOT/.deploy.lock"
  flock -n 9 || return 0
  export WATCHDOG_MODE=1
  load_env
  if [ -f "$ROOT/watchdog.failures" ]; then read -r failures < "$ROOT/watchdog.failures" || failures=0; fi
  [[ "$failures" =~ ^[0-9]+$ ]] || failures=0
  # A healthy HTTP response also requires both application filesystems to work.
  for i in 1 2; do
    rc=0; watch_probe || rc=$?
    if [ "$rc" -eq 0 ]; then rc=0; exec_liveness || rc=$?; fi
    if [ "$rc" -eq 0 ]; then
      printf '0\n' > "$ROOT/watchdog.failures"
      watch_status healthy "health probe passed"
      return 0
    fi
    if [ "$rc" -eq 2 ]; then watch_unknown "health curl or exec" || :; return 0; fi
    [ "$i" -eq 2 ] || sleep 3
  done
  names=("${POD}-postgres" "${POD}-api" "${POD}-web" "${POD}-gateway")
  states=() broken=()
  # Observe everything before acting, so an unknown cannot follow an earlier repair.
  for name in "${names[@]}"; do
    if state="$(watch_state "$name")"; then :; else watch_unknown "inspect $name" || :; return 0; fi
    states+=("$state")
    if [ "$state" = running ] && [ "$name" != "${POD}-postgres" ]; then
      if pid="$(podman inspect --format '{{.State.Pid}}' "$name" 2>/dev/null)" && [[ "$pid" =~ ^[1-9][0-9]*$ ]]; then :
      else watch_unknown "inspect pid $name" || :; return 0; fi
      if [ ! -d "${FG_PROC_ROOT:-/proc}/$pid" ]; then broken+=("$name"); continue; fi
      for i in 1 2; do
        rc=0; podman exec "$name" true >/dev/null 2>&1 || rc=$?
        if [ "$rc" -eq 0 ]; then break; fi
        if [ "$rc" -eq 124 ] || [ "$rc" -eq 137 ]; then watch_unknown "exec $name" || :; return 0; fi
        broken+=("$name"); break
      done
    fi
  done
  if [ "$failures" -ge 3 ]; then watch_status gave-up "recovery limit reached"; return 1; fi
  for i in 0 1 2 3; do
    name="${names[$i]}"; state="${states[$i]}"
    if [ "$name" = "${POD}-postgres" ]; then
      if [ "$state" != running ]; then
        watch_log "start $name"; watch_status recovering "start $name"
        if ! spawn_podman start "$name" >/dev/null; then
          watch_log "WATCHDOG POSTGRES DOWN"; watch_status postgres-down "start $name failed"; return 1
        fi
      fi
    elif [ "$state" = exited ] || [ "$state" = stopped ]; then
      watch_log "start $name"; watch_status recovering "start $name"
      spawn_podman start "$name" >/dev/null || rc=1
    elif [ "$state" != running ]; then
      recreate "$name" "$state" || rc=1
    else
      for state in "${broken[@]-}"; do
        [ "$state" != "$name" ] || recreate "$name" running || rc=1
      done
    fi
  done
  if [ "$failures" -eq 1 ]; then
    watch_log "restart ${POD}-gateway"; watch_status recovering "restart ${POD}-gateway"
    spawn_podman restart "${POD}-gateway" >/dev/null || rc=1
  elif [ "$failures" -eq 2 ]; then
    recreate "${POD}-api" "${states[1]}" && recreate "${POD}-web" "${states[2]}" || rc=1
  fi
  if [ "$rc" -eq 0 ]; then
    rc=0; watch_probe || rc=$?
    if [ "$rc" -eq 0 ]; then rc=0; exec_liveness || rc=$?; fi
    if [ "$rc" -eq 0 ]; then printf '0\n' > "$ROOT/watchdog.failures"; watch_status healthy "health probe passed"; return 0; fi
    if [ "$rc" -eq 2 ]; then watch_unknown "health curl or exec" || :; return 0; fi
  fi
  failures=$((failures + 1))
  printf '%s\n' "$failures" > "$ROOT/watchdog.failures"
  watch_log "probe or recovery failed (pass $failures)"
  if [ "$failures" -ge 3 ]; then
    watch_log "WATCHDOG GAVE UP after $failures failed recovery passes"
    watch_status gave-up "recovery limit reached"
  fi
  return 1
}

do_build() {
  local sha="${1:?usage: build <git-sha>}"
  mkdir -p "$ROOT" || return 1
  [ -d "$SRC/.git" ] || git clone -q "$REPO_URL" "$SRC" || return 1
  git -C "$SRC" fetch -q origin '+refs/heads/*:refs/remotes/origin/*' '+refs/pull/*/head:refs/remotes/origin/pr/*' || return 1
  git -C "$SRC" checkout -q --detach "$sha" || return 1
  local full; full="$(git -C "$SRC" rev-parse HEAD)" || return 1
  nice -n 10 podman build -q --cpu-quota 400000 --cpu-period 100000 -t "localhost/${POD}-api:${full:0:12}" "$SRC/services/api" >/dev/null 9>&- || return 1
  nice -n 10 podman build -q --cpu-quota 400000 --cpu-period 100000 -t "localhost/${POD}-web:${full:0:12}" \
    --build-arg NEXT_PUBLIC_API_URL=/api/v1 --build-arg NEXT_PUBLIC_WS_URL=/ws "$SRC/apps/web" >/dev/null 9>&- || return 1
  podman tag "localhost/${POD}-api:${full:0:12}" "localhost/${POD}-api:current" || return 1
  podman tag "localhost/${POD}-web:${full:0:12}" "localhost/${POD}-web:current" || return 1
  install -m 0644 "$SRC/deploy/lan/nginx.conf" "$ROOT/nginx.conf" || return 1
  echo "$full" > "$ROOT/DEPLOYED_SHA.pending" || return 1
  echo "built ${full}"
}

do_up() {
  warn_service
  load_env
  podman pod exists "$POD" || spawn_podman pod create --name "$POD" \
    --publish "${LAN_BIND_IP}:${LAN_PORT}:80" \
    --add-host postgres:127.0.0.1 --add-host api:127.0.0.1 --add-host web:127.0.0.1 >/dev/null
  podman volume exists "$PGVOL" || podman volume create "$PGVOL" >/dev/null
  podman volume exists "$UPVOL" || podman volume create "$UPVOL" >/dev/null
  podman container exists "${POD}-postgres" || spawn_podman run -d --pod "$POD" --name "${POD}-postgres" \
    --restart unless-stopped --memory 512m --cpus 1.0 --pids-limit 256 \
    -e POSTGRES_DB=family_gifting -e POSTGRES_USER=gifting -e "POSTGRES_PASSWORD=${POSTGRES_PASSWORD}" \
    -v "${PGVOL}:/var/lib/postgresql/data" "$PG_IMAGE" >/dev/null
  for _ in $(seq 1 60); do pg pg_isready -U gifting -d family_gifting >/dev/null 2>&1 && break; sleep 2; done
  podman container exists "${POD}-api" || run_api
  podman container exists "${POD}-web" || run_web
  podman container exists "${POD}-gateway" || run_gateway
  health
  exec_liveness || { echo "container filesystem liveness failed or timed out" >&2; return 1; }
  [ -f "$ROOT/DEPLOYED_SHA.pending" ] && mv "$ROOT/DEPLOYED_SHA.pending" "$ROOT/DEPLOYED_SHA" || true
}

validate_dump() {
  local dump="$1" toc
  [ -s "$dump" ] || { echo "backup validation failed: empty dump" >&2; return 1; }
  toc="$(podman exec -i "${POD}-postgres" pg_restore -l < "$dump")" || {
    echo "backup validation failed: pg_restore cannot read $dump" >&2; return 1;
  }
  [ -n "$toc" ] || { echo "backup validation failed: empty table of contents" >&2; return 1; }
}

lock_operations() {
  local wait="${FG_LOCK_WAIT:-180}"
  [[ "$wait" =~ ^[0-9]+$ ]] || wait=180
  mkdir -p "$ROOT"
  exec 9>"$ROOT/.deploy.lock"
  flock -w "$wait" 9 || { echo "could not acquire deploy lock within ${wait} seconds" >&2; exit 1; }
}

# ---- live state readers (aggregates only, never row contents) ----
live_counts() {
  local o
  o="$(pg psql -X -U gifting -d family_gifting -Atc "select (select count(*) from users)||','||(select count(*) from gifts)" 2>/dev/null)" || return 1
  [[ "$o" =~ ^[0-9]+,[0-9]+$ ]] || return 1
  printf '%s\n' "$o"
}

live_head_info() {
  local o
  o="$(pg psql -X -U gifting -d family_gifting -Atc "select count(*)||':'||coalesce(max(version_num),'') from alembic_version" 2>/dev/null)" || return 1
  [[ "$o" =~ ^1:[A-Za-z0-9_]+$ ]] || return 1
  printf '%s\n' "$o"
}

# ---- backup-name enumeration: NUL-safe, one directory, anchored names, ordered by the timestamp in the name ----
# list_dumps <dir> <nightly|all>  -> LIST_RESULT = bases (no .dump), newest timestamp first. Non-zero only if the listing failed;
# an empty directory is success with an empty LIST_RESULT.
list_dumps() {
  local dir="$1" kind="$2" tmpf re p name k
  local -a keys=()
  LIST_RESULT=()
  [ -n "$dir" ] && [ -n "$POD" ] && [[ "$dir" == /* ]] && [ -d "$dir" ] || return 1
  tmpf="$(umask 077; mktemp "$ROOT/.list.XXXXXX")" || return 1
  if ! find "$dir" -maxdepth 1 -type f -name '*.dump' -print0 > "$tmpf"; then rm -f -- "$tmpf"; return 1; fi
  case "$kind" in
    nightly) re="^${POD}-([0-9]{8}T[0-9]{6})-nightly\\.dump\$" ;;
    all) re="^${POD}-([0-9]{8}T[0-9]{6})-([A-Za-z0-9._-]+)\\.dump\$" ;;
    *) rm -f -- "$tmpf"; return 1 ;;
  esac
  while IFS= read -r -d '' p; do
    name="${p##*/}"
    if [[ "$name" =~ $re ]]; then keys+=("${BASH_REMATCH[1]}|${name%.dump}"); fi
  done < "$tmpf"
  rm -f -- "$tmpf"
  if [ "${#keys[@]}" -gt 0 ]; then
    while IFS= read -r -d '' k; do LIST_RESULT+=("${k#*|}"); done < <(printf '%s\0' "${keys[@]}" | LC_ALL=C sort -z -r)
  fi
  return 0
}

# rm_set <dir> <base>: delete one backup set by validated absolute path; empty or odd arguments abort before any delete.
rm_set() {
  local dir="$1" base="$2" ext p
  if [ -z "$dir" ] || [ -z "$base" ] || [[ "$dir" != /* ]] || [ ! -d "$dir" ]; then echo "refusing delete: bad directory or name" >&2; return 1; fi
  [[ "$base" =~ ^${POD}-[0-9]{8}T[0-9]{6}-[A-Za-z0-9._-]+$ ]] || { echo "refusing delete: unexpected name" >&2; return 1; }
  for ext in dump uploads.tar counts; do
    p="$dir/$base.$ext"
    if [ -f "$p" ] && [ ! -L "$p" ]; then rm -f -- "$p" || return 1; fi
  done
}

# prune_nightly <dir> <keep> [dry]: keep the newest <keep> nightly sets (by name timestamp); PRUNED = number removed.
prune_nightly() {
  local dir="$1" keep="$2" dry="${3:-0}" i=0 base
  PRUNED=0
  [[ "$keep" =~ ^[1-9][0-9]*$ ]] || return 1
  list_dumps "$dir" nightly || return 1
  for base in "${LIST_RESULT[@]}"; do
    i=$((i + 1))
    [ "$i" -gt "$keep" ] || continue
    if [ "$dry" = 1 ]; then echo "dry-run: would prune $base"
    else rm_set "$dir" "$base" || return 1; fi
    PRUNED=$((PRUNED + 1))
  done
}

# ---- receipts (status files the watchdog reads; counts only, never row contents) ----
# Every value is reduced to a safe character set and one line; a failed write leaves the old receipt untouched and returns non-zero.
sanitize_val() {
  local LC_ALL=C v="$1" bad='[^A-Za-z0-9._:,@+/-]'
  v="${v//$'\n'/?}"
  v="${v//$bad/?}"
  printf '%s' "${v:0:200}"
}

write_receipt() { # <file> key=value...
  local f="$1" tmp line k v; shift
  [ -n "$f" ] && [ -n "$ROOT" ] || return 1
  for line in "$@"; do
    k="${line%%=*}"
    if ! [[ "$k" =~ ^[a-z_]+$ ]] || [ "$line" = "$k" ]; then return 1; fi
  done
  mkdir -p "$ROOT" || return 1
  tmp="$(umask 077; mktemp "${f}.XXXXXX")" || return 1
  if ! {
    printf 'timestamp=%s\nepoch=%s\n' "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "$(date +%s)"
    for line in "$@"; do
      k="${line%%=*}"; v="${line#*=}"
      printf '%s=%s\n' "$k" "$(sanitize_val "$v")"
    done
  } > "$tmp"; then rm -f -- "$tmp"; return 1; fi
  mv -fT -- "$tmp" "$f" || { rm -f -- "$tmp"; return 1; }
}

receipt_log() {
  local log="$1" msg; shift
  local LC_ALL=C bad='[^A-Za-z0-9._:,@+/= -]'
  msg="$*"; msg="${msg//$'\n'/?}"; msg="${msg//$bad/?}"; msg="${msg:0:300}"
  ( umask 077; printf '%s %s\n' "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "$msg" >> "$log" ) || return 0
  ( umask 077; tail -n 200 "$log" > "${log}.tmp" ) && mv -fT -- "${log}.tmp" "$log"
  return 0
}

receipt_field() { sed -n "s/^$2=//p" "$1" 2>/dev/null | head -n 1; }

# One status line per receipt for the watchdog: state, plus age in hours.
receipt_summary() {
  local name="$1" f="$2" max="$3" st ep age reason now
  now="$(date +%s)"
  [ -f "$f" ] || { echo "${name}=none"; return 0; }
  st="$(receipt_field "$f" state)"; ep="$(receipt_field "$f" epoch)"
  [[ "$ep" =~ ^[0-9]+$ ]] || { echo "${name}=UNREADABLE"; return 0; }
  age=$(( (now - ep) / 3600 ))
  reason="$(receipt_field "$f" reason)"
  case "$st" in
    ok) if [ "$age" -gt "$max" ]; then echo "${name}=STALE age_h=${age}"; else echo "${name}=ok age_h=${age}"; fi ;;
    unconfigured) echo "${name}=unconfigured age_h=${age}" ;;
    *) echo "${name}=FAILED reason=${reason:-unknown} age_h=${age}" ;;
  esac
}

watch_receipts() {
  receipt_summary restore_test "$RESTORE_STATUS" "${FG_RESTORE_MAX_AGE_H:-36}"
  receipt_summary offnode_copy "$OFFNODE_STATUS" "${FG_OFFNODE_MAX_AGE_H:-36}"
}

# ---- backup ----
# Counts and head are read just before and just after pg_dump and kept in a sidecar, so a restore is
# compared with the database as it was when the dump was taken, not with whatever live holds later.
write_sidecar() { # <base> <head1> <head2> <counts1> <counts2>
  local base="$1" tmp
  tmp="$(umask 077; mktemp "${base}.counts.XXXXXX")" || return 1
  printf 'head_before=%s\nhead_after=%s\nusers_before=%s\nusers_after=%s\ngifts_before=%s\ngifts_after=%s\n' \
    "$2" "$3" "${4%%,*}" "${5%%,*}" "${4##*,}" "${5##*,}" > "$tmp" || { rm -f -- "$tmp"; return 1; }
  mv -fT -- "$tmp" "${base}.counts"
}

do_backup() {
  local label="${1:-nightly}" ts base h1 h2 c1 c2
  [[ "$label" =~ ^[A-Za-z0-9._-]+$ ]] || { echo "invalid backup label" >&2; return 1; }
  [ -n "$ROOT" ] && [ -n "$BACKUPS" ] || return 1
  mkdir -p "$BACKUPS" || return 1
  chmod 700 "$BACKUPS" || return 1
  # A nightly run invalidates yesterday's success marker until it succeeds itself.
  if [ "$label" = nightly ]; then rm -f -- "$ROOT/backup-nightly.ok" || return 1; fi
  ts="$(date +%Y%m%dT%H%M%S)"
  base="$BACKUPS/${POD}-${ts}-${label}"
  if ! { h1="$(live_head_info)" && c1="$(live_counts)"; }; then echo "backup: cannot read live schema head and counts" >&2; return 1; fi
  pg pg_dump -U gifting -d family_gifting -Fc > "${base}.dump.tmp" || return 1
  mv "${base}.dump.tmp" "${base}.dump" || return 1
  if ! { h2="$(live_head_info)" && c2="$(live_counts)"; }; then echo "backup: cannot read live schema head and counts" >&2; return 1; fi
  spawn_podman run --rm -v "${UPVOL}:/u:ro" "$PG_IMAGE" tar -C /u -cf - . > "${base}.uploads.tar" || return 1
  chmod 600 "${base}.dump" "${base}.uploads.tar" || return 1
  write_sidecar "$base" "$h1" "$h2" "$c1" "$c2" || return 1
  validate_dump "${base}.dump" || return 1
  if [ "$label" = nightly ]; then
    write_receipt "$ROOT/backup-nightly.ok" state=ok "day=$(date +%Y%m%d)" "dump=$(basename "${base}.dump")" || return 1
    # prune ONLY nightly sets beyond the newest $KEEP_NIGHTLY, by timestamp in the name; labelled (pre-redeploy) backups are kept
    prune_nightly "$BACKUPS" "$KEEP_NIGHTLY" || echo "warning: local retention pruning failed" >&2
  fi
  echo "${base}.dump"
}

# True when today's nightly backup succeeded (its marker); MARKER_DUMP = that dump's base name.
nightly_marker_ok() {
  local f="$ROOT/backup-nightly.ok"
  MARKER_DUMP=""
  [ -n "$ROOT" ] && [ -f "$f" ] && [ ! -L "$f" ] || return 1
  [ "$(receipt_field "$f" state)" = ok ] && [ "$(receipt_field "$f" day)" = "$(date +%Y%m%d)" ] || return 1
  MARKER_DUMP="$(receipt_field "$f" dump)"
  [ -n "$MARKER_DUMP" ]
}

# ---- scheduled restore-test ----
restore_fail() { # <dump-or-empty> <reason> [key=value...]   (state defaults to failed; "state=" in extras overrides via RT_STATE)
  local dump="$1" reason="$2" st="${RT_STATE:-failed}" shown=none; shift 2
  RT_STATE=""
  [ -z "$dump" ] || shown="$(basename "$dump")"
  if ! write_receipt "$RESTORE_STATUS" "state=$st" "reason=$reason" "dump=$shown" "$@"; then
    echo "RESTORE-TEST: could not write receipt $RESTORE_STATUS" >&2
  fi
  receipt_log "$ROOT/restore-test.log" "$st $reason dump=$shown"
  echo "RESTORE-TEST ${st^^}: $reason (dump=$shown)" >&2
  return 1
}

restore_abort() { # <signal>
  if [ -n "${RT_CID:-}" ]; then podman rm -f "$RT_CID" >/dev/null 2>&1 || :; RT_CID=""; fi
  write_receipt "$RESTORE_STATUS" state=failed "reason=interrupted-$1" dump=none || :
  exit 143
}

sidecar_get() { receipt_field "$1" "$2"; }

restore_test_run() { # <dump> <base> <ts> <kind>
  local dump="$1" base="$2" ts="$3" kind="$4" c="${POD}-restoretest" side rc=0 ready=0 cid
  local rhead rcounts lcounts lhead tarf entries=missing ru rg
  local hb ha ub ua gb ga
  side="${dump%.dump}.counts"
  if [ ! -f "$side" ] || [ -L "$side" ]; then
    RT_STATE=no-baseline; restore_fail "$dump" no-baseline "dump_ts=$ts" "kind=$kind"; return 1
  fi
  hb="$(sidecar_get "$side" head_before)"; ha="$(sidecar_get "$side" head_after)"
  ub="$(sidecar_get "$side" users_before)"; ua="$(sidecar_get "$side" users_after)"
  gb="$(sidecar_get "$side" gifts_before)"; ga="$(sidecar_get "$side" gifts_after)"
  if ! [[ "$ub" =~ ^[0-9]+$ && "$ua" =~ ^[0-9]+$ && "$gb" =~ ^[0-9]+$ && "$ga" =~ ^[0-9]+$ && "$hb" =~ ^1:[A-Za-z0-9_]+$ && "$ha" =~ ^1:[A-Za-z0-9_]+$ ]]; then
    RT_STATE=no-baseline; restore_fail "$dump" baseline-invalid "dump_ts=$ts" "kind=$kind"; return 1
  fi
  if podman container exists "$c"; then podman rm -f "$c" >/dev/null 2>&1 || :; fi
  cid="$(spawn_podman run -d --name "$c" --memory 512m --cpus 1.0 -e POSTGRES_PASSWORD=restoretest \
    -e POSTGRES_USER=gifting -e POSTGRES_DB=family_gifting "$PG_IMAGE" 2>/dev/null)" || { restore_fail "$dump" container-start-failed "dump_ts=$ts" "kind=$kind"; return 1; }
  cid="${cid##*$'\n'}"
  if ! [[ "$cid" =~ ^[0-9a-f]{64}$ ]]; then cid="$(podman inspect --format '{{.Id}}' "$c" 2>/dev/null)" || cid=""; fi
  [[ "$cid" =~ ^[0-9a-f]{64}$ ]] || { restore_fail "$dump" container-id-unknown "dump_ts=$ts" "kind=$kind"; return 1; }
  RT_CID="$cid"
  for _ in $(seq 1 60); do
    # TCP, not the socket: the image's init-time server listens on the socket only, so a socket check can pass before the final restart.
    if podman exec "$cid" pg_isready -h 127.0.0.1 -U gifting -d family_gifting >/dev/null 2>&1; then ready=1; break; fi
    sleep 2
  done
  [ "$ready" = 1 ] || { restore_fail "$dump" throwaway-not-ready "dump_ts=$ts" "kind=$kind"; return 1; }
  sleep 2
  podman exec -i "$cid" pg_restore -U gifting -d family_gifting --no-owner < "$dump" >/dev/null 2>&1 || rc=$?
  [ "$rc" -eq 0 ] || { restore_fail "$dump" "pg_restore-exit-$rc" "dump_ts=$ts" "kind=$kind"; return 1; }
  rhead="$(podman exec "$cid" psql -X -U gifting -d family_gifting -Atc "select count(*)||':'||coalesce(max(version_num),'') from alembic_version" 2>/dev/null)" || rhead=""
  rcounts="$(podman exec "$cid" psql -X -U gifting -d family_gifting -Atc "select (select count(*) from users)||','||(select count(*) from gifts)" 2>/dev/null)" || rcounts=""
  lcounts="$(live_counts)" || lcounts=unreadable
  lhead="$(live_head_info)" || lhead=unreadable
  tarf="${dump%.dump}.uploads.tar"
  if [ -f "$tarf" ] && [ ! -L "$tarf" ] && [ -s "$tarf" ] && entries="$(tar -tf "$tarf" 2>/dev/null | wc -l | tr -d ' ')"; then :; else entries=unreadable; fi
  local -a kv=("dump_ts=$ts" "kind=$kind" "restored_head=${rhead}" "baseline_head=${hb}" "restored_counts=${rcounts}"
    "baseline_users=${ub}-${ua}" "baseline_gifts=${gb}-${ga}" "live_counts=${lcounts}" "live_head=${lhead}" "uploads_entries=${entries}")
  [[ "$rcounts" =~ ^[0-9]+,[0-9]+$ ]] || { restore_fail "$dump" restored-counts-invalid "${kv[@]}"; return 1; }
  [[ "$rhead" =~ ^1:[A-Za-z0-9_]+$ ]] || { restore_fail "$dump" restored-head-invalid "${kv[@]}"; return 1; }
  if [ "$rhead" != "$hb" ] && [ "$rhead" != "$ha" ]; then restore_fail "$dump" head-mismatch "${kv[@]}"; return 1; fi
  ru="${rcounts%%,*}"; rg="${rcounts##*,}"
  if [ "$ru" -lt "$(( ub < ua ? ub : ua ))" ] || [ "$ru" -gt "$(( ub > ua ? ub : ua ))" ]; then restore_fail "$dump" users-count-mismatch "${kv[@]}"; return 1; fi
  if [ "$rg" -lt "$(( gb < ga ? gb : ga ))" ] || [ "$rg" -gt "$(( gb > ga ? gb : ga ))" ]; then restore_fail "$dump" gifts-count-mismatch "${kv[@]}"; return 1; fi
  [[ "$entries" =~ ^[0-9]+$ ]] || { restore_fail "$dump" "uploads-tar-${entries}" "${kv[@]}"; return 1; }
  write_receipt "$RESTORE_STATUS" state=ok reason=none "dump=$(basename "$dump")" "${kv[@]}" || { echo "RESTORE-TEST: could not write receipt" >&2; return 1; }
  receipt_log "$ROOT/restore-test.log" "ok dump=$(basename "$dump") head=${rhead#1:} restored=${rcounts}"
  echo "restore-test dump=$(basename "$dump") restored(users,gifts)=${rcounts} live=${lcounts} head=${rhead#1:} uploads_entries=${entries}"
}

# deploy.sh restore-test [--require-nightly-today] [dump]
# No dump given: the newest NIGHTLY dump (by name timestamp) that is no older than FG_RESTORE_MAX_DUMP_AGE_H (36).
# --require-nightly-today: today's nightly backup must have succeeded (its marker) and be the dump tested.
# Restores into a throwaway container named ${POD}-restoretest and removes it by the ID it created. Always writes the
# receipt; a failed receipt write is itself a failure. Non-zero on any failure.
do_restore_test() {
  local require=0 dump="" base="" kind=nightly ts rc=0 max="${FG_RESTORE_MAX_DUMP_AGE_H:-36}" dep
  if [ "${1:-}" = --require-nightly-today ]; then require=1; shift; fi
  dump="${1:-}"
  if [ "$require" = 1 ] && ! nightly_marker_ok; then restore_fail "" nightly-not-done-today; return 1; fi
  if [ -z "$dump" ]; then
    list_dumps "$BACKUPS" nightly || { restore_fail "" listing-failed; return 1; }
    [ "${#LIST_RESULT[@]}" -gt 0 ] || { restore_fail "" no-nightly-dump; return 1; }
    base="${LIST_RESULT[0]}"; dump="$BACKUPS/$base.dump"
    ts="${base#"${POD}-"}"; ts="${ts%%-*}"
    dep="$(date -d "${ts:0:4}-${ts:4:2}-${ts:6:2} ${ts:9:2}:${ts:11:2}:${ts:13:2}" +%s 2>/dev/null)" || dep=0
    if [ "$dep" -le 0 ] || [ $(( ($(date +%s) - dep) / 3600 )) -gt "$max" ]; then restore_fail "$dump" dump-stale "dump_ts=$ts" kind=nightly; return 1; fi
    if [ "$require" = 1 ] && [ "$MARKER_DUMP" != "$base.dump" ]; then restore_fail "$dump" nightly-marker-mismatch "dump_ts=$ts" kind=nightly; return 1; fi
  else
    base="$(basename "$dump" .dump)"
    if [[ ! "$base" =~ ^${POD}-([0-9]{8}T[0-9]{6})-([A-Za-z0-9._-]+)$ ]] || [ ! -f "$dump" ] || [ -L "$dump" ] || [ ! -s "$dump" ]; then
      restore_fail "" invalid-dump-argument; return 1
    fi
    ts="${BASH_REMATCH[1]}"; kind=named
  fi
  [ -s "$dump" ] || { restore_fail "$dump" empty-dump "dump_ts=$ts" "kind=$kind"; return 1; }
  RT_CID=""
  trap 'restore_abort TERM' TERM; trap 'restore_abort INT' INT; trap 'restore_abort HUP' HUP
  restore_test_run "$dump" "$base" "$ts" "$kind" || rc=$?
  trap - TERM INT HUP
  if [ -n "${RT_CID:-}" ]; then podman rm -f "$RT_CID" >/dev/null 2>&1 || :; RT_CID=""; fi
  return "$rc"
}

# One clearly marked call from do_redeploy (cfbackup-1208): the pre-redeploy dump must restore and match before containers change.
redeploy_restore_gate() { # <dump>
  local bk="$1"
  do_restore_test "$bk" >/dev/null || { echo "pre-redeploy backup failed restore-test (see $RESTORE_STATUS); containers untouched; backup: $bk" >&2; return 1; }
  echo "pre-redeploy restore-test: ok"
}

# ---- off-node copy (storage doctrine tenets 4, 5, 7, 8) ----
# The destination is an explicit, operator-declared directory on a DIFFERENT physical device (the NAS):
# FG_OFFNODE_DIR in $OFFNODE_CONF (or the environment). Nothing is mounted or configured here; an undeclared destination
# is state=unconfigured, never a guess. All checks run on resolved real paths.
offnode_dev() { stat -c %d -- "$1" 2>/dev/null; }

offnode_fail() { # <reason> [key=value...]
  local reason="$1"; shift
  if [ "${OFFNODE_DRY:-0}" != 1 ]; then
    write_receipt "$OFFNODE_STATUS" state=failed "reason=$reason" "$@" || echo "OFFNODE-COPY: could not write receipt" >&2
    receipt_log "$ROOT/offnode.log" "FAILED $reason"
  fi
  echo "OFFNODE-COPY FAILED: $reason" >&2
  return 1
}

sha_of() { # <file> -> hex on stdout; non-zero when the checksum command fails
  local out h
  out="$(sha256sum -- "$1" 2>/dev/null)" || return 1
  h="${out%% *}"
  [[ "$h" =~ ^[0-9a-f]{64}$ ]] || return 1
  printf '%s\n' "$h"
}

# 0 identical, 1 different, 2 a checksum command failed
files_match() {
  local a b
  a="$(sha_of "$1")" || return 2
  b="$(sha_of "$2")" || return 2
  [ "$a" = "$b" ]
}

# offnode_put <src> <destdir> <name>: temp file created exclusively inside the destination, verified, then renamed over the name.
# 3 = content mismatch, 4 = checksum command failed, 5 = refused (symlink/non-file), 1 = other failure
offnode_put() {
  local src="$1" sub="$2" name="$3" tmp rc=0
  if [ -L "$sub/$name" ] || { [ -e "$sub/$name" ] && [ ! -f "$sub/$name" ]; }; then return 5; fi
  tmp="$(umask 077; mktemp "$sub/.${name}.XXXXXX")" || return 1
  if ! cat -- "$src" > "$tmp"; then rm -f -- "$tmp"; return 1; fi
  files_match "$src" "$tmp" || rc=$?
  if [ "$rc" -ne 0 ]; then rm -f -- "$tmp"; if [ "$rc" -eq 2 ]; then return 4; fi; return 3; fi
  if ! { chmod 600 "$tmp" && mv -fT -- "$tmp" "$sub/$name"; }; then rm -f -- "$tmp"; return 1; fi
}

# offnode_sync_file <src> <destdir> <name>: sets ACT=copied|repaired|verified. Existing copies are checksummed, not trusted.
offnode_sync_file() {
  local src="$1" sub="$2" name="$3" d="$2/$3" rc=0
  ACT=copied
  if [ -L "$d" ]; then return 5; fi
  if [ -e "$d" ]; then
    [ -f "$d" ] || return 5
    files_match "$src" "$d" || rc=$?
    case "$rc" in 0) ACT=verified; return 0 ;; 1) ACT=repaired ;; *) return 4 ;; esac
  fi
  if [ "$OFFNODE_DRY" = 1 ]; then return 0; fi
  offnode_put "$src" "$sub" "$name"
}

# deploy.sh offnode-copy [--dry-run] [--require-nightly-today]
do_offnode_copy() {
  OFFNODE_DRY=0
  local require=0 arg dest keep="${FG_OFFNODE_KEEP:-30}" line
  dest="${FG_OFFNODE_DIR:-}"
  for arg in "$@"; do
    case "$arg" in --dry-run) OFFNODE_DRY=1 ;; --require-nightly-today) require=1 ;; *) echo "usage: offnode-copy [--dry-run] [--require-nightly-today]" >&2; return 2 ;; esac
  done
  if [ -z "$dest" ] && [ -f "$OFFNODE_CONF" ]; then
    line="$(grep -E '^FG_OFFNODE_DIR=' "$OFFNODE_CONF" | tail -n 1 || true)"; dest="${line#FG_OFFNODE_DIR=}"
    line="$(grep -E '^FG_OFFNODE_KEEP=' "$OFFNODE_CONF" | tail -n 1 || true)"; [ -z "$line" ] || keep="${line#FG_OFFNODE_KEEP=}"
  fi
  [[ "$keep" =~ ^[1-9][0-9]*$ ]] || { offnode_fail invalid-keep; return 1; }
  if [ -z "$dest" ]; then
    if [ "$OFFNODE_DRY" != 1 ]; then write_receipt "$OFFNODE_STATUS" state=unconfigured reason=no-destination-declared || echo "OFFNODE-COPY: could not write receipt" >&2; fi
    echo "offnode-copy: no destination declared (set FG_OFFNODE_DIR in $OFFNODE_CONF); nothing copied" >&2
    return 0
  fi
  if [ "$require" = 1 ] && ! nightly_marker_ok; then offnode_fail nightly-not-done-today; return 1; fi
  [[ "$dest" == /* ]] || { offnode_fail destination-not-absolute; return 1; }
  [ -d "$dest" ] || { offnode_fail destination-missing; return 1; }
  local rdest rback sub rsub
  rdest="$(realpath -e -- "$dest" 2>/dev/null)" || { offnode_fail destination-unresolvable; return 1; }
  rback="$(realpath -e -- "$BACKUPS" 2>/dev/null)" || { offnode_fail backups-unresolvable; return 1; }
  [ -n "$rdest" ] && [ -n "$rback" ] || { offnode_fail destination-unresolvable; return 1; }
  [ -w "$rdest" ] || { offnode_fail destination-not-writable; return 1; }
  # Doctrine tenet 5: a second path on the same physical device is not a backup.
  if [ "${FG_OFFNODE_ALLOW_SAME_DEVICE:-0}" != 1 ] && [ "$(offnode_dev "$rdest")" = "$(offnode_dev "$rback")" ]; then
    offnode_fail destination-same-device; return 1
  fi
  sub="$rdest/${POD}"
  case "$sub/" in "$rback"/*) offnode_fail destination-inside-backups; return 1 ;; esac
  case "$rback/" in "$sub"/*) offnode_fail destination-contains-backups; return 1 ;; esac
  if [ -L "$sub" ]; then offnode_fail destination-subdir-symlink; return 1; fi
  if [ -e "$sub" ] && [ ! -d "$sub" ]; then offnode_fail destination-subdir-not-directory; return 1; fi
  if [ ! -e "$sub" ] && [ "$OFFNODE_DRY" != 1 ]; then
    mkdir -m 700 -- "$sub" || { offnode_fail destination-mkdir-failed; return 1; }
  fi
  if [ -d "$sub" ]; then
    rsub="$(realpath -e -- "$sub" 2>/dev/null)" || { offnode_fail destination-unresolvable; return 1; }
    [ "$rsub" = "$sub" ] || { offnode_fail destination-subdir-resolves-elsewhere; return 1; }
    [ "$(stat -c %a -- "$sub" 2>/dev/null)" = 700 ] || chmod 700 -- "$sub" || { offnode_fail destination-chmod-failed; return 1; }
  fi
  if [ -d "$sub" ] && [ "${FG_OFFNODE_ALLOW_SAME_DEVICE:-0}" != 1 ] && [ "$(offnode_dev "$sub")" = "$(offnode_dev "$rback")" ]; then
    offnode_fail destination-same-device; return 1
  fi
  list_dumps "$BACKUPS" all || { offnode_fail local-listing-failed; return 1; }
  local -a sets=("${LIST_RESULT[@]}")
  local base ext name src n_copied=0 n_repaired=0 n_verified=0 n_skipped=0 rc changed
  for base in "${sets[@]}"; do
    if ! { [ -f "$BACKUPS/$base.dump" ] && [ ! -L "$BACKUPS/$base.dump" ] && [ -s "$BACKUPS/$base.dump" ] \
      && [ -f "$BACKUPS/$base.uploads.tar" ] && [ ! -L "$BACKUPS/$base.uploads.tar" ] && [ -s "$BACKUPS/$base.uploads.tar" ]; }; then
      n_skipped=$((n_skipped + 1)); continue
    fi
    changed=0
    for ext in dump uploads.tar counts; do
      name="$base.$ext"; src="$BACKUPS/$name"
      if [ "$ext" = counts ] && { [ ! -f "$src" ] || [ -L "$src" ]; }; then continue; fi
      rc=0; offnode_sync_file "$src" "$sub" "$name" || rc=$?
      if [ "$rc" -ne 0 ]; then
        case "$rc" in
          3) offnode_fail checksum-mismatch "last=$base" ;;
          4) offnode_fail checksum-failed "last=$base" ;;
          5) offnode_fail destination-file-refused "last=$base" ;;
          *) offnode_fail copy-failed "last=$base" ;;
        esac
        return 1
      fi
      case "$ACT" in copied) changed=1; if [ "$OFFNODE_DRY" = 1 ]; then echo "dry-run: would copy $name"; fi ;;
        repaired) changed=2; if [ "$OFFNODE_DRY" = 1 ]; then echo "dry-run: would repair $name"; fi ;; esac
    done
    case "$changed" in 0) n_verified=$((n_verified + 1)) ;; 1) n_copied=$((n_copied + 1)) ;; *) n_repaired=$((n_repaired + 1)) ;; esac
  done
  # Retention at the destination: nightly sets beyond the newest $keep by name timestamp; labelled sets and unrecognised files are left alone.
  PRUNED=0
  if [ -d "$sub" ]; then
    prune_nightly "$sub" "$keep" "$OFFNODE_DRY" || { offnode_fail retention-failed; return 1; }
  fi
  if [ "$OFFNODE_DRY" = 1 ]; then
    echo "dry-run: would_copy=$n_copied would_repair=$n_repaired verified=$n_verified would_prune=$PRUNED skipped_incomplete=$n_skipped dest=$sub"
    return 0
  fi
  write_receipt "$OFFNODE_STATUS" state=ok reason=none "copied=$n_copied" "repaired=$n_repaired" "verified=$n_verified" "pruned=$PRUNED" "skipped_incomplete=$n_skipped" "keep=$keep" \
    || { echo "OFFNODE-COPY: could not write receipt" >&2; return 1; }
  receipt_log "$ROOT/offnode.log" "ok copied=$n_copied repaired=$n_repaired verified=$n_verified pruned=$PRUNED"
  echo "offnode-copy copied=$n_copied repaired=$n_repaired verified=$n_verified pruned=$PRUNED skipped_incomplete=$n_skipped"
}

# A single revision is required: ambiguous or unreadable state must never trigger an image-only rollback.
db_head() {
  local head
  head="$(pg psql -X -v ON_ERROR_STOP=1 -U gifting -d family_gifting -Atc 'SELECT version_num FROM alembic_version')" || return 1
  [[ "$head" =~ ^[a-zA-Z0-9_]+$ ]] || return 1
  printf '%s\n' "$head"
}

restore_redeploy_db() {
  local dump="$1"
  echo "Restoring pre-redeploy database dump"
  # Disconnect all clients and replace the database so objects introduced by the failed migration disappear.
  pg psql -X -v ON_ERROR_STOP=1 -U gifting -d postgres -c 'DROP DATABASE family_gifting WITH (FORCE)' >/dev/null &&
    pg psql -X -v ON_ERROR_STOP=1 -U gifting -d postgres -c 'CREATE DATABASE family_gifting' >/dev/null &&
    podman exec -i "${POD}-postgres" pg_restore --exit-on-error --no-owner -U gifting -d family_gifting < "$dump"
}

rollback_database() {
  local old_head="$1" dump="$2" current_head
  if current_head="$(db_head)" && [ "$current_head" = "$old_head" ]; then
    echo "Database head unchanged: $old_head"
    return 0
  fi
  echo "Database head moved or could not be read; downgrading to $old_head with new image"
  if spawn_podman run --rm --pod "$POD" --entrypoint alembic \
    -e "DATABASE_URL=postgresql+psycopg://gifting:${POSTGRES_PASSWORD}@postgres:5432/family_gifting" \
    "localhost/${POD}-api:current" downgrade "$old_head" &&
    current_head="$(db_head)" && [ "$current_head" = "$old_head" ]; then
    echo "Database downgrade complete: $old_head"
    return 0
  fi
  echo "Database downgrade failed; restoring backup" >&2
  if restore_redeploy_db "$dump" && current_head="$(db_head)" && [ "$current_head" = "$old_head" ]; then
    echo "Database restore complete: $old_head"
    return 0
  fi
  echo "ERROR: database downgrade and backup restore failed; old images were not restarted; backup: $dump" >&2
  return 1
}

do_redeploy() {
  local sha="${1:?usage: redeploy <git-sha>}" bk old_api old_web old_sha old_nginx old_head
  warn_service
  load_env
  bk="$(do_backup "pre-redeploy-${sha:0:12}")" || { echo "pre-redeploy backup failed; containers untouched" >&2; exit 1; }
  validate_dump "$bk" || { echo "pre-redeploy backup invalid; containers untouched" >&2; exit 1; }
  echo "pre-redeploy backup: $bk"
  redeploy_restore_gate "$bk" || exit 1  # cfbackup-1208: restore-test gate (single call)
  old_head="$(db_head)" || { echo "cannot determine a single live database head; containers untouched" >&2; exit 1; }
  echo "pre-redeploy alembic head: $old_head"
  old_api="$(podman image inspect --format '{{.Id}}' "localhost/${POD}-api:current")" || exit 1
  old_web="$(podman image inspect --format '{{.Id}}' "localhost/${POD}-web:current")" || exit 1
  old_sha="$(cat "$ROOT/DEPLOYED_SHA")" || { echo "missing deployed SHA" >&2; exit 1; }
  old_nginx="$(cat "$ROOT/nginx.conf" && printf ' .')" || { echo "missing gateway config; containers untouched" >&2; exit 1; }
  if ! (set -e; do_build "$sha"); then
    printf '%s' "${old_nginx% .}" > "$ROOT/nginx.conf" || { echo "failed to restore gateway config" >&2; exit 3; }
    podman tag "$old_api" "localhost/${POD}-api:current"
    podman tag "$old_web" "localhost/${POD}-web:current"
    rm -f "$ROOT/DEPLOYED_SHA.pending"
    echo "build failed; containers untouched; backup: $bk" >&2
    exit 1
  fi
  local health_rc=1
  if podman rm -f --ignore "${POD}-api" "${POD}-web" >/dev/null 2>&1 && run_api && run_web &&
     spawn_podman restart "${POD}-gateway" >/dev/null && health; then
    health_rc=0; sustained_health || health_rc=$?
    if [ "$health_rc" -eq 0 ]; then
      mv "$ROOT/DEPLOYED_SHA.pending" "$ROOT/DEPLOYED_SHA"
      return
    fi
    if [ "$health_rc" -eq 2 ]; then
      echo "deployment health UNKNOWN: filesystem exec timed out; no automatic rollback; backup: $bk" >&2
      return 2
    fi
  fi
  echo "deployment failed; stopping new containers before database rollback" >&2
  if ! podman rm -f --ignore "${POD}-api" "${POD}-web" >/dev/null 2>&1; then
    echo "ERROR: cannot stop new containers; database rollback aborted; backup: $bk" >&2
    exit 3
  fi
  rollback_database "$old_head" "$bk" || exit 3
  echo "Restoring previous images and restarting containers" >&2
  if printf '%s' "${old_nginx% .}" > "$ROOT/nginx.conf" &&
     podman tag "$old_api" "localhost/${POD}-api:current" &&
     podman tag "$old_web" "localhost/${POD}-web:current" &&
     podman rm -f --ignore "${POD}-api" "${POD}-web" >/dev/null 2>&1 &&
     run_api && run_web && spawn_podman restart "${POD}-gateway" >/dev/null && health; then
    health_rc=0; sustained_health || health_rc=$?
    if [ "$health_rc" -eq 0 ]; then
      rm -f "$ROOT/DEPLOYED_SHA.pending"
      echo "ROLLED BACK to $old_sha; pre-redeploy backup: $bk" >&2
      exit 1
    fi
    if [ "$health_rc" -eq 2 ]; then
      rm -f "$ROOT/DEPLOYED_SHA.pending"
      echo "ROLLBACK UNKNOWN: filesystem exec timed out; backup: $bk" >&2
      exit 2
    fi
  fi
  rm -f "$ROOT/DEPLOYED_SHA.pending"
  echo "ROLLBACK UNHEALTHY; pre-redeploy backup: $bk" >&2
  exit 3
}

do_init_secrets() {
  mkdir -p "$CONF_DIR"; chmod 700 "$CONF_DIR"
  if [ -f "$ENV_FILE" ]; then echo "exists: $ENV_FILE (unchanged)"; return 0; fi
  umask 077
  {
    echo "LAN_BIND_IP=${FG_BIND_IP:-10.42.10.76}"
    echo "LAN_PORT=${FG_PORT:-3047}"
    echo "POSTGRES_PASSWORD=$(openssl rand -hex 32)"
    echo "JWT_SECRET_KEY=$(openssl rand -hex 32)"
  } > "$ENV_FILE"
  chmod 600 "$ENV_FILE"
  echo "created: $ENV_FILE (0600; values not printed)"
}

do_install_units() {
  mkdir -p "$HOME/.config/systemd/user"
  for u in family-gifting.service family-gifting-backup.service family-gifting-backup.timer family-gifting-watchdog.service family-gifting-watchdog.timer family-gifting-restoretest.service family-gifting-restoretest.timer family-gifting-offnode.service family-gifting-offnode.timer; do
    install -m 0644 "$HERE/systemd/$u" "$HOME/.config/systemd/user/$u"
  done
  install -m 0755 "$HERE/deploy.sh" "$ROOT/deploy.sh"
  systemctl --user daemon-reload
  systemctl --user enable family-gifting.service family-gifting-backup.timer family-gifting-watchdog.timer family-gifting-restoretest.timer family-gifting-offnode.timer
  systemctl --user start family-gifting.service family-gifting-backup.timer family-gifting-watchdog.timer family-gifting-restoretest.timer family-gifting-offnode.timer
}

kit_main() {
  set -euo pipefail
  kit_init
  case "${1:-}" in
  flags)
    load_flag_config
    local key
    for key in "${FLAG_NAMES[@]}"; do printf '%s=%s\n' "$key" "${!key}"; done
    ;;
  flag) shift; [ "${1:-}" = set ] || { flag_usage; return 2; }; shift; do_flag_set "$@" ;;
  _spawn-probe) shift; [ "$#" -eq 2 ] || exit 2; spawn_podman run -d --pull=never --name "$1" --memory 32m "$2" sleep 90 ;;
  init-secrets) do_init_secrets ;;
  build) shift; do_build "$@" ;;
  up) do_up ;;
  redeploy) lock_operations; shift; do_redeploy "$@" ;;
  backup) lock_operations; shift; do_backup "$@" ;;
  restore-test) lock_operations; shift; do_restore_test "$@" ;;
  offnode-copy) lock_operations; shift; do_offnode_copy "$@" ;;
  install-units) do_install_units ;;
  watchdog) do_watchdog ;;
  health) health ;;
  status)
    podman pod ps --filter "name=^${POD}\$"
    podman ps --filter "pod=${POD}" --format '{{.Names}} {{.Status}}'
    echo "deployed: $(cat "$ROOT/DEPLOYED_SHA" 2>/dev/null || echo unknown)" ;;
  *) sed -n '2,16p' "$0"; exit 2 ;;
esac

}

if [ "${BASH_SOURCE[0]}" = "$0" ]; then
  kit_main "$@"
fi
