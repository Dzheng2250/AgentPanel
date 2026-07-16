"""Maintenance commands for local Agent Panel installations."""

from __future__ import annotations

import argparse
import asyncio
from collections.abc import Sequence

from agent_panel.config import settings
from agent_panel.db.session import engine, init_db
from agent_panel.prompts.seed import seed_all


async def initialize_database(*, seed: bool = True) -> dict[str, int] | None:
    """Create the configured SQLite schema and optionally seed built-in data."""
    settings.ensure_dirs()
    await init_db()
    return await seed_all() if seed else None


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="agent-panel", description="Agent Panel maintenance CLI")
    subcommands = parser.add_subparsers(dest="command", required=True)
    init_parser = subcommands.add_parser("init", help="create the database schema and seed data")
    init_parser.add_argument(
        "--no-seed",
        action="store_true",
        help="create tables without inserting built-in profiles and groups",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.command != "init":  # pragma: no cover - argparse rejects other values
        return 2

    async def run() -> None:
        try:
            counts = await initialize_database(seed=not args.no_seed)
        finally:
            await engine.dispose()
        print(f"数据库已初始化：{settings.db_path}")
        if counts is not None:
            print(
                "Seed 完成："
                f"profiles={counts['profiles']}, "
                f"groups={counts['groups']}, "
                f"memberships={counts['memberships']}"
            )

    asyncio.run(run())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
