---
title: Confetti family record cutover
description: Import approved profile fields and switch Confetti interests to the family record.
audience: [developers, devops]
tags: [confetti, family-record, migration]
created: 2026-12-02
updated: 2026-12-02
category: configuration-deployment
status: review
related:
  - /docs/api/person-entity-spec.md
---

# Confetti family record cutover

Revision `cf04_family_record` creates the empty `family` schema. The normal Alembic upgrade leaves recipient rows untouched. Run the import separately from the API package directory, using the API's database configuration.

```sh
python -m app.family_record migrate --dry-run
python -m app.family_record migrate --apply
python -m app.family_record migrate --revert
```

The dry-run reports counts for all current recipients and counts still pending import. It lists groups of Confetti IDs with duplicate normalized names and IDs without an explicit account binding. Apply assigns each unmapped recipient a distinct UUID, including recipients in those reports. It preserves any existing account bindings. The import copies the plain interests list, legacy size map and structured size attributes. The advanced interest profile includes gift preferences and remains in Confetti.

Pause Confetti recipient edits before applying. Verify the report and rerun the dry-run to confirm the pending counts are zero. Set `FAMILY_RECORD_INTERESTS_ENABLED=true` on every API worker before resuming edits. During a switch, keep workers with different settings from serving writes at the same time. The flag defaults to false. Sizes continue to use Confetti's reader and writer.

Imported interests and new interests established through Confetti use its signed-in household audience. A person-only fact requires the explicit account binding for that recipient. An edit preserves the fact's audience. Sending a null interests value withdraws the fact.

For rollback, pause edits and restart all API workers with `FAMILY_RECORD_INTERESTS_ENABLED=false` before resuming. Confetti will display and edit the legacy interests column, which was frozen while the flag was on. Family edits are still available in the family schema. To remove the import, run `--revert` with the flag off. It removes imported rows and events. Where a subsequent family edit depends on an imported UUID, revert keeps the mapping and the later change. It reports how many such recipients it kept. The legacy columns and gift references stay in Confetti throughout. An Alembic downgrade drops the entire family schema, including later edits.
