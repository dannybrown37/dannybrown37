import pytest

from gather import (
    alerts_from,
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


DISABLED = {"message": "Dependabot alerts are disabled for this repository."}


@pytest.mark.parametrize(
    ("status", "body", "previous", "expected"),
    [
        (200, [], None, 0),
        (200, [{"number": 1}, {"number": 2}], 0, 2),
        (403, DISABLED, 0, None),
        (403, {"message": "Resource not accessible by integration"}, 0, 0),
        (403, {"message": "Resource not accessible by integration"}, None, None),
        (404, None, 3, 3),
    ],
)
def test_alerts_from(status: int, body: object, previous: int | None, expected: int | None) -> None:
    assert alerts_from(status, body, previous) == expected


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
