import re

import pytest

import build
from build import Fact, as_of, band, facts, groups, header_stats, quality_line, widths


def project(**kw: object) -> dict:
    base = {
        "repo": "r",
        "title": "R",
        "blurb": "b",
        "url": "https://github.com/x/r",
        "private": False,
        "tests": 10,
        "e2e": None,
        "live": None,
        "lighthouse": None,
        "ci": True,
        "release": None,
        "coverage": None,
        "quality": None,
        "languages": {"Python": 1},
    }
    return {**base, **kw}


def lh(perf: int, a11y: int = 100, bp: int | None = 100) -> dict:
    scores = {"performance": perf, "accessibility": a11y, "runs": 3}
    return scores if bp is None else {**scores, "best_practices": bp}


def q(strict: bool | None = None, deps: int | None = None) -> dict:
    return {"strict": strict, "deps": deps}


@pytest.mark.parametrize(
    ("score", "expected"),
    [(100, "good"), (90, "good"), (89, "avg"), (50, "avg"), (49, "bad"), (0, "bad")],
)
def test_band_uses_lighthouse_thresholds(score: int, expected: str) -> None:
    assert band(score) == expected


def test_header_stats_measure_quality() -> None:
    data = {
        "projects": [
            project(tests=100, e2e=20, live="a.dev", lighthouse=lh(98), quality=q(True, 3), coverage=91.0),
            project(tests=5, live="b.dev", lighthouse=lh(99, 94), quality=q(False, 1), coverage=84.9),
            project(tests=6, live="c.dev", lighthouse=lh(99, bp=None), quality=q(True, 0)),
            project(tests=1000, quality=q(True, 2), coverage=85.0),
            project(tests=1),
            project(tests=0, languages={"Shell": 10}),
        ],
    }
    assert header_stats(data) == [
        Fact("1,132", "TESTS ACROSS ALL REPOS"),
        Fact("1/3", "LIVE SITES WITH ALL 3 LIGHTHOUSE SCORES 95+"),
        Fact("3/5", "REPOS WITH STRICT TYPES"),
        Fact("2", "REPOS AT 85%+ LINE COVERAGE"),
    ]


def test_header_stats_skips_what_is_missing() -> None:
    data = {"projects": [project(tests=3, languages={"Shell": 1})]}
    assert [f.label for f in header_stats(data)] == ["TESTS ACROSS ALL REPOS"]


def test_facts_lighthouse_is_three_rings() -> None:
    p = project(live="a.dev", lighthouse=lh(57, 96, 100))
    assert facts(p)[0] == Fact(
        "57 · 96 · 100", "LIGHTHOUSE", kind="rings", scores=((57, "PERF"), (96, "A11Y"), (100, "BEST PRACTICES"))
    )


def test_facts_lighthouse_without_best_practices_is_two_rings() -> None:
    p = project(live="a.dev", lighthouse=lh(57, 96, None))
    assert facts(p)[0].scores == ((57, "PERF"), (96, "A11Y"))


@pytest.mark.parametrize(
    ("p", "expected"),
    [
        (project(live="a.dev", lighthouse=lh(99)), ["LIGHTHOUSE", "TESTS"]),
        (project(live="a.dev", lighthouse=lh(99), release="v1.0.0"), ["LIGHTHOUSE", "TESTS"]),
        (
            project(downloads={"registry": "PyPI", "package": "x", "last_month": 5}, release="v1.0.0"),
            ["LATEST RELEASE", "TESTS"],
        ),
        (project(release="v0.1.0"), ["LATEST RELEASE", "TESTS"]),
        (project(), ["TESTS"]),
    ],
)
def test_facts_by_kind_never_include_ci_or_coverage(p: dict, expected: list[str]) -> None:
    assert [f.label for f in facts(p)] == expected


def plug(passed: int, total: int) -> dict:
    return {"skills": 36, "eval_cases": 90, "evals": {"passed": passed, "total": total, "run": "2026-11-25"}}


@pytest.mark.parametrize(
    ("plugin", "expected"),
    [
        (plug(42, 66), [("v0.2.1", "LATEST RELEASE"), ("36", "SKILLS"), ("90", "EVAL CASES"), ("10", "TESTS")]),
        (
            plug(60, 66),
            [
                ("v0.2.1", "LATEST RELEASE"),
                ("36", "SKILLS"),
                ("90", "EVAL CASES"),
                ("90%", "EVALS PASSING"),
                ("10", "TESTS"),
            ],
        ),
        (
            {"skills": 1, "eval_cases": 0, "evals": None},
            [("v0.2.1", "LATEST RELEASE"), ("1", "SKILL"), ("10", "TESTS")],
        ),
    ],
)
def test_plugin_facts_show_pass_rate_only_at_90_percent(plugin: dict, expected: list[tuple[str, str]]) -> None:
    p = project(release="v0.2.1", plugin=plugin)
    assert [(f.value, f.label) for f in facts(p)] == expected


def test_install_command_is_in_the_card_label() -> None:
    p = project(install="/plugin marketplace add dannybrown37/skill-tree")
    assert "/plugin marketplace add dannybrown37/skill-tree" in build.card_label(p, facts(p))


@pytest.mark.parametrize(
    ("p", "expected"),
    [
        (project(), ""),
        (project(quality=q()), ""),
        (project(quality=q(True, 3)), "STRICT TYPES · 3 DEPS"),
        (project(quality=q(False, 1)), "1 DEP"),
        (project(quality=q(True, 0)), "STRICT TYPES · 0 DEPS"),
        (project(quality=q(True, 3), coverage=91.4), "STRICT TYPES · 91% COVERAGE · 3 DEPS"),
        (project(quality=q(deps=2), coverage=84.9), "2 DEPS"),
        (project(coverage=99.9), "99% COVERAGE"),
    ],
)
def test_quality_line(p: dict, expected: str) -> None:
    assert quality_line(p) == expected


def test_groups_split_live_sites_from_tools_and_skip_the_flagship() -> None:
    data = {
        "projects": [
            project(repo="tarn", live="t.dev", lighthouse=lh(99)),
            project(repo="site", live="s.dev", lighthouse=lh(99)),
            project(repo="cli"),
            project(repo="nolh", live="n.dev", lighthouse=None),
        ]
    }
    got = [(title, [p["repo"] for p in ps]) for title, ps in groups({"flagship": "tarn"}, data)]
    assert got == [("Live sites", ["site"]), ("Tools & packages", ["cli", "nolh"])]


@pytest.mark.parametrize(
    ("n", "expected"),
    [(0, []), (1, [True]), (2, [False, False]), (3, [True, False, False]), (6, [False] * 6)],
)
def test_widths_give_an_odd_group_a_full_width_lead_card(n: int, expected: list[bool]) -> None:
    assert widths(n) == expected


@pytest.mark.parametrize(
    ("p", "expected"),
    [
        (project(live="a.dev"), "LIVE"),
        (project(live="a.dev", private=True), "LIVE"),
        (project(live="a.dev", private=True, demo=True), "LIVE DEMO"),
    ],
)
def test_live_label_says_demo_only_for_demos(p: dict, expected: str) -> None:
    assert build.live_label(p) == expected


def test_a_private_live_site_is_a_live_site_card() -> None:
    data = {"projects": [project(repo="h", live="h.com", private=True, lighthouse=lh(99))]}
    assert [title for title, _ in groups({"flagship": "tarn"}, data)] == ["Live sites"]


@pytest.mark.parametrize(
    ("full", "expected"),
    [
        ([False, False], [1, 0]),
        ([True, False, False], [None, 2, 1]),
        ([True, False, False, False, False], [None, 2, 1, 4, 3]),
        ([True], [None]),
    ],
)
def test_row_mates_pair_cards_after_a_full_width_lead(full: list[bool], expected: list[int | None]) -> None:
    assert build.row_mates(full) == expected


def test_as_of_is_an_absolute_date() -> None:
    assert as_of("2026-12-14") == "As of Mon 2026-12-14"


@pytest.fixture(scope="module")
def kit() -> build.Kit:
    return build.kit()


DATA = {"built": "2026-12-14", "projects": [project(tests=4, quality=q(True, 1))]}
CFG = {"name": "N", "role": "Role", "tagline": "Tag line", "privacy": "Private", "proof": [["a", "b"]]}


def keyframe_starts(svg: str) -> list[str]:
    return re.findall(r"@keyframes \w+\{from\{([^}]*)\}", svg)


@pytest.mark.parametrize(
    "render",
    [
        lambda k: build.header(k, CFG, DATA),
        lambda k: build.header(k, CFG, DATA, narrow=True),
        lambda k: build.card(k, project(live="a.dev", lighthouse=lh(99)), 520, False)[0],
    ],
)
def test_first_frame_shows_everything(kit: build.Kit, render) -> None:
    """Regression: entrance animations started from opacity 0 / scale 0, so a still capture showed blanks."""
    starts = keyframe_starts(render(kit))
    assert starts
    for start in starts:
        assert all(float(v) >= 0.5 for v in re.findall(r"opacity:([\d.]+)", start)), start
        assert all(float(v) > 0 for v in re.findall(r"scale[XY]?\(([\d.]+)\)", start)), start


@pytest.mark.parametrize("compact", [False, True])
def test_card_has_no_relative_dates(kit: build.Kit, compact: bool) -> None:
    body, _ = build.card(kit, project(quality=q(True, 1)), 300 if compact else 520, compact)
    assert "SHIPPED" not in body and "AGO" not in body


@pytest.mark.parametrize(("compact", "right_edge"), [(False, 1060 - 32), (True, 600 - 32)])
def test_long_reliability_labels_stay_inside_the_flagship(
    kit: build.Kit, monkeypatch: pytest.MonkeyPatch, compact: bool, right_edge: int
) -> None:
    names = [
        "deploys roll back on failure",
        "every API route access-tested on each push",
        "mobile-optimized: pages tested nightly at 320 and 390 px",
    ]
    spec = {"reliability": [{"name": n, "prs": [1]} for n in names], "replaces": []}
    drawn: list[tuple[str, float]] = []
    original = build.t

    def record(
        font: build.Font, s: str, size: float, x: float, y: float, cls: str, track: float = 0, anchor: str = "start"
    ) -> str:
        drawn.append((s, x + font.width(s, size, track)))
        return original(font, s, size, x, y, cls, track, anchor)

    monkeypatch.setattr(build, "t", record)
    card = project(title="tarn", blurb="Notes.", live="example.com", private=True, e2e=5)
    build.flagship(kit, card, spec, compact)
    lines = [(s, right) for s, right in drawn if any(n.upper() in s for n in names)]
    assert " · ".join(s for s, _ in lines) == " · ".join(n.upper() for n in names)
    assert max(right for _, right in lines) <= right_edge


@pytest.mark.parametrize("height", [273.5, 274, 274.4, 274.5])
def test_card_border_stays_inside_the_image(height: float) -> None:
    """Regression: a height ending in .5 rounded the border past the viewBox, clipping its bottom edge."""
    out = build.svg(300, height, "label", "")
    view = float(re.search(r'viewBox="0 0 \d+ (\d+)"', out)[1])
    edge = float(re.search(r'class="edge"[^>]* height="([\d.]+)"', out)[1])
    assert edge + 1 == view
