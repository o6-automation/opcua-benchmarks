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

"""Single-core and multi-core runs give the server dedicated physical cores."""

import pytest

from common import workers


def fake_topology(tmp_path, monkeypatch, twins):
    """A machine whose physical cores hold the given logical CPUs, all usable by this process."""
    for core in twins:
        for cpu in core:
            folder = tmp_path / f"cpu{cpu}/topology"
            folder.mkdir(parents=True)
            (folder / "thread_siblings_list").write_text(",".join(map(str, core)) + "\n")
    monkeypatch.setattr(workers.os, "sched_getaffinity", lambda pid: {cpu for core in twins for cpu in core}, raising=False)
    return tmp_path


# Six physical cores with two logical CPUs each, numbered the two common ways.
TWINS_APART = [(core, core + 6) for core in range(6)]  # cpu0 and cpu6 share a core
TWINS_ADJACENT = [(2 * core, 2 * core + 1) for core in range(6)]  # cpu0 and cpu1 share a core


@pytest.mark.parametrize(
    "twins, count, server, clients",
    [
        (TWINS_APART, 1, {0}, {1, 2, 3, 4, 5, 7, 8, 9, 10, 11}),
        (TWINS_APART, 4, {0, 1, 2, 3}, {4, 5, 10, 11}),
        (TWINS_ADJACENT, 1, {0}, set(range(2, 12))),
        (TWINS_ADJACENT, 4, {0, 2, 4, 6}, {8, 9, 10, 11}),
    ],
)
def test_server_gets_one_cpu_per_core_and_no_client_shares_its_cores(tmp_path, monkeypatch, twins, count, server, clients):
    sysfs = fake_topology(tmp_path, monkeypatch, twins)
    assert workers.reserve_server_cores(count, sysfs) == (server, clients)


def test_too_few_cores_is_an_error_not_a_shared_cpu(tmp_path, monkeypatch):
    sysfs = fake_topology(tmp_path, monkeypatch, TWINS_ADJACENT[:4])
    with pytest.raises(RuntimeError, match="needs at least 5 physical cores"):
        workers.reserve_server_cores(4, sysfs)


def test_cpu_allocation_names_the_number_of_server_cores():
    assert workers.dedicated_server_cores("split") is None
    assert workers.dedicated_server_cores("singlecore") == 1
    assert workers.dedicated_server_cores("multicore") == workers.MULTICORE_SERVER_CORES == 4


def _subscription_defaults():
    """The default subscription settings, as ``(uniform, varying)``."""
    from subscription.options import OPTIONS

    uniform = {name: option.default for name, option in OPTIONS.items() if option.kind == "uniform"}
    varying = {name: option.default for name, option in OPTIONS.items() if option.kind == "varying"}
    return uniform, varying


def subscription_cases(**uniform_changes):
    from subscription import strategy
    from subscription.options import cases

    uniform, varying = _subscription_defaults()
    return cases({**strategy.DEFAULTS, **uniform, **uniform_changes}, varying)


def test_only_multicore_subscription_cases_name_their_cpu_allocation():
    single = subscription_cases(cpu_allocation="singlecore")
    multi = subscription_cases(cpu_allocation="multicore")
    assert all("cpu_allocation" not in case for case in single)
    assert [dict(case, cpu_allocation="multicore") for case in single] == multi


def test_subscription_settings_saved_before_cpu_allocation_still_load():
    from subscription import strategy
    from subscription.options import cases

    uniform, varying = _subscription_defaults()
    del uniform["cpu_allocation"]
    assert cases({**strategy.DEFAULTS, **uniform}, varying) == subscription_cases()


def test_both_presets_share_the_workload_and_differ_in_servers_and_cpu_allocation():
    import server_bench

    single, multi = server_bench.benchmark_config("singlecore"), server_bench.benchmark_config("multicore")
    for suite, servers in (("throughput", "pair"), ("subscription", "implementation")):
        assert single[suite]["cpu_allocation"] == "singlecore"
        assert multi[suite]["cpu_allocation"] == "multicore"
        assert {**single[suite], "cpu_allocation": "multicore", servers: multi[suite][servers]} == multi[suite]
    assert server_bench.run_name("multicore") == "multicore-server"


def test_multicore_runs_measure_only_multithreaded_servers():
    import server_bench

    single = server_bench.preset_servers("singlecore", "throughput")
    multi = server_bench.preset_servers("multicore", "throughput")
    assert "open62541" in single and "open62541" not in multi
    assert {"ua-dotnet", "milo", "gopcua", "async-opcua", "node-opcua-fronts"} <= set(multi)
    # node-opcua fronts has no counter mode: throughput only.
    assert "node-opcua-fronts" not in server_bench.preset_servers("multicore", "subscription")
    flags = server_bench.build_flags([], "multicore")
    assert flags.index("--node") < flags.index("--node-opcua-fronts")
    config = server_bench.benchmark_config("multicore")
    assert config["throughput"]["pair"] == [f"open62541:{server}" for server in multi]
