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

A redeploy (`deploy.sh redeploy <git-sha>`) runs only when a person starts it. None of the
kit's systemd units runs it; the timers run `backup nightly` and `watchdog`.
`deploy.sh` has no check for whether anyone is using the app, and `redeploy` replaces the
API and web containers. A separate script that looks for recent writes in gateway logs sees
nothing, because the gateway runs with `access_log off`. Before a redeploy, ask whether
anyone is using the app. If a redeploy fails and the migration downgrade also fails, the
rollback drops and recreates the database from the dump taken at the start of that
redeploy, which discards anything saved after it. A real idle guard is planned.
