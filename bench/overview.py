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

"""The header of the combined report: which run, when, and on which machine.

Everything here reads the saved run's metadata; nothing is measured.
"""

from __future__ import annotations

from contextlib import closing
from dataclasses import dataclass
from pathlib import Path

from common.bench_db import BenchDB


@dataclass(frozen=True)
class Overview:
    run_name: str
    measured: str = ""
    machine: str = ""
    cpu_layout: str = ""


def build_overview(database: Path, suites: list[str]) -> Overview | None:
    """The header details of the selected run, or None if they cannot be read.

    The header is a convenience: an unreadable or old database renders the
    report without it instead of failing.
    """
    try:
        metadata, run_name = _run_metadata(database, suites)
    except Exception:  # noqa: BLE001 - see the docstring
        return None
    return Overview(
        run_name=run_name,
        measured=_measured(metadata),
        machine=_machine(metadata),
        cpu_layout=_cpu_layout(metadata),
    )


def _run_metadata(database: Path, suites: list[str]) -> tuple[dict, str]:
    """The saved metadata of the first suite with any, and the run's name."""
    for suite in suites:
        with closing(BenchDB(database, suite=suite)) as store:
            if store.stored_metadata:
                return store.stored_metadata, store.name
    with closing(BenchDB(database, suite="")) as store:
        return {}, store.name


def _measured(metadata: dict) -> str:
    stamp = metadata.get("timestamp_utc", "")
    return f"Measured {stamp[:10]}" if stamp else ""


def _machine(metadata: dict) -> str:
    parts = [metadata.get("cpu_model") or ""]
    if metadata.get("cpu_count_logical"):
        parts.append(f"{metadata['cpu_count_logical']} logical CPUs")
    if metadata.get("total_memory_bytes"):
        parts.append(f"{metadata['total_memory_bytes'] / 1024**3:.1f} GB memory")
    if metadata.get("system"):
        parts.append(f"{metadata['system']} {metadata.get('release', '')}".strip())
    return " · ".join(part for part in parts if part)


def _cpu_ranges(cpus: list[int]) -> str:
    """``[0, 2, 4, 8, 9, 10, 11]`` → ``0, 2, 4, 8–11``."""
    groups: list[list[int]] = []
    for cpu in sorted(cpus):
        if groups and cpu == groups[-1][-1] + 1:
            groups[-1].append(cpu)
        else:
            groups.append([cpu])
    return ", ".join(str(g[0]) if len(g) == 1 else f"{g[0]}–{g[-1]}" for g in groups)


def _cpu_layout(metadata: dict) -> str:
    affinity = metadata.get("cpu_affinity") or {}
    if not affinity.get("server"):
        return ""
    return f"Server on CPUs {_cpu_ranges(affinity['server'])} · clients on CPUs {_cpu_ranges(affinity.get('clients', []))}"
