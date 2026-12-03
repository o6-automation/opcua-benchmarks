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

"""Shared steps of the tools that rename a suite inside a saved database.

Each tool runs them inside its own backed-up writer transaction
(:mod:`common.backup`).
"""

from collections.abc import Callable
import sqlite3

# Every table that stores rows per suite.
SUITE_TABLES = (
    "config",
    "schedule_config",
    "benchmark_config",
    "results",
    "failures",
    "skipped",
    "metadata",
    "profiles",
    "reports",
)


def rows_per_suite(connection: sqlite3.Connection) -> dict[str, dict[str, int]]:
    """``{table: {suite: rows}}`` for every suite table."""
    return {
        table: dict(connection.execute(f"SELECT suite, count(*) FROM {table} GROUP BY suite")) for table in SUITE_TABLES
    }


def has_suite(counts: dict[str, dict[str, int]], suite: str) -> bool:
    """Whether any suite table holds rows of ``suite``."""
    return any(suite in counts[table] for table in SUITE_TABLES)


def changed_schedules(connection: sqlite3.Connection, migrate_schedule: Callable[[str], str]) -> list[tuple[str, str]]:
    """``(new schedule, run name)`` for every saved schedule that ``migrate_schedule`` changes."""
    changes = []
    for name, encoded in connection.execute("SELECT name, schedule FROM benchmarks WHERE schedule IS NOT NULL"):
        migrated = migrate_schedule(encoded)
        if migrated != encoded:
            changes.append((migrated, name))
    return changes


def rename_suite(connection: sqlite3.Connection, old: str, new: str, schedules: list[tuple[str, str]]) -> None:
    """Move every row of suite ``old`` to ``new`` and save the migrated schedules.

    Cached reports of ``new`` and the combined page are deleted, because the
    HTML embeds suite names and links.
    """
    for table in SUITE_TABLES:
        connection.execute(f"UPDATE {table} SET suite=? WHERE suite=?", (new, old))
    connection.executemany("UPDATE benchmarks SET schedule=? WHERE name=?", schedules)
    connection.execute("DELETE FROM reports WHERE suite IN (?, 'index')", (new,))
