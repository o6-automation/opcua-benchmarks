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
#    Copyright 2026 (c) Sterfive (Author: Etienne Rossignon)

"""Starting and checking the server programs from the SDK list in common/sdks.py.

Each one is a single server program under ``common/<sdk>/`` that exposes the
address space of ``common/servers/open62541_server.c`` and takes the same
flags (``--port``, ``--security``, the certificate triple, ``--array-sizes``).
They are measured against the suites' existing clients; none of them is a
client implementation. Toolchains are pinned in ``common/sdk_toolchains.json``
and installed under ``deps/`` by ``python -m bench.build`` with ``--milo``,
``--s2opc`` or ``--gopcua``.
node-opcua-fronts has no toolchain of its own: it runs ``common/node-fronts/``
on the stock node-opcua worker's pinned Node.js and package (``--node``).
"""

from __future__ import annotations

import hashlib
import importlib
import json
import os
import subprocess
import tempfile
from pathlib import Path

from common.sdks import Sdk, all_sdks

ROOT = Path(__file__).resolve().parents[1]
PINS = json.loads((ROOT / "common/sdk_toolchains.json").read_text())

JAVA = ROOT / "deps/jdk/bin/java"
GO = ROOT / "deps/go/bin/go"
S2OPC_PREFIX = ROOT / "deps/s2opc"
STATE = ROOT / "deps/sdk-state"


# The server programs from the SDK list in common/sdks.py (not the built-in SDKs).
SDKS: dict[str, Sdk] = {sdk.name: sdk for sdk in all_sdks() if not sdk.builtin}
NAMES: tuple[str, ...] = tuple(SDKS)
LABELS: dict[str, str] = {name: sdk.label for name, sdk in SDKS.items()}
# Report colours, light and dark.
COLORS: dict[str, tuple[str, str]] = {name: sdk.report_colors for name, sdk in SDKS.items()}


def names(suite: str) -> tuple[str, ...]:
    """The server programs a suite may measure."""
    return tuple(name for name, sdk in SDKS.items() if suite in sdk.suites)


def call(target: str, *args, **kwargs):
    """Call a "module:function" named in an SDK entry; the module is imported only now."""
    module_name, _, function = target.partition(":")
    return getattr(importlib.import_module(module_name), function)(*args, **kwargs)


def _memory_share(memory_bytes: int) -> int:
    from common.oom import WORKER_ADDRESS_SPACE_RESERVE_MB

    return max(0, memory_bytes - WORKER_ADDRESS_SPACE_RESERVE_MB * 1024**2)


def environment(name: str, memory_bytes: int = 0, base: dict[str, str] | None = None) -> dict[str, str]:
    """Remove ambient runtime tuning and point each toolchain at its pinned state."""
    if name == "node-opcua-fronts":
        from common import node_workers

        env = node_workers.environment(base)
        # The stock worker's security module wants a runner-owned PKI root; not every suite sets one.
        env.setdefault("O6_BENCHMARK_PKI_ROOT", tempfile.mkdtemp(prefix="o6-node-fronts-pki-"))
        return env
    env = (os.environ if base is None else base).copy()
    for key in list(env):
        if key.startswith(("JAVA_", "_JAVA_", "JDK_", "GO")) or key in {"CLASSPATH", "MAVEN_OPTS"}:
            del env[key]
    if name == "gopcua" and memory_bytes:
        # A soft limit: the collector works harder near it rather than failing.
        env["GOMEMLIMIT"] = str(_memory_share(memory_bytes) * 3 // 4)
    return env


def command(name: str, memory_bytes: int = 0) -> list[str]:
    """The server command line, before the per-run flags."""
    sdk = SDKS[name]
    if name == "milo":
        heap = [f"-Xmx{max(256, _memory_share(memory_bytes) * 3 // 4 // 1024**2)}m"] if memory_bytes else []
        return [
            str(JAVA),
            *heap,
            "-Dorg.slf4j.simpleLogger.defaultLogLevel=warn",
            "-cp",
            f"{sdk.output / 'server.jar'}{os.pathsep}{sdk.output / 'lib'}/*",
            "o6.benchmark.BenchmarkServer",
        ]
    if name == "node-opcua-fronts":
        from common import node_workers

        heap = [f"--max-old-space-size={max(256, _memory_share(memory_bytes) // 2 // 1024**2)}"] if memory_bytes else []
        return [str(node_workers.NODE), *heap, str(sdk.source / "server.mjs")]
    if name == "s2opc":
        return [str(sdk.output / "server"), "--nodeset", str(sdk.output / "base_nodeset.xml")]
    return [str(sdk.output / "server")]


def address_space_limit(name: str, memory_bytes: int) -> int:
    """The RLIMIT_AS to apply to a server, 0 where the runtime gets a heap limit instead."""
    return 0 if SDKS[name].managed_heap else memory_bytes


def counter_command(name: str) -> list[str]:
    """Subscription worker, before port, item count, sampling and observer."""
    if name == "milo":
        return command(name)[:-1] + ["o6.benchmark.CounterServer"]
    if name == "s2opc":
        output = SDKS[name].output
        return [str(output / "counter"), str(output / "base_nodeset.xml")]
    return command(name) + ["--counter"]


def file_hash(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def input_fingerprint(name: str) -> str:
    """Bind a build to its sources, the build steps and the toolchain pins."""
    sdk = SDKS[name]
    if sdk.fingerprint:
        return call(sdk.fingerprint)
    # An SDK without toolchain pins in common/sdk_toolchains.json is bound to its sources alone.
    digest = hashlib.sha256(json.dumps(PINS.get(name, {}), sort_keys=True).encode())
    files = [Path(__file__), ROOT / "common/sdks.py", ROOT / "bench/build_sdks.py", ROOT / "common/contract.h"]
    if name == "node-opcua-fronts":
        # it runs on the stock worker's helper modules and locked package
        files += list((ROOT / "common/node").glob("*.mjs")) + [ROOT / "common/node/package-lock.json"]
    files += [
        path
        for path in sdk.source.rglob("*")
        if path.is_file() and not {"build", "target", "__pycache__"}.intersection(path.relative_to(sdk.source).parts)
    ]
    for path in sorted(files):
        digest.update(str(path.relative_to(ROOT)).encode())
        digest.update(path.read_bytes())
    return digest.hexdigest()


def artifacts(name: str) -> dict[str, str]:
    output = SDKS[name].output
    return {
        str(path.relative_to(output)): file_hash(path)
        for path in sorted(output.rglob("*"))
        if path.is_file() and path.name != "provenance.json"
    }


def preflight(name: str, profile: str) -> dict:
    """Reject absent, stale, or changed artifacts before starting a matrix."""
    sdk = SDKS[name]
    try:
        manifest = json.loads((sdk.output / "provenance.json").read_text())
        if manifest["inputs"] != input_fingerprint(name):
            raise ValueError("sources, build steps or toolchain pins changed")
        if manifest["artifacts"] != artifacts(name):
            raise ValueError("built artifacts changed")
        executable = Path(command(name)[0])
        if not executable.is_file():
            raise ValueError(f"missing {executable}")
        return {**manifest, "profile": profile}
    except (OSError, ValueError, KeyError) as error:
        raise RuntimeError(f"{sdk.label} server unavailable or stale: {error}. Run python3 -m bench.build --{name}.") from error


def uses(config_key: dict, name: str) -> bool:
    return config_key.get("implementation") == name or name in config_key.get("pair", "").split(":")


def prepare_metadata(store, names: set[str], profile: str, amend: bool) -> None:
    """Require equal provenance before appending to existing samples, as for Node and .NET."""
    for name in NAMES:
        key = f"sdk_{name.replace('-', '_')}"
        rows = [row for row in store.results.values() if row.get("runs") and uses(row.get("config_key", {}), name)]
        if name not in names:
            if rows and key in store.stored_metadata:
                store.metadata[key] = store.stored_metadata[key]
            continue
        current = preflight(name, profile)
        if rows and amend and store.stored_metadata.get(key) != current:
            raise RuntimeError(f"Existing {SDKS[name].label} samples have incompatible provenance; use a new named run.")
        store.metadata[key] = current


def runtime_info(name: str) -> dict:
    """Ask the built server for its runtime and SDK identity where supported."""
    if not SDKS[name].runtime_info:
        return {}
    output = subprocess.run(
        command(name) + ["--runtime-info"], env=environment(name), capture_output=True, text=True, timeout=60, check=True
    )
    return json.loads(output.stdout)
