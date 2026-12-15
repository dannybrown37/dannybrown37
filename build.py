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


def live_label(p: dict) -> str:
    return "LIVE DEMO" if p.get("demo") else "LIVE"


def status(k: Kit, p: dict, x: float, y: float, size: float, max_w: float, anchor: str = "start") -> str:
    """LIVE host and/or a PRIVATE chip (a private repo with a demo gets both); nothing otherwise."""
    priv = chip(k, "PRIVATE", x, y, size, anchor) if p["private"] else ""
    chip_w = k.mono.width("PRIVATE", size, 1.2) + size * 2.4 if priv else 0
    if not p.get("live"):
        return priv
    kind = live_label(p)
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


COVERAGE_BAR = 85
TYPED = {"TypeScript", "Python"}


def header_stats(data: dict) -> list[Fact]:
    """Quality and adoption, summed or counted from data.json. Volume (commits, PRs) proves nothing, so it isn't here."""
    projects = data["projects"]
    tests = sum((p.get("tests") or 0) + (p.get("e2e") or 0) for p in projects)
    scored = [p["lighthouse"] for p in projects if p.get("live") and p.get("lighthouse")]
    keys = ("performance", "accessibility", "best_practices")
    top = sum(all((lh.get(key) or 0) >= 95 for key in keys) for lh in scored)
    quality = [p.get("quality") or {} for p in projects]
    alerts = [qy["alerts"] for qy in quality if qy.get("alerts") is not None]
    typed = [p for p in projects if TYPED & set(p.get("languages") or {})]
    strict = sum(bool((p.get("quality") or {}).get("strict")) for p in typed)
    covered = sum((p.get("coverage") or 0) >= COVERAGE_BAR for p in projects)
    pypi = sum(p["downloads"]["last_month"] for p in projects if (p.get("downloads") or {}).get("registry") == "PyPI")
    found = [
        Fact(f"{tests:,}", "TESTS ACROSS ALL REPOS"),
        scored and Fact(f"{top}/{len(scored)}", "LIVE SITES WITH ALL 3 LIGHTHOUSE SCORES 95+"),
        alerts and not any(alerts) and Fact("0", f"OPEN SECURITY ALERTS ACROSS {len(alerts)} REPOS"),
        typed and Fact(f"{strict}/{len(typed)}", "REPOS WITH STRICT TYPES"),
        covered and Fact(str(covered), f"REPOS AT {COVERAGE_BAR}%+ LINE COVERAGE"),
        pypi and Fact(f"{pypi:,}", "PYPI DOWNLOADS A MONTH"),
    ]
    return [f for f in found if f]


def quality_line(p: dict) -> str:
    """How the code is kept, as small caps. Coverage only when it clears the bar; alerts only when there are none."""
    qy = p.get("quality") or {}
    parts = []
    if qy.get("strict"):
        parts.append("STRICT TYPES")
    if (p.get("coverage") or 0) >= COVERAGE_BAR:
        parts.append(f"{int(p['coverage'])}% COVERAGE")
    if qy.get("alerts") == 0:
        parts.append("0 ALERTS")
    if (deps := qy.get("deps")) is not None:
        parts.append(f"{deps} DEP" if deps == 1 else f"{deps} DEPS")
    return " · ".join(parts)


def as_of(built: str) -> str:
    return "As of " + dt.date.fromisoformat(built).strftime("%a %Y-%m-%d")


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


def rings(lh: dict) -> Fact:
    names = (("performance", "PERF"), ("accessibility", "A11Y"), ("best_practices", "BEST PRACTICES"))
    scores = tuple((lh[key], name) for key, name in names if lh.get(key) is not None)
    return Fact(" · ".join(str(s) for s, _ in scores), "LIGHTHOUSE", kind="rings", scores=scores)


def facts(p: dict) -> list[Fact]:
    """The big numbers for a card: Lighthouse for live sites, adoption for tools, then tests."""
    lh = p.get("lighthouse")
    dl = p.get("downloads")
    tests = p.get("tests") and Fact(f"{p['tests']:,}", "TESTS")
    if p.get("live") and lh:
        found = [rings(lh), tests]
    else:
        found = [
            dl and Fact(f"{dl['last_month']:,}", f"{dl['registry'].upper()} DOWNLOADS / MO"),
            p.get("release") and Fact(p["release"], "LATEST RELEASE"),
            *plugin_facts(p.get("plugin")),
            tests,
        ]
    return [f for f in found if f]


EVAL_BAR = 90


def plugin_facts(plugin: dict | None) -> list[Fact]:
    """Skills and eval cases for an agent plugin; the eval pass rate only once the latest full run clears the bar."""
    if not plugin:
        return []
    skills, cases, run = plugin.get("skills") or 0, plugin.get("eval_cases") or 0, plugin.get("evals")
    rate = int(100 * run["passed"] / run["total"]) if run and run.get("total") else 0
    found = [
        skills and Fact(str(skills), "SKILL" if skills == 1 else "SKILLS"),
        cases and Fact(str(cases), "EVAL CASE" if cases == 1 else "EVAL CASES"),
        rate >= EVAL_BAR and Fact(f"{rate}%", "EVALS PASSING"),
    ]
    return [f for f in found if f]


def ring_group(
    k: Kit, scores: tuple[tuple[int, str], ...], x: float, y: float, r: float, label_size: float, gap: float
) -> tuple[str, float]:
    """Gauges side by side, each over its own label (wrapped, so BEST PRACTICES stacks). Returns markup and width."""
    out, gx = [], x
    for i, (score, name) in enumerate(scores):
        lines = name.split() if len(name) > 6 else [name]
        slot = max(r * 2, *(k.mono.width(line, label_size, 1.1) for line in lines))
        cx = gx + slot / 2
        out.append(ring(k, score, cx, y, r, r * 0.19, 0.3 + i * 0.15))
        for j, line in enumerate(lines):
            out.append(t(k.mono, line, label_size, cx, y + r + 12 + j * label_size * 1.4, "mute", 1.1, "middle"))
        gx += slot + gap
    return "".join(out), gx - gap - x


def quality_rows(k: Kit, p: dict, size: float, max_w: float) -> tuple[float, list[str]]:
    """The CI dot's width and the quality line broken between its parts, never inside one."""
    lead = ci_dot(k, 0, 0, size)[1] + size * 1.2 if p.get("ci") else 0.0
    lines: list[str] = []
    for part in filter(None, quality_line(p).split(" · ")):
        room = max_w - (lead if len(lines) <= 1 else 0)
        joined = f"{lines[-1]} · {part}" if lines else part
        if lines and k.mono.width(joined, size, 1.1) <= room:
            lines[-1] = joined
        else:
            lines.append(part)
    return lead, lines


def ci_line(k: Kit, p: dict, x: float, y: float, size: float, max_w: float) -> tuple[str, float]:
    """CI dot (when the default branch is green) then the quality line. Returns markup and height used."""
    lead, lines = quality_rows(k, p, size, max_w)
    out = [ci_dot(k, x, y, size)[0]] if lead else []
    for i, line in enumerate(lines):
        out.append(t(k.mono, line, size, x + (lead if i == 0 else 0), y + i * size * 1.9, "mute", 1.1))
    rows = max(len(lines), 1 if lead else 0)
    return "".join(out), (rows - 1) * size * 1.9 if rows else -size


def fact_columns(k: Kit, items: list[Fact], x: float, y: float, w: float, size: float, label_size: float) -> str:
    """Big value over a small label; each column as wide as its content, dropping facts that don't fit."""
    r = size * 0.78
    label_y = y + size * 0.62 + 10

    def draw(f: Fact, cx: float) -> tuple[str, float]:
        if f.kind == "rings":
            return ring_group(k, f.scores, cx, y - 2, r, label_size, size * 0.5)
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


def fact_rows(k: Kit, items: list[Fact], x: float, y: float, size: float, step: float) -> tuple[str, float]:
    """One fact per line, value then label, for narrow cards; rings get a row of their own. Returns markup and end y."""
    out = []
    for f in items:
        if f.kind == "rings":
            r = size * 1.15
            out.append(ring_group(k, f.scores, x, y + r - 6, r, size - 3, size * 0.9)[0])
            y += r * 2 + size * 1.9
        else:
            vw = k.semi.width(f.value, size + 2, -0.2)
            out.append(t(k.semi, f.value, size + 2, x, y, "ink", -0.2))
            out.append(t(k.mono, f.label, size - 1, x + vw + 8, y, "mute", 0.8))
        y += step
    return "".join(out), y - step


def code_chip(k: Kit, text: str, x: float, y: float, size: float, max_w: float) -> tuple[str, float]:
    """A command in a tinted box, wrapped between words if it won't fit. y is the first line's centre.
    Returns markup and the height it takes below y."""
    inset, step = size * 0.8, size * 1.7
    lines = wrap(k.mono, text, size, max_w - inset * 2, 99, 0.2)
    box_w = max(k.mono.width(line, size, 0.2) for line in lines) + inset * 2
    box_h = (len(lines) - 1) * step + size * 2.2
    out = [
        f'<rect class="chip" x="{x:.1f}" y="{y - size * 1.1:.1f}" width="{box_w:.1f}" height="{box_h:.1f}" rx="{size * 0.5:.1f}"/>'
    ]
    out += [t(k.mono, line, size, x + inset, y + i * step, "ink", 0.2) for i, line in enumerate(lines)]
    return "".join(out), box_h - size * 1.1


def card_label(p: dict, items: list[Fact]) -> str:
    """Screen-reader text: the same facts the card draws."""
    said = [f"{f.label.lower()} {f.value}" for f in items]
    if p.get("ci"):
        said.append("CI passing")
    if q := quality_line(p):
        said.append(q.lower())
    install = f" Install: {p['install']}." if p.get("install") else ""
    return f"{p['title']}: {p['blurb']}{install} " + ", ".join(said) + "."


def card(k: Kit, p: dict, w: float, compact: bool, h: float | None = None) -> tuple[str, float]:
    """One project. Wide: name and status, blurb, languages, facts in columns, quality line.
    Compact (phones): no blurb, facts as rows. Content is laid out top-down and the card ends where it does;
    h stretches it to match the tallest card in its row. Returns the SVG and its natural height."""
    items = facts(p)
    b = []
    if compact:
        pad = 20.0
        inner = w - pad * 2
        split = lang_split(p, 2)
        b.append(t(k.bold, wrap(k.bold, p["title"], 26, inner, 1)[0], 26, pad, pad + 14, "ink", -0.3))
        y = pad + 14
        if p.get("live") or p["private"]:
            y += 32
            b.append(status(k, p, pad, y, 12, inner))
        if p.get("install"):
            chip, used = code_chip(k, p["install"], pad, y + 38, 11.5, inner)
            b.append(chip)
            y += 38 + used
        y += 22
        b.append(lang_bar(split, pad, y, inner, 5))
        b.append(lang_labels(k, split, pad, y + 22, 12, inner))
        rows, y = fact_rows(k, items, pad, y + 58, 15, 30)
        b.append(rows)
        quality, extra = ci_line(k, p, pad, y + 34, 11.5, inner)
        b.append(quality)
        natural = y + 34 + extra + pad + 4
    else:
        pad = 26.0
        inner = w - pad * 2
        split = lang_split(p, 3)
        title_w = k.bold.width(p["title"], 24, -0.3)
        b.append(t(k.bold, p["title"], 24, pad, pad + 14, "ink", -0.3))
        b.append(status(k, p, w - pad, pad + 14, 11.5, inner - title_w - 24, "end"))
        # Full width: words on the left, numbers on the right, so neither half sits empty.
        split_view = w >= 900
        left = inner / 2 - 24 if split_view else inner
        y = pad + 50
        for line in wrap(k.sans, p["blurb"], 16, left, 2):
            b.append(t(k.sans, line, 16, pad, y, "mute"))
            y += 23
        if p.get("install"):
            chip, used = code_chip(k, p["install"], pad, y + 2, 12, left)
            b.append(chip)
            y += 2 + used + 20
        y += 4
        b.append(lang_bar(split, pad, y, left, 6))
        b.append(lang_labels(k, split, pad, y + 22, 11.5, left))
        fx, fw = (pad + inner / 2 + 24, inner / 2 - 24) if split_view else (pad, inner)
        y = pad + 68 if split_view else y + 66
        b.append(fact_columns(k, items, fx, y, fw, 26, 10))
        y += 62 if any(f.kind == "rings" for f in items) else 52
        quality, extra = ci_line(k, p, fx, y, 11, fw)
        b.append(quality)
        natural = y + extra + pad + 2
    height = max(h or 0, natural)
    return svg(w, height, card_label(p, items), "".join(b), lang_css({n for n, _ in split}) + SIGNAL), natural


def joined_lines(k: Kit, items: list[str], size: float, width: float) -> list[str]:
    """Items joined with ' · ', broken between items, never inside one."""
    lines: list[str] = []
    for item in items:
        joined = f"{lines[-1]} · {item}" if lines else item
        if lines and k.mono.width(joined, size, 1) <= width:
            lines[-1] = joined
        else:
            lines.append(item)
    return lines


def flagship(k: Kit, p: dict, spec: dict, compact: bool = False) -> str:
    """Full width: the project the page leads with, what it replaces, and how it's kept honest."""
    apps = spec.get("replaces", [])
    numbers = [Fact(str(len(apps)), "APP TYPES REPLACED")]
    numbers += [Fact(f"{p['tests']:,}", "UNIT TESTS"), Fact(f"{p['e2e']:,}", "E2E TESTS")]
    gauges = [rings(p["lighthouse"])] if p.get("lighthouse") else []
    replaces = " · ".join(apps)
    reliability = [r.upper() for r in spec.get("reliability", [])]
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
        y += 80
        for i, f in enumerate(numbers):
            col = inner / len(numbers)
            b.append(fact_columns(k, [f], pad + i * col, y, col, 32, 12))
        y += 82
        if gauges:
            b.append(ring_group(k, gauges[0].scores, pad, y + 26, 28, 12, 28)[0])
            y += 112
        for line in joined_lines(k, reliability, 13, inner):
            b.append(t(k.mono, line, 13, pad, y, "mute", 1))
            y += 24
        quality, extra = ci_line(k, p, pad, y + 4, 13, inner)
        b.append(quality)
        h = y + 4 + extra + pad + 6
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
        for line in wrap(k.sans, replaces, 17, inner - 110):
            b.append(t(k.sans, line, 17, pad + 110, y, "ink"))
            y += 25
        y += 15
        b.append(lang_bar(split, pad, y, inner, 6))
        b.append(lang_labels(k, split, pad, y + 24, 12, inner))
        y += 84
        b.append(fact_columns(k, [*numbers, *gauges], pad, y, inner, 34, 11))
        y += 80
        b.append(f'<rect class="faint" x="{pad:.0f}" y="{y - 20:.0f}" width="{inner:.0f}" height="1"/>')
        b.append(t(k.mono, " · ".join(reliability), 11.5, pad, y + 4, "mute", 1.2))
        quality, extra = ci_line(k, p, pad, y + 30, 11.5, inner)
        b.append(quality)
        h = y + 30 + extra + pad
    label = (
        f"{p['title']}: {p['blurb']} Replaces {len(apps)} types of app: {replaces}. "
        + ", ".join(f"{f.value} {f.label.lower()}" for f in [*numbers, *gauges])
        + f". {' · '.join(reliability).lower()}. {quality_line(p).lower()}. Live demo at {p['live']}."
    )
    return svg(w, h, label, "".join(b), lang_css({n for n, _ in split}) + SIGNAL)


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


def pic(wide: str, narrow: str, alt: str, width: str) -> str:
    return (
        f'<picture><source media="{NARROW}" srcset="img/{narrow}">'
        f'<img src="img/{wide}" alt="{html.escape(alt)}" width="{width}"></picture>'
    )


def groups(cfg: dict, data: dict) -> list[tuple[str, list[dict]]]:
    """Cards grouped by what they are: sites with Lighthouse scores, and everything else. The flagship leads alone."""
    rest = [p for p in data["projects"] if p["repo"] != cfg.get("flagship")]
    live = [p for p in rest if p.get("live") and p.get("lighthouse")]
    tools = [p for p in rest if p not in live]
    return [(title, ps) for title, ps in (("Live sites", live), ("Tools & packages", tools)) if ps]


def widths(n: int) -> list[bool]:
    """Cards sit two abreast; an odd group's first card spans the row, so the rest pair evenly. True = full width."""
    return [n % 2 == 1 and i == 0 for i in range(n)]


def row_mates(full: list[bool]) -> list[int | None]:
    """The index of the card sharing each card's row, or None for a full-width card."""
    lead = 1 if full and full[0] else 0
    return [None if f else (i + 1 if (i - lead) % 2 == 0 else i - 1) for i, f in enumerate(full)]


def card_files(k: Kit, cfg: dict, data: dict) -> dict[str, str]:
    """Every card at both widths; cards sharing a row are stretched to the taller one."""
    files = {}
    for _, ps in groups(cfg, data):
        full = widths(len(ps))
        for compact, (half, whole) in ((False, (520.0, 1060.0)), (True, (300.0, 600.0))):
            sizes = [whole if f else half for f in full]
            natural = [card(k, p, w, compact)[1] for p, w in zip(ps, sizes)]
            for i, (p, w, mate) in enumerate(zip(ps, sizes, row_mates(full))):
                row_h = max(natural[i], natural[mate] if mate is not None else 0)
                files[f"card-{p['repo']}{'-compact' if compact else ''}.svg"] = card(k, p, w, compact, row_h)[0]
    return files


def readme(cfg: dict, data: dict) -> str:
    """README body; the same markup GitHub will render."""
    by_repo = {p["repo"]: p for p in data["projects"]}

    def linked(p: dict, kind: str, width: str) -> str:
        return f'<a href="{p["url"]}">{pic(f"{kind}-{p['repo']}.svg", f"{kind}-{p['repo']}-compact.svg", card_label(p, facts(p)), width)}</a>'

    parts = [pic("header.svg", "header-narrow.svg", f"{cfg['name']}: {cfg['tagline']}", "100%")]
    if cfg.get("flagship") in by_repo:
        parts.append("<p>" + linked(by_repo[cfg["flagship"]], "flagship", "100%") + "</p>")
    for title, ps in groups(cfg, data):
        cards = [linked(p, "card", "100%" if f else "49%") for p, f in zip(ps, widths(len(ps)))]
        parts += [f"<h3>{html.escape(title)}</h3>", "<p>" + "\n".join(cards) + "</p>"]
    parts += [
        (
            '<p><b>Find me:</b> <a href="https://dannybrown.dev">Portfolio</a>'
            ' · <a href="https://linkedin.com/in/dannybrown37">LinkedIn</a>'
            ' · <a href="mailto:tinker@dannybrown.dev">Email</a></p>'
        ),
        f"<p><sub>{as_of(data['built'])}. Refreshed weekly.</sub></p>",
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
    k = kit()
    OUT.mkdir(exist_ok=True)
    for old in OUT.glob("*.svg"):
        old.unlink()
    files = {
        "header.svg": header(k, cfg, data),
        "header-narrow.svg": header(k, cfg, data, narrow=True),
        **card_files(k, cfg, data),
    }
    for p in data["projects"]:
        if p["repo"] == cfg.get("flagship"):
            spec = cfg["private"].get(p["repo"], {})
            files[f"flagship-{p['repo']}.svg"] = flagship(k, p, spec)
            files[f"flagship-{p['repo']}-compact.svg"] = flagship(k, p, spec, compact=True)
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
