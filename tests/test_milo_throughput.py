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
#    Copyright 2026 (c) Kevin Herron

"""Milo throughput client wiring, pair validation, and JVM memory-limit handling."""

import io
import json
from pathlib import Path
from unittest.mock import Mock

import pytest

from common import sdk_workers
from throughput import options, run


@pytest.mark.parametrize(
    "pair",
    [
        "milo:milo",
        "milo:open62541",
        "open62541:milo",
        "milo:o6-python",
        "milo:asyncua",
        "milo:ua-dotnet",
        "milo:node-opcua",
        "milo:s2opc",
        "milo:gopcua",
        "milo:node-opcua-fronts",
        "milo:async-opcua",
    ],
)
def test_milo_pairs_are_accepted_in_throughput_options(pair):
    assert options.OPTIONS["pair"].coerce(json.dumps([pair])) == [pair]


@pytest.mark.parametrize("pair", ["s2opc:milo", "gopcua:milo", "async-opcua:milo", "o6-python:asyncua"])
def test_server_only_clients_and_excluded_pairs_remain_rejected(pair):
    with pytest.raises(ValueError):
        options.OPTIONS["pair"].coerce(json.dumps([pair]))


def test_milo_client_command_and_heap_sizing():
    unbounded = sdk_workers.client_command("milo")
    assert Path(unbounded[0]) == sdk_workers.JAVA
    assert unbounded[-1] == "o6.benchmark.BenchmarkClient"
    assert not any(arg.startswith("-Xmx") for arg in unbounded)
    assert sdk_workers.is_managed_heap_command(unbounded)

    bounded = sdk_workers.client_command("milo", memory_bytes=4 * 1024**3)
    assert any(arg.startswith("-Xmx") for arg in bounded)
    assert bounded[-1] == "o6.benchmark.BenchmarkClient"

    with pytest.raises(ValueError, match="does not provide a client worker"):
        sdk_workers.client_command("s2opc")


def test_throughput_client_command_routes_milo():
    secure = ["--security", "Basic256Sha256", "--certificate", "c", "--private-key", "k", "--trust-certificate", "t"]
    command = run.client_command("milo", Path("unused"), secure, memory_bytes=2 * 1024**3)
    assert Path(command[0]) == sdk_workers.JAVA
    assert "o6.benchmark.BenchmarkClient" in command
    assert command[-len(secure) :] == secure


def test_run_sample_skips_rlimit_as_for_milo_client(monkeypatch):
    limits_seen = []

    def fake_child_limits(memory_bytes, oom_score_adj):
        limits_seen.append((memory_bytes, oom_score_adj))
        return None

    process = Mock(stdin=io.StringIO(), stdout=io.StringIO(), returncode=0)
    process.poll.return_value = 0
    process.communicate.return_value = (json.dumps(dict(start_ns=100, end_ns=300, operations=10)), None)
    monkeypatch.setattr(run, "child_limits", fake_child_limits)
    monkeypatch.setattr(run.subprocess, "Popen", Mock(return_value=process))
    monkeypatch.setattr(run, "read_until", lambda *_: [])

    milo_cmd = sdk_workers.client_command("milo", memory_bytes=2 * 1024**3)
    run.run_sample(milo_cmd, "async", "read", 1, 10, 1, 16, run.Payload(1, 1, ()), memory_bytes=2 * 1024**3)
    assert limits_seen == [(0, run.CLIENT_OOM_SCORE_ADJ)]


def test_milo_toolchain_pin_matches_pom():
    pom = (sdk_workers.ROOT / "common/milo/pom.xml").read_text()
    assert "<milo.version>1.2.0-RC4</milo.version>" in pom
    assert "<artifactId>milo-sdk-client</artifactId>" in pom
    assert sdk_workers.PINS["milo"]["sdk"].endswith("1.2.0-RC4")


def test_self_signed_certificate_sets_key_cert_sign(tmp_path):
    from cryptography import x509

    from common.certificates import create_certificate

    key_path = tmp_path / "client-key.der"
    cert_path = tmp_path / "client-cert.der"
    create_certificate("urn:o6:benchmark:client", "o6 benchmark client", key_path, cert_path)
    cert = x509.load_der_x509_certificate(cert_path.read_bytes())
    usage = cert.extensions.get_extension_for_class(x509.KeyUsage).value
    assert usage.key_cert_sign is True

