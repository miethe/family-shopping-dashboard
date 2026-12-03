"""Manage one-time Apple setup codes with python -m app.pending_apple_link."""

import argparse
import asyncio
import json
from secrets import token_urlsafe

from app.core.database import async_session_maker, engine
from app.repositories.pending_apple_link import PendingAppleLinkRepository


async def run(args: argparse.Namespace) -> None:
    try:
        async with async_session_maker.begin() as session:
            repo = PendingAppleLinkRepository(session)
            if args.command == "create":
                code = token_urlsafe(32)
                grant = await repo.create(args.user_id, args.minutes, code)
                result = {
                    "id": grant.id,
                    "expires_at": grant.expires_at.isoformat(),
                    "setup_code": code,
                }
            elif args.command == "list":
                result = [
                    {"id": row.id, "user_id": row.user_id, "expires_at": row.expires_at.isoformat()}
                    for row in await repo.list_active()
                ]
            else:
                result = {"id": args.id, "canceled": await repo.cancel(args.id)}
        print(json.dumps(result))
    finally:
        await engine.dispose()


def main() -> None:
    parser = argparse.ArgumentParser(prog="pending-apple-link", description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    create = commands.add_parser(
        "create", help="Issue a setup code to share privately with its recipient"
    )
    create.add_argument("--user-id", type=int, required=True)
    create.add_argument("--minutes", type=int, choices=range(1, 16), default=15)
    commands.add_parser("list", help="List open grants without their setup codes")
    commands.add_parser("cancel", help="Cancel an open grant").add_argument("id", type=int)
    args = parser.parse_args()
    try:
        asyncio.run(run(args))
    except ValueError as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
