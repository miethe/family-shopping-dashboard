#!/usr/bin/env bash
# Tests for the dump-time baseline, scheduled restore-test receipt, watchdog status lines, redeploy gate,
# retention and the off-node copy. No real database, container or dump is touched: podman, pg and the tar
# producer are stubs, every dump is invented, and every destructive call's argv is recorded and asserted.
set -euo pipefail
kit="$(cd "$(dirname "$0")/.." && pwd)"
tmp="$(mktemp -d)"
trap 'unset -f rm; command rm -rf "$tmp"' EXIT
export HOME="$tmp/home"; mkdir -p "$HOME"
export FG_ROOT="$tmp/root" FG_POD=fgtest
FG_KIT_LIBRARY=1 source "$kit/deploy.sh"
kit_init
mkdir -p "$BACKUPS" "$tmp/u" "$tmp/nas"
printf 'upload\n' > "$tmp/u/file1"
dest="$(realpath "$tmp/nas")"
count=0; ok() { count=$((count + 1)); }
log="$tmp/calls"; rmlog="$tmp/rmlog"; viol="$tmp/viol"; : > "$log"; : > "$rmlog"; : > "$viol"
fakeid="$(printf 'ab%.0s' $(seq 1 32))"

# ---- stubs ----
live_head_val=1:headA; live_counts_val=2,5
restored_head=1:headA; restored_counts=2,5; restore_rc=0; container_exists=1
sha_fail=0; find_fail=0
sleep() { :; }
rm() { # every removal must be: rm -f -- <absolute path under a directory the kit owns>
  printf '%s\n' "$*" >> "$rmlog"
  if [ "$#" -ne 3 ] || [ "$1" != -f ] || [ "$2" != -- ] || [[ "$3" != /* ]]; then echo "BAD-ARGV: $*" >> "$viol"; return 1; fi
  case "$3" in "$ROOT"/*|"$dest"/*|"$BACKUPS"/*|"$tmp"/ret/*|"$tmp"/old/*) ;; *) echo "BAD-PATH: $3" >> "$viol"; return 1 ;; esac
  command rm -f -- "$3"
}
sha256sum() { if [ "$sha_fail" = 1 ]; then return 1; fi; command sha256sum "$@"; }
find() { if [ "$find_fail" = 1 ]; then return 1; fi; command find "$@"; }
spawn_podman() {
  printf 'spawn %s\n' "$*" >> "$log"
  case "$*" in
    *"run -d"*) printf '%s\n' "$fakeid" ;;
    *" tar "*) command tar -C "$tmp/u" -cf - . ;;
  esac
}
pg() {
  printf 'live %s\n' "$*" >> "$log"
  case "$*" in
    *pg_dump*) printf 'PGDUMP-INVENTED\n' ;;
    *alembic_version*) printf '%s\n' "$live_head_val" ;;
    *) printf '%s\n' "$live_counts_val" ;;
  esac
}
podman() {
  printf 'podman %s\n' "$*" >> "$log"
  case "$1" in
    container) return "$((container_exists == 1 ? 1 : 0))" ;;
    exec) case "$*" in
        *pg_isready*) return 0 ;;
        *"pg_restore -l"*) cat >/dev/null; printf 'TOC\n' ;;
        *pg_restore*) cat >/dev/null; return "$restore_rc" ;;
        *alembic_version*) printf '%s\n' "$restored_head" ;;
        *psql*) printf '%s\n' "$restored_counts" ;;
      esac ;;
  esac
  return 0
}
tsago() { date -d "$1 hours ago" +%Y%m%dT%H%M%S; }
mkset() { # <dir> <ts> <label> [counts]   invented dump + uploads tar + dump-time sidecar
  local d="$1" base="${POD}-$2-$3" c="${4:-2,5}"
  printf 'invented dump\n' > "$d/$base.dump"
  command tar -C "$tmp/u" -cf "$d/$base.uploads.tar" .
  printf 'head_before=1:headA\nhead_after=1:headA\nusers_before=%s\nusers_after=%s\ngifts_before=%s\ngifts_after=%s\n' \
    "${c%%,*}" "${c%%,*}" "${c##*,}" "${c##*,}" > "$d/$base.counts"
  chmod 600 "$d/$base.dump" "$d/$base.uploads.tar" "$d/$base.counts"
}
assert_clean() { [ ! -s "$viol" ] || { cat "$viol" >&2; exit 1; }; }
expect_restore_fail() { # <reason> [dump-arg...]
  local want="$1"; shift
  if do_restore_test "$@" >"$tmp/out" 2>&1; then echo "expected restore failure: $want" >&2; exit 1; fi
  [ "$(receipt_field "$RESTORE_STATUS" reason)" = "$want" ] || { echo "reason $(receipt_field "$RESTORE_STATUS" reason) != $want" >&2; exit 1; }
}

# 1. do_backup writes the dump-time sidecar (0600) and today's success marker; names are anchored.
b1="$(do_backup nightly)"
[[ "$b1" =~ /fgtest-[0-9]{8}T[0-9]{6}-nightly\.dump$ ]]
side="${b1%.dump}.counts"
[ "$(stat -c %a "$side")" = 600 ] && [ "$(receipt_field "$side" users_before)" = 2 ] && [ "$(receipt_field "$side" gifts_after)" = 5 ]
[ "$(receipt_field "$side" head_before)" = 1:headA ]
nightly_marker_ok && [ "$MARKER_DUMP" = "$(basename "$b1")" ]
command sleep 1.1
b2="$(do_backup pre-redeploy-abc123)"; nightly_marker_ok; ok
if do_backup 'bad label' >/dev/null 2>&1; then exit 1; fi; ok

# 2. scheduled restore-test selects the newest NIGHTLY dump, even when a newer pre-redeploy set exists.
mkset "$BACKUPS" "$(tsago 60)" nightly
: > "$log"
do_restore_test --require-nightly-today > "$tmp/out"
[ "$(receipt_field "$RESTORE_STATUS" state)" = ok ]
[ "$(receipt_field "$RESTORE_STATUS" dump)" = "$(basename "$b1")" ]
[ "$(receipt_field "$RESTORE_STATUS" kind)" = nightly ]
b1base="$(basename "$b1" .dump)"; ts1="${b1base#fgtest-}"; ts1="${ts1%%-*}"
[ "$(receipt_field "$RESTORE_STATUS" dump_ts)" = "$ts1" ]
[ "$(stat -c %a "$RESTORE_STATUS")" = 600 ]
[ "$(stat -c %a "$ROOT/restore-test.log")" = 600 ]; ok
# 3. destructive podman argv: the throwaway is removed by the ID it created; nothing else is ever removed.
grep -Fxq "podman rm -f $fakeid" "$log"
grep -q -- "--name ${POD}-restoretest " "$log"
if grep -E -- "--name ${POD}-(postgres|api|web|gateway)( |$)" "$log"; then exit 1; fi
container_exists=0; : > "$log"
do_restore_test "$b1" >/dev/null
grep -Fxq "podman rm -f ${POD}-restoretest" "$log"   # exact-name pre-clean of a leftover only
grep -Fxq "podman rm -f $fakeid" "$log"
container_exists=1
while read -r line; do
  case "$line" in
    "podman rm -f $fakeid"|"podman rm -f ${POD}-restoretest") ;;
    "podman rm "*|"podman volume "*|"podman pod "*|"podman system "*|"podman image rm "*) echo "unexpected destructive argv: $line" >&2; exit 1 ;;
  esac
done < "$log"; ok
# 4. watchdog status carries the receipt lines, including unconfigured/none for the off-node copy.
watch_status healthy test
grep -q '^restore_test=ok age_h=0$' "$ROOT/watchdog.status"
grep -q '^offnode_copy=none$' "$ROOT/watchdog.status"
( unset FG_OFFNODE_DIR; do_offnode_copy 2>/dev/null )
watch_status healthy test
grep -q '^offnode_copy=unconfigured age_h=0$' "$ROOT/watchdog.status"; ok

# 5. each failure mode is loud, recorded with its reason, and never leaves a stale ok in place.
restored_counts=3,5; expect_restore_fail users-count-mismatch "$b1"; restored_counts=2,9; expect_restore_fail gifts-count-mismatch "$b1"
restored_counts=""; expect_restore_fail restored-counts-invalid "$b1"; restored_counts=x,y; expect_restore_fail restored-counts-invalid "$b1"; restored_counts=2,5
restored_head=1:headB; expect_restore_fail head-mismatch "$b1"; restored_head=0:; expect_restore_fail restored-head-invalid "$b1"; restored_head=1:headA
restore_rc=1; expect_restore_fail pg_restore-exit-1 "$b1"; restore_rc=0
live_counts_val=garbage; do_restore_test "$b1" >/dev/null 2>&1   # live is informational: unreadable live counts do not fail the test
[ "$(receipt_field "$RESTORE_STATUS" state)" = ok ] && [ "$(receipt_field "$RESTORE_STATUS" live_counts)" = unreadable ]; live_counts_val=2,5
watch_status healthy test; ok
# no baseline: not ok, own state, exit non-zero, watchdog FAILED line
command mv "${b1%.dump}.counts" "$tmp/side.keep"
expect_restore_fail no-baseline "$b1"
[ "$(receipt_field "$RESTORE_STATUS" state)" = no-baseline ]
watch_status healthy test; grep -q '^restore_test=FAILED reason=no-baseline age_h=0$' "$ROOT/watchdog.status"
command mv "$tmp/side.keep" "${b1%.dump}.counts"; ok
# scheduled-mode guards: stale newest nightly, missing or foreign marker, no nightly at all
expect_restore_fail invalid-dump-argument "$BACKUPS/nothere.dump"
command mv "$ROOT/backup-nightly.ok" "$tmp/marker.keep"
expect_restore_fail nightly-not-done-today --require-nightly-today
command mv "$tmp/marker.keep" "$ROOT/backup-nightly.ok"
sed -i 's/^dump=.*/dump=fgtest-20200101T000000-nightly.dump/' "$ROOT/backup-nightly.ok"
expect_restore_fail nightly-marker-mismatch --require-nightly-today
write_receipt "$ROOT/backup-nightly.ok" state=ok "day=$(date +%Y%m%d)" "dump=$(basename "$b1")"
ldir="$tmp/old"; mkdir -p "$ldir"; savedb="$BACKUPS"; BACKUPS="$ldir"
mkset "$ldir" "$(tsago 80)" nightly
expect_restore_fail dump-stale
command rm -f "$ldir"/*; expect_restore_fail no-nightly-dump
BACKUPS="$savedb"; do_restore_test >/dev/null; [ "$(receipt_field "$RESTORE_STATUS" state)" = ok ]; ok

# 6. a failed receipt write is a failure and leaves the previous receipt exactly as it was.
before="$(cat "$RESTORE_STATUS")"
mv() { if [[ "$*" == *"$RESTORE_STATUS" ]]; then return 1; fi; command mv "$@"; }
if do_restore_test "$b1" >"$tmp/out" 2>&1; then echo "receipt-write failure was swallowed" >&2; exit 1; fi
[ "$(cat "$RESTORE_STATUS")" = "$before" ]
grep -q 'could not write receipt' "$tmp/out"
if ls "$ROOT"/restore-test.status.* >/dev/null 2>&1; then echo "temp receipt left behind" >&2; exit 1; fi
unset -f mv; ok
# 7. receipt values are reduced to one safe line; a bad key is refused.
write_receipt "$tmp/r" "x=a b"$'\n'"c;d" "y=ok"
[ "$(wc -l < "$tmp/r" | tr -d ' ')" = 4 ]; grep -Fxq 'x=a?b?c?d' "$tmp/r"; [ "$(stat -c %a "$tmp/r")" = 600 ]
if write_receipt "$tmp/r2" 'bad key=1'; then exit 1; fi; [ ! -e "$tmp/r2" ]
receipt_log "$tmp/l.log" $'two\nlines;here'; [ "$(wc -l < "$tmp/l.log" | tr -d ' ')" = 1 ]; [ "$(stat -c %a "$tmp/l.log")" = 600 ]; ok
# 8. redeploy gate: a count mismatch fails it (containers would stay untouched); the hook is one call placed before the build.
restored_counts=3,5
if redeploy_restore_gate "$b2" >"$tmp/out" 2>&1; then echo "gate passed a count mismatch" >&2; exit 1; fi
grep -q 'containers untouched' "$tmp/out"
restored_counts=2,5; redeploy_restore_gate "$b2" > "$tmp/out"; grep -q 'restore-test: ok' "$tmp/out"
[ "$(grep -c 'redeploy_restore_gate "\$bk"' "$kit/deploy.sh")" = 1 ]
gate_line="$(grep -n 'redeploy_restore_gate "\$bk"' "$kit/deploy.sh" | cut -d: -f1)"
build_line="$(grep -n 'do_build "\$sha"' "$kit/deploy.sh" | head -n 1 | cut -d: -f1)"
[ "$gate_line" -lt "$build_line" ]; ok

# 9. retention (local): exact nightly names, ordered by the timestamp in the name, never by mtime or ls; odd names survive.
R="$tmp/ret"; mkdir -p "$R" "$tmp/victim"; printf 'keep me\n' > "$tmp/victim/v.dump"
mkset "$R" 20261201T000000 nightly; mkset "$R" 20261202T000000 nightly; mkset "$R" 20261203T000000 nightly
mkset "$R" 20261201T000000 pre-redeploy-abc-nightly           # a label that merely ends in -nightly
touch -d '2026-01-01' "$R/fgtest-20261203T000000-nightly.dump"  # newest by name, oldest by mtime
touch -d '2030-01-01' "$R/fgtest-20261201T000000-nightly.dump"  # oldest by name, newest by mtime
printf 'x' > "$R/fgtest-20261202T000000 nightly.dump"            # space
printf 'x' > "$R/fgtest-20261202T000000-nightly"$'\n'".dump"      # newline
printf 'x' > "$R/fgtest-*-nightly.dump"                          # glob
mkdir "$R/fgtest-20200101T000000-nightly.dump"                  # a directory with a nightly name
ln -s "$tmp/victim/v.dump" "$R/fgtest-20200102T000000-nightly.dump"   # a symlink with a nightly name
prune_nightly "$R" 2; [ "$PRUNED" = 1 ]
[ ! -e "$R/fgtest-20261201T000000-nightly.dump" ] && [ ! -e "$R/fgtest-20261201T000000-nightly.uploads.tar" ] && [ ! -e "$R/fgtest-20261201T000000-nightly.counts" ]
[ -e "$R/fgtest-20261202T000000-nightly.dump" ] && [ -e "$R/fgtest-20261203T000000-nightly.dump" ]
[ -e "$R/fgtest-20261201T000000-pre-redeploy-abc-nightly.dump" ] && [ -e "$R/fgtest-20261201T000000-pre-redeploy-abc-nightly.uploads.tar" ]
[ -e "$R/fgtest-20261202T000000 nightly.dump" ] && [ -e "$R/fgtest-20261202T000000-nightly"$'\n'".dump" ] && [ -e "$R/fgtest-*-nightly.dump" ]
[ -d "$R/fgtest-20200101T000000-nightly.dump" ] && [ -L "$R/fgtest-20200102T000000-nightly.dump" ] && [ "$(cat "$tmp/victim/v.dump")" = 'keep me' ]
list_dumps "$R" nightly; [ "${LIST_RESULT[0]}" = fgtest-20261203T000000-nightly ] && [ "${#LIST_RESULT[@]}" = 2 ]
prune_nightly "$R" 5 1 >/dev/null; [ "$PRUNED" = 0 ]
if prune_nightly "" 2 2>/dev/null; then exit 1; fi
if prune_nightly "$R" 0 2>/dev/null; then exit 1; fi
if rm_set "" fgtest-20261201T000000-nightly 2>/dev/null; then exit 1; fi
if rm_set "$R" '../x' 2>/dev/null; then exit 1; fi
if rm_set "$R" '' 2>/dev/null; then exit 1; fi
# empty directory is success, a failed listing is not
E="$tmp/empty"; mkdir "$E"; list_dumps "$E" nightly && [ "${#LIST_RESULT[@]}" = 0 ]
find_fail=1; if list_dumps "$E" nightly; then echo "failed listing treated as empty" >&2; exit 1; fi; find_fail=0
# local retention through do_backup keeps the labelled set and obeys the order
KEEP_NIGHTLY=2; do_backup nightly >/dev/null
[ "$(find "$BACKUPS" -maxdepth 1 -name '*-nightly.dump' | wc -l | tr -d ' ')" = 2 ]
[ -e "$b2" ]; KEEP_NIGHTLY=14; assert_clean; ok

# ---- off-node copy ----
# 10. a same-device destination is refused (doctrine tenet 5) unless the test-only override is set.
export FG_OFFNODE_DIR="$dest"
if [ "$(offnode_dev "$dest")" = "$(offnode_dev "$BACKUPS")" ]; then
  if do_offnode_copy >/dev/null 2>&1; then exit 1; fi
  [ "$(receipt_field "$OFFNODE_STATUS" reason)" = destination-same-device ]; [ ! -e "$dest/$POD" ]
fi
export FG_OFFNODE_ALLOW_SAME_DEVICE=1
# an unresolvable or relative destination, and a destination equal to or inside the backups
if FG_OFFNODE_DIR="relative/x" do_offnode_copy >/dev/null 2>&1; then exit 1; fi; [ "$(receipt_field "$OFFNODE_STATUS" reason)" = destination-not-absolute ]
if FG_OFFNODE_DIR="$tmp/gone" do_offnode_copy >/dev/null 2>&1; then exit 1; fi; [ "$(receipt_field "$OFFNODE_STATUS" reason)" = destination-missing ]
if FG_OFFNODE_DIR="$BACKUPS" do_offnode_copy >/dev/null 2>&1; then exit 1; fi; [ "$(receipt_field "$OFFNODE_STATUS" reason)" = destination-inside-backups ]
ln -s "$BACKUPS" "$tmp/linkdest"
before_ls="$(ls -A "$BACKUPS" | sort | tr '\n' ' ')"
if FG_OFFNODE_DIR="$tmp/linkdest" do_offnode_copy >/dev/null 2>&1; then exit 1; fi; [ "$(receipt_field "$OFFNODE_STATUS" reason)" = destination-inside-backups ]
[ "$(ls -A "$BACKUPS" | sort | tr '\n' ' ')" = "$before_ls" ]; ok
# 11. dest/POD as a symlink (here pointing at the local backups) is refused and nothing is written or deleted.
ln -s "$BACKUPS" "$dest/$POD"
if do_offnode_copy >/dev/null 2>&1; then exit 1; fi; [ "$(receipt_field "$OFFNODE_STATUS" reason)" = destination-subdir-symlink ]
[ "$(ls -A "$BACKUPS" | sort | tr '\n' ' ')" = "$before_ls" ]
command rm -f "$dest/$POD"; ok
# 12. dry run lists work and writes nothing, not even the directory or the receipt.
cp "$OFFNODE_STATUS" "$tmp/off.before"
do_offnode_copy --dry-run > "$tmp/out"
grep -q 'would_copy=' "$tmp/out"; [ ! -e "$dest/$POD" ]; cmp -s "$OFFNODE_STATUS" "$tmp/off.before"; ok
# 13. real copy: dump + tar + sidecar per set, 0600, dir 0700, checksums equal, no temp left, labelled sets copied too.
do_offnode_copy > "$tmp/out"
grep -q 'skipped_incomplete=' "$tmp/out"
sets_local="$(find "$BACKUPS" -maxdepth 1 -name '*.dump' | wc -l | tr -d ' ')"
[ "$(find "$dest/$POD" -maxdepth 1 -name '*.dump' | wc -l | tr -d ' ')" = "$sets_local" ]
[ "$(stat -c %a "$dest/$POD")" = 700 ] && [ "$(receipt_field "$OFFNODE_STATUS" state)" = ok ]
while IFS= read -r -d '' f; do
  [ "$(stat -c %a "$f")" = 600 ]; cmp -s "$f" "$BACKUPS/$(basename "$f")"
done < <(command find "$dest/$POD" -maxdepth 1 -type f -print0)
[ -z "$(command find "$dest/$POD" -maxdepth 1 -name '.*' -type f)" ]
do_offnode_copy > "$tmp/out"; grep -q 'copied=0 repaired=0' "$tmp/out"
watch_status healthy test; grep -q '^offnode_copy=ok age_h=0$' "$ROOT/watchdog.status"; ok
# 14. existing copies are verified, not trusted: a corrupt one is repaired; a symlink in the way is refused and its target untouched.
victim_dump="$dest/$POD/$(basename "$b1")"
printf 'corrupt\n' > "$victim_dump"
do_offnode_copy > "$tmp/out"; grep -q 'repaired=1' "$tmp/out"; cmp -s "$victim_dump" "$b1"
printf 'outside\n' > "$tmp/outside"; command rm -f "$victim_dump"; ln -s "$tmp/outside" "$victim_dump"
if do_offnode_copy >/dev/null 2>&1; then exit 1; fi
[ "$(receipt_field "$OFFNODE_STATUS" reason)" = destination-file-refused ]; [ "$(cat "$tmp/outside")" = outside ]
command rm -f "$victim_dump"; do_offnode_copy >/dev/null; cmp -s "$victim_dump" "$b1"; ok
# 15. a failed checksum command is a failure (two failures never compare equal), on a fresh copy and when verifying.
printf 'corrupt\n' > "$victim_dump"
sha_fail=1; if do_offnode_copy >/dev/null 2>&1; then echo "checksum failure treated as success" >&2; exit 1; fi
[ "$(receipt_field "$OFFNODE_STATUS" reason)" = checksum-failed ]; sha_fail=0
do_offnode_copy >/dev/null; cmp -s "$victim_dump" "$b1"
find_fail=1; if do_offnode_copy >/dev/null 2>&1; then echo "failed listing treated as ok" >&2; exit 1; fi
[ "$(receipt_field "$OFFNODE_STATUS" reason)" = local-listing-failed ]; find_fail=0
# an empty local backup directory is a successful no-op, not a failure
savedb="$BACKUPS"; BACKUPS="$E"; do_offnode_copy > "$tmp/out"; grep -q 'copied=0' "$tmp/out"; BACKUPS="$savedb"; ok
# 16. retention at the destination: nightly by name timestamp, labelled and odd names survive, mtime is ignored.
D="$dest/$POD"
touch -d '2026-01-01' "$D/$(basename "$b1")"
printf 'x' > "$D/fgtest-20261202T000000 nightly.dump"; printf 'x' > "$D/fgtest-*-nightly.dump"
ln -s "$tmp/victim/v.dump" "$D/fgtest-20200102T000000-nightly.dump"
mkset "$D" 20200101T000000 nightly; mkset "$D" 20200102T000000 pre-redeploy-zzz-nightly
FG_OFFNODE_KEEP=2 do_offnode_copy > "$tmp/out"
[ "$(command find "$D" -maxdepth 1 -type f -name 'fgtest-????????T??????-nightly.dump' | wc -l | tr -d ' ')" = 2 ]
[ -e "$D/$(basename "$b1")" ]; [ ! -e "$D/fgtest-20200101T000000-nightly.dump" ]
[ -e "$D/fgtest-20200102T000000-pre-redeploy-zzz-nightly.dump" ] && [ -e "$D/fgtest-20261202T000000 nightly.dump" ] && [ -e "$D/fgtest-*-nightly.dump" ]
[ -L "$D/fgtest-20200102T000000-nightly.dump" ] && [ "$(cat "$tmp/victim/v.dump")" = 'keep me' ]; ok
# 17. the nightly marker gates the off-node unit; a config file can declare the destination; invalid keep is refused.
command mv "$ROOT/backup-nightly.ok" "$tmp/marker.keep"
if do_offnode_copy --require-nightly-today >/dev/null 2>&1; then exit 1; fi; [ "$(receipt_field "$OFFNODE_STATUS" reason)" = nightly-not-done-today ]
command mv "$tmp/marker.keep" "$ROOT/backup-nightly.ok"; do_offnode_copy --require-nightly-today >/dev/null
printf 'FG_OFFNODE_DIR=%s\nFG_OFFNODE_KEEP=5\n' "$dest" > "$tmp/offnode.env"
( unset FG_OFFNODE_DIR; OFFNODE_CONF="$tmp/offnode.env"; do_offnode_copy >/dev/null ); [ "$(receipt_field "$OFFNODE_STATUS" keep)" = 5 ]
if FG_OFFNODE_KEEP=0 do_offnode_copy >/dev/null 2>&1; then exit 1; fi
watch_status healthy test; grep -q '^offnode_copy=FAILED reason=invalid-keep' "$ROOT/watchdog.status"; ok

# 18. every removal the kit made was rm -f -- <absolute path> and only of validated backup names or its own temp files.
assert_clean
while IFS= read -r line; do
  path="${line#-f -- }"
  case "$path" in
    "$ROOT"/*) ;;
    "$dest"/"$POD"/.*) ;;
    "$BACKUPS"/fgtest-[0-9]*|"$R"/fgtest-[0-9]*|"$dest"/"$POD"/fgtest-[0-9]*|"$ldir"/*) [[ "$(basename "$path")" =~ ^fgtest-[0-9]{8}T[0-9]{6}-[A-Za-z0-9._-]+\.(dump|uploads\.tar|counts)$ ]] || { echo "unexpected rm target: $path" >&2; exit 1; } ;;
    *) echo "unexpected rm target: $path" >&2; exit 1 ;;
  esac
done < "$rmlog"; ok
# 19. units exist, are installed by install-units, require the nightly marker and wait on the lock.
for u in restoretest offnode; do
  [ -f "$kit/systemd/family-gifting-$u.service" ] && [ -f "$kit/systemd/family-gifting-$u.timer" ]
  grep -q "family-gifting-$u.timer" "$kit/deploy.sh"
  grep -q -- '--require-nightly-today' "$kit/systemd/family-gifting-$u.service"
  grep -q 'FG_LOCK_WAIT=1500' "$kit/systemd/family-gifting-$u.service"
done; ok
echo "backup tests passed ($count groups)"
