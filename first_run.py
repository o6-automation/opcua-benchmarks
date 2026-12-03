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

"""First run: check the setup with one short measurement and open its report.

    python first_run.py

Builds the native workers, measures open62541 reading from open62541 (one
client, scalar Reads, unencrypted and encrypted, three samples each), and
serves the report on http://127.0.0.1:8765 until Ctrl-C.

The results go to results/first-run.db; each start replaces the previous first
run in that file. To configure and run the suites by hand, see README_DEV.md.
"""

import argparse
import sqlite3
import sys

from server_bench import RESULTS, configure, run_module

NAME = "first-run"
DATABASE = RESULTS / f"{NAME}.db"
SAMPLES = 3
CONFIG = {
    "throughput": {
        "pair": ["open62541:open62541"],
        "operation": ["read"],
        "payload": ["scalar"],
        "security": ["None", "Basic256Sha256"],
        "mode": ["async"],
        "clients": [1],
    },
}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--port", type=int, default=8765, help="port to serve the report on (0 picks a free one)")
    args = parser.parse_args(argv)
    try:
        DATABASE.parent.mkdir(parents=True, exist_ok=True)
        configure(DATABASE, NAME, CONFIG)
        print(f"Database: {DATABASE}", flush=True)
        if run_module("bench.build", check=False):
            print(
                "Build failed; the error is shown above. For more detail run: python -m bench.build --verbose",
                file=sys.stderr,
            )
            return 1
        status = run_module("bench.throughput", "sample", SAMPLES, DATABASE, "--name", NAME, "--amend", check=False)
        if status:
            print("The measurement failed; the report shows what went wrong.", file=sys.stderr)
        return run_module("bench.show", DATABASE, "--name", NAME, "--port", args.port, check=False) or status
    except (OSError, ValueError, RuntimeError, sqlite3.Error) as error:
        print(error, file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
