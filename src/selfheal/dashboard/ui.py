"""Shared presentation helpers: tiles, status labels and charts."""

from __future__ import annotations

import html
from contextlib import contextmanager
from typing import Iterator

import altair as alt
import pandas as pd
import streamlit as st

ACCENT, ORANGE, VIOLET = "#008a7c", "#cf5f28", "#7a5bb5"     # passed colour-blind and contrast checks on CARD
NEUTRAL = "#a39a8c"
PAGE, CARD, LINE, INK, MUTED = "#f8f2e7", "#ffffff", "#e6dccb", "#2b2620", "#6b6255"
GOOD, WARNING, CRITICAL = "#2e7d32", "#945c00", "#b3261e"

# Symbol and colour per state. The symbol and the word carry the meaning without the colour.
STATUS_STYLE = {
    "COMPLETED": ("✓", GOOD), "RECOVERED": ("↻", ACCENT), "HELD": ("‖", WARNING), "CONTAINED": ("‖", WARNING),
    "REJECTED": ("✕", CRITICAL), "BLOCKED": ("✕", CRITICAL), "FAILED": ("✕", CRITICAL), "INTERRUPTED": ("✕", CRITICAL),
    "PROCESSING": ("…", MUTED), "DETECTED": ("…", MUTED), "RESOLVED_MANUALLY": ("✓", GOOD),
}
CSS = f"""<style>
.stApp {{background: {PAGE};}}
[data-testid="stHeader"] {{background: transparent;}}
[data-testid="stDecoration"] {{display: none;}}
.block-container {{padding-top: 1.6rem; max-width: 1240px;}}
h1 {{font-size: 1.9rem !important; font-weight: 700 !important; padding: .6rem 0 .4rem !important;}}
h2, h3 {{font-size: 1.12rem !important; font-weight: 600 !important;}}
.st-key-topnav {{flex-direction: row !important; flex-wrap: wrap; align-items: center; gap: 4px !important;
  background: {CARD}; border: 1px solid {LINE}; border-radius: 12px; padding: 8px 12px;}}
.st-key-topnav div {{width: auto !important;}}
.st-key-topnav [data-testid="stMarkdownContainer"] {{margin-bottom: 0;}}
.st-key-topnav a {{width: auto !important; margin: 0; border-radius: 8px; padding: 2px 11px;}}
.st-key-topnav a p {{font-size: .92rem; white-space: nowrap;}}
.brand {{font-weight: 700; color: {ACCENT}; white-space: nowrap; padding: 0 12px 0 6px;}}
[data-baseweb="select"] > div {{background: {CARD}; border-color: {LINE};}}
[data-testid="stVerticalBlockBorderWrapper"]:has(> div > [data-testid="stVerticalBlock"] > [data-testid="stElementContainer"] .card-title) {{
  background: {CARD}; border-color: {LINE}; border-radius: 12px;}}
.card-title {{font-size: 1.02rem; font-weight: 600; color: {INK};}}
.card-note {{font-size: .84rem; color: {MUTED};}}
.tiles {{display: grid; grid-template-columns: repeat(auto-fit, minmax(150px, 1fr));
  background: {CARD}; border: 1px solid {LINE}; border-radius: 12px; overflow: hidden; margin: 2px 0 14px;}}
.tiles.four {{grid-template-columns: repeat(auto-fit, minmax(max(150px, 24%), 1fr));}}
.tile {{padding: 14px 18px; box-shadow: 1px 1px 0 0 {LINE};}}
.tile .k {{color: {MUTED}; font-size: .86rem;}}
.tile .v {{color: {INK}; font-size: 1.65rem; font-weight: 700; line-height: 1.35; overflow-wrap: anywhere;}}
.tile .n {{color: {MUTED}; font-size: .82rem;}}
.banner {{display: flex; flex-wrap: wrap; align-items: center; gap: 6px 14px; margin: 0 0 12px;}}
.pill {{border-radius: 999px; padding: 3px 14px; font-weight: 600; font-size: .92rem; color: {CARD};}}
.banner .t {{color: {INK};}}
</style>"""


def top_bar(pages: list, current: object) -> None:
    """Page links in one bar above the content, with the open page highlighted."""
    with st.container(key="topnav"):
        st.markdown('<div class="brand">Self-healing pipeline</div>', unsafe_allow_html=True)
        for page in pages:
            st.page_link(page)
    position = next(i for i, page in enumerate(pages) if page.url_path == current.url_path) + 2     # the brand is child 1
    st.markdown(f"<style>.st-key-topnav > div:nth-child({position}) a {{background: {ACCENT};}}"
                f".st-key-topnav > div:nth-child({position}) a * {{color: {CARD} !important;}}</style>", unsafe_allow_html=True)


def banner(state: str, note: str) -> None:
    """Overall pipeline state as one line."""
    symbol, colour = {"Healthy": ("✓", GOOD), "Needs review": ("‖", WARNING)}.get(state, ("✕", CRITICAL))
    st.markdown(f'<div class="banner"><span class="pill" style="background:{colour}">{symbol} {html.escape(state)}</span>'
                f'<span class="t">{html.escape(note)}</span></div>', unsafe_allow_html=True)


@contextmanager
def card(title: str, note: str = "") -> Iterator[None]:
    """A bordered panel with a title."""
    with st.container(border=True):
        text = f'<div class="card-title">{html.escape(title)}</div>'
        st.markdown(text + (f'<div class="card-note">{html.escape(note)}</div>' if note else ""), unsafe_allow_html=True)
        yield


def tiles(items: list[tuple[str, str, str]]) -> None:
    """Render (label, value, note) tiles that wrap to the window width."""
    cells = "".join(
        f'<div class="tile"><div class="k">{html.escape(k)}</div><div class="v">{html.escape(v)}</div>'
        f'<div class="n">{html.escape(n)}</div></div>' for k, v, n in items)
    layout = "tiles four" if len(items) > 6 else "tiles"
    st.markdown(f'<div class="{layout}">{cells}</div>', unsafe_allow_html=True)


def status(value: str) -> str:
    return f"{STATUS_STYLE.get(value, ('',))[0]} {value.replace('_', ' ').capitalize()}"


def check(passed: bool, yes: str = "Passed", no: str = "Failed") -> str:
    return f"✓ {yes}" if passed else f"✕ {no}"


def _state_colour(text: object) -> str:
    """CSS for a table cell that starts with one of the state symbols."""
    colour = {"✓": GOOD, "↻": ACCENT, "‖": WARNING, "✕": CRITICAL}.get(str(text)[:1])
    return f"color: {colour}" if colour else ""


def words(value: object) -> str:
    return str(value).replace("_", " ").capitalize() if value else "–"


def percent(value: float | None) -> str:
    return "–" if value is None or pd.isna(value) else f"{100 * value:.1f}%"


def milliseconds(value: float | None) -> str:
    return "–" if value is None or pd.isna(value) else (f"{value / 1000:.2f} s" if value >= 1000 else f"{value:.0f} ms")


def _style(chart: alt.Chart, height: int) -> alt.Chart:
    return (chart.properties(height=height, background="transparent").configure_view(strokeWidth=0)
            .configure_axis(gridColor=LINE, domainColor=LINE, tickSize=0, labelColor=MUTED,
                            titleColor=MUTED, titleFontWeight="normal", labelLimit=260)
            .configure_legend(orient="top", title=None, labelColor=INK))


def show(chart: alt.Chart, height: int = 260) -> None:
    st.altair_chart(_style(chart, height), use_container_width=True, theme=None)


def bars(frame: pd.DataFrame, label: str, value: str, title: str, fmt: str = ",.0f", colour: str = ACCENT) -> None:
    """Horizontal bars with a value at each end."""
    base = alt.Chart(frame).encode(
        y=alt.Y(f"{label}:N", sort="-x", title=None),
        x=alt.X(f"{value}:Q", title=title, scale=alt.Scale(domain=[0, max(float(frame[value].max()) * 1.25, 1e-9)])),
        tooltip=[alt.Tooltip(f"{label}:N", title="Name"), alt.Tooltip(f"{value}:Q", title=title, format=fmt)])
    text = base.mark_text(align="left", dx=5, color=INK).encode(text=alt.Text(f"{value}:Q", format=fmt))
    show(base.mark_bar(color=colour, size=16, cornerRadiusEnd=4) + text, max(110, 34 * len(frame) + 40))


def lines(frame: pd.DataFrame, x: str, y: str, x_title: str, y_title: str, series: str | None = None,
          order: list[str] | None = None, fmt: str = ",.0f", height: int = 260,
          colours: tuple[str, ...] = (ACCENT, ORANGE, VIOLET)) -> None:
    """Line chart with point markers and tooltips."""
    enc = {"x": alt.X(f"{x}:Q", title=x_title, axis=alt.Axis(tickMinStep=1, grid=False, format=",d")),
           "y": alt.Y(f"{y}:Q", title=y_title, axis=alt.Axis(format=fmt), scale=alt.Scale(zero=True)),
           "tooltip": [alt.Tooltip(f"{x}:Q", title=x_title), alt.Tooltip(f"{y}:Q", title=y_title, format=fmt)]}
    if series:
        enc["color"] = alt.Color(f"{series}:N", sort=order, scale=alt.Scale(domain=order, range=list(colours[:len(order)])))
        enc["tooltip"].insert(0, alt.Tooltip(f"{series}:N", title="Series"))
        chart = alt.Chart(frame).mark_line(strokeWidth=2, point=alt.OverlayMarkDef(size=64)).encode(**enc)
    else:
        chart = alt.Chart(frame).mark_line(strokeWidth=2, color=ACCENT, point=alt.OverlayMarkDef(size=64, color=ACCENT)).encode(**enc)
    show(chart, height)


def table(frame: pd.DataFrame, **config: object) -> None:
    for name in frame.select_dtypes("datetimetz"):
        frame = frame.assign(**{name: frame[name].dt.strftime("%Y-%m-%d %H:%M:%S")})
    states = [c for c in ("Status", "Result", "Batch status") if c in frame.columns]
    shown = frame.style.map(_state_colour, subset=states) if states else frame
    st.dataframe(shown, hide_index=True, use_container_width=True, column_config=config or None)


def activity(frame: pd.DataFrame) -> None:
    """Stacked bars: where the received rows of each batch went."""
    parts = {"Loaded": ACCENT, "Quarantined": ORANGE, "Duplicates removed": VIOLET, "Not loaded": NEUTRAL}
    wide = pd.DataFrame({
        "batch": frame["sequence"], "file": frame["source_name"], "Loaded": frame["loaded"],
        "Quarantined": frame["quarantined"], "Duplicates removed": frame["duplicates_removed"]})
    wide["Not loaded"] = frame["received"] - wide[["Loaded", "Quarantined", "Duplicates removed"]].sum(axis=1)
    long = wide.melt(["batch", "file"], list(parts), "part", "rows")
    long["order"] = long["part"].map({name: i for i, name in enumerate(parts)})
    show(alt.Chart(long[long["rows"] > 0]).mark_bar(stroke=CARD, strokeWidth=1.5).encode(
        x=alt.X("batch:O", title="batch number", axis=alt.Axis(labelAngle=0, labelOverlap=True)),
        y=alt.Y("sum(rows):Q", title="rows"), order=alt.Order("order:Q"),
        color=alt.Color("part:N", sort=list(parts), scale=alt.Scale(domain=list(parts), range=list(parts.values()))),
        tooltip=[alt.Tooltip("batch:O", title="Batch"), alt.Tooltip("file:N", title="File"),
                 alt.Tooltip("part:N", title="Destination"), alt.Tooltip("sum(rows):Q", title="Rows", format=",")]), 280)
