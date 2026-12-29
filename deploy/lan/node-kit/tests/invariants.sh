#!/usr/bin/env bash
# Exercise each case in a fresh shell so assertion failures cannot be masked by a caller's conditional.
set -euo pipefail
kit="$(cd "$(dirname "$0")/.." && pwd)"

if [ "$#" -eq 0 ]; then
  failed=0
  for suite in restore watchdog retention; do
    case "$suite" in
      restore) cases=(success count-mismatch no-baseline cleanup-failure lock-timeout) ;;
      watchdog)
        cases=()
        for marker_case in missing unreadable malformed different; do
          for receipts in none restore offnode both; do cases+=("$marker_case/$receipts"); done
        done ;;
      retention) cases=(newer manual-newer manual-unreadable incomplete checksum listing after-prune local-newer local-listing local-after-prune) ;;
    esac
    suite_failed=0
    for scenario in "${cases[@]}"; do
      if ! bash "$0" "$suite" "$scenario"; then suite_failed=1; fi
    done
    if [ "$suite_failed" = 0 ]; then printf 'PASS %s invariant\n' "$suite"
    else failed=1; fi
  done
  [ "$failed" = 0 ] || exit 1
  echo "all three backup invariants passed"
  exit 0
fi

suite="$1"; scenario="$2"
tmp="$(mktemp -d)"
trap 'command rm -rf -- "${tmp:?}"' EXIT
export HOME="$tmp/home" FG_ROOT="$tmp/root" FG_POD=fgtest
export FG_OFFNODE_DIR="$tmp/nas" FG_OFFNODE_ALLOW_SAME_DEVICE=1 FG_OFFNODE_KEEP=1 FG_KEEP_NIGHTLY=1
FG_KIT_LIBRARY=1 source "$kit/deploy.sh"
kit_init
destination_set="$FG_OFFNODE_DIR/$POD"
marker="$ROOT/backup-nightly.ok"
mkdir -p "$HOME" "$BACKUPS" "$destination_set" "$tmp/uploads"
printf 'fixture\n' > "$tmp/uploads/fixture"
fakeid="$(printf 'ab%.0s' {1..32})"
marked="$POD-$(date +%Y%m%dT%H%M%S)-nightly"
newer="$POD-20991231T235959-nightly"
older="$POD-20000101T000000-nightly"
viol="$tmp/viol"
: > "$viol"
# Also intercept a regression that bypasses the shell stub with an executable lookup.
mkdir "$tmp/bin"
cat > "$tmp/bin/podman" <<'STUB'
#!/usr/bin/env bash
printf 'unexpected executable call: %s %s\n' "$0" "$*" >> "${FG_INVARIANT_VIOLATIONS:?}"
exit 97
STUB
chmod +x "$tmp/bin/podman"
ln -s podman "$tmp/bin/systemctl"
ln -s podman "$tmp/bin/systemd-run"
export PATH="$tmp/bin:$PATH" FG_INVARIANT_VIOLATIONS="$viol"

die() { printf 'FAIL %s/%s: %s\n' "$suite" "$scenario" "$*" >&2; exit 1; }
check() { "$@" || die "assertion failed: $*"; }
mkset() {
  printf 'invented dump\n' > "$1/$2.dump"
  command tar -C "$tmp/uploads" -cf "$1/$2.uploads.tar" .
  printf 'head=1:headA\nusers=2\ngifts=5\n' > "$1/$2.counts"
}
mark() { write_receipt "$marker" state=ok "day=$(date +%Y%m%d)" "dump=$1"; }
unreadable_marker() {
  # Simulate a read error even when the fixture runs as root.
  sed() { if [ "${@: -1}" = "$marker" ]; then return 1; fi; command sed "$@"; }
  mapfile() { if [[ /proc/self/fd/0 -ef "$marker" ]]; then return 1; fi; builtin mapfile "$@"; }
}

# Strict allowlist for every Podman invocation. Violations survive command substitutions and stderr suppression.
forbidden() { printf '%s\n' "$*" >> "$viol"; return 97; }
podman() {
  if [ "$suite" = retention ]; then
    case "$*" in
      "exec -i ${POD}-postgres pg_restore -l") cat >/dev/null; echo TOC; return 0 ;;
      "exec ${POD}-postgres pg_dump "*) echo 'invented dump'; return 0 ;;
      "exec ${POD}-postgres psql "*alembic_version*) echo 1:headA; return 0 ;;
      "exec ${POD}-postgres psql "*) echo 2,5; return 0 ;;
      "run --rm -v ${POD}-uploads:/u:ro "*' tar -C /u -cf - .') command tar -C "$tmp/uploads" -cf - .; return ;;
    esac
  fi
  case "$*" in
    "container exists ${POD}-restoretest") return 1 ;;
    "run -d --name ${POD}-restoretest --cidfile $ROOT/.rt."??????"/cid --network=none --memory 512m --cpus 1.0 --tmpfs /var/lib/postgresql/data:rw,mode=0700,size=256m -e POSTGRES_PASSWORD=restoretest -e POSTGRES_USER=gifting -e POSTGRES_DB=family_gifting $PG_IMAGE")
      printf '%s\n' "$fakeid" > "$6" ;;
    "rm -f -v --ignore $fakeid") [ "$scenario" != cleanup-failure ] ;;
    "exec $fakeid pg_isready "*) return 0 ;;
    "exec -i $fakeid pg_restore "*) cat >/dev/null ;;
    "exec $fakeid psql "*alembic_version*) echo 1:headA ;;
    "exec $fakeid psql "*)
      if [ "$scenario" = count-mismatch ]; then echo 3,5; else echo 2,5; fi ;;
    *) forbidden "podman $*" ;;
  esac
}
systemctl() { forbidden "systemctl $*"; }
systemd-run() { forbidden "systemd-run $*"; }
sleep() { :; }
in_service() { return 1; }

restore_case() {
  local rc=0 state=failed reason receipt="$ADHOC_STATUS"
  mkset "$BACKUPS" "$marked"
  case "$scenario" in
    success) state=ok; reason=none ;;
    count-mismatch) reason=users-count-mismatch ;;
    no-baseline) state=no-baseline; reason=no-baseline; command rm -- "$BACKUPS/$marked.counts" ;;
    cleanup-failure) reason=cleanup-failed ;;
    lock-timeout)
      reason=lock-timeout; receipt="$RESTORE_STATUS"
      exec 8>>"$ROOT/.deploy.lock"
      command flock -n 8
      FG_LOCK_WAIT=0 "$kit/deploy.sh" restore-test > "$tmp/out" 2>&1 || rc=$?
      exec 8>&- ;;
  esac
  if [ "$scenario" != lock-timeout ]; then
    do_restore_test "$BACKUPS/$marked.dump" > "$tmp/out" 2>&1 || rc=$?
  fi
  if [ -s "$viol" ]; then die "restore targeted live or unexpected objects: $(paste -sd ';' "$viol")"; fi
  if [ "$state" = ok ]; then check test "$rc" -eq 0; else check test "$rc" -ne 0; fi
  check test "$(receipt_field "$receipt" state)" = "$state"
  check test "$(receipt_field "$receipt" reason)" = "$reason"
}

watchdog_case() {
  local marker_case="${scenario%/*}" receipts="${scenario#*/}" expected_dump="$marked.dump" name line
  mkset "$BACKUPS" "$marked"
  case "$marker_case" in
    missing) ;;
    unreadable) mark "$expected_dump"; unreadable_marker ;;
    malformed) expected_dump=not-a-nightly-dump; mark "$expected_dump" ;;
    different) mkset "$BACKUPS" "$older"; mark "$older.dump" ;;
  esac
  case "$receipts" in restore|both) write_receipt "$RESTORE_STATUS" state=ok kind=nightly "dump=$expected_dump" ;; esac
  case "$receipts" in offnode|both) write_receipt "$OFFNODE_STATUS" state=ok "marked=$expected_dump" ;; esac
  watch_status healthy fixture
  for name in restore_test offnode_copy; do
    line="$(grep "^${name}=" "$ROOT/watchdog.status")" || die "missing $name line"
    case "$line" in
      "$name=none") case "$receipts/$name" in
        restore/restore_test|offnode/offnode_copy|both/*) die "receipt disappeared from status: $line" ;;
      esac ;;
      "$name=FAILED"*|"$name=PENDING"*|"$name=UNREADABLE"*) ;;
      *) die "$line" ;;
    esac
  done
}

retention_case() {
  local rc=0 ext dump expected=ok reason=""
  local -a args=(--require-nightly-today)
  if [[ "$scenario" == local-* ]]; then
    # Fix the new backup's name, so a clock-skewed set always ranks ahead of it.
    date() { if [ "$*" = +%Y%m%dT%H%M%S ]; then echo "${marked:7:15}"; else command date "$@"; fi; }
    mkset "$BACKUPS" "$newer"
    if [ "$scenario" = local-listing ]; then
      mark "$newer.dump"
      find() { if [ -e "$marker" ]; then echo 'marker visible during retention' >> "$viol"; fi; return 1; }
      do_backup nightly > "$tmp/out" 2>&1 || rc=$?
      if [ "$rc" = 0 ] || [ -e "$marker" ] || [ -s "$viol" ]; then
        die "retention listing failure left nightly successful or its marker visible"
      fi
    elif [ "$scenario" = local-after-prune ]; then
      rm() {
        command rm "$@" || return 1
        if [ "${*: -1}" = "$BACKUPS/$newer.dump" ]; then command rm -f -- "$BACKUPS/$marked.uploads.tar"; fi
      }
      do_backup nightly > "$tmp/out" 2>&1 || rc=$?
      check test "$rc" -ne 0
      check grep -Fxq 'backup: retained set incomplete' "$tmp/out"
      check test ! -e "$marker"
    else
      dump="$(do_backup nightly)" || die "nightly backup did not succeed"
      check test "$dump" = "$BACKUPS/$marked.dump"
      check test "$(receipt_field "$marker" dump)" = "$marked.dump"
      for ext in dump uploads.tar counts; do
        check test -s "$BACKUPS/$marked.$ext"
      done
    fi
    return 0
  fi

  mkset "$BACKUPS" "$marked"
  mark "$marked.dump"
  mkset "$destination_set" "$marked"
  case "$scenario" in
    newer) mkset "$destination_set" "$newer" ;;
    manual-newer) args=(); mkset "$destination_set" "$newer" ;;
    manual-unreadable)
      args=(); expected=failed; reason=nightly-marker-unreadable
      mkset "$destination_set" "$newer"; unreadable_marker ;;
    incomplete) command rm -- "$destination_set/$marked.counts" ;;
    checksum) expected=failed; reason=checksum-failed; sha256sum() { return 1; } ;;
    listing)
      expected=failed; reason=retention-failed
      find() { if [ "$1" = "$destination_set" ]; then return 1; fi; command find "$@"; } ;;
    after-prune)
      expected=failed; reason=retained-set-not-verified; mkset "$destination_set" "$older"
      rm() {
        command rm "$@" || return 1
        if [ "${*: -1}" = "$destination_set/$older.dump" ]; then command rm -f -- "$destination_set/$marked.uploads.tar"; fi
      } ;;
  esac
  do_offnode_copy "${args[@]}" > "$tmp/out" 2>&1 || rc=$?
  check test "$(receipt_field "$OFFNODE_STATUS" state)" = "$expected"
  if [ "$expected" = ok ]; then
    check test "$rc" -eq 0
    for ext in dump uploads.tar counts; do
      if ! cmp -s "$BACKUPS/$marked.$ext" "$destination_set/$marked.$ext"; then
        die "off-node receipt is ok but marked .$ext is missing or differs after pruning"
      fi
    done
  else
    check test "$rc" -ne 0
    check test "$(receipt_field "$OFFNODE_STATUS" reason)" = "$reason"
    if grep -Eq '^offnode-copy copied=|^state=ok$|^verified=' "$tmp/out" "$OFFNODE_STATUS"; then
      die "failed copy reported success or verification"
    fi
  fi
  case "$scenario" in
    newer|manual-newer)
      for ext in dump uploads.tar counts; do check test ! -e "$destination_set/$newer.$ext"; done ;;
    checksum|listing|manual-unreadable)
      for ext in dump uploads.tar counts; do check cmp -s "$BACKUPS/$marked.$ext" "$destination_set/$marked.$ext"; done ;;
    after-prune) check test ! -e "$destination_set/$marked.uploads.tar" ;;
  esac
}

case "$suite" in
  restore) restore_case ;;
  watchdog) watchdog_case ;;
  retention) retention_case ;;
  *) die "unknown suite" ;;
esac
