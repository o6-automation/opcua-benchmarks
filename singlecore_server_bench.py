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

"""Single-core server benchmark: every OPC UA server SDK gets one CPU core.

    python singlecore_server_bench.py              # build, measure, report and plot
    python singlecore_server_bench.py --dry-run    # show what would run
    python singlecore_server_bench.py --continue   # resume the latest run
    python singlecore_server_bench.py --plot       # redraw the plots

What is measured and all options: see server_bench.py.
"""

from server_bench import main

if __name__ == "__main__":
    raise SystemExit(main(cpu_allocation="singlecore"))
