# /// script
# requires-python = ">=3.12"
# dependencies = ["fonttools==4.69.1", "brotli==1.2.1"]
# ///
"""Render data.json into theme-aware SVGs and README.md, plus preview.html to check it locally.

Text is outlined to paths so GitHub can't swap fonts or clip it. Relative dates ("shipped 3 days
ago", the cadence window) are worked out at build time from data.json's dates.
"""

import datetime as dt
import html
import json
import re
import tomllib
from dataclasses import dataclass
from pathlib import Path

from fontTools.pens.svgPathPen import SVGPathPen
from fontTools.pens.transformPen import TransformPen
from fontTools.ttLib import TTFont
from fontTools.varLib.instancer import instantiateVariableFont

ROOT = Path(__file__).parent
OUT = ROOT / "img"
FONTS = ROOT / "fonts"
EASE = "cubic-bezier(.16,1,.3,1)"
LANG = {
    "TypeScript": "#3178c6",
    "Python": "#3572A5",
    "JavaScript": "#f1e05a",
    "CSS": "#663399",
    "HTML": "#e34c26",
    "Astro": "#ff5a03",
    "Svelte": "#ff3e00",
    "Shell": "#89e051",
    "GLSL": "#5686a5",
    "Lua": "#000080",
    "PowerShell": "#012456",
    "HCL": "#844FBA",
    "Just": "#384d54",
}
OTHER = "#8b949e"
NARROW = "(max-width: 600px)"

THEME = """
.bg{fill:#0d1117}.edge{stroke:#3d444d}.ink{fill:#f0f6fc}.mute{fill:#9198a1}.faint{fill:#ffffff1f}
.acc{fill:#5eead4}.a0{stop-color:#5eead4}.a1{stop-color:#818cf8}.chip{fill:#ffffff08;stroke:#ffffff33}
@media (prefers-color-scheme:light){
.bg{fill:#ffffff}.edge{stroke:#d1d9e0}.ink{fill:#1f2328}.mute{fill:#59636e}.faint{fill:#1f23281f}
.acc{fill:#0f766e}.a0{stop-color:#0d9488}.a1{stop-color:#4f46e5}.chip{fill:#1f232806;stroke:#1f23283a}}
@media (prefers-reduced-motion:reduce){*{animation:none!important}}
"""
# Bars light up left to right from a dim, shorter start; the first frame still shows every week.
GROW = (
    f".grow{{transform-box:fill-box;transform-origin:bottom;animation:grow .9s {EASE} backwards}}"
    "@keyframes grow{from{opacity:.5;transform:scaleY(.6)}}"
)


class Font:
    def __init__(self, tag: str, path: Path, wght: int | None = None) -> None:
        self.tag = tag
        font = TTFont(path)
        if wght is not None:
            font = instantiateVariableFont(font, {"wght": wght})
        self.glyphs = font.getGlyphSet()
        self.cmap = font.getBestCmap()
        self.upem = font["head"].unitsPerEm
        self.cap = getattr(font["OS/2"], "sCapHeight", 0) or self.upem * 0.7

    def adv(self, c: str, size: float) -> float:
        return self.glyphs[self.cmap[ord(c)]].width * size / self.upem

    def width(self, text: str, size: float, track: float = 0) -> float:
        return sum(self.adv(c, size) for c in text) + track * max(len(text) - 1, 0)

    def outline(self, c: str, size: float) -> str:
        """One glyph at the origin; y=0 is the vertical centre of capitals."""
        scale = size / self.upem
        pen = SVGPathPen(self.glyphs, ntos=lambda v: f"{v:.1f}")
        self.glyphs[self.cmap[ord(c)]].draw(TransformPen(pen, (scale, 0, 0, -scale, 0, self.cap * scale / 2)))
        return pen.getCommands()


# Glyph outlines used by the SVG being built; each is defined once and placed with <use>, which
# roughly halves file size. svg() empties it.
GLYPHS: dict[str, str] = {}


@dataclass(frozen=True)
class Kit:
    sans: Font
    semi: Font
    bold: Font
    mono: Font


def t(font: Font, s: str, size: float, x: float, y: float, cls: str, track: float = 0, anchor: str = "start") -> str:
    x -= {"start": 0, "middle": 0.5, "end": 1}[anchor] * font.width(s, size, track)
    uses = []
    for c in s:
        if not c.isspace():
            gid = f"{font.tag}{size:g}-{ord(c):x}".replace(".", "_")
            if gid not in GLYPHS:
                GLYPHS[gid] = f'<path id="{gid}" d="{font.outline(c, size)}"/>'
            uses.append(f'<use href="#{gid}" x="{x:.1f}" y="{y:.1f}"/>')
        x += font.adv(c, size) + track
    return f'<g class="{cls}">{"".join(uses)}</g>'


def wrap(font: Font, s: str, size: float, width: float, max_lines: int = 99, track: float = 0) -> list[str]:
    lines, cur = [], ""
    for word in s.split():
        nxt = f"{cur} {word}".strip()
        if cur and font.width(nxt, size, track) > width:
            lines.append(cur)
            cur = word
        else:
            cur = nxt
    lines = [*lines, cur] if cur else lines
    if len(lines) > max_lines:
        last = lines[max_lines - 1]
        while font.width(last + "…", size, track) > width:
            last = last.rsplit(" ", 1)[0]
        lines = [*lines[: max_lines - 1], last.rstrip(",;:") + "…"]
    return lines


def svg(w: float, h: float, label: str, body: str, css: str = "", defs: str = "") -> str:
    defs += "".join(GLYPHS.values())
    GLYPHS.clear()
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {w:.0f} {h:.0f}" width="{w:.0f}" height="{h:.0f}" '
        f'role="img" aria-label="{html.escape(label)}"><style>{THEME}{css}</style>'
        '<defs><linearGradient id="acc" x1="0" x2="1"><stop class="a0" offset="0"/><stop class="a1" offset="1"/></linearGradient>'
        f"{defs}</defs>"
        f'<rect class="bg" width="{w:.0f}" height="{h:.0f}" rx="12"/>'
        f'<rect class="edge" x=".5" y=".5" width="{w - 1:.0f}" height="{h - 1:.0f}" rx="11.5" fill="none"/>'
        f"{body}</svg>\n"
    )


def lang_split(p: dict, top: int) -> list[tuple[str, float]]:
    """Top languages by bytes, the rest folded into Other, as shares of 1."""
    langs = sorted((p.get("languages") or {}).items(), key=lambda kv: -kv[1])
    total = sum(n for _, n in langs) or 1
    split = [(name, n / total) for name, n in langs[:top]]
    rest = 1 - sum(s for _, s in split)
    return [*split, ("Other", rest)] if rest >= 0.005 else split


def lang_cls(name: str) -> str:
    return "lg-" + re.sub(r"[^a-z0-9]", "", name.lower())


def luminance(hex_color: str) -> float:
    r, g, b = (int(hex_color[i : i + 2], 16) / 255 for i in (1, 3, 5))
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def lighten(hex_color: str, amount: float) -> str:
    return "#" + "".join(
        f"{round(int(hex_color[i : i + 2], 16) + (255 - int(hex_color[i : i + 2], 16)) * amount):02x}"
        for i in (1, 3, 5)
    )


def lang_css(names: set[str]) -> str:
    """Linguist colours; the darkest are lifted on the dark theme so they don't vanish."""
    dark, light = [], []
    for name in sorted(names):
        color = LANG.get(name, OTHER)
        on_dark = lighten(color, 0.45) if luminance(color) < 0.25 else color
        dark.append(f".{lang_cls(name)}{{fill:{on_dark}}}")
        light.append(f".{lang_cls(name)}{{fill:{color}}}")
    return "".join(dark) + "@media (prefers-color-scheme:light){" + "".join(light) + "}"


def lang_bar(split: list[tuple[str, float]], x: float, y: float, w: float, h: float) -> str:
    """GitHub-style stacked bar with hairline gaps between languages."""
    out, cx = [], x
    for i, (name, share) in enumerate(split):
        sw = w * share if i < len(split) - 1 else x + w - cx
        out.append(
            f'<rect class="{lang_cls(name)}" x="{cx:.2f}" y="{y:.1f}" width="{max(sw - 1.5, 0.8):.2f}" height="{h}"/>'
        )
        cx += sw
    return f'<clipPath id="lbar"><rect x="{x}" y="{y}" width="{w}" height="{h}" rx="{h / 2}"/></clipPath><g clip-path="url(#lbar)">{"".join(out)}</g>'


def lang_labels(
    k: Kit, split: list[tuple[str, float]], x: float, y: float, size: float, max_w: float, anchor: str = "start"
) -> str:
    items = []
    for name, share in split:
        pct = "<1%" if share < 0.01 else f"{share:.0%}"
        items.append((name, f"{name} {pct}", k.mono.width(f"{name} {pct}", size) + size + 2))
    gap = size * 1.3
    while items and sum(iw for *_, iw in items) + gap * (len(items) - 1) > max_w:
        items.pop()
    if anchor == "end":
        x -= sum(iw for *_, iw in items) + gap * (len(items) - 1)
    out = []
    for name, text, iw in items:
        r = size * 0.33
        out.append(f'<circle class="{lang_cls(name)}" cx="{x + r:.1f}" cy="{y:.1f}" r="{r:.1f}"/>')
        out.append(t(k.mono, text, size, x + size + 2, y, "mute"))
        x += iw + gap
    return "".join(out)


def chip(k: Kit, text: str, x: float, y: float, size: float, anchor: str = "start") -> str:
    tw = k.mono.width(text, size, 1.2) + size * 1.4
    x -= tw if anchor == "end" else 0
    return (
        f'<rect class="chip" x="{x:.1f}" y="{y - size:.1f}" width="{tw:.1f}" height="{size * 2:.1f}" rx="{size * 0.45:.1f}"/>'
        + t(k.mono, text, size, x + size * 0.7, y, "mute", 1.2)
    )


def status(k: Kit, p: dict, x: float, y: float, size: float, max_w: float, anchor: str = "start") -> str:
    """LIVE host and/or a PRIVATE chip (a private repo with a demo gets both); nothing otherwise."""
    priv = chip(k, "PRIVATE", x, y, size, anchor) if p["private"] else ""
    chip_w = k.mono.width("PRIVATE", size, 1.2) + size * 2.4 if priv else 0
    if not p.get("live"):
        return priv
    kind = "LIVE DEMO" if p["private"] else "LIVE"
    text = f"{kind} · {p['live'].upper()}"
    if k.mono.width(text, size, 1.2) > max_w - chip_w:
        text = kind
    lx = x - chip_w if anchor == "end" else x + chip_w
    return priv + t(k.mono, text, size, lx, y, "acc", 1.2, anchor)


@dataclass(frozen=True)
class Fact:
    value: str
    label: str
    kind: str = "text"
    scores: tuple[tuple[int, str], ...] = ()


def band(score: int) -> str:
    """Lighthouse's own colour bands."""
    return "good" if score >= 90 else "avg" if score >= 50 else "bad"


# Lighthouse's gauge colours; the light theme uses its darker text shades so numbers stay readable.
SIGNAL = """
.good{--c:#0cce6b}.avg{--c:#ffa400}.bad{--c:#ff4e42}
.num,.gauge{fill:var(--c)}.gauge{opacity:.13}
.arc{fill:none;stroke:var(--c);stroke-linecap:round;animation:lit 1.1s ease-out backwards}@keyframes lit{from{opacity:.5}}
.ok{fill:#3fb950}.halo{fill:#3fb950;opacity:0;transform-box:fill-box;transform-origin:center;
animation:halo 2.6s ease-out 1s infinite}@keyframes halo{from{opacity:.55;transform:scale(1)}to{opacity:0;transform:scale(2.8)}}
@media (prefers-color-scheme:light){.good{--c:#0a8a3a}.avg{--c:#c05600}.bad{--c:#cc0000}.ok,.halo{fill:#1a7f37}}
"""


def merge_phrase(hours: float) -> str:
    days = int(hours // 24)
    return "same day" if days == 0 else "1 day" if days == 1 else f"{days} days"


def header_stats(data: dict) -> list[Fact]:
    """The page's biggest numbers, each summed or counted from data.json; a stat with no data is left out."""
    projects = data["projects"]
    weeks = len(projects[0]["weekly"])
    tests = sum((p.get("tests") or 0) + (p.get("e2e") or 0) for p in projects)
    scored = [p["lighthouse"]["performance"] for p in projects if p.get("live") and p.get("lighthouse")]
    pypi = sum(p["downloads"]["last_month"] for p in projects if (p.get("downloads") or {}).get("registry") == "PyPI")
    prs = data.get("prs")
    claude = data.get("claude")
    found = [
        Fact(f"{tests:,}", "TESTS ACROSS ALL REPOS"),
        prs and Fact(f"{prs['public'] + prs['private']:,}", f"PRS MERGED IN {weeks} WEEKS"),
        scored and Fact(f"{sum(s >= 95 for s in scored)}/{len(scored)}", "LIVE SITES AT LIGHTHOUSE PERF 95+"),
        pypi and Fact(f"{pypi:,}", "PYPI DOWNLOADS A MONTH"),
        claude
        and Fact(
            f"{claude['prompts']:,}",
            f"CLAUDE CODE PROMPTS SINCE {month_year(dt.date.fromisoformat(claude['first'])).upper()}",
        ),
    ]
    return [f for f in found if f]


def ring(k: Kit, score: int, cx: float, cy: float, r: float, stroke: float, delay: float = 0) -> str:
    """A Lighthouse gauge: tinted disc, arc for the score from 12 o'clock, number in the middle."""
    cls = band(score)
    circ = 2 * 3.14159265 * r
    return (
        f'<circle class="{cls} gauge" cx="{cx:.1f}" cy="{cy:.1f}" r="{r + stroke / 2:.1f}"/>'
        f'<circle class="{cls} arc" cx="{cx:.1f}" cy="{cy:.1f}" r="{r:.1f}" stroke-width="{stroke:.1f}" '
        f'stroke-dasharray="{circ * score / 100:.2f} {circ:.2f}" transform="rotate(-90 {cx:.1f} {cy:.1f})" '
        f'style="animation-delay:{delay:.2f}s"/>'
        + t(k.semi, str(score), r * (0.78 if score == 100 else 0.92), cx, cy, f"{cls} num", -0.4, "middle")
    )


def ci_dot(k: Kit, x: float, y: float, size: float) -> tuple[str, float]:
    """Green dot with a slow pulse, then CI. Returns the markup and its width."""
    r = size * 0.36
    body = (
        f'<circle class="halo" cx="{x + r:.1f}" cy="{y:.1f}" r="{r:.1f}"/>'
        f'<circle class="ok" cx="{x + r:.1f}" cy="{y:.1f}" r="{r:.1f}"/>'
        + t(k.mono, "CI", size, x + r * 2 + size * 0.5, y, "ink", 1.2)
    )
    return body, r * 2 + size * 0.5 + k.mono.width("CI", size, 1.2)


def facts(p: dict, limit: int = 3) -> list[Fact]:
    """Proof that fits the project's kind, best first. Only numbers gather.py measured."""
    lh = p.get("lighthouse")
    dl = p.get("downloads")
    found = {
        "lighthouse": lh
        and Fact(
            f"{lh['performance']} · {lh['accessibility']}",
            "LIGHTHOUSE",
            kind="rings",
            scores=((lh["performance"], "PERF"), (lh["accessibility"], "A11Y")),
        ),
        "downloads": dl and Fact(f"{dl['last_month']:,}", f"{dl['registry'].upper()} DOWNLOADS / MO"),
        "release": p.get("release") and Fact(p["release"], "LATEST RELEASE"),
        "tests": p.get("tests") and Fact(f"{p['tests']:,}", "TESTS"),
        "ci": p.get("ci") and Fact("passing", "CI", kind="ci"),
        "coverage": p.get("coverage") is not None and Fact(f"{p['coverage']:.0f}%", "LINE COVERAGE"),
    }
    if p.get("live"):
        order = ["lighthouse", "tests", "ci", "coverage"]
    elif dl or p.get("release"):
        order = ["downloads", "release", "tests", "ci"]
    else:
        order = ["tests", "ci", "coverage", "release"]
    hidden = set(p.get("hide", []))
    return [f for f in (found[key] for key in order if key not in hidden) if f][:limit]


def shipped(p: dict, today: dt.date) -> str:
    days = (today - dt.date.fromisoformat(p["shipped"])).days
    if days <= 0:
        return "SHIPPED TODAY"
    return "SHIPPED YESTERDAY" if days == 1 else f"SHIPPED {days} DAYS AGO"


def fact_columns(k: Kit, items: list[Fact], x: float, y: float, w: float, size: float, label_size: float) -> str:
    """Big value over a small label; each column as wide as its content, dropping facts that don't fit."""
    r = size * 0.72
    label_y = y + size * 0.62 + 10

    def draw(f: Fact, cx: float) -> tuple[str, float]:
        if f.kind == "ci":
            return ci_dot(k, cx, y, label_size + 2)
        if f.kind == "rings":
            parts, gx = [], cx
            for i, (score, name) in enumerate(f.scores):
                parts.append(ring(k, score, gx + r, y - 2, r, size * 0.14, 0.3 + i * 0.15))
                parts.append(t(k.mono, name, label_size, gx + r, label_y + 4, "mute", 1.1, "middle"))
                gx += r * 2 + size * 0.6
            return "".join(parts), gx - cx - size * 0.6
        body = t(k.semi, f.value, size, cx, y, "ink", -0.3) + t(k.mono, f.label, label_size, cx, label_y, "mute", 1.1)
        return body, max(k.semi.width(f.value, size, -0.3), k.mono.width(f.label, label_size, 1.1))

    drawn = [draw(f, 0) for f in items]
    gap = size * 1.4
    while len(drawn) > 1 and sum(dw for _, dw in drawn) + gap * (len(drawn) - 1) > w:
        items, drawn = items[:-1], drawn[:-1]
    out, cx = [], x
    for f, (_, fw) in zip(items, drawn):
        out.append(draw(f, cx)[0])
        cx += fw + gap
    return "".join(out)


def fact_rows(k: Kit, items: list[Fact], x: float, y: float, size: float, step: float) -> str:
    """One fact per line, value then label, for narrow cards."""
    out = []
    for f in items:
        if f.kind == "ci":
            out.append(ci_dot(k, x, y, size - 1)[0])
        elif f.kind == "rings":
            r, gx = size, x
            for i, (score, name) in enumerate(f.scores):
                out.append(ring(k, score, gx + r, y + 2, r, 2.8, 0.3 + i * 0.15))
                gx += r * 2 + 8
                out.append(t(k.mono, name, size - 1, gx, y + 2, "mute", 0.8))
                gx += k.mono.width(name, size - 1, 0.8) + 18
            y += 10
        else:
            vw = k.semi.width(f.value, size + 2, -0.2)
            out.append(t(k.semi, f.value, size + 2, x, y, "ink", -0.2))
            out.append(t(k.mono, f.label, size - 1, x + vw + 8, y, "mute", 0.8))
        y += step
    return "".join(out)


def fact_line(k: Kit, items: list[Fact], x: float, y: float, size: float, max_w: float) -> str:
    """Facts as one line of small caps for tiles: Lighthouse numbers in their band colour, CI as a dot."""
    track = 1.1
    sep = " · "

    def runs(f: Fact) -> list[tuple[str, str]]:
        if f.kind == "rings":
            out = [("LIGHTHOUSE", "ink")]
            for score, name in f.scores:
                out += [(f" {name} ", "ink"), (str(score), f"{band(score)} num")]
            return out
        return [(f"{f.value} {f.label}", "ink")]

    def width(f: Fact) -> float:
        if f.kind == "ci":
            return ci_dot(k, 0, 0, size)[1]
        return k.mono.width("".join(s for s, _ in runs(f)), size, track)

    sep_w = k.mono.width(sep, size, track)
    while len(items) > 1 and sum(map(width, items)) + sep_w * (len(items) - 1) > max_w:
        items = items[:-1]
    out, cx = [], x
    for i, f in enumerate(items):
        if i:
            out.append(t(k.mono, sep, size, cx, y, "mute", track))
            cx += sep_w + track
        if f.kind == "ci":
            out.append(ci_dot(k, cx, y, size)[0])
        else:
            for s, cls in runs(f):
                out.append(t(k.mono, s, size, cx, y, cls, track))
                cx += k.mono.width(s, size, track) + track
            cx -= track
            continue
        cx += width(f)
    return "".join(out)


def featured(k: Kit, p: dict, today: dt.date, compact: bool = False) -> str:
    """Wide: name and status, blurb, languages, facts in columns, shipped. Compact (phones, two abreast): facts as rows."""
    items = facts(p)
    b = []
    if compact:
        w, pad = 300.0, 20.0
        inner = w - pad * 2
        split = lang_split(p, 2)
        b.append(t(k.bold, wrap(k.bold, p["title"], 28, inner, 1)[0], 28, pad, pad + 16, "ink", -0.3))
        b.append(status(k, p, pad, pad + 50, 12, inner))
        b.append(lang_bar(split, pad, pad + 70, inner, 5))
        b.append(lang_labels(k, split, pad, pad + 92, 12, inner))
        b.append(fact_rows(k, items, pad, pad + 128, 15, 30))
        h = 270.0
        b.append(t(k.mono, shipped(p, today), 12, pad, h - pad - 4, "mute", 1))
    else:
        w, h, pad = 520.0, 262.0, 26.0
        inner = w - pad * 2
        split = lang_split(p, 3)
        title_w = k.bold.width(p["title"], 24, -0.3)
        b.append(t(k.bold, p["title"], 24, pad, pad + 14, "ink", -0.3))
        b.append(status(k, p, w - pad, pad + 14, 11.5, inner - title_w - 24, "end"))
        for i, line in enumerate(wrap(k.sans, p["blurb"], 16, inner, 2)):
            b.append(t(k.sans, line, 16, pad, pad + 52 + i * 23, "mute"))
        b.append(lang_bar(split, pad, pad + 98, inner, 6))
        b.append(lang_labels(k, split, pad, pad + 120, 11.5, inner))
        b.append(fact_columns(k, items, pad, pad + 158, inner, 24, 10))
        b.append(t(k.mono, shipped(p, today), 11, pad, h - pad + 2, "mute", 1.2))
    return svg(
        w,
        h,
        f"{p['title']}: {p['blurb']} " + ", ".join(f"{f.label.lower()} {f.value}" for f in items),
        "".join(b),
        lang_css({n for n, _ in split}) + SIGNAL,
    )


def flagship(k: Kit, p: dict, today: dt.date, spec: dict, compact: bool = False) -> str:
    """Full width: the project the page leads with, what it replaces, and how it's kept honest."""
    items = [Fact(str(len(spec.get("replaces", []))), "APPS REPLACED")]
    if p.get("prs_merged"):
        items.append(Fact(f"{p['prs_merged']:,}", "PRS MERGED"))
    items += [Fact(f"{p['tests']:,}", "UNIT TESTS"), Fact(f"{p['e2e']:,}", "E2E TESTS")]
    if p.get("coverage") is not None:
        items.append(Fact(f"{p['coverage']:.0f}%", "LINE COVERAGE"))
    replaces = " · ".join(spec.get("replaces", []))
    reliability = " · ".join(spec.get("reliability", []))
    b = []
    if compact:
        w, pad = 600.0, 32.0
        inner = w - pad * 2
        split = lang_split(p, 3)
        b.append(t(k.bold, p["title"], 40, pad, pad + 18, "ink", -0.5))
        b.append(status(k, p, pad, pad + 64, 14, inner))
        y = pad + 104
        for line in wrap(k.sans, p["blurb"], 20, inner, 3):
            b.append(t(k.sans, line, 20, pad, y, "mute"))
            y += 28
        y += 10
        b.append(t(k.mono, "REPLACES", 13, pad, y, "acc", 1.6))
        y += 28
        for line in wrap(k.sans, replaces, 19, inner):
            b.append(t(k.sans, line, 19, pad, y, "ink"))
            y += 27
        y += 6
        b.append(lang_bar(split, pad, y, inner, 6))
        b.append(lang_labels(k, split, pad, y + 26, 14, inner))
        y += 74
        for i, f in enumerate(items):
            b.append(fact_columns(k, [f], pad + (i % 2) * inner / 2, y + (i // 2) * 76, inner / 2, 32, 13))
        y += (len(items) + 1) // 2 * 76 + 4
        lines: list[str] = []
        for item in (r.upper() for r in spec.get("reliability", [])):
            joined = f"{lines[-1]} · {item}" if lines else item
            if lines and k.mono.width(joined, 13, 1) <= inner:
                lines[-1] = joined
            else:
                lines.append(item)
        for line in lines:
            b.append(t(k.mono, line, 13, pad, y, "mute", 1))
            y += 24
        b.append(t(k.mono, shipped(p, today), 13, pad, y + 6, "mute", 1))
        h = y + 6 + pad + 6
    else:
        w, pad = 1060.0, 32.0
        inner = w - pad * 2
        split = lang_split(p, 3)
        title_w = k.bold.width(p["title"], 34, -0.5)
        b.append(t(k.bold, p["title"], 34, pad, pad + 18, "ink", -0.5))
        b.append(status(k, p, w - pad, pad + 18, 12.5, inner - title_w - 24, "end"))
        for i, line in enumerate(wrap(k.sans, p["blurb"], 18, inner, 2)):
            b.append(t(k.sans, line, 18, pad, pad + 64 + i * 26, "mute"))
        y = pad + 108
        b.append(t(k.mono, "REPLACES", 12, pad, y, "acc", 1.6))
        b.append(t(k.sans, wrap(k.sans, replaces, 17, inner - 110, 1)[0], 17, pad + 110, y, "ink"))
        y += 40
        left = 330.0
        b.append(lang_bar(split, pad, y, left, 6))
        b.append(lang_labels(k, split, pad, y + 24, 12, left))
        b.append(fact_columns(k, items, pad + left + 64, y + 8, inner - left - 64, 32, 11))
        y += 76
        b.append(f'<rect class="faint" x="{pad:.0f}" y="{y - 18:.0f}" width="{inner:.0f}" height="1"/>')
        b.append(t(k.mono, reliability.upper(), 11.5, pad, y + 2, "mute", 1.2))
        b.append(t(k.mono, shipped(p, today), 11.5, w - pad, y + 2, "mute", 1.2, "end"))
        h = y + 2 + pad
    label = (
        f"{p['title']}: {p['blurb']} Replaces {replaces}. "
        + ", ".join(f"{f.value} {f.label.lower()}" for f in items)
        + f". {reliability}. Live demo at {p['live']}."
    )
    return svg(w, h, label, "".join(b), lang_css({n for n, _ in split}))


def tile(k: Kit, p: dict, today: dt.date, compact: bool = False) -> str:
    """Small, still card for projects that aren't featured: facts as one line of text."""
    items = facts(p)
    line = " · ".join("CI passing" if f.kind == "ci" else f"{f.label} {f.value}" for f in items)
    b = []
    if compact:
        w, pad = 300.0, 20.0
        inner = w - pad * 2
        split = lang_split(p, 2)
        b.append(t(k.bold, wrap(k.bold, p["title"], 26, inner, 1)[0], 26, pad, pad + 14, "ink", -0.3))
        b.append(lang_bar(split, pad, pad + 38, inner, 5))
        b.append(lang_labels(k, split, pad, pad + 60, 12, inner))
        b.append(fact_rows(k, items, pad, pad + 92, 13, 26))
        h = 216.0
        b.append(t(k.mono, shipped(p, today), 11, pad, h - pad - 2, "mute", 1))
    else:
        w, h, pad = 520.0, 140.0, 24.0
        inner = w - pad * 2
        split = lang_split(p, 3)
        title_w = k.bold.width(p["title"], 20, -0.2)
        b.append(t(k.bold, p["title"], 20, pad, pad + 12, "ink", -0.2))
        b.append(lang_labels(k, split, w - pad, pad + 12, 11, inner - title_w - 24, "end"))
        b.append(t(k.sans, wrap(k.sans, p["blurb"], 15, inner, 1)[0], 15, pad, pad + 44, "mute"))
        b.append(lang_bar(split, pad, pad + 62, inner, 4))
        ship = shipped(p, today)
        ship_w = k.mono.width(ship, 10.5, 1.1)
        b.append(fact_line(k, items, pad, h - pad + 2, 10.5, inner - ship_w - 20))
        b.append(t(k.mono, ship, 10.5, w - pad, h - pad + 2, "mute", 1.1, "end"))
    return svg(w, h, f"{p['title']}: {p['blurb']} {line.lower()}", "".join(b), lang_css({n for n, _ in split}) + SIGNAL)


def stat_grid(
    k: Kit, stats: list[Fact], x: float, y: float, w: float, cols: int, size: float, label: float
) -> tuple[str, float]:
    """Big gradient numbers over wrapped labels; each lights up in turn. Returns the markup and the y below it."""
    col_w = w / cols
    row_h = size + 18 + label * 3.2
    out = []
    for i, f in enumerate(stats):
        cx, cy = x + (i % cols) * col_w, y + (i // cols) * row_h
        lines = wrap(k.mono, f.label, label, col_w - 18, 2, 1.1)
        out.append(
            f'<g class="lit" fill="url(#hs)" style="animation-delay:{0.35 + i * 0.12:.2f}s">'
            + t(k.semi, f.value, size, cx - 2, cy, "stat", -1)
            + "</g>"
        )
        for j, line in enumerate(lines):
            out.append(t(k.mono, line, label, cx, cy + size * 0.5 + 14 + j * label * 1.5, "mute", 1.1))
    rows = (len(stats) + cols - 1) // cols
    return "".join(out), y + rows * row_h - size * 0.5


def header(k: Kit, cfg: dict, data: dict, narrow: bool = False) -> str:
    """Name, what I build, the headline numbers, rows of proof and the privacy line."""
    w, pad = (600.0, 36.0) if narrow else (1060.0, 52.0)
    name_size, line_size = (68.0, 26.0) if narrow else (72.0, 24.0)
    inner = w - pad * 2
    b = [t(k.mono, cfg["role"].upper(), 14 if narrow else 13, pad, pad + 8, "mute", 2.6)]
    ny = pad + 8 + 30 + name_size * 0.36
    b.append(t(k.bold, cfg["name"], name_size, pad - 3, ny, "ink", -1.6))
    ry = ny + name_size * 0.36 + 22
    b.append(
        f'<rect class="rule" x="{pad:.0f}" y="{ry:.1f}" width="{120 if narrow else 160}" height="3" rx="1.5" fill="url(#acc)"/>'
    )
    lh = line_size * 1.35
    y = ry + 36
    for line in wrap(k.sans, cfg["tagline"], line_size, inner):
        b.append(t(k.sans, line, line_size, pad, y, "ink"))
        y += lh
    stats = header_stats(data)
    grid, y = (
        stat_grid(k, stats, pad, y + 40, inner, 2, 46, 13)
        if narrow
        else stat_grid(k, stats, pad, y + 34, inner, len(stats), 40, 10.5)
    )
    b.append(grid)
    b.append(f'<rect class="faint" x="{pad:.0f}" y="{y:.0f}" width="{inner:.0f}" height="1"/>')
    y += 32
    size, label_w = (19.0, 0.0) if narrow else (17.0, 104.0)
    for label, text in cfg["proof"]:
        b.append(t(k.mono, label.upper(), 13, pad, y, "acc", 1.6))
        if narrow:
            y += 28
        for line in wrap(k.sans, text, size, inner - label_w):
            b.append(t(k.sans, line, size, pad + label_w, y, "mute"))
            y += size * 1.45
        y += 12 if narrow else 6
    y += 8
    psize = 17 if narrow else 15
    for line in wrap(k.sans, cfg["privacy"], psize, inner):
        b.append(t(k.sans, line, psize, pad, y, "ink"))
        y += 24
    h = y - 24 + pad + 4
    css = (
        f".rule{{transform-box:fill-box;transform-origin:left;animation:draw 1s {EASE} .15s backwards}}"
        "@keyframes draw{from{transform:scaleX(.15)}}"
        f".lit{{animation:glow 1.6s {EASE} backwards}}"
        "@keyframes glow{from{opacity:.55;filter:drop-shadow(0 0 12px #5eead4)}}"
    )
    gradient = (
        f'<linearGradient id="hs" gradientUnits="userSpaceOnUse" x1="{pad:.0f}" x2="{w - pad:.0f}">'
        '<stop class="a0" offset="0"/><stop class="a1" offset="1"/></linearGradient>'
    )
    label = (
        f"{cfg['name']}, {cfg['role']}. {cfg['tagline']} "
        + " ".join(f"{f.value} {f.label.lower()}." for f in stats)
        + " "
        + " ".join(f"{a}: {b_}." for a, b_ in cfg["proof"])
        + f" {cfg['privacy']}"
    )
    return svg(w, h, label, "".join(b), css, gradient)


def month_year(d: dt.date) -> str:
    return d.strftime("%b %Y")


def cadence(data: dict) -> dict:
    """Which weeks had any commit, counted from the first active week in the window."""
    projects = data["projects"]
    n = len(projects[0]["weekly"])
    weekly = [sum(p["weekly"][i] for p in projects) for i in range(n)]
    start = dt.date.fromisoformat(data["week_start"])
    starts = [start + dt.timedelta(weeks=i) for i in range(n)]
    first = next((i for i, v in enumerate(weekly) if v), n - 1)
    active = sum(1 for v in weekly[first:] if v)
    span = n - first
    window = f"for the last {n} weeks" if first == 0 else f"since {month_year(starts[first])}"
    headline = f"Shipped every week {window}" if active == span else f"Shipped in {active} of {span} weeks {window}"
    return {"weekly": weekly, "starts": starts, "headline": headline, "repos": len(projects)}


def activity(k: Kit, data: dict, narrow: bool = False) -> str:
    """One slim strip: did something ship each week, across every repo on the page."""
    c = cadence(data)
    weekly, starts, n = c["weekly"], c["starts"], len(c["weekly"])
    sub = f"Commits per week across {c['repos']} repos"
    if (data.get("prs") or {}).get("median_merge_hours") is not None:
        sub += f" · median PR open to merge: {merge_phrase(data['prs']['median_merge_hours'])}"
    w, pad = (600.0, 32.0) if narrow else (1060.0, 32.0)
    b = []
    if narrow:
        y = pad + 14
        for line in wrap(k.semi, c["headline"], 28, w - pad * 2):
            b.append(t(k.semi, line, 28, pad, y, "ink", -0.3))
            y += 36
        for line in wrap(k.sans, sub, 17, w - pad * 2):
            b.append(t(k.sans, line, 17, pad, y + 2, "mute"))
            y += 24
        bx, bh, base = pad, 48.0, y + 64
        gap = 5.0
        bw = (w - pad * 2 - (n - 1) * gap) / n
    else:
        hl = wrap(k.semi, c["headline"], 22, 330)
        for i, line in enumerate(hl):
            b.append(t(k.semi, line, 22, pad, pad + 14 + i * 30, "ink", -0.3))
        for i, line in enumerate(wrap(k.sans, sub, 14, 330)):
            b.append(t(k.sans, line, 14, pad, pad + 26 + len(hl) * 30 + i * 20, "mute"))
        bx, bh, base = 420.0, 56.0, pad + 78.0
        bw = 16.0
        gap = (w - pad - bx - n * bw) / (n - 1)
    peak = max(weekly) or 1
    for i, v in enumerate(weekly):
        x = bx + i * (bw + gap)
        if v == 0:
            b.append(f'<rect class="faint" x="{x:.1f}" y="{base - 2:.1f}" width="{bw:.1f}" height="2" rx="1"/>')
            continue
        h = max(3.0, bh * v / peak)
        b.append(
            f'<rect class="grow" fill="url(#strip)" x="{x:.1f}" y="{base - h:.1f}" width="{bw:.1f}" height="{h:.1f}" rx="1.5" style="animation-delay:{i * 0.025:.3f}s"/>'
        )
    month = None
    for i, d in enumerate(starts):
        if d.month != month and d.day <= 7:
            month = d.month
            b.append(
                t(k.mono, d.strftime("%b").upper(), 12 if narrow else 10, bx + i * (bw + gap), base + 20, "mute", 1)
            )
    h = base + 46
    strip = (
        f'<linearGradient id="strip" gradientUnits="userSpaceOnUse" x1="{bx:.0f}" x2="{w - pad:.0f}">'
        '<stop class="a0" offset="0"/><stop class="a1" offset="1"/></linearGradient>'
    )
    return svg(w, h, f"{c['headline']}. {sub}.", "".join(b), GROW, strip)


def pic(wide: str, narrow: str, alt: str, width: str) -> str:
    return (
        f'<picture><source media="{NARROW}" srcset="img/{narrow}">'
        f'<img src="img/{wide}" alt="{html.escape(alt)}" width="{width}"></picture>'
    )


def kind_of(cfg: dict, p: dict) -> str:
    if p["repo"] == cfg.get("flagship"):
        return "flagship"
    return "card" if p["repo"] in cfg["featured"] else "tile"


def readme(cfg: dict, data: dict) -> str:
    """README body; the same markup GitHub will render."""
    by_repo = {p["repo"]: p for p in data["projects"]}
    feat = [by_repo[r] for r in cfg["featured"] if r in by_repo]
    rest = [p for p in data["projects"] if kind_of(cfg, p) == "tile"]

    def linked(p: dict, kind: str, width: str = "49%") -> str:
        return f'<a href="{p["url"]}">{pic(f"{kind}-{p['repo']}.svg", f"{kind}-{p['repo']}-compact.svg", p["title"] + ": " + p["blurb"], width)}</a>'

    parts = [pic("header.svg", "header-narrow.svg", f"{cfg['name']}: {cfg['tagline']}", "100%")]
    if cfg.get("flagship") in by_repo:
        parts.append("<p>" + linked(by_repo[cfg["flagship"]], "flagship", "100%") + "</p>")
    parts += [
        "<p>" + "\n".join(linked(p, "card") for p in feat) + "</p>",
        "<p>" + "\n".join(linked(p, "tile") for p in rest) + "</p>",
        pic("activity.svg", "activity-narrow.svg", cadence(data)["headline"], "100%"),
        (
            '<p><b>Find me:</b> <a href="https://dannybrown.dev">Portfolio</a>'
            ' · <a href="https://linkedin.com/in/dannybrown37">LinkedIn</a>'
            ' · <a href="mailto:tinker@dannybrown.dev">Email</a></p>'
        ),
    ]
    return "\n\n".join(parts) + "\n"


PREVIEW = """<!doctype html><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Profile preview</title>
<style>
:root{{color-scheme:light dark}}
body{{margin:0;font:16px/1.5 -apple-system,BlinkMacSystemFont,"Segoe UI",sans-serif;background:#f6f8fa;color:#1f2328}}
.box{{max-width:830px;margin:24px auto;background:#fff;border:1px solid #d1d9e0;border-radius:6px;padding:24px}}
.box img{{max-width:100%}} a{{color:#0969da}} p{{margin:0 0 16px}}
@media (prefers-color-scheme:dark){{body{{background:#010409;color:#f0f6fc}}.box{{background:#0d1117;border-color:#3d444d}}a{{color:#4493f8}}}}
@media (max-width:600px){{.box{{margin:0;border:0;border-radius:0;padding:16px}}}}
</style>
<div class="box">
{body}</div>
"""


def kit() -> Kit:
    inter = FONTS / "inter-tight-latin-var.woff2"
    return Kit(
        Font("gs", inter, 450),
        Font("gm", inter, 600),
        Font("gb", inter, 680),
        Font("gx", FONTS / "dm-mono-400-latin.woff2"),
    )


def main() -> None:
    cfg = tomllib.loads((ROOT / "map.toml").read_text())
    data = json.loads((ROOT / "data.json").read_text())
    for p in data["projects"]:
        p.update(cfg.get("overrides", {}).get(p["repo"], {}))
    today = dt.datetime.now(dt.UTC).astimezone().date()
    k = kit()
    OUT.mkdir(exist_ok=True)
    for old in OUT.glob("*.svg"):
        old.unlink()
    files = {
        "header.svg": header(k, cfg, data),
        "header-narrow.svg": header(k, cfg, data, narrow=True),
        "activity.svg": activity(k, data),
        "activity-narrow.svg": activity(k, data, narrow=True),
    }
    for p in data["projects"]:
        kind = kind_of(cfg, p)
        for suffix, compact in (("", False), ("-compact", True)):
            if kind == "flagship":
                body = flagship(k, p, today, cfg["private"].get(p["repo"], {}), compact)
            else:
                body = (featured if kind == "card" else tile)(k, p, today, compact)
            files[f"{kind}-{p['repo']}{suffix}.svg"] = body
    for name, body in files.items():
        (OUT / name).write_text(body)
    page = readme(cfg, data)
    used = set(re.findall(r'(?:src|srcset)="([^"]+)"', page))
    missing = [path for path in used if path.startswith(("/", "http")) or not (ROOT / path).exists()]
    if missing:
        raise SystemExit(f"README points at images that aren't here: {missing}")
    (ROOT / "README.md").write_text(page)
    (ROOT / "preview.html").write_text(PREVIEW.format(body=page))
    size = sum((ROOT / path).stat().st_size for path in used)
    print(
        f"README.md: {len(used)} images, {size / 1024:.0f} KB of svg (both widths); preview.html to look at it locally"
    )


if __name__ == "__main__":
    main()
