#!/usr/bin/env bash
# Tests for the dump-time baseline, staged/atomic backup sets, scheduled restore-test (isolation, receipts, watchdog lines),
# the redeploy gate, retention and the off-node copy. No real database, container or dump is touched: podman, pg and the tar
# producer are stubs, every dump is invented, and every destructive call (podman rm/volume/exec target, file removal) is checked
# against a strict allowlist; each guard has a negative control that proves it fires.
set -Eeuo pipefail
trap 'echo "backup assertion failed at line $LINENO: $BASH_COMMAND" >&2' ERR
kit="$(cd "$(dirname "$0")/.." && pwd)"
tmp="$(mktemp -d)"
trap 'unset -f rm; command rm -rf "$tmp"' EXIT
export HOME="$tmp/home"; mkdir -p "$HOME"
export FG_ROOT="$tmp/root" FG_POD=fgtest
FG_KIT_LIBRARY=1 source "$kit/deploy.sh"
kit_init
mkdir -p "$BACKUPS" "$tmp/u" "$tmp/nas" "$tmp/ret" "$tmp/old"
printf 'upload\n' > "$tmp/u/file1"
dest="$(realpath "$tmp/nas")"
count=0; ok() { count=$((count + 1)); }
log="$tmp/calls"; rmlog="$tmp/rmlog"; viol="$tmp/viol"; : > "$log"; : > "$rmlog"; : > "$viol"
fakeid="$(printf 'ab%.0s' $(seq 1 32))"

# ---- stubs ----
live_head_val=1:headA; live_counts_val=2,5; unstable_calls=0; counts_calls=0
restored_head=1:headA; restored_counts=2,5; restore_rc=0; container_exists=1; podman_rm_fail=0
sha_fail=0; find_fail=0; sort_fail=0; dump_fail=0; tar_fail=0
sleep() { :; }
rm_ok() { # the only removals the kit may make
  local p="$1" d="${1%/*}" b="${1##*/}"
  case "$d" in
    "$ROOT") [[ "$b" =~ ^(backup-nightly\.ok(\.[A-Za-z0-9]{6})?|restore-test(\.adhoc)?\.(status|log)(\.[A-Za-z0-9]{6})?|offnode\.(status|log)(\.[A-Za-z0-9]{6})?|receipt\.fixture\.[A-Za-z0-9]{6})$ ]] ;;
    "$ROOT"/.rt.??????) [ "$b" = cid ] ;;
    "$BACKUPS"/.stage.??????) [[ "$b" =~ ^(dump|uploads\.tar|counts)$ ]] ;;
    "$BACKUPS"|"$tmp/ret"|"$tmp/old"|"$dest/$POD") [[ "$b" =~ ^fgtest-[0-9]{8}T[0-9]{6}-[A-Za-z0-9._-]+\.(dump|uploads\.tar|counts)$ ]] \
      || { [ "$d" = "$dest/$POD" ] && [[ "$b" =~ ^\.fgtest-[0-9]{8}T[0-9]{6}-[A-Za-z0-9._-]+\.(dump|uploads\.tar|counts)\.[A-Za-z0-9]{6}$ ]]; } ;;
    *) return 1 ;;
  esac
}
rm() {
  printf '%s\n' "$*" >> "$rmlog"
  if [ "$*" = "-f $ROOT/DEPLOYED_SHA.pending" ]; then command rm -f "$ROOT/DEPLOYED_SHA.pending"; return 0; fi   # the redeploy build-failure path, existing behaviour
  if [ "$#" -ne 3 ] || [ "$1" != -f ] || [ "$2" != -- ] || [[ "$3" != /* ]] || ! rm_ok "$3"; then echo "BAD-RM: $*" >> "$viol"; return 1; fi
  command rm -f -- "$3"
}
sha256sum() { if [ "$sha_fail" = 1 ]; then return 1; fi; command sha256sum "$@"; }
find() { if [ "$find_fail" = 1 ]; then return 1; fi; command find "$@"; }
sort() { if [ "$sort_fail" = 1 ]; then return 1; fi; command sort "$@"; }
spawn_podman() {
  printf 'spawn %s\n' "$*" >> "$log"
  case "$*" in
    *"run -d"*)
      # the throwaway restore container must be isolated, ephemeral and registered at creation
      [[ "$*" == *"--network=none"* && "$*" == *"--tmpfs /var/lib/postgresql/data"* && "$*" == *"--cidfile "* && "$*" == *"--name ${POD}-restoretest "* ]] || echo "BAD-RUN: $*" >> "$viol"
      local cf=""; set -- $*; while [ "$#" -gt 0 ]; do if [ "$1" = --cidfile ]; then cf="$2"; fi; shift; done
      printf '%s' "$fakeid" > "$cf" ;;
    *" tar "*)
      if [ "$tar_fail" = 1 ]; then echo 'PRIVATE-TAR-DIAGNOSTIC' >&2; return 1; fi
      command tar -C "$tmp/u" -cf - . ;;
    *) echo "BAD-SPAWN: $*" >> "$viol" ;;
  esac
}
pg() {
  local n
  printf 'live %s\n' "$*" >> "$log"
  case "$*" in
    *pg_dump*)
      if [ "$dump_fail" = 1 ]; then echo 'PRIVATE-DUMP-DIAGNOSTIC' >&2; return 1; fi
      printf 'PGDUMP-INVENTED\n' ;;
    *alembic_version*) printf '%s\n' "$live_head_val" ;;
    *) n="$(cat "$tmp/cc" 2>/dev/null || echo 0)"; n=$((n + 1)); printf '%s' "$n" > "$tmp/cc"
       if [ "$n" -le "$unstable_calls" ]; then printf '2,%s\n' "$((5 + n))"; else printf '%s\n' "$live_counts_val"; fi ;;
  esac
}
podman() {
  printf 'podman %s\n' "$*" >> "$log"
  case "$1" in
    container) return "$((container_exists == 1 ? 1 : 0))" ;;
    rm) if [ "$*" != "rm -f -v --ignore $fakeid" ] && [ "$*" != "rm -f -v ${POD}-restoretest" ]; then echo "BAD-PODMAN-RM: $*" >> "$viol"; return 1; fi
        [ "$podman_rm_fail" = 0 ] || return 1 ;;
    exec)
      case "$*" in
        "exec -i ${POD}-postgres pg_restore -l") cat >/dev/null; printf 'TOC\n'; return 0 ;;
        "exec $fakeid "*|"exec -i $fakeid "*) ;;
        *) echo "BAD-EXEC-TARGET: $*" >> "$viol"; return 1 ;;
      esac
      case "$*" in
        *pg_isready*) return 0 ;;
        *pg_restore*) cat >/dev/null; return "$restore_rc" ;;
        *alembic_version*) printf '%s\n' "$restored_head" ;;
        *psql*) printf '%s\n' "$restored_counts" ;;
      esac ;;
    image) printf 'sha256:invented\n' ;;
    tag) [[ "$*" =~ ^tag\ sha256:invented\ localhost/${POD}-(api|web):current$ ]] || { echo "BAD-PODMAN: $*" >> "$viol"; return 1; } ;;
    volume|pod|system) echo "BAD-PODMAN: $*" >> "$viol"; return 1 ;;
    *) echo "BAD-PODMAN: $*" >> "$viol"; return 1 ;;
  esac
  return 0
}
tsago() { date -d "$1 hours ago" +%Y%m%dT%H%M%S; }
mkset() { # <dir> <ts> <label> [users,gifts]   invented complete set: dump + uploads tar + exact sidecar
  local d="$1" base="${POD}-$2-$3" c="${4:-2,5}"
  printf 'invented dump\n' > "$d/$base.dump"
  command tar -C "$tmp/u" -cf "$d/$base.uploads.tar" .
  printf 'head=1:headA\nusers=%s\ngifts=%s\n' "${c%%,*}" "${c##*,}" > "$d/$base.counts"
  chmod 600 "$d/$base.dump" "$d/$base.uploads.tar" "$d/$base.counts"
}
assert_clean() { [ ! -s "$viol" ] || { cat "$viol" >&2; exit 1; }; }
control_fires() { # negative control: the guard must have recorded a violation; then clear it
  [ -s "$viol" ] || { echo "negative control did not fire: $1" >&2; exit 1; }; : > "$viol"
}
rt_fail() { # <receipt-file> <reason> [args...]
  local rf="$1" want="$2"; shift 2
  if do_restore_test "$@" >"$tmp/out" 2>&1; then echo "expected restore failure: $want" >&2; exit 1; fi
  [ "$(receipt_field "$rf" reason)" = "$want" ] || { echo "reason $(receipt_field "$rf" reason) != $want" >&2; exit 1; }
}
must_fail() { if "$@" >"$tmp/out" 2>&1; then echo "expected failure: $*" >&2; exit 1; fi; }

# 0. controls: the stubs and allowlists themselves reject unexpected targets.
rm -f -- "$BACKUPS/notes.txt" || :; control_fires rm-allowlist
rm -f -- "/etc/hostname" || :; control_fires rm-abs-path
podman rm -f -v "${POD}-postgres" || :; control_fires podman-rm-live
podman exec "${POD}-postgres" psql || :; control_fires podman-exec-live
podman volume rm anything || :; control_fires podman-volume
spawn_podman run -d --name "${POD}-restoretest" img >/dev/null 2>&1 || :; control_fires run-without-isolation
: > "$log"; ok

# 1. do_backup: staged, validated, published as a set (sidecar exact), no staging left, marker written.
b1="$(do_backup nightly)"
[[ "$b1" =~ /fgtest-[0-9]{8}T[0-9]{6}-nightly\.dump$ ]]
side="${b1%.dump}.counts"
[ "$(stat -c %a "$side")" = 600 ]
[ "$(receipt_field "$side" users)" = 2 ]
[ "$(receipt_field "$side" gifts)" = 5 ]
[ "$(receipt_field "$side" head)" = 1:headA ]
set_complete "$BACKUPS" "$(basename "$b1" .dump)"
[ -z "$(command find "$BACKUPS" -maxdepth 1 -name '.stage.*')" ]
nightly_marker_ok
[ "$MARKER_DUMP" = "$(basename "$b1")" ]
command sleep 1.1
b2="$(do_backup pre-redeploy-abc123)"; nightly_marker_ok
if do_backup 'bad label' >/dev/null 2>&1; then exit 1; fi; ok
# 1b. an unstable baseline (counts moved while dumping) retries once, then fails loudly, publishing nothing and clearing the marker.
before_ls="$(ls -A "$BACKUPS" | sort | tr '\n' ' ')"
command sleep 1.1
printf 0 > "$tmp/cc"; unstable_calls=2; b3="$(do_backup nightly 2>"$tmp/err")"; unstable_calls=0
grep -q 'retrying once after unstable baseline' "$tmp/err"; [ "$(receipt_field "${b3%.dump}.counts" users)" = 2 ]
command sleep 1.1
before_ls="$(ls -A "$BACKUPS" | sort | tr '\n' ' ')"
printf 0 > "$tmp/cc"; unstable_calls=4
if do_backup nightly >/dev/null 2>"$tmp/err"; then echo "unstable baseline accepted" >&2; exit 1; fi
unstable_calls=0
grep -q 'baseline-unstable' "$tmp/err"
[ "$(ls -A "$BACKUPS" | sort | tr '\n' ' ')" = "$before_ls" ]
if nightly_marker_ok; then echo "marker survived a failed nightly" >&2; exit 1; fi
command sleep 1.1
b1="$(do_backup nightly)"; nightly_marker_ok; ok

# Backup diagnostics use fixed codes and staging is cleaned on either producer failure.
dump_fail=1; must_fail do_backup private-stderr-fixture; dump_fail=0
grep -Fxq 'backup: pg-dump-failed' "$tmp/out"
if grep -q PRIVATE "$tmp/out"; then exit 1; fi
tar_fail=1; must_fail do_backup private-stderr-fixture; tar_fail=0
grep -Fxq 'backup: uploads-tar-failed' "$tmp/out"
if grep -q PRIVATE "$tmp/out"; then exit 1; fi
[ -z "$(command find "$BACKUPS" -maxdepth 1 -name '.stage.*')" ]
ok

# 2. scheduled restore-test: newest complete NIGHTLY set, isolation flags, cleanup by ID before ok, scheduled receipt only.
mkset "$BACKUPS" "$(tsago 60)" nightly
printf 'x' > "$BACKUPS/${POD}-$(date -d "1 hour" +%Y%m%dT%H%M%S)-nightly.dump"   # an incomplete newest nightly (dump only) must be ignored
: > "$log"; cp /dev/null "$tmp/adhoc.before"
do_restore_test --require-nightly-today > "$tmp/out"
[ "$(receipt_field "$RESTORE_STATUS" state)" = ok ]
[ "$(receipt_field "$RESTORE_STATUS" kind)" = nightly ]
[ "$(receipt_field "$RESTORE_STATUS" dump)" = "$(basename "$b1")" ]
b1base="$(basename "$b1" .dump)"; ts1="${b1base#fgtest-}"; ts1="${ts1%%-*}"
[ "$(receipt_field "$RESTORE_STATUS" dump_ts)" = "$ts1" ]
[ ! -e "$ADHOC_STATUS" ]
[ "$(stat -c %a "$RESTORE_STATUS")" = 600 ]
[ "$(stat -c %a "$ROOT/restore-test.log")" = 600 ]
grep -Fxq "podman rm -f -v --ignore $fakeid" "$log"
grep -q -- '--network=none' "$log"; grep -q -- '--tmpfs /var/lib/postgresql/data' "$log"
[ -z "$(command find "$ROOT" -maxdepth 1 -name '.rt.*')" ]
assert_clean; ok
# 2b. ok is recorded only after the captured container was removed: a failed removal is a failure.
podman_rm_fail=1; must_fail do_restore_test --require-nightly-today; podman_rm_fail=0
[ "$(receipt_field "$RESTORE_STATUS" state)" = failed ]
[ "$(receipt_field "$RESTORE_STATUS" reason)" = cleanup-failed ]
assert_clean
# a leftover container of the same exact name is removed first, with its volumes
container_exists=0; : > "$log"; do_restore_test --require-nightly-today >/dev/null; container_exists=1
grep -Fxq "podman rm -f -v ${POD}-restoretest" "$log"; ok
# 3. an explicit (manual or redeploy) dump writes only the adhoc receipt and can never make the scheduled check green.
cp "$RESTORE_STATUS" "$tmp/sched.before"
do_restore_test "$BACKUPS/$(basename "$b2")" > "$tmp/out"
[ "$(receipt_field "$ADHOC_STATUS" state)" = ok ]
[ "$(receipt_field "$ADHOC_STATUS" kind)" = named ]
cmp -s "$RESTORE_STATUS" "$tmp/sched.before"
write_receipt "$RESTORE_STATUS" state=ok reason=none "dump=$(basename "$b2")" kind=named
watch_status healthy test; grep -q '^restore_test=NOT-NIGHTLY$' "$ROOT/watchdog.status"
write_receipt "$RESTORE_STATUS" state=ok reason=none "dump=fgtest-20200101T000000-nightly.dump" kind=nightly
watch_status healthy test; grep -q '^restore_test=PENDING$' "$ROOT/watchdog.status"
do_restore_test --require-nightly-today >/dev/null
watch_status healthy test; grep -q '^restore_test=ok age_h=0$' "$ROOT/watchdog.status"
grep -q '^offnode_copy=none$' "$ROOT/watchdog.status"; ok
# 4. exact comparison: any difference fails; raw query output never reaches a receipt.
restored_counts=3,5; rt_fail "$ADHOC_STATUS" users-count-mismatch "$b1"; restored_counts=2,6; rt_fail "$ADHOC_STATUS" gifts-count-mismatch "$b1"
restored_counts='SECRET;rows'; rt_fail "$ADHOC_STATUS" restored-counts-invalid "$b1"
if grep -q SECRET "$ADHOC_STATUS" "$ROOT/restore-test.log"; then echo "raw output leaked into a receipt" >&2; exit 1; fi
grep -q '^restored_counts=invalid$' "$ADHOC_STATUS"; restored_counts=2,5
restored_head=1:headB; rt_fail "$ADHOC_STATUS" head-mismatch "$b1"; restored_head='x y'; rt_fail "$ADHOC_STATUS" restored-head-invalid "$b1"; restored_head=1:headA
restore_rc=1; rt_fail "$ADHOC_STATUS" pg_restore-exit-1 "$b1"; restore_rc=0
do_restore_test "$b1" >/dev/null
[ "$(receipt_field "$ADHOC_STATUS" state)" = ok ]; ok
# 5. no baseline / old-format baseline are not ok and have their own state.
command mv "${b1%.dump}.counts" "$tmp/side.keep"
rt_fail "$ADHOC_STATUS" no-baseline "$b1"; [ "$(receipt_field "$ADHOC_STATUS" state)" = no-baseline ]
printf 'head_before=1:headA\nusers_before=2\n' > "${b1%.dump}.counts"; rt_fail "$ADHOC_STATUS" baseline-invalid "$b1"
command mv "$tmp/side.keep" "${b1%.dump}.counts"
write_receipt "$ROOT/backup-nightly.ok" state=ok "day=$(date +%Y%m%d)" "dump=$(basename "$b1")"; ok
# 6. containment: only a complete set that resolves inside the backup directory is restored.
mkset "$tmp/ret" 20261201T000000 nightly; ln -s "$BACKUPS/$(basename "$b1")" "$tmp/linkfile.dump"; ln -s "$tmp/ret" "$tmp/linkret"
rt_fail "$ADHOC_STATUS" unverified-set "$tmp/ret/fgtest-20261201T000000-nightly.dump"          # outside the backups
rt_fail "$ADHOC_STATUS" unverified-set "$tmp/linkret/fgtest-20261201T000000-nightly.dump"      # symlinked parent resolving outside
rt_fail "$ADHOC_STATUS" unverified-set "$tmp/linkfile.dump"                                      # symlinked file
rt_fail "$ADHOC_STATUS" unverified-set "$BACKUPS/nothere.dump"
mkset "$tmp/ret" "$ts1" nightly; rt_fail "$ADHOC_STATUS" unverified-set "$tmp/ret/$(basename "$b1")"   # same name as a real set, different directory
printf 'x' > "$BACKUPS/fgtest-20190101T000000-nightly.dump"; rt_fail "$ADHOC_STATUS" unverified-set "$BACKUPS/fgtest-20190101T000000-nightly.dump"  # incomplete set
printf 'x' > "$tmp/ret/odd.dump"; rt_fail "$ADHOC_STATUS" unverified-set "$tmp/ret/odd.dump"
command rm -f "$BACKUPS/fgtest-20190101T000000-nightly.dump"
do_restore_test "$BACKUPS/$(basename "$b1")" >/dev/null; [ "$(receipt_field "$ADHOC_STATUS" state)" = ok ]   # control: the legitimate path passes
assert_clean; ok
# 6b. scheduled-mode guards.
command mv "$ROOT/backup-nightly.ok" "$tmp/marker.keep"
rt_fail "$RESTORE_STATUS" nightly-not-done-today --require-nightly-today
command mv "$tmp/marker.keep" "$ROOT/backup-nightly.ok"
write_receipt "$ROOT/backup-nightly.ok" state=ok "day=$(date +%Y%m%d)" "dump=fgtest-20200101T000000-nightly.dump"
rt_fail "$RESTORE_STATUS" nightly-marker-mismatch --require-nightly-today
write_receipt "$ROOT/backup-nightly.ok" state=ok "day=$(date +%Y%m%d)" "dump=$(basename "$b1")"
savedb="$BACKUPS"; BACKUPS="$tmp/old"; mkset "$tmp/old" "$(tsago 80)" nightly
rt_fail "$RESTORE_STATUS" dump-stale
command rm -f "$tmp/old"/*; rt_fail "$RESTORE_STATUS" no-nightly-dump
BACKUPS="$savedb"; do_restore_test >/dev/null; [ "$(receipt_field "$RESTORE_STATUS" state)" = ok ]; ok
# 7. every receipt-write failure propagates and leaves the previous receipt untouched.
receipt_fixture="$ROOT/receipt.fixture"
receipt_moves="$tmp/receipt-moves"
write_receipt "$receipt_fixture" state=ok reason=prior
cp "$receipt_fixture" "$tmp/receipt.before"
printf() {
  case "$write_failure/$1/${2:-}" in
    'header/timestamp=%s\nepoch=%s\n/'*|'state/%s=%s\n/state'|'reason/%s=%s\n/reason') return 1 ;;
  esac
  builtin printf "$@"
}
mv() {
  if [ "${@: -1}" = "$receipt_fixture" ]; then echo rename >> "$receipt_moves"; fi
  command mv "$@"
}
for write_failure in header state reason; do
  must_fail write_receipt "$receipt_fixture" state=failed reason=new
  cmp -s "$receipt_fixture" "$tmp/receipt.before"
  [ ! -e "$tmp/receipt-moves" ]
  [ -z "$(command find "$ROOT" -maxdepth 1 -name 'receipt.fixture.*')" ]
done
unset -f printf mv
before="$(cat "$RESTORE_STATUS")"
mv() { if [[ "$*" == *"$RESTORE_STATUS" ]]; then return 1; fi; command mv "$@"; }
must_fail do_restore_test --require-nightly-today
[ "$(cat "$RESTORE_STATUS")" = "$before" ]; grep -q 'could not write receipt' "$tmp/out"
if ls "$ROOT"/restore-test.status.* >/dev/null 2>&1; then echo "temp receipt left behind" >&2; exit 1; fi
unset -f mv
mv() { if [[ "$*" == *"$OFFNODE_STATUS" ]]; then return 1; fi; command mv "$@"; }
( unset FG_OFFNODE_DIR; must_fail do_offnode_copy )
unset -f mv
mv() { if [[ "$*" == *"backup-nightly.ok" ]]; then return 1; fi; command mv "$@"; }
command sleep 1.1; must_fail do_backup nightly
unset -f mv
write_receipt "$ROOT/backup-nightly.ok" state=ok "day=$(date +%Y%m%d)" "dump=$(basename "$b1")"
assert_clean; ok
# 8. receipt values are one safe line; a bad key is refused; logs are 0600 and rotate through exclusive temp files.
write_receipt "$tmp/r" "x=a b"$'\n'"c;d" "y=ok"
[ "$(wc -l < "$tmp/r" | tr -d ' ')" = 4 ]; grep -Fxq 'x=a?b?c?d' "$tmp/r"; [ "$(stat -c %a "$tmp/r")" = 600 ]
if write_receipt "$tmp/r2" 'bad key=1'; then exit 1; fi; [ ! -e "$tmp/r2" ]
receipt_log "$tmp/l.log" $'two\nlines;here'; [ "$(wc -l < "$tmp/l.log" | tr -d ' ')" = 1 ]; [ "$(stat -c %a "$tmp/l.log")" = 600 ]
[ -z "$(command find "$tmp" -maxdepth 1 -name 'l.log.*' -o -maxdepth 1 -name '*.tmp')" ]
ln -s "$tmp/victim.log" "$tmp/sym.log"; receipt_log "$tmp/sym.log" hello; [ ! -e "$tmp/victim.log" ]; ok
# 9. an unreadable or garbled receipt yields an UNREADABLE line and never aborts the watchdog's status write.
cp "$RESTORE_STATUS" "$tmp/good.rt"
chmod 000 "$RESTORE_STATUS"
sed() {
  if [ "${@: -1}" = "$RESTORE_STATUS" ]; then return 1; fi
  command sed "$@"
}
watch_status healthy test; grep -q '^restore_test=UNREADABLE$' "$ROOT/watchdog.status"
chmod 600 "$RESTORE_STATUS"
watch_status healthy test; grep -q '^restore_test=UNREADABLE$' "$ROOT/watchdog.status" # EIO after the readability check
unset -f sed
printf 'garbage\n' > "$RESTORE_STATUS"
watch_status healthy test; grep -q '^restore_test=UNREADABLE$' "$ROOT/watchdog.status"
command cp "$tmp/good.rt" "$RESTORE_STATUS"; chmod 600 "$RESTORE_STATUS"
watch_status healthy test; grep -q '^restore_test=ok age_h=0$' "$ROOT/watchdog.status"; ok
# 10. do_redeploy with a failed restore gate must not reach the build; with a passing gate it does (control).
for fn in warn_service load_env db_head do_build; do eval "saved_$fn=\"\$(declare -f $fn)\""; done
warn_service() { :; }; load_env() { :; }; db_head() { echo headA; }
do_build() { echo build >> "$tmp/build.log"; return 1; }
printf 'deadbeef\n' > "$ROOT/DEPLOYED_SHA"; printf 'server {}\n' > "$ROOT/nginx.conf"
restored_counts=3,5; command sleep 1.1
( do_redeploy abc123456789abc ) > "$tmp/out" 2>&1 || true
[ ! -e "$tmp/build.log" ]; grep -q 'containers untouched' "$tmp/out"
restored_counts=2,5; command sleep 1.1
( do_redeploy abc123456789abc ) > "$tmp/out" 2>&1 || true
[ -e "$tmp/build.log" ]
[ "$(grep -c 'redeploy_restore_gate "\$bk"' "$kit/deploy.sh")" = 1 ]; assert_clean; ok
for fn in warn_service load_env db_head do_build; do eval "saved=\$saved_$fn"; eval "$saved"; done

# 11. retention: complete sets only, by name timestamp. Legacy pairs, invalid baselines, and odd names survive.
R="$tmp/ret"; command rm -f "$R"/*; printf 'keep me\n' > "$tmp/victim.dump"
mkset "$R" 20261201T000000 nightly; mkset "$R" 20261202T000000 nightly; mkset "$R" 20261203T000000 nightly
mkset "$R" 20261201T000000 pre-redeploy-abc-nightly
printf 'x' > "$R/fgtest-20261204T000000-nightly.dump"        # incomplete and newest: neither counted nor removed
printf 'x' > "$R/fgtest-20261130T000000-nightly.dump"        # incomplete and oldest: not removed
mkset "$R" 20900101T000000 nightly
command rm -- "$R/fgtest-20900101T000000-nightly.counts"     # newer legacy pair cannot displace a complete set
mkset "$R" 20000101T000000 nightly
command rm -- "$R/fgtest-20000101T000000-nightly.counts"     # older legacy pair cannot be removed
mkset "$R" 20900102T000000 nightly
printf 'head=1:headA\nusers=bogus\ngifts=5\n' > "$R/fgtest-20900102T000000-nightly.counts"
mkset "$R" 20000102T000000 nightly
printf 'head=1:headA\nusers=2\nusers=5\n' > "$R/fgtest-20000102T000000-nightly.counts"
touch -d '2026-01-01' "$R/fgtest-20261203T000000-nightly.dump"; touch -d '2030-01-01' "$R/fgtest-20261201T000000-nightly.dump"
printf 'x' > "$R/fgtest-20261202T000000 nightly.dump"; printf 'x' > "$R/fgtest-20261202T000000-nightly"$'\n'".dump"; printf 'x' > "$R/fgtest-*-nightly.dump"
mkdir "$R/fgtest-20200101T000000-nightly.dump"; ln -s "$tmp/victim.dump" "$R/fgtest-20200102T000000-nightly.dump"
prune_nightly "$R" 2 ""; [ "$PRUNED" = 1 ]
for ext in dump uploads.tar counts; do [ ! -e "$R/fgtest-20261201T000000-nightly.$ext" ]; done
for ts in 20261202 20261203 20261204 20261130 20900101 20000101 20900102 20000102; do
  [ -e "$R/fgtest-${ts}T000000-nightly.dump" ]
done
for ts in 20900101 20000101 20900102 20000102; do [ -e "$R/fgtest-${ts}T000000-nightly.uploads.tar" ]; done
for ts in 20900102 20000102; do [ -e "$R/fgtest-${ts}T000000-nightly.counts" ]; done
[ -e "$R/fgtest-20261201T000000-pre-redeploy-abc-nightly.dump" ]
[ -e "$R/fgtest-20261202T000000 nightly.dump" ]
[ -e "$R/fgtest-20261202T000000-nightly"$'\n'".dump" ]
[ -e "$R/fgtest-*-nightly.dump" ]
[ -d "$R/fgtest-20200101T000000-nightly.dump" ]
[ -L "$R/fgtest-20200102T000000-nightly.dump" ]
[ "$(cat "$tmp/victim.dump")" = 'keep me' ]
prune_nightly "$R" 5 "" 1 >/dev/null; [ "$PRUNED" = 0 ]
must_fail prune_nightly "" 2 ""; must_fail prune_nightly "$R" 0 ""; must_fail rm_set "" fgtest-20261201T000000-nightly; must_fail rm_set "$R" '../x'; must_fail rm_set "$R" ''
E="$tmp/empty"; mkdir "$E"; list_dumps "$E" nightly; [ "${#LIST_RESULT[@]}" = 0 ]
find_fail=1; must_fail list_dumps "$E" nightly; find_fail=0
printf 'x' > "$E/fgtest-20261201T000000-nightly.dump"; sort_fail=1; must_fail list_dumps "$E" nightly; sort_fail=0
list_dumps "$E" nightly; [ "${#LIST_RESULT[@]}" = 1 ]; command rm -f "$E/fgtest-20261201T000000-nightly.dump"
KEEP_NIGHTLY=2; command sleep 1.1; do_backup nightly >/dev/null
[ "$(for f in "$BACKUPS"/*-nightly.dump; do if set_complete "$BACKUPS" "$(basename "$f" .dump)"; then echo x; fi; done | wc -l | tr -d ' ')" = 2 ]
[ -e "$b2" ]; KEEP_NIGHTLY=14; assert_clean; ok

# A sort failure is fatal to nightly retention and leaves no success marker.
command sleep 1.1
sort_fail=1; must_fail do_backup nightly; sort_fail=0
grep -Fxq 'backup: local retention failed' "$tmp/out"
[ ! -e "$ROOT/backup-nightly.ok" ]
command sleep 1.1
do_backup nightly >/dev/null; ok

# ---- off-node copy ----
nightly_marker_ok; mk="$MARKER_DUMP"
export FG_OFFNODE_DIR="$dest"
# 12. refusals: same device, relative, missing, inside the backups, symlink to the backups, dest/POD symlink.
if [ "$(offnode_dev "$dest")" = "$(offnode_dev "$BACKUPS")" ]; then
  must_fail do_offnode_copy; [ "$(receipt_field "$OFFNODE_STATUS" reason)" = destination-same-device ]; [ ! -e "$dest/$POD" ]
fi
export FG_OFFNODE_ALLOW_SAME_DEVICE=1
FG_OFFNODE_DIR="relative/x" must_fail do_offnode_copy; [ "$(receipt_field "$OFFNODE_STATUS" reason)" = destination-not-absolute ]
FG_OFFNODE_DIR="$tmp/gone" must_fail do_offnode_copy; [ "$(receipt_field "$OFFNODE_STATUS" reason)" = destination-missing ]
FG_OFFNODE_DIR="$BACKUPS" must_fail do_offnode_copy; [ "$(receipt_field "$OFFNODE_STATUS" reason)" = destination-inside-backups ]
ln -s "$BACKUPS" "$tmp/linkdest"; before_ls="$(ls -A "$BACKUPS" | sort | tr '\n' ' ')"
FG_OFFNODE_DIR="$tmp/linkdest" must_fail do_offnode_copy; [ "$(receipt_field "$OFFNODE_STATUS" reason)" = destination-inside-backups ]
ln -s "$BACKUPS" "$dest/$POD"; must_fail do_offnode_copy; [ "$(receipt_field "$OFFNODE_STATUS" reason)" = destination-subdir-symlink ]
[ "$(ls -A "$BACKUPS" | sort | tr '\n' ' ')" = "$before_ls" ]; command rm -f "$dest/$POD"; ok
# 13. CLI dry-run leaves both trees untouched, including metadata that changes when a temporary file is created.
tree_snapshot() { command find "$@" -printf '%p\t%y\t%m\t%s\t%T@\t%C@\n' | LC_ALL=C command sort; }
cli_copy() {
  local -x FG_BACKUP_VIOLATIONS="$viol"
  PATH="$tmp/no-containers:$PATH" "$kit/deploy.sh" offnode-copy "$@"
}
mkdir "$tmp/no-containers"
cat > "$tmp/no-containers/podman" <<'STUB'
#!/usr/bin/env bash
printf 'unexpected CLI call: %s %s\n' "$0" "$*" >> "${FG_BACKUP_VIOLATIONS:?}"
exit 97
STUB
chmod +x "$tmp/no-containers/podman"
ln -s podman "$tmp/no-containers/systemctl"
ln -s podman "$tmp/no-containers/systemd-run"
mkdir -m 755 "$dest/$POD"
tree_snapshot "$ROOT" "$dest" > "$tmp/dry.before"
cli_copy --dry-run --require-nightly-today > "$tmp/out"
grep -q 'would chmod 700' "$tmp/out"
tree_snapshot "$ROOT" "$dest" > "$tmp/dry.after"
cmp -s "$tmp/dry.before" "$tmp/dry.after"
[ ! -e "$ROOT/.deploy.lock" ]
rmdir "$dest/$POD"
tree_snapshot "$ROOT" "$dest" > "$tmp/dry.before"
cli_copy --dry-run > "$tmp/out"
tree_snapshot "$ROOT" "$dest" > "$tmp/dry.after"
cmp -s "$tmp/dry.before" "$tmp/dry.after"
FG_ROOT="$tmp/absent-root" must_fail cli_copy --dry-run
tree_snapshot "$ROOT" "$dest" > "$tmp/dry.after"
cmp -s "$tmp/dry.before" "$tmp/dry.after"
[ ! -e "$tmp/absent-root" ]
assert_clean; ok
# 14. real copy: complete sets only, 0600, checksums equal, no temp left; verified on rerun.
D="$dest/$POD"
publication_log="$tmp/offnode-publishes"
mkdir -m 755 "$D"
legacy="$POD-20900101T000000-nightly"; invalid="$POD-20900102T000000-nightly"
mkset "$BACKUPS" 20900101T000000 nightly
command rm -- "$BACKUPS/$legacy.counts"
mkset "$BACKUPS" 20900102T000000 nightly
printf 'head=1:headA\nusers=bogus\ngifts=5\n' > "$BACKUPS/$invalid.counts"
mv() {
  local target="${@: -1}" base
  if [[ "$target" == "$D/"*.dump ]]; then
    base="${target%.dump}"
    if [ ! -s "$base.uploads.tar" ] || [ ! -s "$base.counts" ]; then
      echo "dump published before its companions: $target" >> "$viol"
      return 1
    fi
    echo "$target" >> "$publication_log"
  fi
  command mv "$@"
}
do_offnode_copy > "$tmp/out"
unset -f mv
[ -s "$tmp/offnode-publishes" ]
[ "$(stat -c %a "$D")" = 700 ]
for base in "$legacy" "$invalid"; do
  for ext in dump uploads.tar counts; do [ ! -e "$D/$base.$ext" ]; done
done
sets_local=0; for f in "$BACKUPS"/*.dump; do if set_complete "$BACKUPS" "$(basename "$f" .dump)"; then sets_local=$((sets_local + 1)); fi; done
[ "$(command find "$D" -maxdepth 1 -name '*.dump' | wc -l | tr -d ' ')" = "$sets_local" ]
grep -q 'skipped_incomplete=3' "$tmp/out"
while IFS= read -r -d '' f; do [ "$(stat -c %a "$f")" = 600 ]; cmp -s "$f" "$BACKUPS/$(basename "$f")"; done < <(command find "$D" -maxdepth 1 -type f -print0)
[ -z "$(command find "$D" -maxdepth 1 -name '.*' -type f)" ]
do_offnode_copy > "$tmp/out"; grep -q 'copied=0 repaired=0' "$tmp/out"
[ "$(receipt_field "$OFFNODE_STATUS" state)" = ok ]; assert_clean; ok
# 15. existing copies are verified; corrupt ones repaired; a symlink in the way is refused; failed checksum commands fail.
victim="$D/$mk"; printf 'corrupt\n' > "$victim"
do_offnode_copy > "$tmp/out"; grep -q 'repaired=1' "$tmp/out"; cmp -s "$victim" "$BACKUPS/$mk"
printf 'outside\n' > "$tmp/outside"; command rm -f "$victim"; ln -s "$tmp/outside" "$victim"
must_fail do_offnode_copy; [ "$(receipt_field "$OFFNODE_STATUS" reason)" = destination-file-refused ]; [ "$(cat "$tmp/outside")" = outside ]
command rm -f "$victim"; do_offnode_copy >/dev/null
printf 'corrupt\n' > "$victim"; sha_fail=1; must_fail do_offnode_copy; [ "$(receipt_field "$OFFNODE_STATUS" reason)" = checksum-failed ]; sha_fail=0
do_offnode_copy >/dev/null; cmp -s "$victim" "$BACKUPS/$mk"
find_fail=1; must_fail do_offnode_copy; [ "$(receipt_field "$OFFNODE_STATUS" reason)" = local-listing-failed ]; find_fail=0
sort_fail=1; must_fail do_offnode_copy; [ "$(receipt_field "$OFFNODE_STATUS" reason)" = local-listing-failed ]; sort_fail=0
do_offnode_copy >/dev/null; [ "$(receipt_field "$OFFNODE_STATUS" state)" = ok ]       # control: no failure injected, ok
( BACKUPS="$E"; must_fail do_offnode_copy )
[ "$(receipt_field "$OFFNODE_STATUS" reason)" = marked-set-not-verified ]; ok
# 16. scheduled mode: ok only when the MARKED nightly set is verified at the destination; the watchdog compares it with the marker.
do_offnode_copy --require-nightly-today >/dev/null
[ "$(receipt_field "$OFFNODE_STATUS" marked)" = "$mk" ]
watch_status healthy test; grep -q '^offnode_copy=ok age_h=0$' "$ROOT/watchdog.status"
mkd="${mk%.dump}"; command mv "$BACKUPS/$mkd.uploads.tar" "$tmp/tar.keep"                  # the marked set is now incomplete locally
must_fail do_offnode_copy --require-nightly-today; [ "$(receipt_field "$OFFNODE_STATUS" reason)" = marked-set-not-verified ]
[ "$(receipt_field "$OFFNODE_STATUS" state)" = failed ]
watch_status healthy test; grep -q '^offnode_copy=FAILED reason=marked-set-not-verified' "$ROOT/watchdog.status"
command mv "$tmp/tar.keep" "$BACKUPS/$mkd.uploads.tar"
do_offnode_copy >/dev/null; write_receipt "$OFFNODE_STATUS" state=ok reason=none marked=none
watch_status healthy test; grep -q '^offnode_copy=PENDING$' "$ROOT/watchdog.status"
do_offnode_copy --require-nightly-today >/dev/null; ok
# 17. destination retention (name order, complete sets only, odd names and labelled sets survive), marker gate, config, keep.
touch -d '2026-01-01' "$D/$mk"
printf 'x' > "$D/fgtest-20261202T000000 nightly.dump"; printf 'x' > "$D/fgtest-*-nightly.dump"; ln -s "$tmp/victim.dump" "$D/fgtest-20200102T000000-nightly.dump"
mkset "$D" 20200101T000000 nightly; mkset "$D" 20200102T000000 pre-redeploy-zzz-nightly; printf 'x' > "$D/fgtest-20100101T000000-nightly.dump"
# A newer destination-only legacy pair cannot take the remaining slot or be removed.
mkset "$D" 20900101T000000 nightly
command rm -- "$D/$legacy.counts"
mkset "$D" 20800101T000000 nightly
FG_OFFNODE_KEEP=2 do_offnode_copy > "$tmp/out"
[ -e "$D/$mk" ]; [ ! -e "$D/fgtest-20200101T000000-nightly.dump" ]
[ -e "$D/$legacy.dump" ]
[ -e "$D/$legacy.uploads.tar" ]
set_complete "$D" "$POD-20800101T000000-nightly"
[ -e "$D/fgtest-20200102T000000-pre-redeploy-zzz-nightly.dump" ]
[ -e "$D/fgtest-20261202T000000 nightly.dump" ]
[ -e "$D/fgtest-*-nightly.dump" ]
[ -e "$D/fgtest-20100101T000000-nightly.dump" ]
[ -L "$D/fgtest-20200102T000000-nightly.dump" ]
[ "$(cat "$tmp/victim.dump")" = 'keep me' ]
command mv "$ROOT/backup-nightly.ok" "$tmp/marker.keep"
must_fail do_offnode_copy --require-nightly-today; [ "$(receipt_field "$OFFNODE_STATUS" reason)" = nightly-not-done-today ]
command mv "$tmp/marker.keep" "$ROOT/backup-nightly.ok"
printf 'FG_OFFNODE_DIR=%s\nFG_OFFNODE_KEEP=5\n' "$dest" > "$tmp/offnode.env"
( unset FG_OFFNODE_DIR; OFFNODE_CONF="$tmp/offnode.env"; do_offnode_copy >/dev/null ); [ "$(receipt_field "$OFFNODE_STATUS" keep)" = 5 ]
FG_OFFNODE_KEEP=0 must_fail do_offnode_copy
( unset FG_OFFNODE_DIR; do_offnode_copy 2>/dev/null ); watch_status healthy test; grep -q '^offnode_copy=unconfigured age_h=0$' "$ROOT/watchdog.status"
assert_clean; ok
# 18. the lock is opened without truncation and not through a symlink; a timeout writes a failed receipt the watchdog reports.
printf 'lock-content\n' > "$ROOT/.deploy.lock"
( lock_operations; true ); [ "$(cat "$ROOT/.deploy.lock")" = lock-content ]
( exec 8>>"$ROOT/.deploy.lock"; flock 8; command sleep 3 ) &
holder=$!; command sleep 0.5
if (FG_LOCK_WAIT=0 lock_operations "$tmp/lt.status") >/dev/null 2>&1; then echo "lock wait did not time out" >&2; exit 1; fi
[ "$(receipt_field "$tmp/lt.status" reason)" = lock-timeout ]
[ "$(receipt_field "$tmp/lt.status" state)" = failed ]
wait "$holder"
command mv "$ROOT/.deploy.lock" "$tmp/lock.real"; ln -s "$tmp/lock.real" "$ROOT/.deploy.lock"
if (lock_operations) >/dev/null 2>&1; then echo "symlinked lock accepted" >&2; exit 1; fi
command rm -f "$ROOT/.deploy.lock"; ok
# 19. units: success-chained, no timers of their own, bounded lock wait; install-units installs services only for the chained pair.
grep -q '^OnSuccess=family-gifting-restoretest.service family-gifting-offnode.service$' "$kit/systemd/family-gifting-backup.service"
for u in restoretest offnode; do
  [ -f "$kit/systemd/family-gifting-$u.service" ]; [ ! -e "$kit/systemd/family-gifting-$u.timer" ]
  grep -q -- '--require-nightly-today' "$kit/systemd/family-gifting-$u.service"
  grep -q 'FG_LOCK_WAIT=1500' "$kit/systemd/family-gifting-$u.service"
  if grep -q '^\[Install\]' "$kit/systemd/family-gifting-$u.service"; then exit 1; fi
  grep -q "family-gifting-$u.service" "$kit/deploy.sh"
  if grep -q "family-gifting-$u.timer" "$kit/deploy.sh"; then exit 1; fi
done; ok
assert_clean
echo "backup tests passed ($count groups)"
