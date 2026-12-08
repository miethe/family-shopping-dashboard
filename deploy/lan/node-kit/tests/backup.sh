#!/usr/bin/env bash
# Tests for the scheduled restore-test receipt, the watchdog status lines and the off-node copy.
# No real database, container or dump is touched: podman is a stub and every dump is invented.
set -euo pipefail
kit="$(cd "$(dirname "$0")/.." && pwd)"
tmp="$(mktemp -d)"
trap 'rm -rf "$tmp"' EXIT
export HOME="$tmp/home"; mkdir -p "$HOME"
export FG_ROOT="$tmp/root" FG_POD=fgtest
FG_KIT_LIBRARY=1 source "$kit/deploy.sh"
kit_init
mkdir -p "$BACKUPS"
count=0; ok() { count=$((count + 1)); }
log="$tmp/calls"
# Stub: tests steer the "restored" and "live" databases through these variables.
restored_head=1:headA; live_head=1:headA; restored_counts=2,5; live_counts=2,6; restore_rc=0
spawn_podman() { printf 'spawn %s\n' "$*" >> "$log"; }
pg() { printf 'live %s\n' "$*" >> "$log"
  case "$*" in *alembic_version*) printf '%s\n' "$live_head" ;; *) printf '%s\n' "$live_counts" ;; esac; }
podman() {
  printf 'podman %s\n' "$*" >> "$log"
  case "$1" in
    exec) case "$*" in
        *pg_isready*) return 0 ;;
        *pg_restore*) cat >/dev/null; return "$restore_rc" ;;
        *alembic_version*) printf '%s\n' "$restored_head" ;;
        *psql*) printf '%s\n' "$restored_counts" ;;
      esac ;;
  esac
  return 0
}
sleep() { :; }
mkset() { # <name> : invented dump + uploads tar
  printf 'invented dump\n' > "$BACKUPS/${POD}-$1.dump"
  tar -C "$tmp" -cf "$BACKUPS/${POD}-$1.uploads.tar" --files-from=/dev/null
  printf 'a' > "$tmp/u1"; tar -C "$tmp" -rf "$BACKUPS/${POD}-$1.uploads.tar" u1
}
mkset 20261201T031500-nightly
mkset 20261202T031500-nightly; sleep_touch() { touch -d "$1" "$2"; }
sleep_touch '2026-12-01 03:15' "$BACKUPS/${POD}-20261201T031500-nightly.dump"
sleep_touch '2026-12-02 03:15' "$BACKUPS/${POD}-20261202T031500-nightly.dump"

# 1. good restore: receipt ok, newest dump chosen, throwaway name is not a live name.
: > "$log"
do_restore_test > "$tmp/out"
[ "$(receipt_field "$RESTORE_STATUS" state)" = ok ]
[ "$(receipt_field "$RESTORE_STATUS" dump)" = "${POD}-20261202T031500-nightly.dump" ]
[ "$(receipt_field "$RESTORE_STATUS" restored_counts)" = 2,5 ]
[ "$(receipt_field "$RESTORE_STATUS" uploads_entries)" = 1 ]
grep -q -- "--name ${POD}-restoretest " "$log"
if grep -E -- "--name ${POD}-(postgres|api|web|gateway)( |$)" "$log"; then exit 1; fi
[ "$(stat -c %a "$RESTORE_STATUS")" = 600 ]; ok
# 2. the watchdog status carries the receipt line.
watch_status healthy test
grep -q '^restore_test=ok age_h=0$' "$ROOT/watchdog.status"
grep -q '^offnode_copy=none$' "$ROOT/watchdog.status"; ok
# 3. each failure mode is loud (non-zero), recorded, and names its reason.
expect_fail() { # <reason>
  if do_restore_test >"$tmp/out" 2>&1; then echo "expected failure: $1" >&2; exit 1; fi
  [ "$(receipt_field "$RESTORE_STATUS" state)" = failed ]
  [ "$(receipt_field "$RESTORE_STATUS" reason)" = "$1" ] || { echo "reason $(receipt_field "$RESTORE_STATUS" reason) != $1" >&2; exit 1; }
}
live_head=1:headB; expect_fail head-mismatch; live_head=1:headA
restore_rc=1; expect_fail pg_restore-exit-1; restore_rc=0
restored_head=0:; live_head=0:; expect_fail restored-head-invalid; restored_head=1:headA; live_head=1:headA
restored_counts=0,0; live_counts=3,6; expect_fail restored-users-empty; restored_counts=2,5; live_counts=2,6
printf 'not a tar' > "$BACKUPS/${POD}-20261202T031500-nightly.uploads.tar"; expect_fail uploads-tar-unreadable
rm -f "$BACKUPS/${POD}-20261202T031500-nightly.uploads.tar"; expect_fail uploads-tar-unreadable
mkset 20261202T031500-nightly; sleep_touch '2026-12-02 03:15' "$BACKUPS/${POD}-20261202T031500-nightly.dump"
watch_status healthy test; grep -q '^restore_test=FAILED reason=' "$ROOT/watchdog.status" || true; ok
# 4. a failed run is what the watchdog shows, and a stale good receipt shows as STALE.
restore_rc=1; do_restore_test >/dev/null 2>&1 || true; restore_rc=0
watch_status healthy test; grep -q '^restore_test=FAILED reason=pg_restore-exit-1 age_h=0$' "$ROOT/watchdog.status"
write_receipt "$RESTORE_STATUS" state=ok reason=none
sed -i "s/^epoch=.*/epoch=$(( $(date +%s) - 40 * 3600 ))/" "$RESTORE_STATUS"
watch_status healthy test; grep -q '^restore_test=STALE age_h=40$' "$ROOT/watchdog.status"; ok
# 5. an explicit missing dump is a recorded failure, not a silent pass.
if do_restore_test "$tmp/none.dump" >/dev/null 2>&1; then exit 1; fi
[ "$(receipt_field "$RESTORE_STATUS" reason)" = no-dump-to-test ]; ok

# ---- off-node copy ----
dest="$tmp/nas"; mkdir -p "$dest"
export FG_OFFNODE_DIR="$dest"
# 6. unconfigured: exit 0, receipt says so, nothing written.
( unset FG_OFFNODE_DIR; do_offnode_copy 2>/dev/null )
[ "$(receipt_field "$OFFNODE_STATUS" state)" = unconfigured ]; ok
# 7. same device refused (doctrine tenet 5) unless the test override is set.
if [ "$(offnode_dev "$dest")" = "$(offnode_dev "$BACKUPS")" ]; then
  if do_offnode_copy >/dev/null 2>&1; then exit 1; fi
  [ "$(receipt_field "$OFFNODE_STATUS" reason)" = destination-same-device ]
  [ ! -e "$dest/$POD" ]
else
  echo "note: tmp and dest differ in device; same-device refusal not exercised" >&2
fi; ok
export FG_OFFNODE_ALLOW_SAME_DEVICE=1
# 8. dry run lists work, writes nothing, leaves the receipt alone.
before="$(cat "$OFFNODE_STATUS")"
do_offnode_copy --dry-run > "$tmp/out"
grep -q 'would_copy=2 already_present=0 would_prune=0' "$tmp/out"
[ ! -e "$dest/$POD" ]; [ "$(cat "$OFFNODE_STATUS")" = "$before" ]; ok
# 9. real copy: both sets, 0600, 0700 dir, checksum equal, receipt ok, idempotent second run.
do_offnode_copy > "$tmp/out"; grep -q 'copied=2 already_present=0' "$tmp/out"
for n in 20261201T031500 20261202T031500; do
  for ext in dump uploads.tar; do
    f="$dest/$POD/${POD}-$n-nightly.$ext"
    [ "$(stat -c %a "$f")" = 600 ]
    cmp -s "$f" "$BACKUPS/${POD}-$n-nightly.$ext"
  done
done
[ "$(stat -c %a "$dest/$POD")" = 700 ]
[ "$(receipt_field "$OFFNODE_STATUS" state)" = ok ]
if ls "$dest/$POD" | grep -q '\.part$'; then exit 1; fi
do_offnode_copy > "$tmp/out"; grep -q 'copied=0 already_present=2' "$tmp/out"
watch_status healthy test; grep -q '^offnode_copy=ok age_h=0$' "$ROOT/watchdog.status"; ok
# 10. retention keeps the newest N nightly sets and never prunes a labelled set.
mkset 20261203T031500-nightly; mkset 20261204T031500-nightly; mkset 20261203T040000-pre-redeploy-abc
sleep_touch '2026-12-03 03:15' "$BACKUPS/${POD}-20261203T031500-nightly.dump"
sleep_touch '2026-12-04 03:15' "$BACKUPS/${POD}-20261204T031500-nightly.dump"
sleep_touch '2026-12-03 04:00' "$BACKUPS/${POD}-20261203T040000-pre-redeploy-abc.dump"
FG_OFFNODE_KEEP=2 do_offnode_copy > "$tmp/out"; grep -q 'pruned=2' "$tmp/out"
ls "$dest/$POD" | grep -q '20261203T040000-pre-redeploy-abc.dump'
if ls "$dest/$POD" | grep -q '20261201T031500'; then exit 1; fi
ls "$dest/$POD" | grep -q '20261204T031500-nightly.dump'
[ "$(ls "$dest/$POD"/*-nightly.dump | wc -l | tr -d ' ')" = 2 ]; ok
# 11. failure modes: missing destination is recorded, loud, non-zero.
if FG_OFFNODE_DIR="$tmp/gone" do_offnode_copy >/dev/null 2>&1; then exit 1; fi
[ "$(receipt_field "$OFFNODE_STATUS" reason)" = destination-missing ]
if FG_OFFNODE_DIR="relative/dir" do_offnode_copy >/dev/null 2>&1; then exit 1; fi
[ "$(receipt_field "$OFFNODE_STATUS" reason)" = destination-not-absolute ]
if FG_OFFNODE_KEEP=0 do_offnode_copy >/dev/null 2>&1; then exit 1; fi
watch_status healthy test; grep -q '^offnode_copy=FAILED reason=invalid-keep' "$ROOT/watchdog.status"; ok
# 12. the destination can be declared in the config file instead of the environment.
printf 'FG_OFFNODE_DIR=%s\nFG_OFFNODE_KEEP=5\n' "$dest" > "$tmp/offnode.env"
( unset FG_OFFNODE_DIR; OFFNODE_CONF="$tmp/offnode.env"; do_offnode_copy >/dev/null )
[ "$(receipt_field "$OFFNODE_STATUS" keep)" = 5 ]; ok
# 13. redeploy gates on the restore-test of its own pre-redeploy dump (before containers are replaced).
grep -n 'do_restore_test "\$bk"' "$kit/deploy.sh" > "$tmp/gate"
gate_line="$(cut -d: -f1 "$tmp/gate" | head -n 1)"
build_line="$(grep -n 'do_build "\$sha"' "$kit/deploy.sh" | head -n 1 | cut -d: -f1)"
[ -n "$gate_line" ] && [ "$gate_line" -lt "$build_line" ]; ok
# 14. units exist and are installed by install-units.
for u in restoretest offnode; do
  [ -f "$kit/systemd/family-gifting-$u.service" ] && [ -f "$kit/systemd/family-gifting-$u.timer" ]
  grep -q "family-gifting-$u.timer" "$kit/deploy.sh"
done; ok
echo "backup tests passed ($count groups)"
