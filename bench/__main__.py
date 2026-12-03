#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-or-later
# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU Affero General Public License as published
# by the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.
#
# This program is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE. See the
# GNU Affero General Public License for more details.
#
# You should have received a copy of the GNU Affero General Public License
# along with this program. If not, see <https://www.gnu.org/licenses/>.
#
#    Copyright 2026 (c) o6 Automation GmbH (Author: Daniel Opitz)

"""Seed missing configuration and open the benchmark scheduler."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from common.extensions import suites


_DEFAULT_DB = Path("bench.db")

# Suite composition order for ``_seed_db`` — the order in which
# ``python -m bench <db>`` scaffolds each suite's config rows when the
# database has missing settings. Kept as a module-level constant so tests
# can pin it against ``bench.config.SUITE_ORDER`` (a reordering bug is
# the kind of regression a string-based check would miss).

_SEED_ORDER: tuple[str, ...] = tuple(suite.name for suite in suites())
MODULES = ("build", "show", "config", *_SEED_ORDER)


def build_parser() -> argparse.ArgumentParser:
    """Build the scheduler CLI parser with an explicit help-only mode."""
    return argparse.ArgumentParser(
        prog="python -m bench",
        description=(
            "Top-level bench entry point. With no arguments, or with a single "
            "optional <db> positional, missing settings are seeded into the shared "
            "bench.db and the "
            "schedule/options TUI is opened on it. With --help, every per-suite "
            "and helper module is listed instead.\n\n"
            "Per-suite CLIs:\n\n" + "\n".join(f"  python -m bench.{module}" for module in MODULES)
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
        add_help=False,
    )


def _add_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "db",
        type=Path,
        nargs="?",
        default=_DEFAULT_DB,
        help="path to the bench.db file to open in the TUI (seeded if missing); defaults to 'bench.db'",
    )
    parser.add_argument(
        "--help", "-h",
        action="store_true",
        dest="show_help",
        help="list every per-suite and helper module instead of opening the TUI",
    )


def _seed_db(db: Path) -> int:
    """Fill missing declared settings without overwriting configured suites."""
    from contextlib import closing

    from bench.migrate_subscription import PREVIOUS, RETIRED
    from common.bench_db import BenchDB
    from common.config_cli import seed_missing_settings
    from common.suites import SUITE_OPTIONS

    # Older databases keep results under retired suite names; a tool moves each.
    migrations = (
        (("server_limits_simple",), "python -m bench.server_capacity migrate"),
        ((PREVIOUS, *RETIRED), "python -m bench.migrate_subscription"),
    )
    db.parent.mkdir(parents=True, exist_ok=True)
    with closing(BenchDB(db, suite="")) as store:
        for retired, command in migrations:
            marks = ", ".join("?" * len(retired))
            query = (
                f"SELECT 1 FROM config WHERE suite IN ({marks}) "
                f"UNION ALL SELECT 1 FROM results WHERE suite IN ({marks}) LIMIT 1"
            )
            if store._connection.execute(query, (*retired, *retired)).fetchone():
                print(f"Migrate older results first: {command} {db}", file=sys.stderr)
                return 1
        for suite in _SEED_ORDER:
            seed_missing_settings(store, suite, SUITE_OPTIONS[suite])
    return 0


def main(argv: list[str] | None = None) -> int:
    """Seed the database and open the scheduler, or print help without scheduling."""
    parser = build_parser()
    _add_arguments(parser)
    args = parser.parse_args(argv)

    if getattr(args, "show_help", False):
        return _print_help_and_run_list(parser)

    db: Path = args.db
    seed_code = _seed_db(db)
    if seed_code != 0:
        return seed_code

    from bench.config import main as config_main

    return config_main([str(db)])


def _print_help_and_run_list(parser: argparse.ArgumentParser) -> int:
    """Print available commands and return 1 to distinguish help from a scheduled run."""
    parser.print_help()
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
