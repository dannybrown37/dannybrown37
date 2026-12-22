import json
import subprocess
import sys
from pathlib import Path

import pytest

import gather
from gather import (
    ci_passing,
    combine_coverage,
    covered_lines,
    node_coverage,
    parse_jsonc,
    pytest_coverage,
    runtime_deps,
    source_lines,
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


LCOV = "SF:js/logic.js\nLF:90\nLH:81\nend_of_record\nSF:js/data.js\nLF:10\nLH:10\nend_of_record\n"


@pytest.mark.parametrize(
    ("lcov", "sources", "expected"),
    [
        (LCOV, {"js/logic.js": 90, "js/data.js": 10}, (91, 100)),
        # app.js is imported by no test: node leaves it out, but its lines are still untested.
        (LCOV, {"js/logic.js": 90, "js/data.js": 10, "js/app.js": 100}, (91, 200)),
        ("", {"js/app.js": 100}, None),
    ],
)
def test_node_coverage_counts_files_no_test_loads(
    lcov: str, sources: dict[str, int], expected: tuple[float, float] | None
) -> None:
    assert node_coverage(lcov, sources) == expected


def test_source_lines_skips_tests_docs_and_other_files(tmp_path) -> None:
    files = {"js/a.js": "1\n2\n", "s/b.ts": "1\n", "js/a.test.js": "1\n", "types/x.d.ts": "1\n", "docs/c.js": "1\n"}
    for name, text in files.items():
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / name).write_text(text)
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    subprocess.run(["git", "add", "."], cwd=tmp_path, check=True)
    assert source_lines(tmp_path) == {"js/a.js": 2, "s/b.ts": 1}


@pytest.mark.parametrize(
    ("runs", "expected"),
    [
        ([(1, "push", "success")], True),
        ([(1, "push", "failure")], False),
        ([(1, "schedule", "failure"), (1, "push", "success")], False),
        ([(1, "push", "success"), (1, "schedule", "failure")], True),
        ([(2, "schedule", "failure"), (1, "push", "success")], True),
        ([(1, "workflow_dispatch", "failure"), (1, "push", "success")], True),
        ([(2, "schedule", "success")], False),
        ([], False),
    ],
)
def test_ci_passing_counts_scheduled_runs_of_the_same_workflow(
    monkeypatch, runs: list[tuple[int, str, str]], expected: bool
) -> None:
    newest_first = [{"workflow_id": w, "event": e, "conclusion": c} for w, e, c in runs]

    def fake_gh(path: str) -> tuple[int, dict]:
        if "event=push" in path:
            return 200, {"workflow_runs": [r for r in newest_first if r["event"] == "push"]}
        workflow = int(path.split("/workflows/")[1].split("/")[0])
        if not path.split("?")[0].endswith("/runs"):
            return 200, {"state": "active"}
        return 200, {"workflow_runs": [r for r in newest_first if r["workflow_id"] == workflow]}

    monkeypatch.setattr(gather, "gh", fake_gh)
    assert ci_passing("o/r", "main") is expected


@pytest.mark.parametrize(
    ("state", "expected"), [("active", True), ("disabled_manually", False), ("disabled_inactivity", False)]
)
def test_ci_passing_needs_the_workflow_switched_on(monkeypatch: pytest.MonkeyPatch, state: str, expected: bool) -> None:
    runs = {"workflow_runs": [{"workflow_id": 1, "event": "push", "conclusion": "success"}]}
    monkeypatch.setattr(gather, "gh", lambda path: (200, runs if "/runs?" in path else {"state": state}))
    assert ci_passing("o/r", "main") is expected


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


def test_pytest_coverage_counts_scripts_no_test_imports(tmp_path: Path) -> None:
    files = {
        "pkg/__init__.py": "",
        "pkg/used.py": "A = 1\nB = 2\n",
        "tools/deep/unused.py": "C = 3\nD = 4\n",
        "tests/test_used.py": "import pkg.used\n\n\ndef test_a():\n    assert pkg.used.A == 1\n",
        ".venv/bin/python": f'#!/bin/sh\nexec "{sys.executable}" "$@"\n',
    }
    for path, text in files.items():
        (tmp_path / path).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / path).write_text(text)
    (tmp_path / ".venv/bin/python").chmod(0o755)
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    subprocess.run(["git", "add", "pkg", "tools", "tests"], cwd=tmp_path, check=True)
    (tmp_path / "build/lib").mkdir(parents=True)
    (tmp_path / "build/lib/stale.py").write_text("E = 5\nF = 6\n")
    assert pytest_coverage(tmp_path) == (2, 4)
