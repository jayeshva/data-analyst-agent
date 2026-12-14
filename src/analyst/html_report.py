"""HTML reports.

Two kinds:
1. Agent-authored reports (the main path). The model writes a complete HTML document with its
   own design via the create_html_report tool and revises it when the user asks for changes.
   Charts and tables come from the data, never from the model's pen: it places
   {{chart:c1}} / {{table:q3}} placeholders, which are filled with inline SVG charts and tables
   drawn from stored query results. The charts read CSS variables (--series-1..6, --chart-grid,
   --chart-text, --chart-text-strong, --chart-bg) so the model's stylesheet can theme them.
   Every document is sanitised (no scripts, event handlers, frames, forms or external
   resources) and served with a Content-Security-Policy that blocks scripts.
2. A conversation export (render_report): a fixed template over saved turns, no LLM needed.

Both are single self-contained files: no scripts, no external fonts or CDNs.
"""

from __future__ import annotations

import html
import math
import re
from html.parser import HTMLParser
from datetime import datetime
from typing import Any, Iterable

SERIES = ["#2f6fb7", "#d9622b", "#119c8c", "#b08800", "#b0458f", "#2e7d4f"]  # validated, fixed order
INK, SOFT, FAINT, GRID, SURFACE = "#24231f", "#57544b", "#8d897c", "#ece6da", "#fffdf8"
# Charts carry inline styles that read CSS variables, so they render in any page and a page's own
# stylesheet can restyle them: --series-1..6, --chart-grid, --chart-text, --chart-text-strong, --chart-bg.
SVG = "width:100%;height:auto;display:block;margin-top:6px;overflow:visible"
TICK = f"font-size:11px;fill:var(--chart-text,{FAINT})"
AXIS = f"font-size:11px;fill:var(--chart-text-strong,{SOFT})"
DOT = "display:inline-block;width:9px;height:9px;border-radius:50%;margin-right:6px"

esc = html.escape


# ----------------------------------------------------------------------
# Number formatting
# ----------------------------------------------------------------------
def fmt_num(v: Any) -> str:
    if v is None or (isinstance(v, float) and math.isnan(v)):
        return "—"
    if isinstance(v, bool):
        return str(v).lower()
    if isinstance(v, int):
        return f"{v:,}"
    if isinstance(v, float):
        a = abs(v)
        if a >= 100:
            return f"{v:,.2f}".rstrip("0").rstrip(".")
        return f"{v:,.4f}".rstrip("0").rstrip(".") if a < 1 else f"{v:,.3f}".rstrip("0").rstrip(".")
    s = str(v)
    return s[:10] if re.match(r"^\d{4}-\d{2}-\d{2}T00:00:00", s) else s


def compact(v: float) -> str:
    a = abs(v)
    for div, suf in ((1e9, "B"), (1e6, "M"), (1e3, "K")):
        if a >= div:
            return f"{v / div:.1f}".rstrip("0").rstrip(".") + suf
    return f"{v:g}" if a >= 1 or v == 0 else f"{v:.2g}"


def tick_label(v: Any, n: int = 16) -> str:
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        return compact(v) if abs(v) >= 10_000 else fmt_num(v)
    s = fmt_num(v)
    return s if len(s) <= n else s[: n - 1] + "…"


def nice_ticks(lo: float, hi: float, n: int = 5) -> list[float]:
    if lo == hi:
        hi = lo + (abs(lo) or 1)
    span = hi - lo
    step = 10 ** math.floor(math.log10(span / n))
    for m in (1, 2, 2.5, 5, 10):
        if span / (step * m) <= n:
            step *= m
            break
    start = math.floor(lo / step) * step
    ticks, t = [], start
    while t < hi + step * 0.999:
        ticks.append(round(t, 10))
        t += step
    return ticks


def _num(v: Any) -> float | None:
    if isinstance(v, bool) or v is None:
        return None
    if isinstance(v, (int, float)):
        return None if isinstance(v, float) and math.isnan(v) else float(v)
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


# ----------------------------------------------------------------------
# Charts (inline SVG)
# ----------------------------------------------------------------------
def shape(chart: dict) -> tuple[list[dict], list[str], int]:
    """Long -> wide when series are split by a colour column (colour follows the entity)."""
    data, x = chart.get("data") or [], chart["x"]
    if not chart.get("color"):
        return data, list(chart["y"]), 0
    y, col = chart["y"][0], chart["color"]
    order: list[str] = []
    rows: dict[str, dict] = {}
    for r in data:
        key = str(r.get(col))
        if key not in order:
            order.append(key)
        xv = str(r.get(x))
        rows.setdefault(xv, {x: r.get(x)})[key] = r.get(y)
    return list(rows.values()), order[: len(SERIES)], max(0, len(order) - len(SERIES))


def svg_chart(chart: dict) -> str:
    rows, series, _ = shape(chart)
    kind = chart.get("chart_type", "bar")
    if not rows or not series:
        return f'<p style="color:var(--chart-text,{FAINT});font-size:13px">No data to plot.</p>'
    if kind == "pie":
        return _pie(rows, chart["x"], series[0])
    if kind == "horizontal_bar":
        return _hbar(rows, chart["x"], series)
    if kind == "scatter":
        return _scatter(rows, chart["x"], series[0])
    return _cartesian(rows, chart["x"], series, kind)


def _legend(series: list[str]) -> str:
    if len(series) < 2:
        return ""
    items = "".join(f'<span><i style="{DOT};background:var(--series-{i + 1},{SERIES[i]})"></i>{esc(str(s))}</span>'
                    for i, s in enumerate(series))
    return (f'<div style="display:flex;flex-wrap:wrap;gap:4px 14px;font-size:12px;'
            f'color:var(--chart-text-strong,{SOFT});margin-top:6px">{items}</div>')


def _cartesian(rows, x, series, kind) -> str:
    W, H, L, R, T = 640, 300, 56, 16, 12
    n = len(rows)
    rotate = kind == "bar" and n > 6
    B = 70 if rotate else 34
    vals = [v for r in rows for s in series if (v := _num(r.get(s))) is not None]
    if not vals:
        return f'<p style="color:var(--chart-text,{FAINT});font-size:13px">No numeric values to plot.</p>'
    lo, hi = min(0.0, min(vals)), max(0.0, max(vals))
    ticks = nice_ticks(lo, hi)
    lo, hi = ticks[0], ticks[-1]
    pw, ph = W - L - R, H - T - B

    def yy(v: float) -> float:
        return T + ph - (v - lo) / (hi - lo) * ph

    out = [f'<svg viewBox="0 0 {W} {H}" role="img" class="chart" style="{SVG}">']
    for t in ticks:
        out.append(f'<line x1="{L}" x2="{W - R}" y1="{yy(t):.1f}" y2="{yy(t):.1f}" style="stroke:var(--chart-grid,{GRID})"/>'
                   f'<text x="{L - 6}" y="{yy(t) + 4:.1f}" text-anchor="end" style="{TICK}">{esc(tick_label(t))}</text>')
    every = max(1, math.ceil(n / (16 if rotate else 10)))
    if kind == "bar":
        band = pw / n
        bw = min(24.0, band * 0.8 / len(series))
        for i, r in enumerate(rows):
            cx = L + band * (i + 0.5)
            x0 = cx - bw * len(series) / 2
            for j, s in enumerate(series):
                v = _num(r.get(s))
                if v is None:
                    continue
                top, base = yy(max(v, 0)), yy(min(v, 0))
                out.append(f'<rect x="{x0 + j * bw + 1:.1f}" y="{top:.1f}" width="{max(bw - 2, 1):.1f}" '
                           f'height="{max(base - top, 0.5):.1f}" rx="3" style="fill:var(--series-{j + 1},{SERIES[j]})">'
                           f'<title>{esc(str(r.get(x)))} · {esc(s)}: {esc(fmt_num(r.get(s)))}</title></rect>')
            if i % every == 0:
                label = esc(tick_label(r.get(x), 14))
                if rotate:
                    out.append(f'<text transform="translate({cx:.1f},{H - B + 14}) rotate(-35)" text-anchor="end" '
                               f'style="{TICK}">{label}</text>')
                else:
                    out.append(f'<text x="{cx:.1f}" y="{H - B + 18}" text-anchor="middle" style="{TICK}">{label}</text>')
    else:  # line / area
        step = pw / max(n - 1, 1)
        for j, s in enumerate(series):
            pts = [(L + i * step, yy(v)) for i, r in enumerate(rows) if (v := _num(r.get(s))) is not None]
            if not pts:
                continue
            path = " ".join(f"{px:.1f},{py:.1f}" for px, py in pts)
            if kind == "area":
                out.append(f'<polygon points="{pts[0][0]:.1f},{yy(max(lo, 0)):.1f} {path} '
                           f'{pts[-1][0]:.1f},{yy(max(lo, 0)):.1f}" opacity="0.12" style="fill:var(--series-{j + 1},{SERIES[j]})"/>')
            out.append(f'<polyline points="{path}" fill="none" style="stroke:var(--series-{j + 1},{SERIES[j]})" stroke-width="2" '
                       f'stroke-linejoin="round" stroke-linecap="round"/>')
            if n <= 40:
                out += [f'<circle cx="{px:.1f}" cy="{py:.1f}" r="2.5" style="fill:var(--series-{j + 1},{SERIES[j]})"/>' for px, py in pts]
        for i, r in enumerate(rows):
            if i % every == 0 or i == n - 1:
                out.append(f'<text x="{L + i * step:.1f}" y="{H - B + 18}" text-anchor="middle" style="{TICK}">'
                           f'{esc(tick_label(r.get(x), 12))}</text>')
    out.append(f'<line x1="{L}" x2="{W - R}" y1="{yy(max(lo, 0)):.1f}" y2="{yy(max(lo, 0)):.1f}" stroke="#cfc8b8"/>')
    out.append("</svg>")
    return _legend(series) + "".join(out)


def _hbar(rows, x, series) -> str:
    rows = rows[:30]
    n = len(rows)
    row_h = 28
    W, L, R, T = 640, 150, 24, 8
    H = T + n * row_h + 28
    vals = [v for r in rows for s in series if (v := _num(r.get(s))) is not None]
    if not vals:
        return f'<p style="color:var(--chart-text,{FAINT});font-size:13px">No numeric values to plot.</p>'
    ticks = nice_ticks(min(0.0, min(vals)), max(0.0, max(vals)))
    lo, hi = ticks[0], ticks[-1]
    pw = W - L - R

    def xx(v: float) -> float:
        return L + (v - lo) / (hi - lo) * pw

    out = [f'<svg viewBox="0 0 {W} {H}" role="img" class="chart" style="{SVG}">']
    for t in ticks:
        out.append(f'<line x1="{xx(t):.1f}" x2="{xx(t):.1f}" y1="{T}" y2="{T + n * row_h}" style="stroke:var(--chart-grid,{GRID})"/>'
                   f'<text x="{xx(t):.1f}" y="{T + n * row_h + 16}" text-anchor="middle" style="{TICK}">{esc(tick_label(t))}</text>')
    bh = min(20.0, (row_h - 6) / len(series))
    for i, r in enumerate(rows):
        cy = T + i * row_h + row_h / 2
        out.append(f'<text x="{L - 8}" y="{cy + 4:.1f}" text-anchor="end" style="{TICK}">{esc(tick_label(r.get(x), 22))}</text>')
        y0 = cy - bh * len(series) / 2
        for j, s in enumerate(series):
            v = _num(r.get(s))
            if v is None:
                continue
            a, b = xx(min(v, 0)), xx(max(v, 0))
            out.append(f'<rect x="{a:.1f}" y="{y0 + j * bh + 1:.1f}" width="{max(b - a, 0.5):.1f}" height="{bh - 2:.1f}" '
                       f'rx="3" style="fill:var(--series-{j + 1},{SERIES[j]})"><title>{esc(str(r.get(x)))} · {esc(s)}: {esc(fmt_num(r.get(s)))}</title></rect>')
    out.append("</svg>")
    return _legend(series) + "".join(out)


def _scatter(rows, x, y) -> str:
    pts = [(a, b, r) for r in rows if (a := _num(r.get(x))) is not None and (b := _num(r.get(y))) is not None]
    if not pts:
        return f'<p style="color:var(--chart-text,{FAINT});font-size:13px">No numeric pairs to plot.</p>'
    W, H, L, R, T, B = 640, 300, 56, 16, 12, 34
    xt = nice_ticks(min(p[0] for p in pts), max(p[0] for p in pts))
    yt = nice_ticks(min(p[1] for p in pts), max(p[1] for p in pts))
    pw, ph = W - L - R, H - T - B

    def sx(v):
        return L + (v - xt[0]) / (xt[-1] - xt[0]) * pw

    def sy(v):
        return T + ph - (v - yt[0]) / (yt[-1] - yt[0]) * ph

    out = [f'<svg viewBox="0 0 {W} {H}" role="img" class="chart" style="{SVG}">']
    for t in yt:
        out.append(f'<line x1="{L}" x2="{W - R}" y1="{sy(t):.1f}" y2="{sy(t):.1f}" style="stroke:var(--chart-grid,{GRID})"/>'
                   f'<text x="{L - 6}" y="{sy(t) + 4:.1f}" text-anchor="end" style="{TICK}">{esc(tick_label(t))}</text>')
    for t in xt:
        out.append(f'<text x="{sx(t):.1f}" y="{H - B + 18}" text-anchor="middle" style="{TICK}">{esc(tick_label(t))}</text>')
    for a, b, _ in pts:
        out.append(f'<circle cx="{sx(a):.1f}" cy="{sy(b):.1f}" r="4" stroke-width="1.5" style="fill:var(--series-1,{SERIES[0]});stroke:var(--chart-bg,{SURFACE})">'
                   f'<title>{esc(x)} {esc(fmt_num(a))} · {esc(y)} {esc(fmt_num(b))}</title></circle>')
    out.append(f'<text x="{W - R}" y="{H - 4}" text-anchor="end" style="{AXIS}">{esc(x)} →</text>')
    out.append("</svg>")
    return "".join(out)


def _pie(rows, x, y) -> str:
    items = [(str(r.get(x)), v) for r in rows if (v := _num(r.get(y))) is not None and v > 0][: len(SERIES)]
    total = sum(v for _, v in items)
    if not total:
        return f'<p style="color:var(--chart-text,{FAINT});font-size:13px">No positive values to plot.</p>'
    cx, cy, ro, ri = 130, 130, 110, 62
    out = [f'<div style="display:flex;align-items:center;gap:18px;flex-wrap:wrap"><svg viewBox="0 0 260 260" role="img" class="chart" style="{SVG};max-width:200px">']
    a0 = -math.pi / 2
    for i, (label, v) in enumerate(items):
        a1 = a0 + 2 * math.pi * v / total
        large = 1 if a1 - a0 > math.pi else 0
        if len(items) == 1:
            a1 -= 1e-4
        p = [cx + ro * math.cos(a0), cy + ro * math.sin(a0), cx + ro * math.cos(a1), cy + ro * math.sin(a1),
             cx + ri * math.cos(a1), cy + ri * math.sin(a1), cx + ri * math.cos(a0), cy + ri * math.sin(a0)]
        out.append(f'<path d="M{p[0]:.2f},{p[1]:.2f} A{ro},{ro} 0 {large} 1 {p[2]:.2f},{p[3]:.2f} '
                   f'L{p[4]:.2f},{p[5]:.2f} A{ri},{ri} 0 {large} 0 {p[6]:.2f},{p[7]:.2f} Z" stroke-width="2" '
                   f'style="fill:var(--series-{i + 1},{SERIES[i]});stroke:var(--chart-bg,{SURFACE})"><title>{esc(label)}: {esc(fmt_num(v))}</title></path>')
        a0 = a1
    out.append(f'</svg><ul style="list-style:none;padding:0;margin:0;font-size:13px;color:var(--chart-text-strong,{SOFT})">')
    for i, (label, v) in enumerate(items):
        out.append(f'<li><i style="{DOT};background:var(--series-{i + 1},{SERIES[i]})"></i>{esc(label)} <b>{100 * v / total:.1f}%</b></li>')
    out.append("</ul></div>")
    return "".join(out)


# ----------------------------------------------------------------------
# Markdown (small, safe subset) and tables
# ----------------------------------------------------------------------
def inline_md(text: str) -> str:
    s = esc(text)
    s = re.sub(r"`([^`]+)`", r"<code>\1</code>", s)
    s = re.sub(r"\*\*([^*]+)\*\*", r"<strong>\1</strong>", s)
    s = re.sub(r"(?<![*\w])\*([^*\n]+)\*(?!\*)", r"<em>\1</em>", s)
    return s


def markdown(text: str) -> str:
    out: list[str] = []
    lines = (text or "").strip().splitlines()
    i = 0
    while i < len(lines):
        line = lines[i].rstrip()
        if not line.strip():
            i += 1
            continue
        if line.lstrip().startswith("|"):
            block = []
            while i < len(lines) and lines[i].lstrip().startswith("|"):
                block.append(lines[i].strip().strip("|"))
                i += 1
            cells = [[c.strip() for c in b.split("|")] for b in block if not re.match(r"^[\s|:-]+$", b)]
            if cells:
                head, body = cells[0], cells[1:]
                out.append('<table class="data"><thead><tr>' + "".join(f"<th>{inline_md(c)}</th>" for c in head)
                           + "</tr></thead><tbody>" + "".join(
                               "<tr>" + "".join(f"<td>{inline_md(c)}</td>" for c in r) + "</tr>" for r in body)
                           + "</tbody></table>")
            continue
        h = re.match(r"^(#{1,4})\s+(.*)$", line)
        if h:
            level = min(len(h.group(1)) + 1, 4)
            out.append(f"<h{level}>{inline_md(h.group(2))}</h{level}>")
            i += 1
            continue
        lm = re.match(r"^\s*([-*•]|\d+[.)])\s+(.*)$", line)
        if lm:
            ordered = lm.group(1)[0].isdigit()
            items = []
            while i < len(lines):
                m = re.match(r"^\s*([-*•]|\d+[.)])\s+(.*)$", lines[i])
                if not m or m.group(1)[0].isdigit() != ordered:
                    break
                items.append(f"<li>{inline_md(m.group(2))}</li>")
                i += 1
            tag = "ol" if ordered else "ul"
            out.append(f"<{tag}>{''.join(items)}</{tag}>")
            continue
        para = [line.strip()]
        i += 1
        while i < len(lines) and lines[i].strip() and not re.match(r"^(\s*([-*•]|\d+[.)])\s|#{1,4}\s|\s*\|)", lines[i]):
            para.append(lines[i].strip())
            i += 1
        out.append(f"<p>{inline_md(' '.join(para))}</p>")
    return "\n".join(out)


def table_html(columns: list[str], rows: Iterable[list], limit: int = 50) -> str:
    rows = list(rows)
    head = "".join(f"<th>{esc(str(c))}</th>" for c in columns)
    body = "".join("<tr>" + "".join(
        f'<td class="{"num" if _num(v) is not None and not isinstance(v, str) else ""}">{esc(fmt_num(v))}</td>'
        for v in r) + "</tr>" for r in rows[:limit])
    more = f'<p style="color:var(--chart-text,{FAINT});font-size:13px">Showing {limit} of {len(rows)} rows.</p>' if len(rows) > limit else ""
    return f'<div class="scroll"><table class="data"><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table></div>{more}'


# ----------------------------------------------------------------------
# Document
# ----------------------------------------------------------------------
CSS = f"""
:root {{ color-scheme: light; }}
* {{ box-sizing: border-box; }}
body {{ margin: 0; background: #f6f4ee; color: {INK}; font: 15px/1.6 -apple-system, BlinkMacSystemFont, "Segoe UI",
  Inter, Roboto, "Helvetica Neue", Arial, sans-serif; }}
main {{ max-width: 880px; margin: 0 auto; padding: 48px 28px 64px; }}
h1, h2, h3 {{ font-family: Georgia, "Iowan Old Style", "Times New Roman", serif; font-weight: 500; letter-spacing: -0.01em;
  color: {INK}; }}
h1 {{ font-size: 2.1rem; line-height: 1.15; margin: 6px 0 10px; }}
h2 {{ font-size: 1.45rem; line-height: 1.3; margin: 4px 0 16px; }}
h3 {{ font-size: 1.1rem; margin: 22px 0 8px; }}
h4 {{ font-size: .95rem; margin: 16px 0 6px; }}
.eyebrow {{ color: #4d6b45; font-size: 12px; font-weight: 600; letter-spacing: .08em; text-transform: uppercase; }}
.meta, .muted {{ color: {FAINT}; font-size: 13px; }}
.card {{ background: {SURFACE}; border: 1px solid #e6e0d3; border-radius: 16px; padding: 24px 26px; margin: 22px 0;
  box-shadow: 0 1px 2px rgba(60,50,30,.04); }}
.question {{ color: {SOFT}; font-size: 13px; margin: 0 0 4px; }}
.question b {{ color: {INK}; }}
.banner {{ background: #fbefe8; color: #9a3f17; border-radius: 10px; padding: 8px 12px; font-size: 13px; margin-bottom: 12px; }}
ol.findings {{ padding-left: 0; list-style: none; counter-reset: f; }}
ol.findings li {{ counter-increment: f; position: relative; padding-left: 36px; margin: 10px 0; color: {SOFT}; }}
ol.findings li::before {{ content: counter(f); position: absolute; left: 0; top: 1px; width: 24px; height: 24px;
  border-radius: 50%; background: #eef3ea; color: #4d6b45; font: 600 13px/24px Georgia, serif; text-align: center; }}
.ev {{ font: 11px ui-monospace, SFMono-Regular, Menlo, monospace; color: {FAINT}; border: 1px solid #e6e0d3;
  border-radius: 4px; padding: 0 4px; margin-left: 4px; }}
.charts {{ display: grid; gap: 16px; grid-template-columns: repeat(auto-fit, minmax(340px, 1fr)); margin: 18px 0; }}
figure {{ margin: 0; border: 1px solid #ece6da; border-radius: 12px; padding: 14px; background: #fff; break-inside: avoid; }}
figcaption {{ font-size: 14px; font-weight: 600; margin-bottom: 2px; }}
figcaption span {{ display: block; font-weight: 400; color: {FAINT}; font-size: 12px; }}
svg.chart {{ width: 100%; height: auto; display: block; margin-top: 6px; }}
.tick {{ font-size: 11px; fill: {FAINT}; }} .axis {{ font-size: 11px; fill: {SOFT}; }}
.legend {{ display: flex; flex-wrap: wrap; gap: 4px 14px; font-size: 12px; color: {SOFT}; margin-top: 6px; }}
.legend i, .pie-keys i {{ display: inline-block; width: 9px; height: 9px; border-radius: 50%; margin-right: 6px; }}
.pie {{ display: flex; align-items: center; gap: 18px; flex-wrap: wrap; }} .pie-svg {{ max-width: 200px; }}
.pie-keys {{ list-style: none; padding: 0; margin: 0; font-size: 13px; color: {SOFT}; }} .pie-keys b {{ color: {INK}; margin-left: 4px; }}
details {{ margin-top: 8px; }} summary {{ cursor: pointer; color: {SOFT}; font-size: 13px; }}
.scroll {{ overflow-x: auto; }}
table.data {{ border-collapse: collapse; width: 100%; font-size: 12.5px; margin: 8px 0; }}
table.data th {{ text-align: left; color: {FAINT}; font-weight: 600; border-bottom: 1px solid #e6e0d3; padding: 5px 8px; }}
table.data td {{ border-bottom: 1px solid #f0ebe0; padding: 5px 8px; white-space: nowrap; }}
td.num {{ text-align: right; font-variant-numeric: tabular-nums; }}
.details {{ color: {SOFT}; }} .details strong {{ color: {INK}; }}
.caveats {{ background: #f3f0e8; border-radius: 12px; padding: 12px 16px; margin-top: 18px; font-size: 14px; color: {SOFT}; }}
.caveats h4 {{ margin: 0 0 4px; font-size: 11px; letter-spacing: .06em; text-transform: uppercase; color: {FAINT}; }}
.caveats ul {{ margin: 0; padding-left: 18px; }}
.check {{ font-size: 12.5px; margin-top: 14px; }} .ok {{ color: #3f6a37; }} .warn {{ color: #9a3f17; }}
pre {{ background: #f6f4ee; border: 1px solid #ece6da; border-radius: 8px; padding: 10px 12px; font: 12px/1.5 ui-monospace,
  SFMono-Regular, Menlo, monospace; white-space: pre-wrap; word-break: break-word; color: {SOFT}; }}
code {{ font: .88em ui-monospace, SFMono-Regular, Menlo, monospace; background: #f1ede3; border-radius: 4px; padding: 1px 4px; }}
.notice {{ text-align: center; color: {FAINT}; font-size: 12.5px; margin: 26px 0; }}
footer {{ color: {FAINT}; font-size: 12px; margin-top: 36px; border-top: 1px solid #e6e0d3; padding-top: 14px; }}
@media print {{ body {{ background: #fff; }} main {{ padding: 0; }} .card {{ box-shadow: none; break-inside: auto; }}
  details {{ display: block; }} details > * {{ display: block; }} }}
"""


def _queries_in(turn: dict) -> list[dict]:
    purposes = {e["id"]: e.get("input", {}).get("purpose", "") for e in turn.get("events", []) if e.get("kind") == "tool_call"}
    out = []
    for e in turn.get("events", []):
        if e.get("kind") == "tool_result" and e.get("result"):
            out.append({**e["result"], "purpose": purposes.get(e["id"], "")})
    return out


def _turn_html(turn: dict) -> str:
    if turn.get("kind") == "notice":
        return f'<p class="notice">{esc(turn.get("text", ""))}</p>'
    events = turn.get("events", [])
    rep_ev = next((e for e in events if e.get("kind") == "report"), None)
    done = next((e for e in events if e.get("kind") == "done"), {})
    parts = ['<section class="card">', f'<p class="question">Question · <b>{esc(turn.get("question", ""))}</b></p>']
    if rep_ev:
        r, g = rep_ev["report"], rep_ev.get("grounding", {})
        if not r.get("answerable", True):
            parts.append('<div class="banner">The data can’t fully answer this question.</div>')
        parts.append(f"<h2>{inline_md(r.get('headline', ''))}</h2>")
        if r.get("drivers"):
            parts.append('<ol class="findings">' + "".join(
                f"<li>{inline_md(d.get('finding', ''))}"
                + "".join(f'<span class="ev">{esc(x)}</span>' for x in d.get("evidence", [])) + "</li>"
                for d in r["drivers"]) + "</ol>")
        charts = rep_ev.get("charts", [])
        if charts:
            parts.append('<div class="charts">')
            for c in charts:
                cols = list((c.get("data") or [{}])[0].keys())
                parts.append(
                    f'<figure><figcaption>{esc(c.get("title", ""))}<span>{esc(c.get("y_label") or ", ".join(c.get("y", [])))}'
                    f' · from {esc(c.get("result_id", ""))}</span></figcaption>{svg_chart(c)}'
                    f'<details><summary>Data</summary>{table_html(cols, [list(d.values()) for d in c.get("data", [])])}</details>'
                    "</figure>")
            parts.append("</div>")
        if r.get("details"):
            parts.append(f'<div class="details">{markdown(r["details"])}</div>')
        if r.get("caveats"):
            parts.append('<div class="caveats"><h4>Caveats &amp; definitions</h4><ul>'
                         + "".join(f"<li>{inline_md(c)}</li>" for c in r["caveats"]) + "</ul></div>")
        if g:
            if g.get("ok"):
                msg = (f"All {len(g.get('checked', []))} numbers were traced to query results."
                       if g.get("checked") else "No numbers to check.")
                parts.append(f'<p class="check ok">✓ {msg}</p>')
            else:
                parts.append(f'<p class="check warn">⚠ Not traced to a query result: {esc(", ".join(g.get("ungrounded", [])))}</p>')
    elif done.get("final_text"):
        parts.append(f'<div class="details">{markdown(done["final_text"])}</div>')
    else:
        err = next((e.get("message") for e in events if e.get("kind") == "error"), "No answer was produced.")
        parts.append(f'<p style="color:var(--chart-text,{FAINT});font-size:13px">{esc(err)}</p>')

    qs = _queries_in(turn)
    if qs:
        parts.append(f"<details><summary>How this was calculated · {len(qs)} quer{'y' if len(qs) == 1 else 'ies'}</summary>")
        for q in qs:
            parts.append(f'<h4>{esc(q["id"])}{" · " + esc(q["purpose"]) if q["purpose"] else ""}</h4>')
            if q.get("sql"):
                parts.append(f"<pre>{esc(q['sql'])}</pre>")
            parts.append(table_html(q.get("columns", []), q.get("rows", []), limit=10))
        parts.append("</details>")
    if done:
        parts.append(f'<p class="meta">{done.get("tool_calls", 0)} steps · {esc(str(done.get("model", "")))}</p>')
    parts.append("</section>")
    return "\n".join(parts)


def render_report(*, title: str, dataset: str, tables: list[dict], turns: list[dict],
                  generated: datetime | None = None) -> str:
    generated = generated or datetime.now()
    reports = [e["report"] for t in turns for e in t.get("events", []) if e.get("kind") == "report"]
    heading = (reports[0].get("title") if len(turns) == 1 and reports and reports[0].get("title") else None) or title
    models = sorted({t.get("model") for t in turns if t.get("model")})
    data_rows = "".join(
        f"<tr><td><code>{esc(t['table'])}</code></td><td>{esc(t.get('source') or '')}</td>"
        f'<td class="num">{t["rows"]:,}</td><td class="num">{len(t["columns"])}</td></tr>' for t in tables)
    body = "\n".join(_turn_html(t) for t in turns) or f'<p style="color:var(--chart-text,{FAINT});font-size:13px">No questions answered yet.</p>'
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="generator" content="AI Data Analyst">
<title>{esc(heading)}</title>
<style>{CSS}</style>
</head>
<body>
<main>
<header>
<div class="eyebrow">Data analysis report</div>
<h1>{esc(heading)}</h1>
<div class="meta">{esc(dataset)} · {generated:%d %b %Y, %H:%M}{" · " + esc(", ".join(models)) if models else ""}</div>
</header>
<section class="card">
<h3 style="margin-top:0">Data used</h3>
<div class="scroll"><table class="data"><thead><tr><th>Table</th><th>Source</th><th>Rows</th><th>Columns</th></tr></thead>
<tbody>{data_rows}</tbody></table></div>
</section>
{body}
<footer>Generated by AI Data Analyst. Every chart is drawn from a stored query result; the SQL behind each answer is
listed under “How this was calculated”. Check important numbers before acting on them.</footer>
</main>
</body>
</html>
"""


# ----------------------------------------------------------------------
# Agent-authored reports: placeholders, sanitising, text for the number check
# ----------------------------------------------------------------------
PLACEHOLDER = re.compile(r"\{\{\s*(chart|table)\s*:\s*([A-Za-z0-9_]+)((?:\s+[a-z_]+=[^\s}]+)*)\s*\}\}")


def placeholders(doc: str) -> list[tuple[str, str]]:
    return [(m.group(1), m.group(2)) for m in PLACEHOLDER.finditer(doc)]


def expand_placeholders(doc: str, assets: dict) -> str:
    """{{chart:c1}} -> inline SVG chart; {{table:q2 limit=20}} -> HTML table (from saved assets)."""
    def sub(m: re.Match) -> str:
        kind, key, opts = m.group(1), m.group(2), dict(o.split("=", 1) for o in m.group(3).split())
        a = assets.get(f"{kind}:{key}")
        if a is None:
            return f"<!-- missing {kind} {esc(key)} -->"
        if kind == "chart":
            return f'<div class="ai-chart" data-chart="{esc(key)}">{svg_chart(a)}</div>'
        limit = int(opts.get("limit", 50)) if str(opts.get("limit", "50")).isdigit() else 50
        return f'<div class="ai-table" data-result="{esc(key)}">{_plain_table(a["columns"], a["rows"], limit)}</div>'
    return PLACEHOLDER.sub(sub, doc)


def _plain_table(columns: list[str], rows: list[list], limit: int) -> str:
    """A table with no classes or inline colours, so the report's own CSS styles it."""
    head = "".join(f"<th>{esc(str(c))}</th>" for c in columns)
    num = ' class="num"'
    body = "".join("<tr>" + "".join(
        f'<td{num if _num(v) is not None and not isinstance(v, str) else ""}>{esc(fmt_num(v))}</td>'
        for v in r) + "</tr>" for r in rows[:limit])
    return f'<table><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table>'


_DROP_WITH_CONTENT = {"script", "iframe", "object", "embed", "noscript", "template", "frame", "frameset",
                      "applet", "foreignobject"}
_DROP_TAG = {"link", "base", "form", "input", "textarea", "select", "option", "portal", "param"}
_URL_ATTRS = {"href", "src", "xlink:href", "action", "formaction", "srcset", "poster", "background", "data", "ping"}
_VOID = {"area", "br", "col", "hr", "img", "meta", "source", "track", "wbr", "circle", "rect", "line", "path",
         "polyline", "polygon", "ellipse", "stop", "use"}


def _safe_css(css: str) -> str:
    css = re.sub(r"@import[^;]*;?", "", css, flags=re.I)
    css = re.sub(r"expression\s*\(", "(", css, flags=re.I)
    css = re.sub(r"url\(\s*(['\"]?)(?!data:image/|#)[^)]*\)", "none", css, flags=re.I)
    return css.replace("</", "<\\/")


class _Sanitizer(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=False)
        self.out: list[str] = []
        self.skip = 0
        self.tag_stack: list[str] = []

    def _attrs(self, tag: str, attrs) -> str:
        keep = []
        for k, v in attrs:
            k = k.lower()
            v = v or ""
            if k.startswith("on") or k in ("srcdoc", "formaction"):
                continue
            if k in _URL_ATTRS:
                val = v.strip().lower()
                ok = val.startswith("#") or val.startswith("data:image/") or (
                    tag == "a" and k == "href" and val.startswith(("https://", "http://", "mailto:")))
                if not ok:
                    continue
            if k == "style":
                v = _safe_css(v)
            if tag == "meta" and k == "http-equiv":
                continue
            keep.append(f' {k}="{esc(v, quote=True)}"')
        if tag == "a" and any(k == "href" for k, _ in attrs):
            keep.append(' rel="noopener noreferrer" target="_blank"')
        return "".join(keep)

    def handle_starttag(self, tag, attrs):
        t = tag.lower()
        if self.skip or t in _DROP_WITH_CONTENT:
            if t in _DROP_WITH_CONTENT:
                self.skip += 1
            return
        if t in _DROP_TAG:
            return
        self.out.append(f"<{t}{self._attrs(t, attrs)}>")

    def handle_startendtag(self, tag, attrs):
        t = tag.lower()
        if self.skip or t in _DROP_WITH_CONTENT or t in _DROP_TAG:
            return
        self.out.append(f"<{t}{self._attrs(t, attrs)}/>")

    def handle_endtag(self, tag):
        t = tag.lower()
        if t in _DROP_WITH_CONTENT:
            self.skip = max(0, self.skip - 1)
            return
        if self.skip or t in _DROP_TAG:
            return
        self.out.append(f"</{t}>")

    def handle_data(self, data):
        if self.skip:
            return
        if self.cdata_elem == "style":
            self.out.append(_safe_css(data))
        elif self.cdata_elem:
            self.out.append(data)
        else:
            self.out.append(data.replace("<", "&lt;"))

    def handle_entityref(self, name):
        if not self.skip:
            self.out.append(f"&{name};")

    def handle_charref(self, name):
        if not self.skip:
            self.out.append(f"&#{name};")

    def handle_comment(self, data):
        pass

    def handle_decl(self, decl):
        if not self.skip and decl.lower().startswith("doctype"):
            self.out.append(f"<!{decl}>")

    def handle_pi(self, data):
        pass


def sanitize_html(doc: str) -> str:
    p = _Sanitizer()
    p.feed(doc)
    p.close()
    return "".join(p.out)


def finish_document(doc: str, title: str) -> str:
    """Make sure the model's HTML is a whole document with a charset and a title."""
    body = doc.strip()
    if not re.search(r"<html[\s>]", body, re.I):
        body = (f'<!DOCTYPE html>\n<html lang="en"><head><meta charset="utf-8">'
                f'<meta name="viewport" content="width=device-width, initial-scale=1"><title>{esc(title)}</title>'
                f"</head><body>{body}</body></html>")
    elif not re.match(r"<!doctype", body, re.I):
        body = "<!DOCTYPE html>\n" + body
    if not re.search(r"<meta[^>]+charset", body, re.I):
        body = re.sub(r"<head([^>]*)>", r'<head\1><meta charset="utf-8">', body, count=1, flags=re.I)
    return body


def build_agent_report(raw: str, title: str, assets: dict) -> str:
    """Placeholders -> charts/tables, then sanitise. Charts are inserted before sanitising and
    contain only safe SVG, so they pass through unchanged."""
    return sanitize_html(finish_document(expand_placeholders(raw, assets), title))


CSP = ("default-src 'none'; style-src 'unsafe-inline'; img-src data:; font-src data:; "
       "base-uri 'none'; form-action 'none'; frame-ancestors 'self'")


class _Text(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.parts: list[str] = []
        self.hidden = 0

    def handle_starttag(self, tag, attrs):
        if tag in ("style", "script", "head", "svg"):
            self.hidden += 1

    def handle_endtag(self, tag):
        if tag in ("style", "script", "head", "svg"):
            self.hidden = max(0, self.hidden - 1)

    def handle_data(self, data):
        if not self.hidden:
            self.parts.append(data)


def visible_text(doc: str) -> str:
    """The words a reader sees, minus placeholders (their numbers come from the data)."""
    p = _Text()
    p.feed(PLACEHOLDER.sub(" ", doc))
    return re.sub(r"[ \t]+", " ", "\n".join(p.parts))
