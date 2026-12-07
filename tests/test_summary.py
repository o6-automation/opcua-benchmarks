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

"""The Summary tab shows the server benchmark's headline numbers."""

import json

from bench.summary import _faster, _items, _subscription_data, _throughput_data, _unencrypted, render_summary, summary_data
from server_plots import SDK_COLORS, SubscriptionObservation, ThroughputResult


def test_throughput_rows_carry_both_policies_in_publication_colours():
    results = [
        ThroughputResult("open62541", "None", (100.0, 110.0)),
        ThroughputResult("open62541", "Basic256Sha256", (50.0,)),
    ]
    (row,) = _throughput_data(results, {"open62541": "1.5.6"})
    assert row["label"] == "open62541 (C)"
    assert row["color"] == SDK_COLORS["open62541"]
    assert row["version"] == "1.5.6"
    assert row["None"] == {"mean": 105.0, "sd": row["None"]["sd"], "n": 2}
    assert row["Basic256Sha256"]["n"] == 1


def test_subscription_capacity_is_the_largest_passing_load():
    series = {
        10: {
            "open62541": [
                SubscriptionObservation(64, 100, 100, True),
                SubscriptionObservation(128, 100, 100, True),
                SubscriptionObservation(256, 50, 80, False),
            ],
            "asyncua": [SubscriptionObservation(64, 100, 100, True)],
        }
    }
    (chart,) = _subscription_data(series)
    assert chart["title"] == "Values changing 100 times per second"
    open62541, asyncua = chart["rows"]
    assert (open62541["items"], open62541["at_least"]) == (128, False)
    # Every load tried passed: the server handled at least that many.
    assert (asyncua["items"], asyncua["at_least"]) == (64, True)


def test_rendered_summary_embeds_its_data_safely():
    data = {"throughput": [{"label": "</script>", "color": "#000", "version": ""}], "subscriptions": []}
    page = render_summary(data)
    assert 'id="summary-throughput"' in page
    assert "</script><" not in page.split('id="summary-data">', 1)[1].split("</script>", 1)[0]
    embedded = page.split('id="summary-data">', 1)[1].split("</script>", 1)[0]
    assert json.loads(embedded.replace("<\\/", "</")) == data


def test_runs_without_headline_numbers_get_no_summary(tmp_path):
    assert summary_data(tmp_path / "missing.db", "singlecore-server") is None


def test_configured_servers_without_results_get_empty_rows():
    results = [ThroughputResult("open62541", "None", (100.0,))]
    rows = _throughput_data(results, {}, configured=["open62541", "asyncua", "node-opcua"], failed={"node-opcua"})
    assert [row["label"] for row in rows] == ["open62541 (C)", "asyncua (Python)", "node-opcua (TypeScript)"]
    assert "measured" not in rows[0]
    assert rows[1]["measured"] is False and rows[1]["failed"] is False
    assert rows[2]["failed"] is True
    series = {10: {"open62541": [SubscriptionObservation(64, 100, 100, True)]}}
    (chart,) = _subscription_data(series, configured=["open62541", "milo"])
    assert [row["label"] for row in chart["rows"]] == ["open62541 (C)", "Eclipse Milo (Java)"]
    assert chart["rows"][1]["measured"] is False


def test_no_empty_rows_without_any_result():
    assert _throughput_data([], {}, configured=["open62541"]) == []
    assert _subscription_data({}, configured=["open62541"]) == []


def test_each_sdk_shows_its_faster_run_and_marks_multicore():
    single = _throughput_data(
        [
            ThroughputResult("open62541", "None", (300.0,)),
            ThroughputResult("node-opcua", "None", (100.0,)),
            ThroughputResult("milo", "None", (90.0,)),
        ],
        {},
    )
    multi = _throughput_data(
        [ThroughputResult("node-opcua-fronts", "None", (250.0,)), ThroughputResult("milo", "None", (80.0,))], {}
    )
    rows = _faster(single, multi, _unencrypted)
    assert [row["sdk"] for row in rows] == ["open62541", "node-opcua", "milo"]
    # The front-thread variant wins and is shown as node-opcua, marked multi-core.
    node = rows[1]
    assert node["label"] == "node-opcua (TypeScript)" and node["multicore"] is True
    assert node["variant"] == "node-opcua fronts (TypeScript)" and node["None"]["mean"] == 250.0
    # Milo was faster on one core: that result stays, unmarked.
    assert rows[2]["None"]["mean"] == 90.0 and "multicore" not in rows[2]


def test_a_multicore_result_replaces_an_empty_single_core_row():
    single = _throughput_data([ThroughputResult("open62541", "None", (300.0,))], {}, configured=["open62541", "gopcua"])
    multi = _throughput_data([ThroughputResult("gopcua", "None", (50.0,))], {})
    rows = _faster(single, multi, _unencrypted)
    assert [(row["sdk"], row.get("multicore")) for row in rows] == [("open62541", None), ("gopcua", True)]


def test_subscription_charts_merge_by_largest_load():
    single = _subscription_data({10: {"milo": [SubscriptionObservation(64, 100, 100, True)]}})
    multi = _subscription_data({10: {"milo": [SubscriptionObservation(256, 100, 100, True)]}})
    (row,) = _faster(single[0]["rows"], multi[0]["rows"], _items)
    assert (row["items"], row["multicore"]) == (256, True)


def test_the_note_explains_multicore_only_when_shown():
    plain = render_summary({"throughput": [{"sdk": "milo", "label": "x", "color": "#000"}], "subscriptions": []})
    marked = render_summary(
        {"throughput": [{"sdk": "milo", "label": "x", "color": "#000", "multicore": True}], "subscriptions": []}
    )
    assert "marked: multicore" not in plain and "marked: multicore" in marked
