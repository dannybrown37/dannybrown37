import json

import pytest

import gather
from gather import (
    combine_coverage,
    covered_lines,
    node_coverage,
    parse_jsonc,
    runtime_deps,
    strict_types,
)


def reader(files: dict[str, str]):
    return files.get


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ('{"a": 1}', {"a": 1}),
        ('{\n  // comment\n  "a": 1, /* block */\n}', {"a": 1}),
        ('{"$schema": "https://x.dev/s.json", "b": [1, 2,],}', {"$schema": "https://x.dev/s.json", "b": [1, 2]}),
        ('{"s": "a /* not a comment */ b"}', {"s": "a /* not a comment */ b"}),
    ],
)
def test_parse_jsonc(text: str, expected: dict) -> None:
    assert parse_jsonc(text) == expected


@pytest.mark.parametrize(
    ("files", "expected"),
    [
        ({}, None),
        ({"package.json": "{}"}, None),
        ({"tsconfig.json": '{"compilerOptions": {"strict": true}}'}, True),
        ({"tsconfig.json": '{"compilerOptions": {"target": "es2022"}}'}, False),
        ({"tsconfig.json": '{"extends": "astro/tsconfigs/strict"}'}, True),
        ({"tsconfig.json": '{"extends": "astro/tsconfigs/strictest"}'}, True),
        ({"tsconfig.json": '{"extends": "astro/tsconfigs/strict", "compilerOptions": {"strict": false}}'}, False),
        ({"web/tsconfig.json": '{"extends": "astro/tsconfigs/strict"}'}, True),
        ({"pyproject.toml": '[tool.mypy]\nstrict = true\nfiles = ["src"]'}, True),
        ({"pyproject.toml": '[tool.mypy]\nfiles = ["src"]'}, False),
        ({"pyproject.toml": '[tool.pyright]\ntypeCheckingMode = "strict"'}, True),
        ({"pyproject.toml": '[tool.pyright]\ntypeCheckingMode = "basic"'}, False),
        ({"pyproject.toml": '[project]\nname = "x"'}, None),
        ({"mypy.ini": "[mypy]\nstrict = True\n"}, True),
        ({"mypy.ini": "[mypy]\nfiles = scripts\n"}, False),
        ({"pyrightconfig.json": '{"typeCheckingMode": "strict"}'}, True),
        ({"pyproject.toml": '[tool.ty.src]\ninclude = ["src"]'}, False),
        ({"pyproject.toml": '[tool.ty.rules]\nall = "error"'}, True),
        ({"ty.toml": '[src]\ninclude = ["scripts"]'}, False),
        ({"ty.toml": '[rules]\nall = "error"'}, True),
        (
            {
                "web/tsconfig.json": '{"extends": "astro/tsconfigs/strict"}',
                "pyproject.toml": '[tool.pyright]\ntypeCheckingMode = "basic"',
            },
            False,
        ),
    ],
)
def test_strict_types_needs_every_checker_strict(files: dict[str, str], expected: bool | None) -> None:
    assert strict_types(reader(files)) is expected


SPLIT_REPO = {
    "scraper/pyproject.toml": '[project]\ndependencies = ["requests", "bs4", "psycopg"]\n[tool.mypy]\nstrict = true',
    "web/tsconfig.json": '{"compilerOptions": {"strict": true}}',
    "web/package.json": '{"dependencies": {"next": "16", "react": "19"}}',
}


@pytest.mark.parametrize(
    ("dirs", "strict", "deps"),
    [(("", "web/"), True, 2), (("scraper/", "web/"), True, 5), (("scraper/",), True, 3)],
)
def test_configs_are_read_from_each_code_dir(dirs: tuple[str, ...], strict: bool, deps: int) -> None:
    read = reader(SPLIT_REPO)
    assert (strict_types(read, dirs), runtime_deps(read, dirs)) == (strict, deps)


@pytest.mark.parametrize(
    ("files", "expected"),
    [
        ({}, None),
        ({"package.json": '{"devDependencies": {"vitest": "1"}}'}, 0),
        ({"package.json": '{"dependencies": {"a": "1", "b": "2"}, "devDependencies": {"c": "1"}}'}, 2),
        ({"package.json": '{"dependencies": {"a": "1"}}', "web/package.json": '{"dependencies": {"b": "1"}}'}, 2),
        ({"pyproject.toml": '[project]\nname = "x"\ndependencies = ["rich>=13", "typer"]'}, 2),
        ({"pyproject.toml": '[project]\nname = "x"'}, 0),
        ({"pyproject.toml": "[tool.ruff]\nline-length = 120"}, None),
        (
            {"pyproject.toml": '[project]\ndependencies = ["a"]', "package.json": '{"dependencies": {"b": "1"}}'},
            2,
        ),
    ],
)
def test_runtime_deps(files: dict[str, str], expected: int | None) -> None:
    assert runtime_deps(reader(files)) == expected


def test_private_card_without_clone_keeps_numbers_but_takes_copy_from_config(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(gather, "PROJECTS", tmp_path)
    previous = {"repo": "tarn", "tests": 5, "title": "old", "live": "old.dev", "private": True}
    spec = {"title": "tarn", "blurb": "b", "url": "https://t.dev", "live": "t.dev", "demo": True}
    card = gather.private_card("me", "tarn", spec, previous)
    assert card == {**previous, "title": "tarn", "blurb": "b", "url": "https://t.dev", "live": "t.dev", "demo": True}


def test_private_card_without_clone_or_history_is_skipped(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(gather, "PROJECTS", tmp_path)
    assert gather.private_card("me", "tarn", {"title": "tarn", "blurb": "b", "url": "u"}, None) is None


def make(root, paths: list[str]) -> None:
    for path in paths:
        target = root / path
        target.parent.mkdir(parents=True, exist_ok=True)
        if path.endswith("/"):
            target.mkdir(exist_ok=True)
        else:
            target.write_text("x")


@pytest.mark.parametrize(
    ("paths", "skills", "cases"),
    [
        ([], 0, 0),
        (["skills/a/SKILL.md", "skills/b/SKILL.md", "skills/README.md", "skills/c/notes.md"], 2, 0),
        (
            ["evals/a/01-x/", "evals/a/02-y/", "evals/a/fixtures/", "evals/b/01-z/", "evals/README.md", "evals/run.py"],
            0,
            3,
        ),
    ],
)
def test_plugin_counts(tmp_path, paths: list[str], skills: int, cases: int) -> None:
    make(tmp_path, paths)
    assert (gather.count_skills(tmp_path), gather.count_eval_cases(tmp_path)) == (skills, cases)


def result(passed: int, total: int, partial: bool = False, **suite: object) -> str:
    return json.dumps(
        {
            "partial": partial,
            "suite": {"threshold": 1, **suite},
            "aggregates": {"casesPassed": passed, "casesTotal": total},
        }
    )


@pytest.mark.parametrize(
    ("runs", "expected"),
    [
        ({}, None),
        ({"2026-11-25T01-33-57Z": result(42, 66)}, {"passed": 42, "total": 66, "run": "2026-11-25"}),
        (
            {
                "2026-11-25T01-33-57Z": result(42, 66),
                "2026-12-01T00-00-00Z": result(2, 2, tagFilters=["to-spec"]),
                "2026-12-02T00-00-00Z": result(1, 1, caseFilter="ui-designer/04-*"),
                "2026-12-03T00-00-00Z": result(60, 66, partial=True),
            },
            {"passed": 42, "total": 66, "run": "2026-11-25"},
        ),
        (
            {"2026-10-01T00-00-00Z": result(10, 66), "2026-12-10T00-00-00Z": result(63, 70)},
            {"passed": 63, "total": 70, "run": "2026-12-10"},
        ),
    ],
)
def test_latest_full_eval_skips_partial_and_filtered_runs(tmp_path, runs: dict[str, str], expected) -> None:
    for name, body in runs.items():
        (tmp_path / name).mkdir()
        (tmp_path / name / "aggregate-result.json").write_text(body)
    assert gather.latest_full_eval(tmp_path) == expected


NODE_TAP = """# duration_ms 59.2
# start of coverage report
# ----------------------------------------------------------
# file      | line % | branch % | funcs % | uncovered lines
# lib.js    |  91.50 |    66.67 |  100.00 | 3-4
# all files |  92.25 |    66.67 |  100.00 |
# end of coverage report
"""


@pytest.mark.parametrize(
    ("tap", "expected"),
    [(NODE_TAP, (92.25, 100.0)), ("# tests 3\n# pass 3\n", None), ("", None)],
)
def test_node_coverage(tap: str, expected: tuple[float, float] | None) -> None:
    assert node_coverage(tap) == expected


@pytest.mark.parametrize(
    ("report", "expected"),
    [
        ({"total": {"lines": {"total": 200, "covered": 180, "pct": 90}}}, (180, 200)),
        ({"totals": {"covered_lines": 45, "num_statements": 50, "percent_covered": 90.0}}, (45, 50)),
        ({"total": {"lines": {"total": 0, "covered": 0, "pct": "Unknown"}}}, None),
        ({}, None),
    ],
)
def test_covered_lines_reads_vitest_and_coverage_py(report: dict, expected: tuple[float, float] | None) -> None:
    assert covered_lines(report) == expected


@pytest.mark.parametrize(
    ("parts", "expected"),
    [
        ([], None),
        ([(90, 100)], 90.0),
        ([(180, 200), (10, 100)], 63.3),
        ([(1, 3)], 33.3),
    ],
)
def test_combine_coverage_weights_by_lines(parts: list[tuple[float, float]], expected: float | None) -> None:
    assert combine_coverage(parts) == expected


@pytest.mark.parametrize(
    ("project", "override", "expected"),
    [
        ({"url": "https://www.deluge.quest/", "live": True}, {}, "deluge.quest"),
        # Scoring only the host would measure whatever sits at the github.io root, not this project.
        (
            {"url": "https://dannybrown37.github.io/the-letter-station/", "live": True},
            {"live": "letters.dannybrown.dev"},
            "letters.dannybrown.dev",
        ),
        ({"url": "https://github.com/o/r"}, {}, None),
    ],
)
def test_live_host_is_the_site_the_card_names(project: dict, override: dict, expected: str | None) -> None:
    assert gather.live_host(project, override) == expected
