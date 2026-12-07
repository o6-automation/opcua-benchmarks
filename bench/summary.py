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

"""The Summary tab of the combined report: the server benchmark's headline charts.

It shows the same numbers as the publication charts of server_plots.py,
read with the same functions, as interactive charts: read requests per second
per server, and the largest subscription load each server handled. Runs
without these measurements get no Summary tab.
"""

from __future__ import annotations

from contextlib import closing
import json
from pathlib import Path
import sqlite3

import server_plots
from common import theme
from common.sdks import all_sdks
from common.workers import MULTICORE_SERVER_CORES

# The two sampling intervals of the server benchmark and how the page names them.
SUBSCRIPTION_CHARTS = ((10, "Values changing 100 times per second"), (100, "Values changing 10 times per second"))
# Multi-core variants by the SDK they serve differently (common/sdks.py).
VARIANT_OF = {sdk.name: sdk.variant_of for sdk in all_sdks() if sdk.variant_of}


def _named(sdk: str) -> dict:
    """The start of a server's row: its id, name and colour in the publication charts."""
    return {"sdk": sdk, "label": server_plots.SDK_LABELS[sdk], "color": server_plots.SDK_COLORS[sdk]}


def _placeholder(sdk: str, failed=()) -> dict:
    """A row for a server the run was set up to measure but has no result for."""
    return {**_named(sdk), "measured": False, "failed": sdk in failed}


def _throughput_data(results, versions, configured=(), failed=()) -> list[dict]:
    """One row per server: label, colours, version and both security policies' mean and spread.

    Servers in ``configured`` without a result follow as empty rows; ``failed``
    names those whose measurement failed.
    """
    rows: dict[str, dict] = {}
    for result in results:
        row = rows.setdefault(result.sdk, {**_named(result.sdk), "version": versions.get(result.sdk, "")})
        row[result.policy] = {"mean": result.middle, "sd": result.deviation, "n": len(result.rates)}
    if rows:
        rows.update({sdk: {**_placeholder(sdk, failed), "version": ""} for sdk in configured if sdk not in rows})
    return list(rows.values())


def _subscription_data(series, configured=(), failed=()) -> list[dict]:
    """Per sampling interval, the largest monitored-item count each server kept up with.

    Servers in ``configured`` without a result follow as empty rows.
    """
    charts = []
    for sampling_ms, title in SUBSCRIPTION_CHARTS:
        servers = series.get(sampling_ms) or {}
        rows = []
        for sdk, observations in servers.items():
            passing = [row.items for row in observations if row.passed]
            rows.append(
                {
                    **_named(sdk),
                    "items": max(passing, default=0),
                    # No failing load measured: the server handled the largest load tried.
                    "at_least": bool(observations) and all(row.passed for row in observations),
                }
            )
        if rows:
            rows.sort(key=lambda row: -row["items"])
            rows += [{**_placeholder(sdk, failed), "items": 0, "at_least": False} for sdk in configured if sdk not in servers]
            charts.append({"title": title, "rows": rows})
    return charts


def _configured_servers(connection, name: str) -> dict[str, list[str]]:
    """The servers each suite of run ``name`` was set up to measure, in order.

    Throughput counts the servers paired with the open62541 client. SDKs this
    checkout does not list are left out, as their results are.
    """
    settings = {}
    for suite, option in (("throughput", "pair"), ("subscription", "implementation")):
        row = connection.execute(
            "SELECT value FROM benchmark_config WHERE name = ? AND suite = ? AND option = ?", (name, suite, option)
        ).fetchone()
        values = json.loads(row[0]) if row else []
        if suite == "throughput":
            values = [pair.partition(":")[2] for pair in values if pair.startswith("open62541:")]
        settings[suite] = [sdk for sdk in values if sdk in server_plots.SDK_LABELS]
    return settings


def _failed_servers(connection, name: str) -> dict[str, set[str]]:
    """The servers with a recorded failed measurement in each suite of run ``name``.

    Throughput counts only failures with the open62541 client, as
    :func:`_configured_servers` does. Unreadable failure records are skipped.
    """
    failed: dict[str, set[str]] = {"throughput": set(), "subscription": set()}
    for suite, raw in connection.execute(
        "SELECT suite, config_key FROM failures WHERE name = ? AND suite IN ('throughput', 'subscription')", (name,)
    ):
        try:
            key = json.loads(raw) if raw else {}
        except ValueError:
            continue
        if not isinstance(key, dict):
            continue
        if suite == "throughput":
            client, _, server = str(key.get("pair", "")).partition(":")
            if client != "open62541":
                continue
        else:
            server = key.get("implementation")
        if isinstance(server, str) and server:
            failed[suite].add(server)
    return failed


def summary_data(database: Path, name: str, multicore: Path | None = None) -> dict | None:
    """The Summary tab's chart data for run ``name``, or None when the run has none.

    With ``multicore``, the database of a multi-core server benchmark, each SDK
    shows the faster of its single-core and multi-core results.
    """
    data = _run_data(database, name)
    if multicore is None:
        return data
    try:
        other = _run_data(multicore, _multicore_run(multicore))
    except (OSError, sqlite3.Error):
        other = None
    if data is None or other is None:
        return data or other
    charts = {chart["title"]: chart for chart in data["subscriptions"]}
    for chart in other["subscriptions"]:
        rows = charts[chart["title"]]["rows"] if chart["title"] in charts else []
        charts[chart["title"]] = {"title": chart["title"], "rows": _faster(rows, chart["rows"], _items)}
    order = [title for _, title in SUBSCRIPTION_CHARTS]
    return {
        "throughput": _faster(data["throughput"], other["throughput"], _unencrypted),
        "subscriptions": sorted(charts.values(), key=lambda chart: order.index(chart["title"])),
    }


def _multicore_run(database: Path) -> str:
    """The name of the multi-core server benchmark in ``database``."""
    with closing(sqlite3.connect(database.resolve().as_uri() + "?mode=ro", uri=True)) as connection:
        names = [row[0] for row in connection.execute("SELECT name FROM benchmarks ORDER BY rowid")]
    return names[0] if len(names) == 1 else "multicore-server"


def _unencrypted(row: dict) -> float:
    policy = row.get("None") or row.get("Basic256Sha256") or {}
    return policy.get("mean", 0)


def _items(row: dict) -> float:
    return row.get("items", 0)


def _faster(rows: list[dict], multicore_rows: list[dict], score) -> list[dict]:
    """One row per SDK, the faster of its single-core and multi-core result, fastest first.

    A multi-core variant of an SDK (``variant_of`` in common/sdks.py) counts as
    that SDK. A multi-core row that wins is marked ``multicore``.
    """
    best = {row["sdk"]: row for row in rows}
    for row in multicore_rows:
        sdk = VARIANT_OF.get(row["sdk"], row["sdk"])
        current = best.get(sdk)
        measured = row.get("measured", True)
        if current is None or (measured and (current.get("measured") is False or score(row) > score(current))):
            best[sdk] = {**row, **_named(sdk), "multicore": measured}
            if row["sdk"] != sdk:
                best[sdk]["variant"] = row["label"]
    measured = sorted((row for row in best.values() if row.get("measured", True)), key=score, reverse=True)
    return measured + [row for row in best.values() if not row.get("measured", True)]


def _run_data(database: Path, name: str) -> dict | None:
    """The Summary tab's chart data for one run, or None when the run has none."""
    try:
        with closing(sqlite3.connect(database.resolve().as_uri() + "?mode=ro", uri=True)) as connection:
            results, versions = server_plots.read_throughput_results(connection, name)
            # The server benchmark observes at the client; a run that observed
            # only at the server still gets its chart.
            series = server_plots.read_subscription_results(connection, name) or server_plots.read_subscription_results(
                connection, name, "server"
            )
            try:
                servers, failed = _configured_servers(connection, name), _failed_servers(connection, name)
            except sqlite3.Error:
                # An older database without settings or failure records: no empty rows.
                servers, failed = {"throughput": [], "subscription": []}, {"throughput": set(), "subscription": set()}
    except (OSError, ValueError, KeyError, sqlite3.Error):
        # Runs other than the server benchmark (mixed workloads, other tables)
        # have no headline numbers; their suite tabs still show everything.
        return None
    data = {
        "throughput": _throughput_data(results, versions, servers["throughput"], failed["throughput"]),
        "subscriptions": _subscription_data(series, servers["subscription"], failed["subscription"]),
    }
    return data if data["throughput"] or data["subscriptions"] else None


SUMMARY_CSS = """
.summary { display: grid; gap: 18px; }
.summary-card {
  background: var(--surface); border: 1px solid var(--border); border-radius: 10px;
  padding: 16px 18px 10px;
}
.summary-card h2 { font-size: 16px; font-weight: 600; margin: 0 0 2px; }
.summary-card .sub { margin: 0 0 6px; color: var(--secondary); font-size: 13px; }
.summary-pair { display: grid; gap: 18px; grid-template-columns: repeat(auto-fit, minmax(min(420px, 100%), 1fr)); }
.summary > *, .summary-pair > * { min-width: 0; }
.summary-key { display: flex; gap: 18px; font-size: 12.5px; color: var(--secondary); margin: 4px 0 0; }
.summary-key span::before {
  content: ""; display: inline-block; width: 14px; height: 10px; margin-right: 6px;
  vertical-align: -1px; border-radius: 2px; background: var(--secondary);
}
.summary-key .encrypted::before {
  background: repeating-linear-gradient(135deg, var(--secondary) 0 2px, transparent 2px 5px);
  border: 1px solid var(--secondary);
}
.summary-chart { width: 100%; }
"""

SUMMARY_JS = r"""
'use strict';
(function () {
  const data = JSON.parse(document.getElementById('summary-data').textContent);
  const number = (value) => Math.round(value).toLocaleString('en-US');
  // Rows the run was set up for but did not measure: no bar, a quiet note instead.
  const notMeasured = (rows) => rows.filter((row) => row.measured === false).map((row) => ({
    xref: 'paper', x: 0, xanchor: 'left', yref: 'y', y: row.label, xshift: 6,
    text: row.failed ? 'measurement failed' : 'not measured', showarrow: false,
    font: { color: benchTheme.color('muted'), size: 12 },
  }));
  // A result from the multi-core run: a quiet note right of the number.
  const note = (row) => (row.multicore
    ? ` <span style="color:${benchTheme.color('muted')}">· multicore</span>` : '');
  const coresHover = (row) => (row.multicore ? ' · multicore' + (row.variant ? ', ' + row.variant : '') : '');
  const anyMulticore = (rows) => rows.some((row) => row.multicore);
  const config = { displayModeBar: false, responsive: true };
  const layout = (rows, extra, wide) => Object.assign({
    height: 70 + rows * 46, margin: { l: 10, r: wide ? 150 : 70, t: 10, b: 40 },
    paper_bgcolor: 'rgba(0,0,0,0)', plot_bgcolor: 'rgba(0,0,0,0)',
    font: { family: 'system-ui, -apple-system, "Segoe UI", sans-serif', size: 13, color: benchTheme.color('primary') },
    showlegend: false, bargap: 0.28, bargroupgap: 0.06,
    yaxis: { automargin: true, autorange: 'reversed', ticks: '', ticksuffix: '  ' },
  }, extra);

  function drawThroughput() {
    const rows = data.throughput;
    const element = document.getElementById('summary-throughput');
    if (!element || !rows.length) return;
    const labels = rows.map((row) => row.label);
    const trace = (policy, name, pattern) => ({
      type: 'bar', orientation: 'h', name, y: labels,
      x: rows.map((row) => (row[policy] ? row[policy].mean : null)),
      text: rows.map((row) => (row.measured === false ? '' : row[policy] ? number(row[policy].mean) + note(row) : 'no result')),
      textposition: 'outside', cliponaxis: false,
      marker: {
        color: rows.map((row) => row.color),
        pattern: pattern ? { shape: '/', fgcolor: benchTheme.color('surface'), size: 7, solidity: 0.35 } : undefined,
      },
      customdata: rows.map((row) => [
        (row.version ? ' ' + row.version : '') + coresHover(row),
        row[policy] ? number(row[policy].sd) : '', row[policy] ? row[policy].n : 0,
      ]),
      hovertemplate: '%{y}%{customdata[0]}<br>' + name + ': %{x:,.0f} ± %{customdata[1]} requests/s'
        + '<br>average of %{customdata[2]} runs<extra></extra>',
    });
    const traces = [trace('None', 'Unencrypted', false), trace('Basic256Sha256', 'Encrypted', true)];
    Plotly.react(element, traces, layout(rows.length * 1.6, {
      barmode: 'group', annotations: notMeasured(rows),
      xaxis: { gridcolor: benchTheme.color('grid'), zeroline: false, tickformat: ',d' },
    }, anyMulticore(rows)), config);
  }

  function drawSubscriptions() {
    data.subscriptions.forEach((chart, index) => {
      const element = document.getElementById('summary-subscriptions-' + index);
      if (!element) return;
      const rows = chart.rows;
      const label = (row) => (row.measured === false ? '' : row.items ? (row.at_least ? '≥ ' : '') + number(row.items) : 'none');
      Plotly.react(element, [{
        type: 'bar', orientation: 'h', y: rows.map((row) => row.label),
        x: rows.map((row) => (row.measured === false ? null : Math.max(row.items, 1))),
        text: rows.map((row) => label(row) + (row.measured === false ? '' : note(row))), textposition: 'outside',
        cliponaxis: false, marker: { color: rows.map((row) => row.color) },
        customdata: rows.map((row) => [label(row) + coresHover(row)]),
        hovertemplate: '%{y}: %{customdata[0]} values<extra></extra>',
      }], layout(rows.length, {
        annotations: notMeasured(rows),
        xaxis: { type: 'log', dtick: 1, tickformat: ',d', gridcolor: benchTheme.color('grid'), zeroline: false },
      }, anyMulticore(rows)), config);
    });
  }

  function draw() { if (window.Plotly) { drawThroughput(); drawSubscriptions(); } }
  draw();
  matchMedia('(prefers-color-scheme: dark)').addEventListener('change', draw);
  document.addEventListener('bench-theme', draw);
})();
"""


def _escape(text: str) -> str:
    return str(text).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;")


def render_summary(data: dict) -> str:
    """The Summary tab's HTML: chart cards, their data and the drawing script."""
    cards = []
    rows = [*data["throughput"], *(row for chart in data["subscriptions"] for row in chart["rows"])]
    cores = (
        f" Each server's faster result of one and {MULTICORE_SERVER_CORES} server cores; marked: multicore."
        if any(row.get("multicore") for row in rows)
        else ""
    )
    if data["throughput"]:
        cards.append(
            '<section class="summary-card">\n'
            "  <h2>Read requests per second</h2>\n"
            f'  <p class="sub">Ten clients reading single values. Longer bars are faster.{cores}</p>\n'
            '  <p class="summary-key"><span>Unencrypted</span><span class="encrypted">Encrypted</span></p>\n'
            '  <div id="summary-throughput" class="summary-chart"></div>\n'
            f"  {theme.logo_html()}\n"
            "</section>"
        )
    if data["subscriptions"]:
        charts = "\n".join(
            '<section class="summary-card">\n'
            f"  <h2>{_escape(chart['title'])}</h2>\n"
            f'  <p class="sub">Most values a server watched with at most 1% of updates missed.{cores}</p>\n'
            f'  <div id="summary-subscriptions-{index}" class="summary-chart"></div>\n'
            "</section>"
            for index, chart in enumerate(data["subscriptions"])
        )
        cards.append(f'<div class="summary-pair">\n{charts}\n</div>')
    payload = json.dumps(data).replace("</", "<\\/")
    return (
        '<div class="summary">\n'
        + "\n".join(cards)
        + f'\n</div>\n<script type="application/json" id="summary-data">{payload}</script>\n'
        + f"<script>{SUMMARY_JS}</script>"
    )
