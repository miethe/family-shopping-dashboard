"""Explicit, transactional import and rollback of approved Confetti profile fields."""

import argparse
import asyncio
import json
from collections import defaultdict
from typing import Any

from app.core.config import settings
from app.core.database import async_session_maker, engine
from app.family_record.repository import IMPORT_FIELDS, FamilyRecordRepository


async def migrate(mode: str) -> dict[str, Any]:
    if mode != "dry-run" and settings.FAMILY_RECORD_INTERESTS_ENABLED:
        raise ValueError("Turn off the interests cutover before applying or reverting the import.")

    async with async_session_maker.begin() as session:
        repo = FamilyRecordRepository(session)
        if mode == "revert":
            removed, retained = await repo.revert_import()
            return {"mode": mode, "removed_people": removed, "retained_edited_people": retained}

        rows = await repo.legacy_rows(read_only=mode == "dry-run")
        names: dict[str, list[int]] = defaultdict(list)
        unlinked = []
        counts = dict.fromkeys(IMPORT_FIELDS, 0)
        pending_counts = counts.copy()
        mapped = 0
        for row in rows:
            names[row.display_name.strip().casefold()].append(row.id)
            if row.user_id is None:
                unlinked.append(row.id)
            # Size profile notes are free text. Copy only the structured size attributes.
            profile = [
                {key: entry[key] for key in ("type", "value", "fit", "brand") if key in entry}
                for entry in row.size_profile or []
            ]
            values = {
                field: value
                for field, value in zip(IMPORT_FIELDS, (row.interests, row.sizes, profile))
                if value
            }
            for field in values:
                counts[field] += 1
            if row.person_id is not None:
                mapped += 1
                continue
            for field in values:
                pending_counts[field] += 1
            if mode == "apply":
                await repo.import_person(row.id, values)

        return {
            "mode": mode,
            "people": len(rows),
            "already_mapped": mapped,
            "field_counts": counts,
            "pending_field_counts": pending_counts,
            "duplicate_name_groups": [ids for ids in names.values() if len(ids) > 1],
            "unlinked_person_ids": unlinked,
        }


async def run(mode: str) -> None:
    try:
        print(json.dumps(await migrate(mode), indent=2))
    finally:
        await engine.dispose()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    migrate_parser = commands.add_parser("migrate", help="Move approved recipient profile fields")
    modes = migrate_parser.add_mutually_exclusive_group(required=True)
    for mode in ("dry-run", "apply", "revert"):
        modes.add_argument(f"--{mode}", dest="mode", action="store_const", const=mode)
    args = parser.parse_args()
    try:
        asyncio.run(run(args.mode))
    except ValueError as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
