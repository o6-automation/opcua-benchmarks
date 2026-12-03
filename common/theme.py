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

"""Light and dark colours, and the logo, shared by the HTML reports.

A report follows the reader's system setting. ``data-theme="light"`` or
``"dark"`` on the ``<html>`` element overrides it. Pages use the colours as
CSS variables, for example ``var(--primary)``.
"""

import base64
from pathlib import Path

LIGHT = {
    "surface": "#fcfcfb",
    "plane": "#f9f9f7",
    "primary": "#0b0b0b",
    "secondary": "#52514e",
    "muted": "#898781",
    "grid": "#e1e0d9",
    "axis": "#c3c2b7",
    "border": "rgba(11,11,11,0.10)",
    "ghost": "rgba(11,11,11,0.05)",
    "accent": "#2a78d6",
    "warn": "#b35900",
    "hover": "#ffffff",
    "good": "#0ca30c",
    "critical": "#d03b3b",
}
DARK = {
    "surface": "#1a1a19",
    "plane": "#0d0d0d",
    "primary": "#ffffff",
    "secondary": "#c3c2b7",
    "muted": "#898781",
    "grid": "#2c2c2a",
    "axis": "#383835",
    "border": "rgba(255,255,255,0.10)",
    "ghost": "rgba(255,255,255,0.07)",
    "accent": "#3987e5",
    "warn": "#e0b070",
    "hover": "#242422",
    "good": "#0ca30c",
    "critical": "#d03b3b",
}


def css(light: dict[str, str] = LIGHT, dark: dict[str, str] = DARK) -> str:
    """The colours as CSS variables on ``:root``, light by default and dark when chosen.

    A report with colours of its own passes ``LIGHT`` and ``DARK`` extended by them.
    """

    def variables(colors: dict[str, str]) -> str:
        return " ".join(f"--{name}: {value};" for name, value in colors.items())

    dark_rule = f"color-scheme: dark; {variables(dark)}"
    return (
        f":root {{ color-scheme: light; {variables(light)} }}\n"
        f'@media (prefers-color-scheme: dark) {{ :root:not([data-theme="light"]) {{ {dark_rule} }} }}\n'
        f':root[data-theme="dark"] {{ {dark_rule} }}\n'
    )


# Recolours every Plotly chart on the page from the CSS variables above, on load
# and whenever the system theme changes. Reports that draw their own charts can
# call benchTheme.color('primary') for a variable's current value.
SCRIPT = r"""
'use strict';
window.benchTheme = (function () {
  const color = (name) => getComputedStyle(document.documentElement).getPropertyValue('--' + name).trim();
  function recolorCharts() {
    if (!window.Plotly) return;
    const update = {
      paper_bgcolor: 'rgba(0,0,0,0)', plot_bgcolor: 'rgba(0,0,0,0)', 'font.color': color('primary'),
      'xaxis.gridcolor': color('grid'), 'yaxis.gridcolor': color('grid'),
      'xaxis.linecolor': color('axis'), 'yaxis.linecolor': color('axis'),
      'xaxis.zerolinecolor': color('axis'), 'yaxis.zerolinecolor': color('axis'),
    };
    document.querySelectorAll('.js-plotly-plot').forEach((chart) => Plotly.relayout(chart, update));
  }
  matchMedia('(prefers-color-scheme: dark)').addEventListener('change', recolorCharts);
  window.addEventListener('load', recolorCharts);
  return { color, recolorCharts };
})();
"""


LOGO_DIR = Path(__file__).resolve().parents[1] / "docs" / "images"
LOGOS = (("o6-logo.png", "image/png", "bench-logo"), ("o6-logo-white.svg", "image/svg+xml", "bench-logo bench-logo-dark"))
LOGO_CSS = """
.bench-logo { display: block; width: 44px; height: 44px; margin: -6px 0 6px auto; }
.bench-logo-dark { display: none; width: 32px; height: auto; margin: 0 6px 12px auto; }
@media (prefers-color-scheme: dark) {
  :root:not([data-theme="light"]) .bench-logo:not(.bench-logo-dark) { display: none; }
  :root:not([data-theme="light"]) .bench-logo-dark { display: block; }
}
:root[data-theme="dark"] .bench-logo:not(.bench-logo-dark) { display: none; }
:root[data-theme="dark"] .bench-logo-dark { display: block; }
"""


def logo_html() -> str:
    """The logo for light and dark pages as inline images; a missing file is left out."""
    images = []
    for name, media_type, classes in LOGOS:
        try:
            encoded = base64.b64encode((LOGO_DIR / name).read_bytes()).decode("ascii")
        except OSError:
            continue
        images.append(f'<img class="{classes}" src="data:{media_type};base64,{encoded}" alt="o6 Automation">')
    return "".join(images)
