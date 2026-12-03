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

"""Consolidate subscription suites: python -m bench.migrate_subscription [bench.db]."""

import argparse
from contextlib import closing
import json
from pathlib import Path
import sqlite3

from common.backup import verified_backup, verify_snapshot, writer_transaction
from common.migration import SUITE_TABLES, changed_schedules, has_suite, rename_suite, rows_per_suite

RETIRED = ("subscriptions", "subscription_delivery")
PREVIOUS = "subscription_counter"
CURRENT = "subscription"


def migrate_schedule(encoded):
    """Rename scheduled counter work and discard entries for retired suites."""
    schedule = json.loads(encoded)
    entries = []
    for entry in schedule["entries"]:
        suites = entry["suites"]
        if PREVIOUS in suites and CURRENT in suites:
            raise ValueError("Schedule contains both subscription and subscription_counter")
        retained = {CURRENT if key == PREVIOUS else key: value for key, value in suites.items() if key not in RETIRED}
        if retained or not suites:
            entries.append({**entry, "suites": retained})
    migrated = {**schedule, "entries": entries}
    return json.dumps(migrated) if migrated != schedule else encoded


def migrate(database: Path):
    """Back up and atomically migrate suite identities without rewriting evidence."""
    with closing(sqlite3.connect(database.resolve().as_uri() + "?mode=rw", uri=True)) as connection:
        connection.execute("PRAGMA foreign_keys=ON")
        with writer_transaction(connection):
            counts = rows_per_suite(connection)
            if has_suite(counts, PREVIOUS) and has_suite(counts, CURRENT):
                raise ValueError("Database contains both subscription and subscription_counter; refusing to merge runs")
            schedules = changed_schedules(connection, migrate_schedule)
            removed = sum(counts[table].get(suite, 0) for table in SUITE_TABLES for suite in RETIRED)
            renamed = sum(counts[table].get(PREVIOUS, 0) for table in SUITE_TABLES)
            if not (removed or renamed or schedules):
                return dict(removed=0, renamed=0, schedules=0, backup=None)
            backup = verified_backup(connection)
            for table in SUITE_TABLES:
                connection.execute(f"DELETE FROM {table} WHERE suite IN (?, ?)", RETIRED)
            rename_suite(connection, PREVIOUS, CURRENT, schedules)
            verify_snapshot(connection)
            if connection.execute("PRAGMA foreign_key_check").fetchall():
                raise sqlite3.IntegrityError("Migration failed foreign_key_check")
        # Reclaim space occupied by the retired observations and embedded reports.
        connection.execute("VACUUM")
        verify_snapshot(connection)
    return dict(removed=removed, renamed=renamed, schedules=len(schedules), backup=str(backup))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("database", nargs="?", type=Path, default=Path("bench.db"))
    args = parser.parse_args(argv)
    print(json.dumps(migrate(args.database), indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
