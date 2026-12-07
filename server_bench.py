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

"""Server benchmark: compare OPC UA server SDKs on one or on four CPU cores.

Start it through one of the two scripts. Each one does everything in a single
command: build the workers, measure, save the HTML reports and draw the plots.

    python singlecore_server_bench.py    # every server gets one CPU core
    python multicore_server_bench.py     # the multithreaded servers get four CPU cores

What is measured, for every SDK of the run (see preset() below):

- Reads: ten native open62541 clients keep 100 scalar Read requests in flight
  each, without encryption and with Basic256Sha256. This loads the server to
  its limit and shows what encryption costs.
- Subscriptions: a linear sweep of monitored items with 10 ms and 100 ms
  sampling and 1,000 ms publishing. Client-side progress shows how many
  monitored items each server keeps up with.

CPU layout: the server gets one logical CPU on each of its physical cores (one
core, or MULTICORE_SERVER_CORES from common/workers.py). The other logical
CPUs of those cores stay idle, and the clients get the remaining physical
cores. Single-threaded servers do not get faster with more cores, so the
multi-core run measures only the SDKs marked multithreaded in common/sdks.py.
Needs Linux and at least one more physical core than the server gets.

Options (the same for both scripts):

    --dry-run    show the database, CPU layout and SDKs, then stop
    --with NAME  also measure an optional server, when OPTIONAL_SERVERS defines one
    --continue   resume the latest saved run instead of starting over
    --plot       only redraw the plots from saved results
    DATABASE     another database file (default: results/bench-<run>-<date>.db)

A normal run clears earlier results of the same run in its database. Plots are
PNG files in <database name>.plots/ beside the database; server_plots.py draws
them. Edit the settings below to change what is measured.
"""

import argparse
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime
import json
import os
from pathlib import Path
import shlex
import sqlite3
import subprocess
import sys

from common.bench_db import BenchDB
from common.sdks import all_sdks
from common.workers import dedicated_server_cores, physical_cores, reserve_server_cores
import server_plots

# The --help text; the module docstring is for developers.
DESCRIPTION = """\
Compare OPC UA server SDKs: build them, measure reads and subscriptions, save
the report and draw the charts.

A normal start replaces earlier results of the same benchmark in its database;
--continue keeps them. Charts go to the folder <database name>.plots/ next to
the database."""

# --- Settings ----------------------------------------------------------------

# Throughput repetitions per SDK and security policy.
SAMPLES = 7
ROOT = Path(__file__).resolve().parent
RESULTS = ROOT / "results"


@dataclass(frozen=True)
class OptionalServer:
    """A server that is measured only when a run asks for it with --with NAME."""

    # The bench.build flag that builds it.
    build_flag: str
    # Why it stays out of the subscription sweep; empty when it takes part.
    no_subscriptions_reason: str = ""
    # Start a new server process for every throughput sample instead of reusing one.
    fresh_server_per_sample: bool = False


# Optional servers by name. The public harness has none; a checkout that adds
# servers registers them here.
OPTIONAL_SERVERS: dict[str, OptionalServer] = {}


# The server SDKs come from the list in common/sdks.py: a single-core run measures
# every SDK with in_presets=True, a multi-core run every SDK with multithreaded=True.
# Each one is measured with the same open62541 client.
def preset(cpu_allocation):
    """The SDKs a run measures: every SDK with in_presets on one core; on several, only the multithreaded ones."""
    if cpu_allocation == "singlecore":
        return [sdk for sdk in all_sdks() if sdk.in_presets]
    return [sdk for sdk in all_sdks() if sdk.multithreaded]


def preset_servers(cpu_allocation, suite):
    """The names of the run's SDKs that ``suite`` can measure."""
    return [sdk.name for sdk in preset(cpu_allocation) if suite in sdk.suites]


def preset_build_flags(cpu_allocation):
    """The bench.build flags for the run's SDKs; a variant also needs its SDK's build."""
    sdks = {sdk.name: sdk for sdk in all_sdks()}
    flags = []
    for sdk in preset(cpu_allocation):
        if sdk.variant_of:
            flags.append(sdks[sdk.variant_of].flag)
        flags.append(sdk.flag)
    return list(dict.fromkeys(flag for flag in flags if flag))


def run_name(cpu_allocation):
    """The saved run's name, also used in the database file name: singlecore-server or multicore-server."""
    return f"{cpu_allocation}-server"


def benchmark_config(cpu_allocation, optional=()):
    """Suite settings for one run. Single-core and multi-core runs differ in cpu_allocation and servers.

    ``optional`` names servers from OPTIONAL_SERVERS to measure as well.
    """
    subscription_servers = [server for server in optional if not OPTIONAL_SERVERS[server].no_subscriptions_reason]
    return {
        "throughput": {
            "pair": [f"open62541:{server}" for server in [*preset_servers(cpu_allocation, "throughput"), *optional]],
            "operation": ["read"],
            "payload": ["scalar"],
            "security": ["None", "Basic256Sha256"],
            "mode": ["async"],
            "clients": [10],
            "cpu_allocation": cpu_allocation,
            "max_outstanding": 100,  # per client
            "samples": SAMPLES,
            "iterations": 100000,
            "warmup": 10000,
        },
        "subscription": {
            "implementation": [*preset_servers(cpu_allocation, "subscription"), *subscription_servers],
            "measurement": ["client"],
            "search": "linear",
            "sampling_ms": [10, 100],
            "publishing_ms": [1000],
            "items_max": 262144,
            "cpu_allocation": cpu_allocation,
        },
    }


# --- Running -----------------------------------------------------------------


def run_module(module, *arguments, check=True):
    """Run ``python -m <module> <arguments>`` from the repository root."""
    command = [sys.executable, "-m", module, *map(str, arguments)]
    return subprocess.run(command, cwd=ROOT, check=check).returncode


def configure(database, name, config):
    """Write the suite settings and start the named run afresh."""
    from common.suites import SUITE_OPTIONS  # loads every suite's options; only needed here

    with closing(BenchDB(database, "")) as store, store.transaction():
        for suite, settings in config.items():
            for option_name, option in SUITE_OPTIONS[suite].items():
                value = settings.get(option_name, option.default)
                if value is not None:
                    store.set_config(suite, option_name, json.dumps(value))
        if name in store.benchmark_names():
            store.restart_benchmark(name)
        else:
            store.create_benchmark(name)


def saved_run(database, name, cpu_allocation):
    """Check that the database holds this run with this CPU allocation.

    Returns the run's throughput sample count and the optional servers it measures.
    """
    with closing(BenchDB(database, "throughput", name=name)) as store:
        if name not in store.benchmark_names():
            raise ValueError("No configured run found; start again without --continue.")
        uniform, varying = store.get_config("throughput")
    saved = uniform.get("cpu_allocation")
    if saved != cpu_allocation:
        raise ValueError(
            f"The saved run uses cpu_allocation {saved!r}, but this script measures {cpu_allocation!r}; "
            "start a fresh run in a new database."
        )
    measured = {pair.split(":", 1)[1] for pair in varying.get("pair", [])}
    optional = [server for server in OPTIONAL_SERVERS if server in measured]
    return uniform.get("samples") or SAMPLES, optional


def saved_throughput_settings(database, name):
    """The run's saved throughput settings, as ``(uniform, varying)``."""
    with closing(BenchDB(database, "throughput", name=name)) as store:
        return store.get_config("throughput")


def save_throughput_setting(database, name, option, value):
    """Change one saved throughput setting of the run."""
    with closing(BenchDB(database, "throughput", name=name)) as store:
        store.set_config("throughput", option, json.dumps(value))


def throughput_complete(database, name, samples):
    # The throughput CLI can return success with missing samples or failed cases.
    with closing(BenchDB(database, "throughput", name=name)) as store:
        rows = list(store.results.values())
        return (
            bool(rows)
            and not store.failures
            and not store.stored_metadata.get("partial", True)
            and all(len(row.get("runs", [])) == samples for row in rows)
        )


def measure(database, name, samples, optional=()):
    """Measure throughput, then subscriptions, and store the HTML reports."""
    # A million encrypted reads can outlive the generic collection limit.
    previous = os.environ.get("BENCH_SAMPLE_TIMEOUT")
    os.environ.setdefault("BENCH_SAMPLE_TIMEOUT", "600")
    try:
        return _measure(database, name, samples, optional)
    finally:
        if previous is None:
            os.environ.pop("BENCH_SAMPLE_TIMEOUT", None)


def _measure(database, name, samples, optional):
    try:
        status = measure_throughput(database, name, samples, optional)
        if status != 130:
            status = measure_subscriptions(database, name, optional) or status
    except KeyboardInterrupt:
        status = 130
    if status == 130:
        print("Interrupted; completed measurements are saved.", file=sys.stderr)
    if not throughput_complete(database, name, samples):
        print("Throughput incomplete: inspect failures and sample counts in the report.", file=sys.stderr)
        status = status or 1
    report_status = run_module("bench.show", database, "--name", name, "--build-only", check=False)
    command = shlex.join([sys.executable, "-m", "bench.show", str(database), "--name", name])
    print(f"\nView the reports:\n  cd {shlex.quote(str(ROOT))} && {command}", flush=True)
    return status or report_status


def sample(suite, database, name, count, *options):
    """Run ``bench.<suite> sample`` for the run. Returns 0 on success, 1 on failures, 130 when interrupted."""
    code = run_module(f"bench.{suite}", "sample", count, database, "--name", name, "--amend", *options, check=False)
    if code in (130, -2):
        return 130
    return 1 if code else 0


def measure_throughput(database, name, samples, optional):
    """Measure all throughput samples.

    Servers that need a fresh process for every sample are measured last, one
    sample per call. The other servers are complete by then, so those calls
    skip them, and they keep one server process for all their samples.
    """
    fresh = [f"open62541:{server}" for server in optional if OPTIONAL_SERVERS[server].fresh_server_per_sample]
    if not fresh:
        return sample("throughput", database, name, samples)
    pairs = saved_throughput_settings(database, name)[1]["pair"]
    # First every other server, with the fresh-server pairs left out for now.
    save_throughput_setting(database, name, "pair", [pair for pair in pairs if pair not in fresh])
    try:
        status = sample("throughput", database, name, samples)
    finally:
        save_throughput_setting(database, name, "pair", pairs)
    if status == 130:
        return status
    try:
        for count in range(1, samples + 1):
            # --skip-failed: a configuration that failed once is not tried again in every call.
            code = sample("throughput", database, name, count, *(["--skip-failed"] if count > 1 else []))
            if code == 130:
                return code
            status = status or code
    finally:
        # Each call saves its own count as the target; keep the run's real target.
        save_throughput_setting(database, name, "samples", samples)
    return status


def measure_subscriptions(database, name, optional):
    """Run the subscription sweep, after saying which optional servers it leaves out."""
    for server in optional:
        reason = OPTIONAL_SERVERS[server].no_subscriptions_reason
        if reason:
            print(f"{server} is left out of the subscription sweep: {reason}", flush=True)
    return sample("subscription", database, name, 1)


def default_database(name, args):
    """Pick the database: the one given, the latest saved one (--continue), or today's."""
    if args.database is not None:
        database = args.database.expanduser()
        # A bare file name that does not exist here means a file in results/.
        if database.parent == Path(".") and not database.exists():
            database = RESULTS / database
        return database
    if args.resume:
        latest = max(RESULTS.glob(f"bench-{name}-*.db"), key=lambda path: path.stat().st_mtime_ns, default=None)
        if latest is None:
            raise ValueError(f"No saved {name} benchmark found to continue.")
        return latest
    return RESULTS / f"bench-{name}-{datetime.now():%Y-%m-%d}.db"


def build_flags(optional, cpu_allocation="singlecore"):
    """The bench.build flags for the run's SDKs plus the chosen optional servers."""
    return [*preset_build_flags(cpu_allocation), *(OPTIONAL_SERVERS[server].build_flag for server in optional)]


def dry_run(database, cpu_allocation, optional):
    """Show what a run would do, without building or measuring anything."""
    print(f"Database:      {database}")
    print(f"Run name:      {run_name(cpu_allocation)}")
    print(f"Server SDKs:   {', '.join([*preset_servers(cpu_allocation, 'throughput'), *optional])}")
    for server in preset_servers(cpu_allocation, "throughput"):
        if server not in preset_servers(cpu_allocation, "subscription"):
            print(f"               {server}: throughput only, it has no counter mode")
    for server in optional:
        reason = OPTIONAL_SERVERS[server].no_subscriptions_reason
        if reason:
            print(f"               {server}: throughput only, {reason}")
    unused = [server for server in OPTIONAL_SERVERS if server not in optional]
    if unused:
        print(f"Optional:      {', '.join(unused)} (add with --with NAME)")
    print(f"Build flags:   {' '.join(build_flags(optional, cpu_allocation))}")
    server, clients = cpu_layout(cpu_allocation)
    print(f"Server CPUs:   {sorted(server)}")
    print(f"Client CPUs:   {sorted(clients)}")
    return 0


def cpu_layout(cpu_allocation):
    """The server and client CPUs; fails before anything is built when the machine has too few cores."""
    needed = dedicated_server_cores(cpu_allocation) + 1
    available = len(physical_cores())
    if available < needed:
        message = f"This benchmark needs at least {needed} CPU cores; this computer has {available}."
        if cpu_allocation != "singlecore" and available >= dedicated_server_cores("singlecore") + 1:
            message += " Use singlecore_server_bench.py instead."
        raise RuntimeError(message)
    return reserve_server_cores(needed - 1)


def build(optional, cpu_allocation="singlecore"):
    """Build the workers of every measured SDK; a failure names the command that shows the details."""
    flags = build_flags(optional, cpu_allocation)
    try:
        run_module("bench.build", *flags)
    except subprocess.CalledProcessError:
        command = shlex.join(["python", "-m", "bench.build", "--verbose", *flags])
        raise RuntimeError(f"Build failed; the error is shown above. For more detail run: {command}") from None


def plot_after_run(database, name, cpu_allocation):
    """Draw the plots at the end of a run; a plotting problem must not hide the measurements."""
    try:
        server_plots.plot(database, name, cpu_allocation)
    except (OSError, ValueError, KeyError, TypeError, RuntimeError, sqlite3.Error) as error:
        print(f"Plots skipped: {error!r}. Redraw them with --plot.", file=sys.stderr)


def main(argv=None, cpu_allocation="singlecore"):
    """Run, resume or plot one benchmark; the two scripts pass their CPU allocation."""
    name = run_name(cpu_allocation)
    parser = argparse.ArgumentParser(description=DESCRIPTION, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument(
        "database",
        nargs="?",
        type=Path,
        metavar="DATABASE",
        help=f"database path (default: results/bench-{name}-<today>.db, or the latest one with --continue)",
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--continue", dest="resume", action="store_true", help="resume saved results instead of starting over")
    mode.add_argument("--plot", action="store_true", help="only redraw the plots from saved results")
    mode.add_argument("--dry-run", action="store_true", help="show the database, CPU layout and SDKs, then stop")
    if OPTIONAL_SERVERS:
        parser.add_argument(
            "--with",
            dest="optional",
            action="append",
            choices=list(OPTIONAL_SERVERS),
            metavar="NAME",
            help=f"also measure an optional server: {', '.join(OPTIONAL_SERVERS)} (repeat for several)",
        )
    parser.set_defaults(optional=[])
    args = parser.parse_args(argv)
    chosen = list(dict.fromkeys(args.optional))
    try:
        database = default_database(name, args)
        if args.plot:
            return server_plots.plot(database, name, cpu_allocation)
        if args.dry_run:
            return dry_run(database, cpu_allocation, chosen)
        cpu_layout(cpu_allocation)  # before a normal start clears saved results
        if args.resume:
            if chosen:
                raise ValueError("--continue measures the servers saved with the run; leave out --with.")
            if not database.is_file():
                raise ValueError(f"Database not found: {database}")
        else:
            database.parent.mkdir(parents=True, exist_ok=True)
            configure(database, name, benchmark_config(cpu_allocation, chosen))
        samples, optional = saved_run(database, name, cpu_allocation)
        print(f"Database: {database}", flush=True)
        build(optional, cpu_allocation)
        status = measure(database, name, samples, optional)
        if status != 130:  # Ctrl-C: stop right away.
            plot_after_run(database, name, cpu_allocation)
        return status
    except (OSError, ValueError, RuntimeError, sqlite3.Error, subprocess.CalledProcessError) as error:
        print(error, file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    raise SystemExit("Start python singlecore_server_bench.py or python multicore_server_bench.py instead.")
