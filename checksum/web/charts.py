"""Charts as inline SVG, drawn on the server (the app runs no JavaScript). Colors come from CSS classes so charts follow
the light/dark theme; every bar and point has an SVG <title>, which browsers show as a tooltip on hover."""
from __future__ import annotations

from markupsafe import Markup, escape


def money(cents: int | None) -> str:
    if cents is None:
        return "n/a"
    sign = "-" if cents < 0 else ""
    return f"{sign}${abs(cents) // 100:,}.{abs(cents) % 100:02d}"


def short_money(cents: float) -> str:
    v = abs(cents) / 100
    sign = "-" if cents < 0 else ""
    if v >= 1_000_000:
        return f"{sign}${v / 1_000_000:.1f}M"
    if v >= 1000:
        return f"{sign}${v / 1000:.0f}k" if v >= 10_000 else f"{sign}${v / 1000:.1f}k"
    return f"{sign}${v:.0f}"


def _ticks(lo: float, hi: float, n: int = 4) -> list[float]:
    """Round axis ticks covering lo..hi (both may be 0)."""
    span = (hi - lo) or abs(hi) or 100
    raw = span / n
    mag = 10 ** (len(str(int(raw))) - 1) if raw >= 1 else 1
    step = next(s * mag for s in (1, 2, 2.5, 5, 10) if s * mag >= raw)
    start = (lo // step) * step
    out, v = [], start
    while v < hi + step * 0.999:
        out.append(v)
        v += step
    return out if len(out) > 1 else [start, start + step]


def _attr(v: float) -> str:
    return f"{v:.1f}"


def bars(labels: list[str], series: list[tuple[str, str, list[int | None]]], *, line: tuple[str, str, list[int]] | None = None,
         marks: set[int] | None = None, highlight: int | None = None, title: str = "", height: int = 240,
         width: int = 760, lines: list[tuple[str, str, list[int | None]]] | None = None) -> Markup:
    """Grouped bars per label (e.g. income and spending per month), optional line overlay (e.g. net).
    marks: indexes of labels to flag (drawn with a dashed outline, e.g. partial months).
    highlight: the index of the label being looked at (shaded behind its bars, label in bold)."""
    pad_l, pad_r, pad_t, pad_b = 56, 12, 14, 30
    all_lines = ([line] if line else []) + list(lines or [])
    vals = [v for _, _, vs in series for v in vs if v is not None] + [v for _, _, vs in all_lines for v in vs if v is not None] + [0]
    lo, hi = min(vals), max(vals)
    ticks = _ticks(lo, hi)
    lo, hi = min(ticks[0], lo), max(ticks[-1], hi)
    ih, iw = height - pad_t - pad_b, width - pad_l - pad_r
    y = lambda v: pad_t + ih - (v - lo) / ((hi - lo) or 1) * ih
    n = max(1, len(labels))
    group = iw / n
    bw = min(26.0, group * 0.72 / max(1, len(series)))
    out = [f'<svg class="chart" viewBox="0 0 {width} {height}" role="img" aria-label="{escape(title)}" preserveAspectRatio="xMidYMid meet">']
    if title:
        out.append(f"<title>{escape(title)}</title>")
    for t in ticks:
        out.append(f'<line class="grid" x1="{pad_l}" x2="{width - pad_r}" y1="{_attr(y(t))}" y2="{_attr(y(t))}"/>'
                   f'<text class="axis" x="{pad_l - 8}" y="{_attr(y(t) + 4)}" text-anchor="end">{escape(short_money(t))}</text>')
    out.append(f'<line class="zero" x1="{pad_l}" x2="{width - pad_r}" y1="{_attr(y(0))}" y2="{_attr(y(0))}"/>')
    for i, lab in enumerate(labels):
        gx = pad_l + i * group + (group - bw * len(series)) / 2
        if i == highlight:
            out.append(f'<rect class="hl" x="{_attr(pad_l + i * group + 1)}" y="{pad_t - 6}" width="{_attr(group - 2)}" '
                       f'height="{ih + 6}" rx="8"/>')
        if marks and i in marks:
            out.append(f'<rect class="mark" x="{_attr(pad_l + i * group + 2)}" y="{pad_t}" width="{_attr(group - 4)}" height="{ih}" rx="6"/>')
        for j, (name, css, vs) in enumerate(series):
            v = vs[i]
            if v is None:
                continue
            top, bot = sorted((y(v), y(0)))
            out.append(f'<rect class="bar {css}" x="{_attr(gx + j * bw)}" y="{_attr(top)}" width="{_attr(bw - 2)}" '
                       f'height="{_attr(max(bot - top, 1))}" rx="3"><title>{escape(lab)} · {escape(name)}: {escape(money(v))}</title></rect>')
        if n > 12 and i % -(-n // 12) and i != highlight:
            continue  # many bars: label every few, so the labels don't overlap
        out.append(f'<text class="axis{" hl-label" if i == highlight else ""}" x="{_attr(pad_l + i * group + group / 2)}" y="{height - 9}" text-anchor="middle">'
                   f'{escape(lab)}{"*" if marks and i in marks else ""}</text>')
    for name, css, vs in all_lines:  # None leaves a gap (e.g. a rolling average before there's enough history)
        pts = [(i, pad_l + i * group + group / 2, None if v is None else y(v), v) for i, v in enumerate(vs)]
        run: list[tuple] = []
        for p in pts + [(None, 0, None, None)]:
            if p[2] is None:
                if len(run) > 1:
                    out.append(f'<polyline class="line {css}" points="{" ".join(f"{_attr(px)},{_attr(py)}" for _, px, py, _ in run)}"/>')
                run = []
            else:
                run.append(p)
        dot = 4 if len(vs) <= 36 else 0  # dense charts: the line alone
        for i, px, py, v in pts:
            if py is not None:
                out.append(f'<circle class="dot {css}" cx="{_attr(px)}" cy="{_attr(py)}" r="{dot or 2.5}"><title>{escape(labels[i])} · '
                           f'{escape(name)}: {escape(money(v))}</title></circle>')
    out.append("</svg>")
    return Markup("".join(out))


def lines(labels: list[str], series: list[tuple[str, str, list[int | None]]], *, title: str = "", height: int = 230,
          width: int = 760) -> Markup:
    """One line per series over the labels; None leaves a gap."""
    pad_l, pad_r, pad_t, pad_b = 56, 12, 14, 30
    vals = [v for _, _, vs in series for v in vs if v is not None] + [0]
    ticks = _ticks(min(vals), max(vals))
    lo, hi = min(ticks[0], min(vals)), max(ticks[-1], max(vals))
    ih, iw = height - pad_t - pad_b, width - pad_l - pad_r
    y = lambda v: pad_t + ih - (v - lo) / ((hi - lo) or 1) * ih
    x = lambda i: pad_l + (iw / max(1, len(labels) - 1)) * i if len(labels) > 1 else pad_l + iw / 2
    out = [f'<svg class="chart" viewBox="0 0 {width} {height}" role="img" aria-label="{escape(title)}" preserveAspectRatio="xMidYMid meet">']
    if title:
        out.append(f"<title>{escape(title)}</title>")
    for t in ticks:
        out.append(f'<line class="grid" x1="{pad_l}" x2="{width - pad_r}" y1="{_attr(y(t))}" y2="{_attr(y(t))}"/>'
                   f'<text class="axis" x="{pad_l - 8}" y="{_attr(y(t) + 4)}" text-anchor="end">{escape(short_money(t))}</text>')
    for i, lab in enumerate(labels):
        out.append(f'<text class="axis" x="{_attr(x(i))}" y="{height - 9}" text-anchor="middle">{escape(lab)}</text>')
    for name, css, vs in series:
        seg: list[str] = []
        for i, v in enumerate(vs + [None]):
            if v is None:
                if len(seg) > 1:
                    out.append(f'<polyline class="line {css}" points="{" ".join(seg)}"/>')
                seg = []
            else:
                seg.append(f"{_attr(x(i))},{_attr(y(v))}")
        for i, v in enumerate(vs):
            if v is not None:
                out.append(f'<circle class="dot {css}" cx="{_attr(x(i))}" cy="{_attr(y(v))}" r="3.5"><title>{escape(labels[i])} · '
                           f'{escape(name)}: {escape(money(v))}</title></circle>')
    out.append("</svg>")
    return Markup("".join(out))


def spark(values: list[int | None], *, css: str = "s-accent", width: int = 120, height: int = 30, label: str = "") -> Markup:
    """A tiny trend line; the last point is emphasized."""
    pts = [(i, v) for i, v in enumerate(values) if v is not None]
    if not pts:
        return Markup("")
    lo, hi = min(0, min(v for _, v in pts)), max(v for _, v in pts) or 1
    x = lambda i: 3 + (width - 6) * (i / max(1, len(values) - 1))
    y = lambda v: height - 3 - (v - lo) / ((hi - lo) or 1) * (height - 6)
    poly = " ".join(f"{_attr(x(i))},{_attr(y(v))}" for i, v in pts)
    li, lv = pts[-1]
    return Markup(f'<svg class="spark" viewBox="0 0 {width} {height}" width="{width}" height="{height}" role="img" '
                  f'aria-label="{escape(label)}"><polyline class="line {css}" points="{poly}"/>'
                  f'<circle class="dot {css}" cx="{_attr(x(li))}" cy="{_attr(y(lv))}" r="2.8"/>'
                  f'<title>{escape(label)}</title></svg>')


def meter(value: int, total: int, *, css: str = "s-accent", label: str = "") -> Markup:
    """A horizontal share bar (value out of total), sized by SVG attributes because the CSP forbids inline styles."""
    pct = 0 if total <= 0 else max(0.0, min(100.0, value * 100 / total))
    return Markup(f'<svg class="meter" viewBox="0 0 100 8" preserveAspectRatio="none" role="img" aria-label="{escape(label)}">'
                  f'<rect class="track" width="100" height="8" rx="4"/><rect class="fill {css}" width="{pct:.2f}" height="8" rx="4"/>'
                  f'<title>{escape(label)}</title></svg>')


def stack(parts: list[tuple[int, str, str]], *, label: str = "") -> Markup:
    """One bar split into parts [(value, css class, label)], e.g. spending by bucket. Negative parts are left out."""
    parts = [(v, css, lab) for v, css, lab in parts if v > 0]
    total = sum(v for v, _, _ in parts) or 1
    out = [f'<svg class="stack" viewBox="0 0 100 10" preserveAspectRatio="none" role="img" aria-label="{escape(label)}">',
           '<rect class="track" width="100" height="10" rx="5"/>']
    x = 0.0
    for v, css, lab in parts:
        w = v * 100 / total
        out.append(f'<rect class="seg {css}" x="{x:.2f}" width="{max(w - 0.4, 0):.2f}" height="10"><title>{escape(lab)}</title></rect>')
        x += w
    out.append(f"<title>{escape(label)}</title></svg>")
    return Markup("".join(out))
