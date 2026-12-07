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

"""Build and serve a tabbed report from the stored suite results."""

from __future__ import annotations

import argparse
from contextlib import closing
import sys
from dataclasses import dataclass
from pathlib import Path

import tempfile

import importlib

from common.extensions import suites
from bench.show_index import SHOW_SUITES, SuiteTab, render_index_page
from common.bench_db import BenchDB
from common.report import named_report
from common.report import add_serve_arguments, classify_results, short_circuit

_INDEX_SUITE = "index"


@dataclass(frozen=True)
class _SuiteSpec:
    """What the combined CLI needs to know to run one suite's ``cmd_show``.

    ``module`` is the suite's CLI module (``bench.throughput`` etc.),
    imported at module load so each ``cmd_show`` is the same function
    object the per-suite ``main`` calls. ``report_name`` is the canonical
    filename the suite's report is served under; ``new_cli`` and
    ``sample_cli`` are the recovery commands the index's empty-state card
    points at when the suite is ``none``.

    The dataclass is frozen so the per-suite table below can be trusted
    as a lookup table, not as a mutable dispatcher.
    """

    module: object
    report_name: str
    new_cli: str
    sample_cli: str


def _suite_spec(suite) -> _SuiteSpec:
    """Resolve registered CLI modules in the renderer's order."""
    module = importlib.import_module(f"bench.{suite.name}")
    return _SuiteSpec(
        module=module,
        report_name=module.REPORT_NAME,
        new_cli=f"python -m bench.{suite.name} new",
        sample_cli=suite.sample_cli,
    )


_SUITES: tuple[_SuiteSpec, ...] = tuple(_suite_spec(suite) for suite in suites())


def parse_arguments(argv: list[str] | None = None) -> argparse.Namespace:
    """Parse report selection, rendering, and serving options."""
    parser = argparse.ArgumentParser(
        prog="python -m bench.show",
        description=(
            f"Build a tabbed index page that brings the suite reports together — {', '.join(SHOW_SUITES)} — into one "
            "self-contained HTML page with one iframe per suite. By default, existing "
            "per-suite reports in the database are reused; missing ones are built. --force "
            "always rebuilds. Serves on 127.0.0.1:<port> by default; --build-only skips "
            "the server."
        ),
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )
    parser.add_argument(
        "db",
        type=Path,
        nargs="?",
        default=Path("bench.db"),
        help="path to the bench.db file to build the index over; defaults to 'bench.db'",
    )
    add_serve_arguments(parser)
    parser.add_argument("--list-names", action="store_true", help="List saved benchmark names and exit.")
    parser.add_argument(
        "--multicore",
        type=Path,
        metavar="DB",
        help=(
            "The database of a multi-core server benchmark (multicore_server_bench.py). The Summary tab then "
            "shows each server's faster result of the two runs and marks the multi-core ones."
        ),
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help=(
            "Rebuild every per-suite report, regardless of whether one is already in the database. "
            "The default reuses stored reports and only builds the ones that are "
            "missing or were made by an older version of the report."
        ),
    )
    for spec in _SUITES:
        if hasattr(spec.module, "add_show_arguments"):
            spec.module.add_show_arguments(parser)
    return parser.parse_args(argv)


def _namespace_for(spec: _SuiteSpec, database: Path, args: argparse.Namespace) -> argparse.Namespace:
    """Build the arguments for a suite report without starting its HTTP server."""
    namespace = argparse.Namespace(db=database, cdn=args.cdn, port=args.port, build_only=True)
    if hasattr(spec.module, "show_arguments"):
        vars(namespace).update(spec.module.show_arguments(args))
    return namespace


def _empty_state_for(spec: _SuiteSpec, message: str) -> tuple[str, str]:
    """The reason and the command for a suite tab without results.

    A database without rows for the suite points at its sample command; an
    unconfigured one at its ``new`` command.
    """
    return message, spec.sample_cli if "nothing to render" in message else spec.new_cli


def _report_stored(database: Path, suite: str) -> bool:
    """Whether ``suite`` has a report stored in ``database``."""
    if not database.exists():
        return False
    with closing(BenchDB(database, suite=suite)) as store:
        return store.has_rows("reports")


def _should_rebuild(spec: _SuiteSpec, database: Path, suite: str, force: bool) -> bool:
    """Whether the suite report must be built now.

    ``--force`` always rebuilds. Otherwise a stored report is reused, unless the
    suite marks its reports with a ``REPORT_MARKER`` and the stored one lacks
    the current marker, because an older version of the suite built it.
    """
    if force:
        return True
    with closing(BenchDB(database, suite=suite)) as store:
        start = store.report_start()
    marker = getattr(spec.module, "REPORT_MARKER", None)
    return start is None or (marker is not None and marker.encode() not in start)


def _tab_for(spec: _SuiteSpec, database: Path, suite: str, args: argparse.Namespace) -> SuiteTab:
    """Build the ``SuiteTab`` for one suite: rebuild if needed, classify, attach report filename.

    Three branches, in order:

    * ``short_circuit`` returned — the database has nothing to render for
      this suite, the tab is an empty-state card with no iframe.
      ``short_circuit`` for a *missing database* returns ``(1, msg)``; the
      combined CLI short-circuits on it before the per-suite loop starts,
      so this function only sees the ``(0, msg)`` (empty) case.
    * The per-suite report is already stored in the database and
      ``--force`` is not set — reuse it; classify against the document
      so the tab's badge reflects the current verdict.
    * Otherwise, rebuild: invoke the suite's ``cmd_show`` with
      ``build_only=True`` so it stores the report but does not block on
      its own server. Classify against the freshly stored report.

    The renderer's only input is ``SuiteTab``; this function is where
    the per-suite orchestration happens.
    """
    short = short_circuit(database, suite, spec.new_cli, spec.sample_cli)
    if short is not None:
        message = short[1]
        reason, cli = _empty_state_for(spec, message)
        return SuiteTab(suite=suite, state="none", reason=reason, recovery_cli=cli)

    if not _should_rebuild(spec, database, suite, force=args.force):
        # Reuse the stored report. Classify against the database so the
        # tab badge reflects the current verdict (a previous run might
        # have left a fresh report behind for a database that is now
        # ``partial``).
        state = classify_results(database, suite)
        if state == "complete":
            return SuiteTab(suite=suite, state="complete", report_filename=spec.report_name)
        if state == "partial":
            return SuiteTab(
                suite=suite,
                state="partial",
                report_filename=spec.report_name,
                reason=f"{spec.report_name} rendered with degraded data",
                recovery_cli=spec.sample_cli,
            )
        # ``none`` rows + a stale report already stored (a previous run
        # had data, the latest sample has none): drop the iframe and
        # show the empty-state card so the page does not embed a stale
        # page whose body contradicts the database's current verdict.
        reason, cli = _empty_state_for(spec, f"{database} has nothing to render")
        return SuiteTab(suite=suite, state="none", reason=reason, recovery_cli=cli)

    namespace = _namespace_for(spec, database, args)
    try:
        spec.module.cmd_show(namespace)
    except (OSError, ValueError, KeyError) as error:
        return SuiteTab(
            suite=suite,
            state="partial",
            reason=f"{spec.report_name} could not be built: {error}",
            recovery_cli=spec.sample_cli,
        )

    state = classify_results(database, suite)
    if state == "complete" and _report_stored(database, suite):
        return SuiteTab(suite=suite, state="complete", report_filename=spec.report_name)
    if state == "partial":
        return SuiteTab(
            suite=suite,
            state="partial",
            report_filename=spec.report_name if _report_stored(database, suite) else None,
            reason=f"{spec.report_name} rendered with degraded data",
            recovery_cli=spec.sample_cli,
        )
    # ``none`` verdict after ``cmd_show`` ran — the file is empty or
    # missing. Use the empty-state card with a generic message.
    return SuiteTab(
        suite=suite,
        state="none",
        reason=f"{spec.report_name} was not produced",
        recovery_cli=spec.sample_cli,
    )


def _summarise_issues(tabs: list[SuiteTab]) -> str:
    """A ``stderr`` summary listing every ``partial`` tab and its fix.

    ``none`` tabs are *not* listed here: ``none`` is the "no results yet"
    state (an empty database or one that does not exist yet),
    and the index page already shows a friendly empty-state card for it
    on its own. The ``partial`` state is the only verdict that means
    "the page rendered but something is wrong with the data"; that is
    the one worth flagging in ``stderr`` and exiting non-zero for. A
    reader who wants every empty tab surfaced can read the index page.
    """
    lines = ["The following suites did not render fully:"]
    for tab in tabs:
        if tab.state != "partial":
            continue
        lines.append(f"  - {tab.suite}: run '{tab.recovery_cli} <db>' to recover")
    return "\n".join(lines)


def build_tabs(database: Path, args: argparse.Namespace) -> list[SuiteTab]:
    """Walk every suite and return one ``SuiteTab`` per suite, in fixed order.

    The function is the single seam tests substitute: it takes the
    database the CLI was handed and the parsed args, walks ``SHOW_SUITES``
    in fixed order, and returns one ``SuiteTab`` per suite. The CLI
    orchestrator (``main``) is just "call this, then render the page,
    then pick an exit code", so a test can drop in its own
    ``_tab_for`` and exercise the rendering + exit-code logic alone.
    The default implementation walks each suite against the database
    unchanged.
    """
    specs_by_suite = {suite: spec for spec, suite in zip(_SUITES, SHOW_SUITES)}
    tabs = []
    for suite in SHOW_SUITES:
        print(f"Preparing {suite} report…", file=sys.stderr, flush=True)
        tabs.append(_tab_for(specs_by_suite[suite], database, suite, args))
    return tabs


def _has_issues(tabs: list[SuiteTab]) -> bool:
    """``True`` iff at least one tab is ``partial``.

    ``partial`` is the verdict that means "the page rendered but the
    data is degraded" — that is worth flagging in ``stderr`` and
    returning a non-zero exit code for. ``none`` (an empty bench
    document, or one that does not exist yet) is not an issue: the
    index page already shows an empty-state card with the recovery
    command, and treating "no results yet" as a failure makes a fresh
    ``python -m bench.show`` exit non-zero before any measurement has
    landed, which is the opposite of what the page is for.
    """
    return any(tab.state == "partial" for tab in tabs)


def main(argv: list[str] | None = None) -> int:
    """The CLI seam: parse, short-circuit the missing database, run, render, exit."""
    args = parse_arguments(argv)
    if args.list_names:
        if not args.db.exists():
            print(f"{args.db} does not exist", file=sys.stderr)
            return 1
        store = BenchDB(args.db, suite="")
        try:
            print("\n".join(store.benchmark_names()))
        finally:
            store.close()
        return 0
    return _show(args)


@named_report
def _show(args) -> int:
    database = args.db

    if not database.exists():
        print(
            (
                f"{database} does not exist. Run 'python -m bench {database}' to seed "
                "every suite's config there (or 'python -m bench.<suite> new "
                f"{database}' for one at a time)."
            ),
            file=sys.stderr,
        )
        return 1

    tabs = build_tabs(database, args)

    from bench.overview import build_overview
    from bench.summary import render_summary, summary_data
    from common.report import plotly_tag

    measured = [suite for suite, tab in zip(SHOW_SUITES, tabs) if tab.state != "none"]
    overview = build_overview(database, measured)
    data = summary_data(database, overview.run_name, args.multicore) if overview else None
    page = render_index_page(
        database.name,
        tabs,
        overview,
        summary=render_summary(data) if data else "",
        head=plotly_tag(args.cdn) if data else "",
    )
    with closing(BenchDB(database, suite=_INDEX_SUITE)) as store:
        store.put_report(page)

    # An incomplete suite is reported and gives a non-zero exit code, but its
    # report is still served: it shows what was measured, with a notice.
    status = 0
    if _has_issues(tabs):
        print(_summarise_issues(tabs), file=sys.stderr)
        status = 2

    if args.build_only:
        return status

    # Every report lives only in the database (index included), but the
    # index page's tabs are same-origin iframes that reference each
    # per-suite report by relative filename, so serving needs all of them
    # materialized as real files next to each other. A private temporary
    # directory holds that snapshot for the life of the server and is
    # torn down the moment it stops; nothing is left on disk either way.
    from common.report import serve

    with tempfile.TemporaryDirectory(prefix="bench-show-index-") as working:
        working_dir = Path(working)
        destination = working_dir / "index.html"
        destination.write_text(page, encoding="utf-8")
        for suite, tab in zip(SHOW_SUITES, tabs):
            if tab.state != "none" and tab.report_filename:
                with closing(BenchDB(database, suite=suite)) as store:
                    store.export_report(working_dir / tab.report_filename)
        with closing(BenchDB(database, suite="")) as store:
            serve(destination, args.port)
    return status


if __name__ == "__main__":
    raise SystemExit(main())
