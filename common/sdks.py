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

"""Every OPC UA server SDK the benchmarks know, in one list.

To add your SDK:

1. Put its server program in ``common/<name>/`` (see docs/adding-an-sdk.md).
2. Add one ``Sdk(...)`` entry to ``SDKS`` below.
3. Build it with ``python -m bench.build --<name>``.
4. Run ``python singlecore_server_bench.py`` or ``python multicore_server_bench.py``.

Build flags, the servers every suite accepts, report colours and the two
server benchmarks are all read from this list. A checkout that keeps its
SDKs elsewhere adds entries with ``common.extensions.register_sdk(Sdk(...))``.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from common import extensions

ROOT = Path(__file__).resolve().parents[1]
ALL_SUITES = ("throughput", "server_limits", "server_capacity", "subscription")


@dataclass(frozen=True)
class Sdk:
    # The name used on the command line and in saved results, e.g. "async-opcua".
    name: str
    # How reports and plots name it, e.g. "async-opcua (Rust)".
    label: str
    # Colour in the published plots, and in the HTML reports (light and dark theme).
    plot_color: str
    report_colors: tuple[str, str]
    # Folder with the server program; built output goes to <source>/build.
    # None for the five built-in SDKs, which the runners start themselves.
    source: Path | None = None
    # The bench.build flag that builds it; "" when every build includes it.
    build_flag: str | None = None
    # A custom build step "module:function", called as function(verbose=, force=)
    # and returning True on success. Empty: bench/build_sdks.py builds it, which
    # it can only for the SDKs in its BUILDERS; a new SDK names its own step.
    build: str = ""
    # A custom "module:function" returning the hash that ties a build to its inputs.
    fingerprint: str = ""
    # The suites that may measure it.
    suites: tuple[str, ...] = ALL_SUITES
    # Measured by singlecore_server_bench.py.
    in_presets: bool = True
    # The server runs on several threads, so more cores can make it faster:
    # multicore_server_bench.py measures it.
    multithreaded: bool = False
    # The name of the SDK this one serves differently, e.g. with other threads.
    # The Summary tab shows the faster of the two in that SDK's row.
    variant_of: str = ""
    # The server answers --runtime-info with its runtime and SDK versions.
    runtime_info: bool = False
    # JVM and Go reserve far more address space than they use: they get a heap
    # limit instead of an address-space limit.
    managed_heap: bool = False

    @property
    def builtin(self) -> bool:
        """Built into the runners (these SDKs also have clients), rather than a server program."""
        return self.source is None

    @property
    def flag(self) -> str:
        return f"--{self.name}" if self.build_flag is None else self.build_flag

    @property
    def output(self) -> Path:
        if self.source is None:
            raise ValueError(f"{self.name} is built into the runners and has no separate build folder")
        return self.source / "build"


SDKS: list[Sdk] = [
    # The five built-in SDKs: servers and clients, started by the runners themselves.
    Sdk("open62541", "open62541 (C)", "#697078", ("#2a78d6", "#3987e5"), build_flag=""),
    Sdk("o6-python", "o6\\Python (Python)", "#007F8F", ("#eb6834", "#d95926"), build_flag=""),
    Sdk("asyncua", "asyncua (Python)", "#257153", ("#1baf7a", "#199e70"), build_flag=""),
    Sdk("node-opcua", "node-opcua (TypeScript)", "#A86100", ("#007f86", "#44bbbb"), build_flag="--node"),
    Sdk(
        "ua-dotnet",
        "OPC Foundation .NET (C#)",
        "#B6404C",
        ("#663399", "#bb88ee"),
        build_flag="--dotnet",
        multithreaded=True,
    ),
    # Server programs under common/<name>/, measured with the clients above.
    Sdk(
        "milo",
        "Eclipse Milo (Java)",
        "#7555A3",
        ("#e87ba4", "#d55181"),
        ROOT / "common/milo",
        multithreaded=True,
        managed_heap=True,
        runtime_info=True,
    ),
    Sdk(
        "gopcua",
        "gopcua (Go)",
        "#2878B5",
        ("#4a3aa7", "#9085e9"),
        ROOT / "common/gopcua",
        multithreaded=True,
        managed_heap=True,
        runtime_info=True,
    ),
    Sdk("s2opc", "S2OPC (C)", "#A65383", ("#eda100", "#c98500"), ROOT / "common/s2opc", multithreaded=True),
    Sdk(
        "async-opcua",
        "async-opcua (Rust)",
        "#BD661A",
        ("#b45309", "#fbbf24"),
        ROOT / "common/async-opcua",
        multithreaded=True,
        runtime_info=True,
    ),
    # The stock node-opcua package served by front threads, one per server CPU but one
    # (common/node-fronts/server.mjs). It runs on the --node installation and has no
    # counter mode, so it takes no part in the subscription suite.
    Sdk(
        "node-opcua-fronts",
        "node-opcua fronts (TypeScript)",
        "#008300",
        ("#008300", "#5fb85f"),
        ROOT / "common/node-fronts",
        suites=("throughput", "server_limits", "server_capacity"),
        in_presets=False,
        multithreaded=True,
        variant_of="node-opcua",
        managed_heap=True,
    ),
]


def all_sdks() -> list[Sdk]:
    """The list above plus the SDKs a checkout registered, in that order."""
    return SDKS + list(extensions.registered_sdks())


def labels() -> dict[str, str]:
    """How reports and plots name each SDK."""
    return {sdk.name: sdk.label for sdk in all_sdks()}
