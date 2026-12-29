# Node kit safety and feature flags

Execute `deploy.sh` directly. Sourcing it normally fails with status 2. To use its
functions in a controlled shell, set `FG_KIT_LIBRARY=1` while sourcing, then call
`kit_init` explicitly. Sourcing in library mode only defines functions; it does
not initialize variables or run a command. `kit_init` validates `FG_POD` and
initializes the derived names. Set `FG_POD` before initialization to use an
isolated pod and its derived container, volume and image names. The default is
`family-gifting`; names must match `^[a-z0-9][a-z0-9-]{0,40}$`. A rehearsal
should also guard against live objects in its Podman wrapper.

`deploy.sh flags` displays the effective non-secret flags. Values come from
`~/.config/family-gifting/flags.env` first, then the existing secrets env, then
the built-in defaults. The flags file accepts `FAMILY_RECORD_INTERESTS_ENABLED`,
`CATALOG_MARKS_ENABLED`, and `LOOKUP_PREMIUM_REQUIRED` with `true` or `false`.
Put one assignment per line. The parser rejects invalid lines. To change the interests flag:

```bash
deploy.sh flag set FAMILY_RECORD_INTERESTS_ENABLED true
```

The command writes the flags file atomically with mode 0644 and does not restart
anything. Apply it by recreating the API container using the normal deployment
procedure (`load_env` followed by `run_api` in a controlled library shell after removing the
old API container, or `up` when the API container
is absent). To revert, set the flag to `false` and restart the API the same way;
perform the existing `migrate --revert` procedure as well when reverting the
associated data migration. Setting the flag alone does not revert that migration.

## Gift lookup

`LOOKUP_PROVIDER` defaults to `off`. Select the installation's search service
with `deploy.sh flag set LOOKUP_PROVIDER estate` after setting
`LOOKUP_ESTATE_SEARCH_URL` to an HTTP(S) URL with an explicit port and optional
`/search` path. The API supplies the query parameters. Recreate the API using the
normal deployment procedure above to apply the settings.

Select `brave` to use an installation's existing `BRAVE_SEARCH_API_KEY` from
the secrets env file. Lookup sends searches only to the selected provider.
`LOOKUP_PREMIUM_REQUIRED` defaults to `false`. If enabled, the
`users.lookup_premium` database flag grants access per account after migration
`cf07_lookup_premium`.

## Store and brand marks

`CATALOG_MARKS_ENABLED` defaults to `false`. Set it with
`deploy.sh flag set CATALOG_MARKS_ENABLED true`, then recreate the API container
as above. The store and brand pickers use name tiles until a local mark is available.

On the node kit, import a local file after applying migration `cf06_catalog_marks`.
For the default pod name:

```bash
podman cp /path/to/mark.png family-gifting-api:/tmp/catalog-import.png
podman exec family-gifting-api python -m app.import_mark --kind store --name Target --file /tmp/catalog-import.png
podman exec family-gifting-api rm /tmp/catalog-import.png
```

Use `--kind brand` for brands. Imports accept PNGs up to 2048 × 2048 and static
SVGs with basic shapes, paths, and local paint references. Files up to 1 MiB are
converted with ImageMagick into 256 × 256 PNGs. The node kit keeps marks in the
uploads volume under `/tmp/uploads/catalog-marks`, which is included in its
existing backups. For a standalone API, set `CATALOG_MARKS_DIR` to an absolute,
writable directory outside the checkout and run `uv run import-mark` with the
same arguments. Clients resolve `mark_url` against their configured API base.

## Redeploys are manual

No systemd unit in this kit runs `redeploy`. `deploy.sh` does not check whether anyone is
using the app. Keep everyone off the app from before a redeploy until you have checked that
the app is healthy again or that recovery has completed.

## Backups: restore-test and off-node copy

`family-gifting-backup.timer` (03:15) writes a nightly backup set to `~/family-gifting/backups`
(same disk as the database). A set is `<pod>-<timestamp>-<label>.dump`, `.uploads.tar` and a
`.counts` sidecar (alembic head and users/gifts counts read just before and just after
`pg_dump`; they must be identical, otherwise the backup retries once and then fails with
`baseline-unstable`). Everything is staged in a private `.stage.*` directory and published (tar,
sidecar, then the dump) after validation. Retention, scheduled restore-test, and off-node copy
require a dump, tar, and valid sidecar. Legacy pairs and incomplete sets stay outside retention and
off-node copy. The nightly backup reserves a retention slot for its new set and writes
`backup-nightly.ok` only after retention succeeds.

On success the backup service starts `family-gifting-restoretest.service` and
`family-gifting-offnode.service` (`OnSuccess=`); they have no timers of their own, wait up to
`FG_LOCK_WAIT` (1500 s) for the deploy lock, and record a failed receipt if that wait times out.

- `deploy.sh restore-test [--require-nightly-today] [dump]` restores a set into the throwaway
  container `<pod>-restoretest` with no network (`--network=none`) and a tmpfs data directory, so
  no database copy or anonymous volume stays on disk. The container is created with a cidfile (so a
  signal during launch cannot leak it) and removed by that ID with its volumes; `ok` is recorded only
  after that cleanup succeeded. The restored head and users/gifts counts must equal the sidecar
  exactly. Restore-test never opens the live database. An explicit restore-test of a legacy pair
  reports `no-baseline`.
  Receipts hold fixed codes and aggregates only (never raw query output), are 0600, and a failed
  receipt write is a failure. With no dump argument (scheduled mode) it tests the newest complete
  NIGHTLY set by the timestamp in its name (not older than 36 h), writes `restore-test.status`, and
  with `--require-nightly-today` also requires today's marker to name that same dump. An explicit
  dump (manual run, or the redeploy gate on its own pre-redeploy dump) must be a complete set that
  resolves to a regular file directly inside the backup directory, and writes only
  `restore-test.adhoc.status`, so it can never turn the scheduled check green. `redeploy` runs the
  gate before any container is replaced and stops on a mismatch.
- The watchdog appends `restore_test=ok|PENDING|NOT-NIGHTLY|STALE|FAILED|UNREADABLE|none` and
  `offnode_copy=ok|PENDING|STALE|FAILED|unconfigured|UNREADABLE|none` (with `age_h`) to
  `watchdog.status`. Both checks need a valid marker for today and a fresh receipt for the dump
  it names. Restore-test also requires a nightly-kind receipt. Receipts older than 36 h are stale
  (`FG_RESTORE_MAX_AGE_H`, `FG_OFFNODE_MAX_AGE_H`). An unreadable receipt is reported and never
  stops health checks or recovery.
- `deploy.sh offnode-copy [--dry-run] [--require-nightly-today]` copies each complete set not yet at
  the destination (exclusive temp files, checksums, mode 0600, directory mode 0700), then verifies
  retained copies after pruning. It publishes the tar and counts first and the dump last. A corrupt
  copy is repaired and symlinked files are refused. Retention reserves a slot for the marked set
  and fills the remaining `FG_OFFNODE_KEEP` slots (30 total by default) with the newest complete
  nightly sets by name timestamp. Labelled pre-redeploy sets stay outside the nightly rotation.
  Scheduled mode (`--require-nightly-today`) records `ok` only when today's marked set is verified
  at the destination after pruning. `--dry-run` lists prospective changes without taking the lock
  or writing to either tree.
  The destination is declared, never guessed: `FG_OFFNODE_DIR=<absolute dir>` (and optional
  `FG_OFFNODE_KEEP`) in `~/.config/family-gifting/offnode.env`. Per the estate storage doctrine it
  must be on the NAS, a different physical device from the backups. Paths are resolved first
  (realpath); the same device, a destination inside or containing the backups, and a symlinked
  `<dir>/<pod>` are refused. With nothing declared it records `state=unconfigured` and exits 0.
  The kit never mounts anything or stores credentials.
- Install on the node after merge: `deploy.sh install-units` (from the repo copy).

### Known limits

- A directory swapped for a symlink between a check and its use (the destination directory, or the
  local staging paths) is not defended against; operations are not pinned to a directory
  descriptor. This is a deliberate decline: the node is a single-user LAN host, and an actor able to
  race those paths already has the database. The existing pre-checks stay.
- The baseline is two counts read around `pg_dump`; equal counts do not prove no row changed in
  between. The restore-test proves the dump restores and matches those counts and the schema head,
  not row-level equality.
