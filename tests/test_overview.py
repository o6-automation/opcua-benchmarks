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

"""The report header names the run and where it was measured."""

from contextlib import closing

from bench.overview import build_overview
from common.bench_db import BenchDB


def test_header_shows_run_machine_and_cpu_layout(tmp_path):
    database = tmp_path / "bench.db"
    with closing(BenchDB(database, "throughput")) as store:
        store.create_benchmark("multicore-server")
    with closing(BenchDB(database, "throughput", name="multicore-server")) as store:
        store.metadata.update(
            timestamp_utc="2026-12-01T10:00:00+00:00",
            cpu_model="Example CPU",
            cpu_count_logical=12,
            cpu_affinity={"server": [0, 2, 4, 6], "clients": [8, 9, 10, 11]},
        )
        store.save_metadata()
    overview = build_overview(database, ["throughput"])
    assert overview.run_name == "multicore-server"
    assert overview.measured == "Measured 2026-12-01"
    assert overview.machine.startswith("Example CPU · 12 logical CPUs")
    assert overview.cpu_layout == "Server on CPUs 0, 2, 4, 6 · clients on CPUs 8–11"


def test_an_unreadable_database_renders_without_a_header(tmp_path):
    broken = tmp_path / "broken.db"
    broken.write_text("not a database")
    assert build_overview(broken, ["throughput"]) is None
