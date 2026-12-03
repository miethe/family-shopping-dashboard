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
`false`. The flags file accepts only `FAMILY_RECORD_INTERESTS_ENABLED=true` or
`FAMILY_RECORD_INTERESTS_ENABLED=false`, one assignment per line; it is parsed,
not executed. Invalid lines stop the command. To change the flag:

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
