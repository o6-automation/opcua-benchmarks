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

"""Render the combined report index and its suite tabs."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable

from bench.summary import SUMMARY_CSS
from common import theme
from common.report import ResultClass
from common.extensions import suites

# Use the same registration order as configuration, seeding, and scheduling.
SHOW_SUITES: tuple[str, ...] = tuple(suite.name for suite in suites())
SUITE_TITLES: dict[str, str] = {suite.name: suite.display_title for suite in suites()}
SUITE_DESCRIPTIONS: dict[str, str] = {suite.name: suite.description for suite in suites()}

# What the per-tab button says next to the suite's title. Suites without
# results share the "Not measured" tab instead of getting a tab of their own.
_BADGE_LABELS: dict[ResultClass, str] = {
    "complete": "",
    "partial": "incomplete",
    "none": "",
}


@dataclass
class SuiteTab:
    """Inputs the renderer needs to build one tab.

    A renderer does not classify — that is :func:`common.report.classify_results`'s
    job. It does not invoke the per-suite ``show.py`` — that is the CLI's
    job. So every field the renderer needs is on this dataclass,
    pre-classified and pre-resolved.

    ``report_filename`` is the file name of the stored suite report, served
    next to ``index.html``; the tab embeds it. ``reason`` says why a tab has
    no report, and ``recovery_cli`` is the command that measures the suite.
    """

    suite: str
    state: ResultClass
    report_filename: str | None = None
    reason: str = ""
    recovery_cli: str = ""


def _escape(text: str) -> str:
    return str(text).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;")


def _title(suite: str) -> str:
    return SUITE_TITLES.get(suite, suite)


def _button(panel: str, label_html: str, css_class: str = "tab-btn") -> str:
    """The ``<button>`` that opens the panel ``tab-<panel>``."""
    return (
        f'<button type="button" id="tab-btn-{_escape(panel)}" class="{css_class}" '
        f'data-suite="{_escape(panel)}" '
        f'role="tab" aria-controls="tab-{_escape(panel)}">{label_html}</button>'
    )


def _panel_start(panel: str, *, visible: bool) -> str:
    """The opening ``<section>`` tag of the panel ``tab-<panel>``, hidden unless ``visible``."""
    hidden = "" if visible else " hidden"
    return (
        f'<section id="tab-{_escape(panel)}" class="tab-panel" role="tabpanel" '
        f'aria-labelledby="tab-btn-{_escape(panel)}"{hidden}>'
    )


def _badge_text(state: ResultClass) -> str:
    """One-line label the tab button shows next to the suite name."""
    label = _BADGE_LABELS[state]
    return f'<span class="badge badge-{state}">{_escape(label)}</span>' if label else ""


def _tab_button(suite: str, state: ResultClass) -> str:
    """The ``<button>`` for one tab, with its badge in the right place."""
    return _button(suite, f"{_escape(_title(suite))} {_badge_text(state)}")


def _empty_card(tab: SuiteTab) -> str:
    """The card shown for a suite tab without a report: why, and how to measure it."""
    reason = tab.reason if tab.state == "partial" and tab.reason else "Not measured in this run."
    cli = f' Measure it with <code>{_escape(tab.recovery_cli)}</code>.' if tab.recovery_cli else ""
    return (
        f'<div class="empty-card">\n'
        f'  <h2 class="empty-title">{_escape(_title(tab.suite))}</h2>\n'
        f'  <p class="empty-reason">{_escape(reason)}{cli}</p>\n'
        f"</div>"
    )


def _tab_panel(tab: SuiteTab, *, visible: bool) -> str:
    """One ``<section>`` holding a suite's description and its report.

    The report is a same-origin ``<iframe src="<report>.html">`` loaded on
    demand. An incomplete suite keeps its report, with a notice above it
    saying how to continue the run. A suite without a report gets the
    empty-state card. Only the first tab is visible on load; the small
    inline script switches between them.
    """
    parts = []
    if not tab.report_filename or tab.state == "none":
        parts.append(_empty_card(tab))
    else:
        if tab.state == "partial":
            continue_cli = f" Continue the run with <code>{_escape(tab.recovery_cli)}</code>." if tab.recovery_cli else ""
            parts.append(
                f'<p class="notice">Some measurements of this suite failed or are still missing; '
                f"the report shows what was measured.{continue_cli}</p>"
            )
        # ``loading="lazy"``: off-screen reports do not load their plotting
        # library until their tab is opened.
        parts.append(
            f'<iframe class="tab-iframe" scrolling="no" '
            f'title="{_escape(_title(tab.suite))} report" '
            f'src="{_escape(tab.report_filename)}" '
            f'loading="lazy"></iframe>'
        )
    return _panel_start(tab.suite, visible=visible) + "\n".join(parts) + "</section>"


_NOT_MEASURED = "not-measured"
_SUMMARY = "summary"


def _summary_button() -> str:
    return _button(_SUMMARY, "Summary")


def _summary_panel(summary_html: str, *, visible: bool) -> str:
    return f"{_panel_start(_SUMMARY, visible=visible)}\n{summary_html}\n</section>"


def _not_measured_button(count: int) -> str:
    """One quiet tab, at the end of the strip, for every suite without results."""
    return _button(_NOT_MEASURED, f"Not measured ({count})", "tab-btn not-measured")


def _not_measured_panel(tabs: list[SuiteTab], *, visible: bool) -> str:
    """The suites this run did not measure: what each one measures and how to run it."""
    items = []
    for tab in tabs:
        description = SUITE_DESCRIPTIONS.get(tab.suite, "")
        command = f"<br><code>{_escape(tab.recovery_cli)}</code>" if tab.recovery_cli else ""
        items.append(
            f"<li><strong>{_escape(_title(tab.suite))}</strong>"
            + (f' <span class="what">— {_escape(description)}</span>' if description else "")
            + f"{command}</li>"
        )
    return (
        _panel_start(_NOT_MEASURED, visible=visible)
        + '\n<p class="tab-description">Suites without results in this run, and the command that measures each.</p>\n'
        + '<ul class="not-measured-list">\n'
        + "\n".join(items)
        + "\n</ul>\n</section>"
    )


# The page's own layout; its colours come from common/theme.py.
INDEX_CSS = """
* { box-sizing: border-box; }
body {
  margin: 0;
  font-family: system-ui, -apple-system, "Segoe UI", sans-serif;
  background: var(--plane);
  color: var(--primary);
  -webkit-font-smoothing: antialiased;
}
.wrap { max-width: 1180px; margin: 0 auto; padding: 28px 20px 72px; }
header.page { display: flex; gap: 6px 16px; align-items: baseline; flex-wrap: wrap; margin-bottom: 14px; }
header.page h1 { font-size: 20px; font-weight: 650; margin: 0; letter-spacing: -0.01em; }
header.page p { margin: 0; color: var(--secondary); font-size: 13px; line-height: 1.5; }

.tab-description { margin: 0 0 10px; color: var(--secondary); font-size: 13px; }
.notice {
  margin: 0 0 10px; padding: 9px 12px; border-radius: 8px; font-size: 13px; line-height: 1.5;
  background: var(--ghost); color: var(--primary); border: 1px solid var(--warn);
}
.notice code, footer.page code, .not-measured-list code {
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace; font-size: 12px;
  padding: 1px 5px; background: var(--ghost); border-radius: 4px;
}

/* ---- tab strip --------------------------------------------------------- */
.tab-strip {
  position: sticky; top: 0; z-index: 10;
  display: flex; flex-wrap: wrap; gap: 6px;
  margin: 0 0 12px; padding: 6px;
  background: var(--surface); border: 1px solid var(--border); border-radius: 10px;
}
.tab-btn {
  border: 1px solid transparent; background: transparent;
  padding: 7px 14px; font-size: 13px; line-height: 1.4;
  color: var(--secondary); cursor: pointer; border-radius: 7px;
  font: inherit; font-weight: 500;
}
.tab-btn:hover { background: var(--ghost); }
.tab-btn.not-measured { margin-left: auto; color: var(--muted); font-weight: 400; }
.not-measured-list { list-style: none; margin: 0; padding: 0; max-width: 820px; }
.not-measured-list li { padding: 10px 0; border-bottom: 1px solid var(--border); font-size: 13px; line-height: 1.55; }
.not-measured-list li:last-child { border-bottom: none; }
.not-measured-list .what { color: var(--secondary); }
.tab-btn[aria-pressed="true"] {
  background: var(--accent); color: #fff; border-color: transparent;
}
.tab-btn:focus-visible { outline: 2px solid var(--accent); outline-offset: 2px; }
.badge {
  display: inline-block; margin-left: 7px; padding: 1px 7px;
  font-size: 11px; font-weight: 500; line-height: 1.5;
  border-radius: 999px; vertical-align: 1px;
}
.badge-partial { background: var(--ghost); color: var(--warn); }

/* ---- tab panels -------------------------------------------------------- */
.tab-panel { display: block; }
.tab-panel[hidden] { display: none; }
/* The report grows to its full height (see INDEX_JS), so only the page scrolls. */
.tab-iframe { display: block; width: 100%; height: 600px; border: 0; background: transparent; }

/* ---- empty-state card -------------------------------------------------- */
.empty-card {
  background: var(--surface); border: 1px solid var(--border); border-radius: 10px;
  padding: 28px 28px 22px; max-width: 720px;
}
.empty-card .empty-title {
  font-size: 17px; font-weight: 600; margin: 0 0 6px;
  color: var(--primary); letter-spacing: -0.01em;
}
.empty-card .empty-reason { margin: 0 0 16px; color: var(--secondary); font-size: 13.5px; }

footer.page { color: var(--muted); font-size: 12px; line-height: 1.6; margin-top: 34px; }
footer.page code { font-size: 11.5px; }
.hidden { display: none !important; }
"""


# A short, dependency-free tab switcher. Event delegation on the strip is
# one listener, not one per button, so it survives a re-render of the
# buttons. ``hidden`` is the HTML attribute that says "this element is not
# yet relevant", and removing it (rather than toggling ``display``) leaves
# the per-suite pages' own CSS untouched.
INDEX_JS = r"""
'use strict';
(function () {
  // Each report is a page of its own, served from the same address. Its frame
  // takes the report's full height, so the page scrolls as one document
  // instead of a box inside it. The report's full-window minimum height and
  // side padding are switched off while it is embedded.
  const EMBEDDED_CSS =
    'html, body, .viz-root { min-height: 0 !important; overflow: hidden !important; }' +
    ' .wrap { padding-left: 0 !important; padding-right: 0 !important; }';

  function fit(frame) {
    const doc = frame.contentDocument;
    if (doc && doc.documentElement) frame.style.height = doc.documentElement.scrollHeight + 'px';
  }

  function embed(frame) {
    const doc = frame.contentDocument;
    if (!doc || !doc.head || frame.dataset.embedded) return;
    frame.dataset.embedded = '1';
    const style = doc.createElement('style');
    style.textContent = EMBEDDED_CSS;
    doc.head.appendChild(style);
    fit(frame);
    // Follow the report when it changes size: charts drawn, tables opened.
    new frame.contentWindow.ResizeObserver(() => fit(frame)).observe(doc.body);
  }

  document.querySelectorAll('.tab-iframe').forEach((frame) => {
    frame.addEventListener('load', () => embed(frame));
    const doc = frame.contentDocument;
    if (doc && doc.readyState === 'complete' && doc.URL !== 'about:blank') embed(frame);
  });

  const strip = document.querySelector('.tab-strip');
  if (!strip) return;
  strip.addEventListener('click', (event) => {
    const btn = event.target.closest('button[data-suite]');
    if (!btn) return;
    const suite = btn.getAttribute('data-suite');
    strip.querySelectorAll('button[data-suite]').forEach((b) => {
      b.setAttribute('aria-pressed', b === btn ? 'true' : 'false');
    });
    // Start the newly opened report at its top, just below the pinned tabs. The
    // heading above the tabs does not move, unlike the pinned tab strip itself.
    const heading = strip.previousElementSibling;
    const reportsTop = heading ? heading.getBoundingClientRect().bottom + window.scrollY : 0;
    if (window.scrollY > reportsTop) window.scrollTo({ top: reportsTop });
    document.querySelectorAll('.tab-panel').forEach((panel) => {
      if (panel.id === 'tab-' + suite) {
        panel.removeAttribute('hidden');
        panel.querySelectorAll('.tab-iframe').forEach(fit);
      } else {
        panel.setAttribute('hidden', '');
      }
    });
  });
  // Mark the active button for screen readers and CSS state. The default
  // active button is the one whose panel is not hidden on load.
  const initialPanel = document.querySelector('.tab-panel:not([hidden])');
  if (initialPanel) {
    const suite = initialPanel.id.replace(/^tab-/, '');
    const activeBtn = strip.querySelector('button[data-suite="' + suite + '"]');
    if (activeBtn) activeBtn.setAttribute('aria-pressed', 'true');
  }
})();
"""


def _ordered_tabs(tabs: Iterable[SuiteTab]) -> list[SuiteTab]:
    """Return ``tabs`` in the canonical order, with unknown suites dropped."""
    by_name = {tab.suite: tab for tab in tabs}
    return [by_name[suite] for suite in SHOW_SUITES if suite in by_name]


def _first_complete(tabs: list[SuiteTab]) -> str | None:
    """The name of the first ``complete`` tab, or ``None`` if every tab is missing/partial."""
    for tab in tabs:
        if tab.state == "complete":
            return tab.suite
    return None


def render_index_page(folder_name: str, tabs: Iterable[SuiteTab], overview=None, summary: str = "", head: str = "") -> str:
    """Build the combined ``index.html`` for the database file ``folder_name``.

    ``tabs`` are pre-classified (:class:`SuiteTab`); ``overview`` is the
    optional run summary from :func:`bench.overview.build_overview`. Suites
    with results get a tab each. The others share one quiet "Not measured"
    tab at the end that lists them with the command to measure each.
    ``summary`` is the optional Summary tab (:func:`bench.summary.render_summary`),
    shown first; ``head`` goes into ``<head>``, for the plotting library it needs.
    """
    ordered = _ordered_tabs(tabs)
    measured = [tab for tab in ordered if tab.state != "none"]
    not_run = [tab for tab in ordered if tab.state == "none"]
    active = (_first_complete(measured) or measured[0].suite) if measured else _NOT_MEASURED
    if summary:
        active = _SUMMARY

    tab_buttons = "\n".join(_tab_button(tab.suite, tab.state) for tab in measured)
    tab_panels = "\n".join(_tab_panel(tab, visible=(tab.suite == active)) for tab in measured)
    if summary:
        tab_buttons = _summary_button() + "\n" + tab_buttons
        tab_panels = _summary_panel(summary, visible=True) + "\n" + tab_panels
    if not_run:
        tab_buttons += "\n" + _not_measured_button(len(not_run))
        tab_panels += "\n" + _not_measured_panel(not_run, visible=(active == _NOT_MEASURED))

    run_name = overview.run_name if overview else ""
    title = run_name or folder_name
    details = [title]
    if overview:
        details += [line for line in (overview.measured, overview.machine) if line]
    cpu_layout = overview.cpu_layout if overview else ""
    empty = "" if measured else '<p class="tab-description">Nothing measured yet.</p>'

    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{_escape(title)} · OPC UA benchmark</title>
<style>{theme.css()}{INDEX_CSS}{SUMMARY_CSS + theme.LOGO_CSS if summary else ""}</style>
{head}
<script>{theme.SCRIPT}</script>
</head>
<body>
<div class="index-page">
<div class="wrap">
<header class="page">
  <h1>OPC UA server benchmarks</h1>
  <p>{_escape(" · ".join(details))}</p>
</header>
{empty}
<div class="tab-strip" role="tablist">
{tab_buttons}
</div>

{tab_panels}

<footer class="page">
  <p>{_escape(cpu_layout)}</p>
</footer>
</div>
</div>
<script>{INDEX_JS}</script>
</body>
</html>
"""
