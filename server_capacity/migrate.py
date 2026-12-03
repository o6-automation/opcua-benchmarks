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

"""Explicit, backed-up rename of historical grid runs without reinterpreting them."""

from contextlib import closing
import json
import sqlite3

from common.backup import verified_backup, verify_snapshot, writer_transaction
from common.migration import changed_schedules, has_suite, rename_suite, rows_per_suite

OLD = "server_limits_simple"
NEW = "server_capacity"


def migrate_schedule(encoded):
    """Rename the old suite in one saved schedule."""
    schedule = json.loads(encoded)
    if schedule is None:
        return encoded
    changed = False
    for entry in schedule.get("entries", []):
        suites = entry["suites"]
        if OLD in suites:
            if NEW in suites:
                raise ValueError("Both suite names exist in a saved schedule")
            suites[NEW] = suites.pop(OLD)
            changed = True
    return json.dumps(schedule) if changed else encoded


def migrate(database):
    with closing(sqlite3.connect(database.resolve().as_uri() + "?mode=rw", uri=True)) as connection:
        with writer_transaction(connection):
            counts = rows_per_suite(connection)
            if not has_suite(counts, OLD):
                return None
            if has_suite(counts, NEW):
                raise ValueError("Both suite names exist; refusing to merge evidence. Keep them in separate databases.")
            schedules = changed_schedules(connection, migrate_schedule)
            backup = verified_backup(connection)
            rename_suite(connection, OLD, NEW, schedules)
            for name, encoded in connection.execute("SELECT name, value FROM metadata WHERE suite=?", (NEW,)).fetchall():
                value = json.loads(encoded)
                value["method"] = "legacy_grid"
                connection.execute("UPDATE metadata SET value=? WHERE name=? AND suite=?", (json.dumps(value), name, NEW))
            # Historical config snapshots and observations remain unchanged. Only
            # future-run settings drop the retired Cartesian-grid options.
            connection.execute(
                "DELETE FROM config WHERE suite=? AND option IN ('clients', 'outstanding', 'duration_ms')", (NEW,)
            )
            verify_snapshot(connection)
        return str(backup)
