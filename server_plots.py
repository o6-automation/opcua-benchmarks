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

"""The publication plots of the server benchmarks.

Reads a saved singlecore-server or multicore-server run and draws three PNGs
into <database name>.plots/ beside the database:

- throughput_publication.png: mean Read rate per SDK, unencrypted and
  encrypted, with ticks at ±1 sample standard deviation;
- subscriptions_10ms_publication.png and subscriptions_100ms_publication.png:
  missed samples against load, with each SDK's largest passing load on top.

Rates and progress are recomputed from the raw saved counts, so a plot never
shows numbers that disagree with the measurements. Plotting reads the database
read-only and never measures anything. server_bench.py calls plot() at the end
of a run and for --plot.
"""

from collections import defaultdict
from contextlib import closing
from dataclasses import dataclass
import json
from math import isclose, isfinite, log10
from pathlib import Path
import sqlite3
from statistics import mean, stdev
import sys

from common.sdks import all_sdks, labels
from common.workers import dedicated_server_cores

PLOT_DPI = 600
ROOT = Path(__file__).resolve().parent

INK, GRAY, BACKGROUND = "#111315", "#697078", "#F4F5F6"

# Plot names and colours of every SDK, from common/sdks.py.
SDK_LABELS = labels()
SDK_COLORS = {sdk.name: sdk.plot_color for sdk in all_sdks()}

SECURITY_POLICIES = ("None", "Basic256Sha256")


def server_cores_label(cpu_allocation):
    """'1 Server Core' or '4 Server Cores', for plot titles."""
    cores = dedicated_server_cores(cpu_allocation)
    return f"{cores} Server Core{'s' if cores > 1 else ''}"


@dataclass(frozen=True)
class ThroughputResult:
    sdk: str
    policy: str
    rates: tuple[float, ...]

    @property
    def middle(self) -> float:
        return mean(self.rates)

    @property
    def deviation(self) -> float:
        return stdev(self.rates) if len(self.rates) > 1 else 0


@dataclass(frozen=True)
class SubscriptionObservation:
    items: int
    worst_progress: float
    mean_progress: float
    passed: bool


def read_throughput_results(connection, name: str) -> tuple[list[ThroughputResult], dict[str, str]]:
    """Recompute rates from the named run's raw service-call counts and times."""
    grouped = {}
    conditions = set()
    for raw_key, raw_value in connection.execute(
        "SELECT config_key, value FROM results WHERE name = ? AND suite = 'throughput'", (name,)
    ):
        key, value = json.loads(raw_key), json.loads(raw_value)
        client, _, sdk = key.get("pair", "").partition(":")
        if (
            client != "open62541"
            or sdk not in SDK_LABELS
            or (key.get("operation"), key.get("payload"), key.get("mode")) != ("read", "scalar", "async")
            or key.get("security") not in SECURITY_POLICIES
        ):
            continue
        rates = []
        for run in value.get("runs", []):
            calls, elapsed = run["operations"], run["elapsed_ns"]
            if not all(isfinite(v) and v > 0 for v in (calls, elapsed)):
                raise ValueError(f"Invalid throughput count or elapsed time for {sdk}.")
            rates.append(calls * 1e9 / elapsed)
        if not rates:
            continue
        identity = sdk, key["security"]
        if identity in grouped:
            raise ValueError(f"Multiple throughput configurations for {sdk}/{key['security']}.")
        conditions.add(json.dumps({k: v for k, v in key.items() if k not in ("pair", "security")}, sort_keys=True))
        grouped[identity] = rates
    if len(conditions) > 1:
        raise ValueError("Throughput results have mixed workload settings; cannot compare them in one plot.")
    sdks = {sdk for sdk, policy in grouped}
    order = sorted(sdks, key=lambda sdk: (-mean(grouped.get((sdk, "None"), [0])), sdk))
    results = [
        ThroughputResult(sdk, policy, tuple(grouped[sdk, policy]))
        for sdk in order
        for policy in SECURITY_POLICIES
        if (sdk, policy) in grouped
    ]
    row = connection.execute("SELECT value FROM metadata WHERE name = ? AND suite = 'throughput'", (name,)).fetchone()
    metadata = json.loads(row[0]) if row else {}
    versions = {
        "o6-python": metadata.get("o6_version"),
        "asyncua": metadata.get("asyncua_version"),
        "open62541": metadata.get("open62541_version"),
        "ua-dotnet": metadata.get("ua_dotnet", {}).get("source_version"),
        "node-opcua": metadata.get("node_opcua", {})
        .get("runtime_info", {})
        .get("packages", {})
        .get("node_modules/node-opcua", {})
        .get("version"),
    }
    if metadata.get("open62541", {}).get("source_commit"):
        versions["open62541"] = metadata["open62541"]["source_commit"][:12]
    for sdk in (entry.name for entry in all_sdks() if not entry.builtin):
        recorded = metadata.get(f"sdk_{sdk.replace('-', '_')}", {})
        identity = recorded.get("sdk", "")
        # A worker reports its version at runtime, or its build records "<name> <version>".
        versions[sdk] = recorded.get("runtime_info", {}).get("sdk") or (
            identity.rsplit(" ", 1)[-1] if isinstance(identity, str) else ""
        )
    # Both Node variants use the same pinned installation recorded by this run.
    versions["node-opcua-fronts"] = versions["node-opcua"]
    # Missing runtime versions stay unknown; today's installed SDKs may differ.
    return results, {sdk: str(version) for sdk, version in versions.items() if version}


def read_subscription_results(
    connection, name: str, measurement: str = "client"
) -> dict[int, dict[str, list[SubscriptionObservation]]]:
    """Recompute worst-item and mean progress from the saved counter deltas of one observer."""
    grouped = defaultdict(lambda: defaultdict(list))
    seen = set()
    conditions = defaultdict(set)
    for raw_key, raw_value in connection.execute(
        "SELECT config_key, value FROM results WHERE name = ? AND suite = 'subscription'", (name,)
    ):
        key = json.loads(raw_key)
        sampling_ms, sdk = key.get("sampling_ms"), key.get("implementation")
        if (
            key.get("measurement") != measurement
            or key.get("publishing_ms") != 1000
            or sampling_ms not in (10, 100)
            or sdk not in SDK_LABELS
        ):
            continue
        items = key["items"]
        identity = sampling_ms, sdk, items
        if identity in seen:
            raise ValueError(f"Duplicate subscription observation: {identity}.")
        seen.add(identity)
        observation = json.loads(raw_value)["observation"]
        summary = observation["summary"]
        counts = observation["recording"]["counts"]
        expected = summary["expected_per_item"]
        if (
            items <= 0
            or len(counts) != items
            or not isfinite(expected)
            or expected <= 0
            or any(not isfinite(value) or value < 0 for value in counts)
        ):
            raise ValueError(f"Invalid subscription counters for {identity}.")
        worst, mean = min(counts) / expected, sum(counts) / len(counts) / expected
        if not (
            isclose(worst, summary["progress_fraction_min"], abs_tol=1e-12)
            and isclose(mean, summary["progress_fraction_mean"], abs_tol=1e-12)
        ):
            raise ValueError(f"Subscription counters disagree with the summary for {identity}.")
        conditions[sampling_ms].add((summary["warmup_ms"], summary["measured_duration_ms"], observation["setup"]["queue_size"]))
        grouped[sampling_ms][sdk].append(SubscriptionObservation(items, 100 * worst, 100 * mean, worst >= 0.99))
    if any(len(values) > 1 for values in conditions.values()):
        raise ValueError("Subscription results have mixed measurement windows or queue sizes.")
    return {
        sampling_ms: {sdk: sorted(series[sdk], key=lambda row: row.items) for sdk in SDK_COLORS if sdk in series}
        for sampling_ms, series in grouped.items()
    }


def configure_plot_style():
    from matplotlib import font_manager, pyplot as plt
    from matplotlib.colors import to_rgba

    # DejaVu Sans ships with Matplotlib, so plots need no external font assets.
    font_family = "DejaVu Sans"
    title_font = font_manager.FontProperties(family=font_family, weight="bold", size=17)
    plt.rcParams.update(
        {
            "font.family": font_family,
            "font.size": 12,
            "axes.labelsize": 12,
            "axes.edgecolor": to_rgba(GRAY, 0.28),
            "axes.linewidth": 0.6,
            "text.color": INK,
            "axes.labelcolor": INK,
            "xtick.color": INK,
            "ytick.color": INK,
            "pdf.fonttype": 42,
            "ps.fonttype": 42,
            "svg.fonttype": "none",
            "figure.facecolor": BACKGROUND,
            "axes.facecolor": BACKGROUND,
            "savefig.facecolor": BACKGROUND,
        }
    )
    return title_font


def add_plot_watermark(fig):
    from matplotlib import pyplot as plt

    # Beside this file, so a checkout that moves ROOT (results) keeps the logo.
    logo_path = Path(__file__).resolve().parent / "docs" / "images" / "o6-logo.png"
    if logo_path.is_file():
        logo = plt.imread(logo_path)
        width = 0.05
        height = width * fig.get_figwidth() / fig.get_figheight() * logo.shape[0] / logo.shape[1]
        axes = fig.add_axes([0.96 - width, 0.04, width, height])
        axes.imshow(logo, alpha=1.0, interpolation="lanczos")
        axes.set_axis_off()


def draw_throughput(results: list[ThroughputResult], versions: dict[str, str], cores_label=None):
    """Plot the mean and ±1 sample standard deviation across repetitions."""
    from matplotlib import patheffects
    from matplotlib import pyplot as plt
    from matplotlib.colors import to_rgba
    from matplotlib.offsetbox import AnchoredOffsetbox, HPacker, TextArea, VPacker
    from matplotlib.patches import Patch
    from matplotlib.ticker import AutoMinorLocator, FuncFormatter, MaxNLocator

    title_font = configure_plot_style()
    sdks = list(dict.fromkeys(r.sdk for r in results))
    height = 4.1 + 0.6 * len(sdks)
    fig, ax = plt.subplots(figsize=(8.4, height))
    fig.subplots_adjust(left=0.31, right=0.96, bottom=2.7 / height, top=1 - 1.65 / height)
    fig.suptitle(
        f"OPC UA Server Throughput\n(Single Scalar Reads{f' · {cores_label}' if cores_label else ''})",
        fontproperties=title_font,
        y=1 - 0.25 / height,
        linespacing=1.25,
    )
    limits = []
    for result in results:
        encrypted = result.policy == "Basic256Sha256"
        position = sdks.index(result.sdk) + (0.17 if encrypted else -0.17)
        ax.barh(
            position,
            result.middle,
            height=0.29,
            color=SDK_COLORS[result.sdk],
            edgecolor=BACKGROUND,
            linewidth=0,
            hatch="////" if encrypted else None,
            zorder=3,
        )
        lower, upper = result.middle - result.deviation, result.middle + result.deviation
        limits.append((lower, upper))
        if len(result.rates) > 1:
            bars = ax.errorbar(
                result.middle,
                position,
                xerr=result.deviation,
                fmt="none",
                ecolor=INK,
                elinewidth=0.9,
                capsize=3,
                capthick=0.9,
                zorder=4,
            )
            # Keep ticks visible on dark and hatched bars.
            for artist in (*bars[1], *bars[2]):
                artist.set_path_effects([patheffects.Stroke(linewidth=2.1, foreground=BACKGROUND), patheffects.Normal()])
        ax.annotate(
            f"{result.middle:,.0f}",
            (upper, position),
            xytext=(5, 0),
            textcoords="offset points",
            ha="left",
            va="center",
            fontsize=11,
            color=INK,
            zorder=4,
        )
    measured = {(result.sdk, result.policy) for result in results}
    for index, sdk in enumerate(sdks):
        for policy, offset in (("None", -0.17), ("Basic256Sha256", 0.17)):
            if (sdk, policy) not in measured:
                ax.annotate(
                    "No result",
                    (0, index + offset),
                    xytext=(5, 0),
                    textcoords="offset points",
                    ha="left",
                    va="center",
                    fontsize=10,
                    color=GRAY,
                )
    fig.text(
        0.5,
        1 - 1.45 / height,
        "Bars and labels: mean · Ticks: ±1 sample standard deviation",
        ha="center",
        va="center",
        fontsize=10,
        color=GRAY,
    )
    fig.legend(
        handles=[
            Patch(facecolor=GRAY, label="Unencrypted"),
            Patch(
                facecolor=GRAY,
                edgecolor=BACKGROUND,
                linewidth=0,
                hatch="////",
                label="Encrypted",
            ),
        ],
        loc="upper center",
        bbox_to_anchor=(0.5, 1 - 1.0 / height),
        ncol=2,
        frameon=False,
        fontsize=11,
        handlelength=2.4,
        columnspacing=2.5,
    )
    ax.set_yticks(range(len(sdks)), [SDK_LABELS[sdk] for sdk in sdks])
    ax.set_ylim(len(sdks) - 0.5, -0.5)
    ax.set_xlim(min(0, min(lower for lower, _ in limits)), max(upper for _, upper in limits) * 1.18)
    ax.xaxis.set_major_locator(MaxNLocator(nbins=5, steps=[1, 2, 2.5, 5, 10]))
    ax.xaxis.set_minor_locator(AutoMinorLocator(10))
    ax.xaxis.set_major_formatter(FuncFormatter(lambda value, _: f"{value:,.0f}"))
    ax.set_xlabel("Requests/second", labelpad=10)
    ax.set_axisbelow(True)
    ax.grid(axis="x", which="major", color=GRAY, alpha=0.18, linewidth=0.6)
    ax.grid(axis="x", which="minor", color=GRAY, alpha=0.09, linewidth=0.45)
    ax.tick_params(axis="y", length=0, pad=10)
    ax.tick_params(axis="x", length=3, pad=5)
    ax.tick_params(axis="x", which="minor", length=2, color=to_rgba(GRAY, 0.28))
    for spine in ("top", "right", "left"):
        ax.spines[spine].set_visible(False)
    # Keep versions below the chart so they cannot cover bars, including when
    # plotting a partial run or all nine SDKs.
    legend_font = title_font.copy()
    legend_font.set_size(10.5)
    label_props = {"size": 10.5, "color": INK}
    columns = []
    rows_per_column = max(4, (len(sdks) + 1) // 2)
    for start in range(0, len(sdks), rows_per_column):
        column = sdks[start : start + rows_per_column]
        names = VPacker(
            children=[TextArea(SDK_LABELS[sdk].split(" (")[0], textprops=label_props) for sdk in column],
            align="left",
            pad=0,
            sep=6,
        )
        numbers = VPacker(
            children=[TextArea(versions.get(sdk, "Not recorded"), textprops=label_props) for sdk in column],
            align="left",
            pad=0,
            sep=6,
        )
        columns.append(HPacker(children=[names, numbers], align="top", pad=0, sep=18))
    table = HPacker(children=columns, align="top", pad=0, sep=35)
    content = VPacker(
        children=[
            TextArea("Library versions", textprops={"fontproperties": legend_font}),
            table,
        ],
        align="left",
        pad=0,
        sep=9,
    )
    version_box = AnchoredOffsetbox(
        loc="lower center",
        child=content,
        frameon=True,
        bbox_to_anchor=(0.5, 0.025),
        bbox_transform=fig.transFigure,
        pad=0.7,
        borderpad=0,
    )
    version_box.patch.set_facecolor(BACKGROUND)
    version_box.patch.set_edgecolor(to_rgba(GRAY, 0.28))
    version_box.patch.set_linewidth(0.6)
    fig.add_artist(version_box)
    add_plot_watermark(fig)
    return fig


def subscription_marker_indices(rows, width_points, height_points, sample_rate=100, axis_end=1000000, axis_start=1):
    """Thin only dense markers, never the curve or its underlying observations."""
    if not rows:
        return []
    # Project into the logarithmic axis before judging visible marker spacing.
    points = [
        (
            log10(r.items * sample_rate / axis_start) / log10(axis_end / axis_start) * width_points,
            (100 - r.worst_progress) / 83 * height_points,
        )
        for r in rows
    ]
    keep = {0, len(rows) - 1}
    previous = 0
    for index in range(1, len(rows) - 1):
        if points[index][0] - points[previous][0] >= 7:
            keep.add(index)
            previous = index
    last_passing = max((i for i, r in enumerate(rows) if r.passed), default=None)
    if last_passing is not None:
        keep.add(last_passing)
    # Distances are in typographic points at this figure's actual layout.
    # Douglas-Peucker selection preserves visible bends between retained markers.

    def select(first, last):
        if last - first < 2:
            return
        x0, y0 = points[first]
        dx, dy = points[last][0] - x0, points[last][1] - y0
        norm = (dx * dx + dy * dy) ** 0.5
        distances = [(abs(dy * (points[i][0] - x0) - dx * (points[i][1] - y0)) / norm, i) for i in range(first + 1, last)]
        distance, index = max(distances)
        if distance > 2.0:
            keep.add(index)
            select(first, index)
            select(index, last)

    anchors = sorted(keep)
    for first, last in zip(anchors, anchors[1:]):
        select(first, last)
    return sorted(keep)


def draw_subscriptions(series, sampling_ms=10, cores_label=None):
    from matplotlib import pyplot as plt
    from matplotlib.colors import to_rgba
    from matplotlib.lines import Line2D
    from matplotlib.patches import ConnectionPatch
    from matplotlib.ticker import FuncFormatter, LogLocator, MultipleLocator, NullFormatter

    title_font = configure_plot_style()
    sample_rate = 1000 / sampling_ms
    smallest_load = min(row.items * sample_rate for rows in series.values() for row in rows)
    largest_load = max(row.items * sample_rate for rows in series.values() for row in rows)
    axis_start, axis_end = smallest_load / 1.25, largest_load * 1.15
    extra_height = max(0, len(series) - 5) * 0.25
    fig = plt.figure(figsize=(8.4, 8.1 + extra_height))
    grid = fig.add_gridspec(
        2, 1, height_ratios=[1.6 + extra_height, 3.3], hspace=0.25, left=0.29, right=0.935, bottom=0.20, top=0.73
    )
    ax = fig.add_subplot(grid[1])
    guides = fig.add_subplot(grid[0], sharex=ax)
    title = fig.suptitle(
        f"OPC UA Monitoring Samples\n({sample_rate:g}Hz/Variable{f' · {cores_label}' if cores_label else ''})",
        fontproperties=title_font,
        y=0.96,
        linespacing=1.25,
    )
    handles = []
    for sdk, rows in series.items():
        x, color = [r.items * sample_rate for r in rows], SDK_COLORS[sdk]
        y = [100 - r.worst_progress for r in rows]
        last_passing = max((i for i, r in enumerate(rows) if r.passed), default=None)
        if last_passing is not None:
            ax.plot(x[: last_passing + 1], y[: last_passing + 1], color=color, lw=2.1, zorder=3)
            ax.plot(x[last_passing:], y[last_passing:], color=color, lw=2.1, ls=":", zorder=3)
        else:
            ax.plot(x, y, color=color, lw=2.1, ls=":", zorder=3)
        position = ax.get_position()
        marked = subscription_marker_indices(
            rows,
            position.width * fig.get_figwidth() * 72,
            position.height * fig.get_figheight() * 72,
            sample_rate,
            axis_end,
            axis_start,
        )
        ax.plot(
            [x[i] for i in marked],
            [y[i] for i in marked],
            color=color,
            marker="|",
            markersize=7,
            linestyle="none",
            markeredgewidth=1.3,
            zorder=5,
        )
        handles.append(Line2D([], [], color=color, lw=2, label=SDK_LABELS[sdk], linestyle="-"))
    ax.axhline(1, color="#FF0000", linestyle=":", linewidth=1.3, zorder=2)
    handles.append(Line2D([], [], color="#FF0000", lw=1.3, linestyle=":", label="1% missed threshold"))
    ax.set_xscale("log")
    ax.set_xlim(axis_start, axis_end)
    ax.xaxis.set_major_locator(LogLocator(base=10))
    ax.xaxis.set_minor_locator(LogLocator(base=10, subs=range(2, 10)))
    ax.xaxis.set_minor_formatter(NullFormatter())
    ax.set_ylim(80, -3)  # Burndown: 0% missed at the top, 80% at the bottom.
    ax.yaxis.set_major_locator(MultipleLocator(10))
    ax.yaxis.set_minor_locator(MultipleLocator(5))
    ax.yaxis.set_major_formatter(FuncFormatter(lambda value, _: f"{value:.0f}%"))
    ax.tick_params(axis="x", labelsize=10.5, pad=5)
    ax.set_xlabel("Samples/second", labelpad=9)
    ax.set_ylabel("Percent Missed Samples", labelpad=10)
    ax.set_axisbelow(True)
    ax.grid(which="major", color=GRAY, alpha=0.18, linewidth=0.6)
    ax.grid(which="minor", color=GRAY, alpha=0.09, linewidth=0.45)
    ax.tick_params(which="major", length=3, pad=5)
    ax.tick_params(which="minor", length=2, color=to_rgba(GRAY, 0.28))
    for spine in ("top", "right"):
        ax.spines[spine].set_visible(False)
    legend = fig.legend(
        handles=handles,
        loc="upper center",
        bbox_to_anchor=(0.5, 0.89),
        ncol=3,
        fontsize=10.5,
        framealpha=1,
        columnspacing=1.2,
        borderpad=0.6,
        labelspacing=0.4,
        facecolor=BACKGROUND,
    )
    legend.get_frame().set_edgecolor(to_rgba(GRAY, 0.28))
    legend.get_frame().set_linewidth(0.6)
    guides.set_title(
        "Largest tested load with ≤1% missed",
        loc="left",
        fontsize=11,
        pad=12,
        bbox={"facecolor": BACKGROUND, "edgecolor": "none", "pad": 2},
    )
    capacities = [(sdk, max((r.items * sample_rate for r in rows if r.passed), default=0)) for sdk, rows in series.items()]
    capacities.sort(key=lambda item: item[1], reverse=True)
    for index, (sdk, limit) in enumerate(capacities):
        color = SDK_COLORS[sdk]
        if limit > 0:
            guides.hlines(index, axis_start, limit, color=color, linewidth=1.8)
            guides.plot(limit, index, marker="|", color=color, markersize=8)
            guides.annotate(
                f"{limit:,.0f}", (limit, index), xytext=(5, 0), textcoords="offset points", fontsize=10.5, va="center"
            )
            # Same x-coordinate on both shared axes: link the 1% missed reference
            # at the last passing load to its capacity endpoint above.
            arrow = ConnectionPatch(
                xyA=(limit, 1),
                coordsA="data",
                axesA=ax,
                xyB=(limit, index),
                coordsB="data",
                axesB=guides,
                arrowstyle="-|>",
                mutation_scale=7,
                linewidth=0.65,
                color=color,
                alpha=0.55,
                shrinkA=2,
                shrinkB=1,
                clip_on=False,
                zorder=1.5,
            )
            guides.add_artist(arrow)
        else:
            guides.text(
                0.005,
                index,
                "No passing load",
                fontsize=10.5,
                transform=guides.get_yaxis_transform(),
                va="center",
                color=color,
            )
    guides.set_yticks(range(len(capacities)), [SDK_LABELS[sdk] for sdk, _ in capacities])
    guides.set_ylim(len(capacities) - 0.5, -0.5)
    guides.tick_params(axis="y", length=0, labelsize=10.5, pad=8)
    guides.tick_params(axis="x", which="both", labelbottom=False)
    guides.set_axisbelow(True)
    guides.grid(axis="x", which="major", color=GRAY, alpha=0.18, linewidth=0.6)
    guides.grid(axis="x", which="minor", color=GRAY, alpha=0.09, linewidth=0.45)
    for spine in ("top", "right", "left"):
        guides.spines[spine].set_visible(False)
    fig.text(
        guides.get_position().x0,
        0.04,
        "Solid: through last passing sample\nDotted: beyond passing load",
        fontsize=10.5,
        color=INK,
        linespacing=1.4,
        va="bottom",
    )
    add_plot_watermark(fig)
    # Balance the title over the full artwork, including the left-side labels.
    fig.canvas.draw()
    bounds = fig.get_tightbbox(fig.canvas.get_renderer())
    title.set_x((bounds.x0 + bounds.x1) / (2 * fig.get_figwidth()))
    return fig


def plot(database, name, cpu_allocation):
    """Draw the throughput and subscription plots from a saved run into <database name>.plots/."""
    # Open read-only before importing optional plotting dependencies. A typo must
    # never create an empty database or restart a benchmark.
    if not database.is_file():
        raise ValueError(f"Database not found: {database}")
    with closing(sqlite3.connect(database.resolve().as_uri() + "?mode=ro", uri=True)) as connection:
        if not connection.execute("SELECT 1 FROM benchmarks WHERE name = ?", (name,)).fetchone():
            raise ValueError(f"No {name!r} run found in {database}.")
        try:
            import matplotlib

            matplotlib.use("Agg")
            import matplotlib.pyplot as plt
        except ModuleNotFoundError as error:
            raise RuntimeError("Plotting requires matplotlib; install requirements.txt first.") from error
        connection.execute("BEGIN")
        reads, versions = read_throughput_results(connection, name)
        series = read_subscription_results(connection, name)

    if not reads and not series:
        raise ValueError("No matching throughput or subscription measurements found.")
    cores_label = server_cores_label(cpu_allocation)
    output_dir = database.with_suffix(".plots")
    output_dir.mkdir(parents=True, exist_ok=True)

    def save(figure, name, **settings):
        output = output_dir / name
        try:
            figure.savefig(output, dpi=PLOT_DPI, **settings)
        finally:
            plt.close(figure)
        print(f"Saved {output}", flush=True)

    if reads:
        save(draw_throughput(reads, versions, cores_label), "throughput_publication.png")
    else:
        print("No throughput measurements; skipping throughput plot.", file=sys.stderr)
    for sampling_ms in (10, 100):
        if sampling_ms not in series:
            print(f"No {sampling_ms} ms subscription measurements; skipping plot.", file=sys.stderr)
            continue
        save(
            draw_subscriptions(series[sampling_ms], sampling_ms=sampling_ms, cores_label=cores_label),
            f"subscriptions_{sampling_ms}ms_publication.png",
            bbox_inches="tight",
            pad_inches=0.22,
        )
    return 0
