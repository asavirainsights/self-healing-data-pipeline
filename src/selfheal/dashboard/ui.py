"""Shared presentation helpers: tiles, status labels and charts."""

from __future__ import annotations

import html
from contextlib import contextmanager
from numbers import Number
from typing import Iterator

import altair as alt
import pandas as pd
import streamlit as st

ACCENT, ORANGE, VIOLET = "#008a7c", "#cf5f28", "#7a5bb5"     # passed colour-blind and contrast checks on CARD
NEUTRAL = "#a39a8c"
ACCENT_TEXT, ORANGE_TEXT = "#00695f", "#a8420f"     # darker steps, readable as small text on a tint
PAGE, CARD, LINE, INK, MUTED = "#f8f2e7", "#ffffff", "#e6dccb", "#2b2620", "#6b6255"
HEAD, STRIPE, HOVER = "#f1e8d8", "#fdfaf4", "#e8f4f2"     # table header, even rows, row under the pointer
GOOD, WARNING, CRITICAL = "#2e7d32", "#945c00", "#b3261e"

# Windows fonts, so nothing is downloaded. Other systems use the fallbacks.
DISPLAY = "Bahnschrift, 'DIN Alternate', 'Roboto Condensed', 'Segoe UI', sans-serif"     # headings and figures
BODY = "'Segoe UI', system-ui, -apple-system, Roboto, sans-serif"
MONO = "Consolas, 'Cascadia Mono', Menlo, monospace"     # ids, codes and file names

# Symbol and colour per state. The symbol and the word carry the meaning without the colour.
STATUS_STYLE = {
    "COMPLETED": ("✓", GOOD), "RECOVERED": ("↻", ACCENT_TEXT), "HELD": ("‖", WARNING), "CONTAINED": ("‖", WARNING),
    "REJECTED": ("✕", CRITICAL), "BLOCKED": ("✕", CRITICAL), "FAILED": ("✕", CRITICAL), "INTERRUPTED": ("✕", CRITICAL),
    "PROCESSING": ("…", MUTED), "DETECTED": ("…", MUTED), "RESOLVED_MANUALLY": ("✓", GOOD),
}
# Tile tones: colour, and tint for the background. Good, held and failed keep the colours they have everywhere else.
TILE_NOTE = "#574f44"
TONES = {
    "teal": (ACCENT_TEXT, "#e3f3f0"), "violet": ("#5f4299", "#efeaf8"), "orange": (ORANGE_TEXT, "#fcebe2"), "sand": ("#5c5346", "#f3ecdf"),
    "good": (GOOD, "#e6f3e7"), "warning": ("#805000", "#fbf0d6"), "critical": (CRITICAL, "#fbe6e4"),
}
TILE_CSS = "\n".join(
    f".tile.{name} {{background: {tint}; border-color: {colour}33; border-left-color: {colour};}} "
    f".tile.{name} .v {{color: {colour};}} .stApp .tile.{name} .i {{background: {colour};}}" for name, (colour, tint) in TONES.items())
# Tone and icon per label. "problem" and "held" depend on the value: green at zero, otherwise red or amber.
TILE_STYLE = {
    "Batches processed": ("teal", "inventory_2"), "Records ingested": ("violet", "database"), "Incidents detected": ("orange", "notifications"),
    "Recovered incidents": ("good", "check_circle"), "Failed recoveries": ("problem", "cancel"), "Contained incidents": ("held", "pause_circle"),
    "Automatic recovery rate": ("teal", "autorenew"), "Average recovery time": ("violet", "timer"),
    "Missing required values": ("held", "help"), "Duplicate rows": ("violet", "content_copy"), "Invalid values": ("orange", "rule"),
    "Unreadable rows": ("problem", "broken_image"), "Schema changes": ("teal", "schema"),
    "Root cause": ("orange", "search"), "Severity": ("state", "priority_high"), "Evidence score": ("teal", "fact_check"),
    "Strategy": ("violet", "build"), "Status": ("state", "flag"), "Recovery time": ("sand", "timer"),
    "Recovery success rate": ("teal", "check_circle"), "Median recovery time": ("violet", "timer"), "Rows loaded after recovery": ("teal", "database"),
    "Rows quarantined": ("held", "inventory_2"), "Duplicates removed": ("violet", "content_copy"),
    "Faulty batches": ("orange", "bug_report"), "Recall": ("teal", "search"), "Precision": ("teal", "my_location"),
    "Detection accuracy": ("teal", "fact_check"), "Exact diagnosis": ("violet", "rule"), "Automatic recovery": ("violet", "autorenew"),
    "Mean time to recovery": ("violet", "timer"), "Wrong rows after recovery": ("problem", "verified"),
    "Scenario": ("sand", "science"), "Records affected": ("orange", "bug_report"), "Received": ("violet", "download"),
    "Loaded": ("teal", "database"), "Set aside": ("held", "inventory_2"), "Detection": ("sand", "search"), "Recovery": ("sand", "timer"),
}
CSS = f"""<style>
.stApp {{background: {PAGE};}}
.stApp :where(p, label, div, span, button, input, li, a, td, th):not([data-testid="stIconMaterial"]) {{font-family: {BODY};}}
.stApp h1, .stApp h1 *, .stApp h2, .stApp h2 *, .stApp h3, .stApp h3 *, .stApp .card-title, .stApp .brand,
.stApp .tile .v, .stApp .tbl th {{font-family: {DISPLAY} !important;}}
.stApp .tbl .mono {{font-family: {MONO}; font-size: .84rem; color: {MUTED};}}
[data-testid="stHeader"] {{background: transparent;}}
[data-testid="stDecoration"] {{display: none;}}
.block-container {{padding: 1.6rem 1.5rem 3rem; max-width: 1360px;}}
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
.tiles {{display: grid; grid-template-columns: repeat(auto-fit, minmax(165px, 1fr)); gap: 12px; margin: 2px 0 12px;}}
.tiles.four {{grid-template-columns: repeat(auto-fit, minmax(max(165px, 23%), 1fr));}}
.tile {{position: relative; padding: 14px 16px 13px; border-radius: 12px; border: 1px solid {LINE}; border-left-width: 5px;}}
.tile .k {{color: {INK}; font-size: .86rem; padding-right: 38px;}}
.tile .v {{font-size: 1.75rem; font-weight: 600; line-height: 1.35; overflow-wrap: anywhere;}}
.tile .n {{color: {TILE_NOTE}; font-size: .82rem;}}
.stApp .tile .i {{position: absolute; top: 11px; right: 12px; width: 32px; height: 32px; border-radius: 9px; color: #fff; font-size: 19px;
  line-height: 32px; text-align: center; overflow: hidden; font-family: "Material Symbols Rounded" !important; font-feature-settings: "liga"; user-select: none;}}
{TILE_CSS}
.banner {{display: flex; flex-wrap: wrap; align-items: center; gap: 6px 14px; margin: 0 0 12px;}}
.pill {{border-radius: 999px; padding: 3px 14px; font-weight: 600; font-size: .92rem; color: {CARD};}}
.banner .t {{color: {INK};}}
.tbl {{background: {CARD}; border: 1px solid {LINE}; border-radius: 12px; overflow: auto; max-height: 430px;}}
.tbl table {{width: 100%; border-collapse: separate; border-spacing: 0; font-size: .9rem; color: {INK}; margin: 0;}}
.tbl th {{position: sticky; top: 0; z-index: 1; background: {HEAD}; color: {INK}; font-weight: 600; font-size: .88rem; text-align: left;
  white-space: nowrap; padding: 11px 12px; border: 0; border-bottom: 2px solid {ACCENT};}}
.tbl td {{padding: 9px 12px; border: 0; border-bottom: 1px solid {LINE}; vertical-align: middle; white-space: nowrap;}}
.tbl tr:last-child td {{border-bottom: 0;}}
.tbl tbody tr:nth-child(even) td {{background: {STRIPE};}}
.tbl tbody tr:hover td {{background: {HOVER};}}
.tbl .num {{text-align: right; font-variant-numeric: tabular-nums;}}
.tbl .zero {{color: {MUTED};}}
.tbl .wrap {{white-space: normal; min-width: 210px; overflow-wrap: anywhere;}}
.tbl .clip {{max-width: 200px; overflow: hidden; text-overflow: ellipsis;}}
.tag {{display: inline-block; border-radius: 999px; padding: 2px 11px; font-size: .82rem; font-weight: 600; margin-right: 4px;}}
.meter {{display: inline-block; vertical-align: middle; width: 54px; height: 6px; margin-right: 9px; border-radius: 3px; background: {LINE}; overflow: hidden;}}
.meter i {{display: block; height: 100%; background: {ACCENT};}}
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


def _tone(tone: str, value: str) -> str:
    if value == "–":
        return "sand"
    if tone in ("problem", "held"):
        return "good" if value == "0" else {"problem": "critical", "held": "warning"}[tone]
    if tone == "state":
        colour = {"Critical": "critical", "High": "orange", "Medium": "warning", "Recovered": "good", "Resolved manually": "good",
                  "Contained": "warning", "Failed": "critical"}
        return colour.get(value, "sand")
    return tone


def tiles(items: list[tuple[str, str, str]]) -> None:
    """Render (label, value, note) tiles that wrap to the window width."""
    cells = ""
    for label, value, note in items:
        tone, icon = TILE_STYLE.get(label, ("sand", "info"))
        cells += (f'<div class="tile {_tone(tone, value)}"><span class="i" aria-hidden="true">{icon}</span><div class="k">{html.escape(label)}</div>'
                  f'<div class="v">{html.escape(value)}</div><div class="n">{html.escape(note)}</div></div>')
    layout = "tiles four" if len(items) > 6 else "tiles"
    st.markdown(f'<div class="{layout}">{cells}</div>', unsafe_allow_html=True)


def status(value: str) -> str:
    return f"{STATUS_STYLE.get(value, ('',))[0]} {value.replace('_', ' ').capitalize()}"


def check(passed: bool, yes: str = "Passed", no: str = "Failed") -> str:
    return f"✓ {yes}" if passed else f"✕ {no}"


def words(value: object) -> str:
    return str(value).replace("_", " ").capitalize() if value else "–"


def percent(value: float | None) -> str:
    return "–" if value is None or pd.isna(value) else f"{100 * value:.1f}%"


def milliseconds(value: float | None) -> str:
    return "–" if value is None or pd.isna(value) else (f"{value / 1000:.2f} s" if value >= 1000 else f"{value:.0f} ms")


def _style(chart: alt.Chart, height: int) -> alt.Chart:
    return (chart.properties(height=height, background="transparent").configure(font="Segoe UI").configure_view(strokeWidth=0)
            .configure_axis(gridColor=LINE, domainColor=LINE, tickSize=0, labelColor=MUTED,
                            titleColor=MUTED, titleFontWeight="normal", labelLimit=260)
            .configure_legend(orient="top", title=None, labelColor=INK))


def show(chart: alt.Chart, height: int = 260) -> None:
    st.altair_chart(_style(chart, height), use_container_width=True, theme=None)


def bars(frame: pd.DataFrame, label: str, value: str, title: str, fmt: str = ",.0f", colour: str = ACCENT) -> None:
    """Horizontal bars with a value at each end."""
    base = alt.Chart(frame).encode(
        y=alt.Y(f"{label}:N", sort="-x", title=None),
        x=alt.X(f"{value}:Q", title=title, axis=alt.Axis(labelExpr="datum.value % 1 ? '' : format(datum.value, ',d')"), scale=alt.Scale(domain=[0, max(float(frame[value].max()) * 1.25, 1e-9)])),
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


MAX_ROWS = 200
CODES = {"Batch", "Incident", "File", "Signal", "Column", "Variant", "Fault", "Original record"}
CLIPPED = {"File", "Expected", "Actual", "Original record"}
LONG_TEXT = {"Detail", "Evidence", "Reason"}
STATES = {"Status", "Result", "Outcome", "Batch status", "Expected status", "Actual status"}
METERS = {"Share loaded": 100.0, "Evidence score": 1.0, "Strength": 1.0}     # column and its full-scale value
SEVERITY = {"low": MUTED, "medium": WARNING, "high": ORANGE_TEXT, "critical": CRITICAL}


def _tag(text: str, colour: str) -> str:
    return f'<span class="tag" style="color:{colour};background:{colour}1a">{html.escape(text)}</span>'


def _state_tags(value: str) -> str:
    """One label per state. Accepts raw states, several states, and texts made by status() or check()."""
    symbols = {"✓": GOOD, "↻": ACCENT_TEXT, "‖": WARNING, "✕": CRITICAL}
    if value[:1] in symbols:
        return _tag(value, symbols[value[0]])
    parts = [part.strip() for part in value.split(",")]
    if all(part.split(" ")[0].upper() in STATUS_STYLE for part in parts):
        return "".join(_tag(status(part.upper()), STATUS_STYLE[part.split(" ")[0].upper()][1]) for part in parts)
    return html.escape(value)


def _cell(name: str, value: object, fmt: str | None, numeric: bool) -> str:
    """One table cell. All text is escaped, because it can come from incoming files."""
    if value is None or (not isinstance(value, (list, dict)) and pd.isna(value)):
        return f'<td class="{"num " if numeric else ""}zero">–</td>'
    number = isinstance(value, Number) and not isinstance(value, bool)
    if not number:
        text = str(value)
    elif fmt or name in METERS:
        text = (fmt or "%.2f") % value
    else:
        text = f"{value:,.0f}" if float(value).is_integer() else f"{value:,.{3 if abs(value) < 1 else 2}f}"
    if name.endswith("(UTC)"):
        text = text[:19].replace("T", " ")
    if name in METERS and text != "–":
        share = max(0.0, min(1.0, float(text.rstrip("%")) / METERS[name]))
        return f'<td class="num"><span class="meter"><i style="width:{100 * share:.0f}%"></i></span>{html.escape(text)}</td>'
    if name in STATES:
        return f"<td>{_state_tags(text)}</td>"
    if name == "Severity":
        return f"<td>{_tag(text.capitalize(), SEVERITY.get(text.lower(), MUTED))}</td>"
    if number:
        return f'<td class="num{" zero" if value == 0 else ""}">{text}</td>'
    classes = [c for c, names in (("mono", CODES), ("clip", CLIPPED), ("wrap", LONG_TEXT)) if name in names]
    hint = f' title="{html.escape(text)}"' if name in CLIPPED else ""
    return f'<td class="{" ".join(classes)}"{hint}>{html.escape(text)}</td>'


def table(frame: pd.DataFrame, **formats: str) -> None:
    """A styled table. `formats` gives printf formats for number columns, for example {"Time (ms)": "%.0f"}."""
    for name in frame.select_dtypes("datetimetz"):
        frame = frame.assign(**{name: frame[name].dt.strftime("%Y-%m-%d %H:%M:%S")})
    shown = frame.head(MAX_ROWS)
    numeric = {c for c in frame.columns if pd.api.types.is_numeric_dtype(frame[c]) or c in METERS} - STATES
    head = "".join(f'<th class="{"num" if c in numeric else ""}">{html.escape(str(c))}</th>' for c in shown.columns)
    body = "".join("<tr>" + "".join(_cell(c, v, formats.get(c), c in numeric) for c, v in zip(shown.columns, row)) + "</tr>"
                   for row in shown.astype(object).itertuples(index=False, name=None))
    st.html(f'<div class="tbl"><table><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table></div>')
    if len(frame) > MAX_ROWS:
        st.caption(f"Showing {MAX_ROWS} of {len(frame):,} rows.")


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
