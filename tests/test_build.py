import re

import pytest

import build
from build import Fact, band, facts, header_stats, merge_phrase

WEEKS = 4


def project(**kw: object) -> dict:
    base = {
        "repo": "r",
        "title": "R",
        "blurb": "b",
        "private": False,
        "tests": 10,
        "e2e": None,
        "live": None,
        "lighthouse": None,
        "downloads": None,
        "ci": True,
        "release": None,
        "coverage": None,
        "languages": {"Python": 1},
        "shipped": "2026-12-01",
        "weekly": [0] * WEEKS,
    }
    return {**base, **kw}


def lh(perf: int, a11y: int = 100) -> dict:
    return {"performance": perf, "accessibility": a11y, "runs": 3}


@pytest.mark.parametrize(
    ("score", "expected"),
    [(100, "good"), (90, "good"), (89, "avg"), (50, "avg"), (49, "bad"), (0, "bad")],
)
def test_band_uses_lighthouse_thresholds(score: int, expected: str) -> None:
    assert band(score) == expected


@pytest.mark.parametrize(
    ("hours", "expected"),
    [(0.03, "same day"), (23.9, "same day"), (24, "1 day"), (47.9, "1 day"), (72, "3 days")],
)
def test_merge_phrase(hours: float, expected: str) -> None:
    assert merge_phrase(hours) == expected


def test_header_stats_sums_and_counts() -> None:
    data = {
        "projects": [
            project(tests=100, e2e=20, live="a.dev", lighthouse=lh(98)),
            project(tests=5, live="b.dev", lighthouse=lh(94)),
            project(tests=1000, downloads={"registry": "PyPI", "package": "x", "last_month": 800}),
            project(tests=1, downloads={"registry": "PyPI", "package": "y", "last_month": 503}),
            project(tests=0, downloads={"registry": "npm", "package": "z", "last_month": 9999}),
            project(tests=7, live="c.dev", lighthouse=None),
        ],
        "prs": {"public": 228, "private": 146, "median_merge_hours": 0.5},
        "claude": {"first": "2026-07-26", "prompts": 8572},
    }
    assert header_stats(data) == [
        Fact("1,133", "TESTS ACROSS ALL REPOS"),
        Fact("374", f"PRS MERGED IN {WEEKS} WEEKS"),
        Fact("1/2", "LIVE SITES AT LIGHTHOUSE PERF 95+"),
        Fact("1,303", "PYPI DOWNLOADS A MONTH"),
        Fact("8,572", "CLAUDE CODE PROMPTS SINCE JUL 2026"),
    ]


def test_header_stats_skips_what_is_missing() -> None:
    data = {"projects": [project(tests=3)], "claude": {"first": "2026-07-26", "prompts": 2}}
    assert [f.label for f in header_stats(data)] == ["TESTS ACROSS ALL REPOS", "CLAUDE CODE PROMPTS SINCE JUL 2026"]


def test_facts_lighthouse_is_two_rings() -> None:
    p = project(live="a.dev", lighthouse=lh(57, 96))
    assert facts(p)[0] == Fact("57 · 96", "LIGHTHOUSE", kind="rings", scores=((57, "PERF"), (96, "A11Y")))


@pytest.mark.parametrize(("ci", "expected"), [(True, True), (False, False), (None, False)])
def test_facts_ci_is_a_dot_only_when_passing(ci: bool | None, expected: bool) -> None:
    found = [f for f in facts(project(ci=ci)) if f.kind == "ci"]
    assert bool(found) is expected


@pytest.fixture(scope="module")
def kit() -> build.Kit:
    return build.kit()


DATA = {
    "week_start": "2026-11-15",
    "projects": [project(weekly=[3, 0, 5, 1], tests=4)],
    "prs": {"public": 3, "private": 0, "median_merge_hours": 2.0},
    "claude": {"first": "2026-07-26", "prompts": 12},
}
CFG = {
    "name": "N",
    "role": "Role",
    "tagline": "Tag line",
    "privacy": "Private",
    "proof": [["a", "b"]],
}


def keyframe_starts(svg: str) -> list[str]:
    return re.findall(r"@keyframes \w+\{from\{([^}]*)\}", svg)


@pytest.mark.parametrize(
    "render",
    [
        lambda k: build.header(k, CFG, DATA),
        lambda k: build.header(k, CFG, DATA, narrow=True),
        lambda k: build.activity(k, DATA),
        lambda k: build.activity(k, DATA, narrow=True),
    ],
)
def test_first_frame_shows_everything(kit: build.Kit, render) -> None:
    """Regression: entrance animations started from opacity 0 / scale 0, so a still capture showed blanks."""
    starts = keyframe_starts(render(kit))
    assert starts
    for start in starts:
        assert all(float(v) >= 0.5 for v in re.findall(r"opacity:([\d.]+)", start)), start
        assert all(float(v) > 0 for v in re.findall(r"scale[XY]?\(([\d.]+)\)", start)), start


def test_activity_draws_a_bar_per_active_week(kit: build.Kit) -> None:
    assert build.activity(kit, DATA).count('class="grow"') == 3
