"""Shared presentation helpers: tiles, status labels and charts."""

from __future__ import annotations

import html

import altair as alt
import pandas as pd
import streamlit as st

GREEN, BLUE, ORANGE, AQUA = "#008a17", "#257de0", "#f47230", "#00b894"
STATUS_ICON = {
    "COMPLETED": "✅", "RECOVERED": "🔧", "HELD": "✋", "REJECTED": "⛔", "FAILED": "❌", "BLOCKED": "⛔",
    "INTERRUPTED": "❌", "PROCESSING": "⏳", "CONTAINED": "✋", "DETECTED": "⏳", "RESOLVED_MANUALLY": "👤",
}
CSS = """<style>
.block-container {padding-top: 2.6rem; max-width: 1200px;}
.tiles {display: grid; grid-template-columns: repeat(auto-fit, minmax(165px, 1fr)); gap: 12px; margin: 4px 0 20px;}
.tile {background: #eff6f1; border: 1px solid #d8e8dd; border-radius: 8px; padding: 12px 14px;}
.tile .k {color: #55605a; font-size: .82rem;}
.tile .v {color: #191919; font-size: 1.55rem; font-weight: 600; line-height: 1.35; overflow-wrap: anywhere;}
.tile .n {color: #55605a; font-size: .78rem;}
</style>"""


def tiles(items: list[tuple[str, str, str]]) -> None:
    """Render (label, value, note) tiles that wrap to the window width."""
    cells = "".join(
        f'<div class="tile"><div class="k">{html.escape(k)}</div><div class="v">{html.escape(v)}</div>'
        f'<div class="n">{html.escape(n)}</div></div>' for k, v, n in items)
    st.markdown(f'<div class="tiles">{cells}</div>', unsafe_allow_html=True)


def status(value: str) -> str:
    return f"{STATUS_ICON.get(value, '')} {value.replace('_', ' ').capitalize()}"


def words(value: object) -> str:
    return str(value).replace("_", " ").capitalize() if value else "–"


def percent(value: float | None) -> str:
    return "–" if value is None or pd.isna(value) else f"{100 * value:.1f}%"


def milliseconds(value: float | None) -> str:
    return "–" if value is None or pd.isna(value) else (f"{value / 1000:.2f} s" if value >= 1000 else f"{value:.0f} ms")


def _style(chart: alt.Chart, height: int) -> alt.Chart:
    return (chart.properties(height=height).configure_view(strokeWidth=0)
            .configure_axis(gridColor="#ececec", domainColor="#d0d0d0", tickSize=0, labelColor="#666666",
                            titleColor="#666666", titleFontWeight="normal", labelLimit=260)
            .configure_legend(orient="top", title=None, labelColor="#191919"))


def show(chart: alt.Chart, height: int = 260) -> None:
    st.altair_chart(_style(chart, height), use_container_width=True, theme=None)


def bars(frame: pd.DataFrame, label: str, value: str, title: str, fmt: str = ",.0f", colour: str = GREEN) -> None:
    """Horizontal bars with a value at each end."""
    base = alt.Chart(frame).encode(
        y=alt.Y(f"{label}:N", sort="-x", title=None),
        x=alt.X(f"{value}:Q", title=title, scale=alt.Scale(domain=[0, max(float(frame[value].max()) * 1.12, 1e-9)])),
        tooltip=[alt.Tooltip(f"{label}:N", title="Name"), alt.Tooltip(f"{value}:Q", title=title, format=fmt)])
    text = base.mark_text(align="left", dx=5, color="#191919").encode(text=alt.Text(f"{value}:Q", format=fmt))
    show(base.mark_bar(color=colour, size=16, cornerRadiusEnd=4) + text, max(110, 34 * len(frame) + 40))


def lines(frame: pd.DataFrame, x: str, y: str, x_title: str, y_title: str, series: str | None = None,
          order: list[str] | None = None, fmt: str = ",.0f", height: int = 260) -> None:
    """Line chart with point markers and tooltips."""
    enc = {"x": alt.X(f"{x}:Q", title=x_title, axis=alt.Axis(tickMinStep=1, grid=False, format=",d")),
           "y": alt.Y(f"{y}:Q", title=y_title, axis=alt.Axis(format=fmt), scale=alt.Scale(zero=True)),
           "tooltip": [alt.Tooltip(f"{x}:Q", title=x_title), alt.Tooltip(f"{y}:Q", title=y_title, format=fmt)]}
    if series:
        enc["color"] = alt.Color(f"{series}:N", sort=order, scale=alt.Scale(domain=order, range=[BLUE, ORANGE, AQUA][:len(order)]))
        enc["tooltip"].insert(0, alt.Tooltip(f"{series}:N", title="Series"))
        chart = alt.Chart(frame).mark_line(strokeWidth=2, point=alt.OverlayMarkDef(size=64)).encode(**enc)
    else:
        chart = alt.Chart(frame).mark_line(strokeWidth=2, color=GREEN, point=alt.OverlayMarkDef(size=64, color=GREEN)).encode(**enc)
    show(chart, height)


def table(frame: pd.DataFrame, **config: object) -> None:
    for name in frame.select_dtypes("datetimetz"):
        frame = frame.assign(**{name: frame[name].dt.strftime("%Y-%m-%d %H:%M:%S")})
    st.dataframe(frame, hide_index=True, use_container_width=True, column_config=config or None)
