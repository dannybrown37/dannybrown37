# /// script
# requires-python = ">=3.12"
# ///
"""Collect real numbers for the profile into data.json.

Projects come from dannybrown.dev's projects.ts (the portfolio is the source of truth); each one
with a public GitHub repo gets a card. Public repos are shallow-cloned fresh, so the numbers match
the default branch and CI can run this.

Some numbers need a local clone under PROJECTS_DIR (default ~/projects), and CI has none:
- test counts and line coverage come from the repo's own test runners, which need installed deps
  (coverage only where the repo already has the tool: a vitest coverage provider, pytest-cov in its
  venv, or node --test's built-in coverage);
- private projects listed in map.toml come only from their clone, and so does the check that every
  claim on their card is backed by a real file or merged PR. An unproven claim stops the run.
Without a clone the last run's values are kept; a test count with no previous value falls back to
counting test definitions in the source.

    uv run gather.py                    # everything, including Lighthouse (about 10 minutes)
    uv run gather.py --no-lighthouse    # keep the previous Lighthouse scores; new sites still get measured
"""

import argparse
import configparser
import datetime as dt
import json
import os
import re
import shutil
import statistics
import subprocess
import tempfile
import tomllib
import urllib.error
import urllib.request
from collections.abc import Callable
from pathlib import Path
from urllib.parse import urlparse

from claims import unproven

ROOT = Path(__file__).parent
PROJECTS = Path(os.environ.get("PROJECTS_DIR") or Path.home() / "projects")
LOCAL_PROJECTS = PROJECTS / "dannybrown-dev/src/lib/projects.ts"
RUNNER_TIMEOUT = 900
LIGHTHOUSE = "lighthouse@13.8.0"
LIGHTHOUSE_RUNS = 3
# Where a repo keeps its code: the root and a web/ app. A private repo can name its own (code_dirs in map.toml).
PACKAGE_DIRS = ("", "web/")

JS_TEST_FILES = [f":(glob)**/*.{kind}.{ext}" for kind in ("test", "spec") for ext in ("ts", "tsx", "js", "mjs")]
PY_TEST_FILES = [":(glob)**/test_*.py", ":(glob)**/*_test.py"]
# Fallback only: one definition per test, so test.each / parametrize count once.
JS_TEST = r"^[[:space:]]*(test|it)(\.(only|skip|each|concurrent|fails|todo|fixme|slow|sequential))*[[:space:]]*\("
PY_TEST = r"^[[:space:]]*(async[[:space:]]+)?def test_"


def gh(path: str) -> tuple[int, object]:
    """GET a GitHub API path; returns (status, json). 202 = GitHub is still computing stats."""
    r = subprocess.run(["gh", "api", "-i", path], capture_output=True, text=True, check=False)
    head, _, body = r.stdout.replace("\r\n", "\n").partition("\n\n")
    m = re.match(r"HTTP/\S+ (\d+)", head)
    status = int(m.group(1)) if m else 0
    try:
        return status, json.loads(body) if body.strip() else None
    except json.JSONDecodeError:
        return status, None


def git(repo: Path, *args: str, check: bool = True) -> str:
    return subprocess.run(["git", "-C", str(repo), *args], check=check, capture_output=True, text=True).stdout


def load_projects(source: str) -> list[dict]:
    if LOCAL_PROJECTS.exists():
        path = LOCAL_PROJECTS
    else:
        with urllib.request.urlopen(f"https://raw.githubusercontent.com/{source}", timeout=30) as resp:
            path = Path(tempfile.mkdtemp()) / "projects.ts"
            path.write_bytes(resp.read())
    js = f'import("{path.as_uri()}").then(m => console.log(JSON.stringify(m.projects)))'
    out = subprocess.run(
        ["node", "--experimental-strip-types", "--no-warnings", "-e", js], check=True, capture_output=True, text=True
    )
    return json.loads(out.stdout)


def repo_for(project: dict, owner: str) -> str | None:
    """owner/name of a project's public repo, or None."""
    url = urlparse(project["url"])
    if url.netloc == "github.com":
        candidates = ["/".join(url.path.strip("/").split("/")[:2])]
    else:
        slug = re.sub(r"[ .]+", "-", project["name"].strip().lower())
        candidates = [f"{owner}/{slug}"]
    for full in candidates:
        status, meta = gh(f"repos/{full}")
        if status == 200 and isinstance(meta, dict) and not meta["private"]:
            return full
    return None


def live_host(project: dict, override: dict) -> str | None:
    """The host a card names and Lighthouse scores; an override in map.toml wins."""
    if not project.get("live"):
        return None
    return override.get("live") or urlparse(project["url"]).netloc.removeprefix("www.")


EXT = {
    "ts": "TypeScript",
    "tsx": "TypeScript",
    "mts": "TypeScript",
    "js": "JavaScript",
    "mjs": "JavaScript",
    "cjs": "JavaScript",
    "jsx": "JavaScript",
    "py": "Python",
    "css": "CSS",
    "html": "HTML",
    "sh": "Shell",
    "bash": "Shell",
    "tf": "HCL",
    "astro": "Astro",
    "svelte": "Svelte",
    "glsl": "GLSL",
    "lua": "Lua",
}
SKIP = re.compile(r"(^|/)(docs|node_modules|vendor|dist|build|fixtures)/|\.min\.")


def local_languages(repo: Path, ref: str) -> dict[str, int]:
    """Bytes per language, like GitHub's languages API but from the clone's tree."""
    out: dict[str, int] = {}
    for line in git(repo, "ls-tree", "-r", "-l", ref).splitlines():
        meta, path = line.split("\t", 1)
        size = meta.split()[3]
        lang = EXT.get(path.rsplit(".", 1)[-1]) if "." in path.rsplit("/", 1)[-1] else None
        if lang and size.isdigit() and not SKIP.search(path):
            out[lang] = out.get(lang, 0) + int(size)
    return dict(sorted(out.items(), key=lambda kv: -kv[1]))


def count_tests(repo: Path, ref: str, only: str | None = None, exclude: str | None = None) -> int:
    """Static test definitions at ref. only/exclude are top-level folders (tarn's e2e/)."""
    total = 0
    for pattern, files in ((JS_TEST, JS_TEST_FILES), (PY_TEST, PY_TEST_FILES)):
        specs = [f.replace("**/", f"{only}/**/") for f in files] if only else files
        if exclude:
            specs = [*specs, f":(exclude){exclude}/**"]
        out = git(repo, "grep", "-c", "-E", pattern, ref, "--", *specs, check=False)
        total += sum(int(line.rsplit(":", 1)[1]) for line in out.splitlines() if line.rsplit(":", 1)[1].isdigit())
    return total


def run(cmd: list[str], cwd: Path) -> subprocess.CompletedProcess[str] | None:
    try:
        return subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, timeout=RUNNER_TIMEOUT, check=False)
    except (subprocess.TimeoutExpired, FileNotFoundError):
        return None


def pytest_count(clone: Path) -> int | None:
    """pytest --collect-only, so every parametrize case counts. Uses the repo's venv when it has one."""
    pyproject = clone / "pyproject.toml"
    if not (clone / "pytest.ini").exists() and not (pyproject.exists() and "pytest" in pyproject.read_text()):
        return None
    venv = clone / ".venv/bin/python"
    base = ["--collect-only", "-q", "-p", "no:cacheprovider"]
    if venv.exists():
        cmd = [str(venv), "-m", "pytest", *base]
    else:
        cmd = ["uv", "run", "--no-project", "--with", "pytest", "--with", "pytest-xdist", "pytest", *base, "-n0"]
    r = run(cmd, clone)
    # Only the summary line: test ids can contain text like "collected 3 items".
    summary = (r.stdout.strip().splitlines() or [""])[-1] if r else ""
    m = re.match(r"(\d+)(?:/\d+)? tests? collected", summary)
    if not m or "error" in summary:
        return None
    return int(m.group(1))


Lines = tuple[float, float]
# Coverage.py measures everything under the repo unless told otherwise; tests covering themselves don't count.
# Without include_namespace_packages it skips untested files in folders with no __init__.py, which inflates the number.
COVERAGERC = """[run]
source = .
omit = tests/*, */tests/*, test_*.py, */test_*.py, *_test.py, conftest.py, */conftest.py, .venv/*
[report]
include_namespace_packages = true
"""


def covered_lines(report: dict) -> Lines | None:
    """(covered, total) lines from a vitest json-summary or a coverage.py JSON report."""
    if "total" in report:
        lines = report["total"].get("lines", {})
        covered, total = lines.get("covered", 0), lines.get("total", 0)
    elif "totals" in report:
        covered, total = report["totals"].get("covered_lines", 0), report["totals"].get("num_statements", 0)
    else:
        return None
    return (covered, total) if total else None


def node_coverage(lcov: str, sources: dict[str, int]) -> Lines | None:
    """node --test leaves out files no test loads, so their lines are added here as uncovered."""
    seen = set(re.findall(r"^SF:(.+)$", lcov, re.MULTILINE))
    if not seen:
        return None
    covered = sum(int(n) for n in re.findall(r"^LH:(\d+)$", lcov, re.MULTILINE))
    total = sum(int(n) for n in re.findall(r"^LF:(\d+)$", lcov, re.MULTILINE))
    return covered, total + sum(lines for path, lines in sources.items() if path not in seen)


def source_lines(clone: Path) -> dict[str, int]:
    """Line count of every tracked JS/TS source file: no tests, type declarations or vendored folders."""
    tracked = git(clone, "ls-files", "*.js", "*.mjs", "*.ts").splitlines()
    skip = re.compile(r"\.(test|spec)\.|\.d\.ts$")
    kept = [path for path in tracked if not skip.search(path) and not SKIP.search(path)]
    return {path: len((clone / path).read_text().splitlines()) for path in kept}


def combine_coverage(parts: list[Lines]) -> float | None:
    total = sum(t for _, t in parts)
    return round(100 * sum(c for c, _ in parts) / total, 1) if total else None


def pytest_coverage(clone: Path) -> Lines | None:
    """Runs the suite under pytest-cov, only if the repo's own venv already has it."""
    venv = clone / ".venv/bin/python"
    probe = run([str(venv), "-c", "import pytest_cov"], clone) if venv.exists() else None
    if not probe or probe.returncode != 0:
        return None
    tmp = Path(tempfile.mkdtemp())
    (tmp / "coveragerc").write_text(COVERAGERC)
    cov = [f"--cov-config={tmp / 'coveragerc'}", "--cov", f"--cov-report=json:{tmp / 'cov.json'}"]
    run([str(venv), "-m", "pytest", "-q", "-p", "no:cacheprovider", *cov], clone)
    out = tmp / "cov.json"
    if not out.exists():
        return None
    # A local clone can hold stale build output and other ignored copies of the code.
    tracked = set(git(clone, "ls-files", "*.py").splitlines())
    files = [f["summary"] for path, f in json.loads(out.read_text())["files"].items() if path in tracked]
    return covered_lines({"totals": {key: sum(f[key] for f in files) for key in ("covered_lines", "num_statements")}})


def vitest_count(pkg_dir: Path) -> tuple[int | None, Lines | None]:
    """vitest run's own total; `vitest list` doesn't expand test.each, so the suite has to run.
    Line coverage comes from the same run when the repo already has a coverage provider."""
    tmp = Path(tempfile.mkdtemp())
    cmd = [str(pkg_dir / "node_modules/.bin/vitest"), "run", "--reporter=json", f"--outputFile={tmp / 'vitest.json'}"]
    if (pkg_dir / "node_modules/@vitest/coverage-v8").exists():
        cmd += [
            "--coverage.enabled=true",
            "--coverage.reporter=json-summary",
            f"--coverage.reportsDirectory={tmp / 'cov'}",
        ]
    run(cmd, pkg_dir)
    if not (tmp / "vitest.json").exists():
        return None, None
    summary = tmp / "cov/coverage-summary.json"
    lines = covered_lines(json.loads(summary.read_text())) if summary.exists() else None
    return json.loads((tmp / "vitest.json").read_text()).get("numTotalTests"), lines


def node_test_count(clone: Path, script: str) -> tuple[int | None, Lines | None]:
    """node --test, the built-in runner: its TAP summary has the total, and its lcov report needs no deps."""
    lcov = Path(tempfile.mkdtemp()) / "lcov.info"
    flags = (
        "--test-reporter=tap --test-reporter-destination=stdout "
        f"--test-reporter=lcov --test-reporter-destination={lcov} "
        "--experimental-test-coverage --test-coverage-exclude='**/*.test.*'"
    )
    r = run(["sh", "-c", script.replace("node --test", f"node --test {flags}", 1)], clone)
    out = r.stdout if r else ""
    m = re.search(r"^# tests (\d+)", out, re.MULTILINE)
    lines = node_coverage(lcov.read_text(), source_lines(clone)) if lcov.exists() else None
    return (int(m.group(1)) if m else None), lines


def playwright_count(clone: Path) -> int | None:
    r = run([str(clone / "node_modules/.bin/playwright"), "test", "--list"], clone)
    m = re.search(r"Total: (\d+) tests?", r.stdout if r else "")
    return int(m.group(1)) if m else None


def runner_counts(clone: Path, dirs: tuple[str, ...] = PACKAGE_DIRS) -> dict | None:
    """Tests as the repo's runners count them, in a local clone with deps installed. None if any runner fails."""
    if not (clone / ".git").exists():
        return None
    unit, e2e, found, lines = 0, None, False, []
    for pkg_dir in (clone / d for d in dirs):
        n = pytest_count(pkg_dir)
        if n is not None:
            unit, found = unit + n, True
            if part := pytest_coverage(pkg_dir):
                lines.append(part)
        package = pkg_dir / "package.json"
        if not package.exists():
            continue
        if (pkg_dir / "node_modules/.bin/vitest").exists():
            n, part = vitest_count(pkg_dir)
        elif (script := json.loads(package.read_text()).get("scripts", {}).get("test", "")).startswith("node --test"):
            n, part = node_test_count(pkg_dir, script)
        else:
            continue
        if n is None:
            return None
        unit, found = unit + n, True
        if part:
            lines.append(part)
    if (clone / "playwright.config.ts").exists() and (clone / "node_modules/.bin/playwright").exists():
        e2e = playwright_count(clone)
        if e2e is None:
            return None
    return {"tests": unit, "e2e": e2e, "coverage": combine_coverage(lines)} if found else None


def test_counts(repo: str, previous: dict | None, static: dict, dirs: tuple[str, ...] = PACKAGE_DIRS) -> dict:
    """Runner counts and coverage from the local clone, else last run's, else the static count."""
    counted = runner_counts(PROJECTS / repo, dirs)
    if counted:
        return {**counted, "tests_from": "runner"}
    if previous and previous.get("tests_from") == "runner":
        keep = ("tests", "e2e", "coverage")
        return {**{k: previous.get(k) for k in keep}, "tests_from": "runner"}
    print(f"{repo}: no runner count, using test definitions in the source")
    return {**static, "coverage": None, "tests_from": "static"}


def shallow_clone(full: str, into: Path) -> Path:
    dest = into / full.replace("/", "__")
    subprocess.run(["git", "clone", "-q", "--depth", "1", f"https://github.com/{full}.git", str(dest)], check=True)
    return dest


def ci_passing(full: str, branch: str) -> bool:
    """The workflow that last ran on a push to the default branch is green, counting its scheduled runs too.
    Other scheduled workflows (data checks, say) and Dependabot's own jobs don't count.
    A workflow that is switched off proves nothing about the code there now, however its last run went."""

    def finished(path: str) -> list[dict]:
        _, runs = gh(f"repos/{full}/actions/{path}branch={branch}&status=completed&per_page=20")
        return (runs.get("workflow_runs") or []) if isinstance(runs, dict) else []

    pushed = finished("runs?event=push&")
    if not pushed:
        return False
    workflow = pushed[0]["workflow_id"]
    _, meta = gh(f"repos/{full}/actions/workflows/{workflow}")
    if not isinstance(meta, dict) or meta.get("state") != "active":
        return False
    same = finished(f"workflows/{workflow}/runs?")
    latest = next((run for run in same if run["event"] in ("push", "schedule")), pushed[0])
    return latest["conclusion"] == "success"


def latest_tag(full: str) -> str | None:
    out = subprocess.run(
        ["git", "ls-remote", "--tags", "--refs", f"https://github.com/{full}.git"],
        capture_output=True,
        text=True,
        check=False,
    ).stdout
    tags = [line.rsplit("/", 1)[1] for line in out.splitlines()]
    semver = [t for t in tags if re.fullmatch(r"v?\d+\.\d+\.\d+", t)]
    return max(semver, key=lambda t: tuple(int(n) for n in t.lstrip("v").split("."))) if semver else None


Reader = Callable[[str], str | None]


def clone_reader(clone: Path) -> Reader:
    return lambda path: (clone / path).read_text() if (clone / path).is_file() else None


def ref_reader(repo: Path, ref: str) -> Reader:
    return lambda path: git(repo, "show", f"{ref}:{path}", check=False) or None


def parse_jsonc(text: str) -> dict:
    """tsconfig-style JSON: comments and trailing commas allowed. Skips over strings so URLs survive."""
    out, i = [], 0
    while i < len(text):
        c = text[i]
        if c == '"':
            m = re.match(r'"(?:\\.|[^"\\])*"', text[i:])
            end = i + (m.end() if m else 1)
            out.append(text[i:end])
            i = end
        elif text.startswith("//", i):
            i = text.find("\n", i) if "\n" in text[i:] else len(text)
        elif text.startswith("/*", i):
            i = text.find("*/", i) + 2 if "*/" in text[i:] else len(text)
        else:
            out.append(c)
            i += 1
    return json.loads(re.sub(r",(\s*[}\]])", r"\1", "".join(out)))


def ty_strict(cfg: dict) -> bool:
    """ty has no strict mode; the nearest is every rule raised to an error."""
    return cfg.get("rules", {}).get("all") == "error"


def strict_types(read: Reader, dirs: tuple[str, ...] = PACKAGE_DIRS) -> bool | None:
    """True if every type checker the repo configures (in any of dirs) runs strict; None if it configures none."""
    found: list[bool] = []
    for d in dirs:
        if text := read(f"{d}tsconfig.json"):
            cfg = parse_jsonc(text)
            opts = cfg.get("compilerOptions", {})
            preset = re.search(r"strict(est)?(\.json)?$", str(cfg.get("extends", "")))
            found.append(opts.get("strict", bool(preset)) is True)
        if text := read(f"{d}pyproject.toml"):
            tool = tomllib.loads(text).get("tool", {})
            if "mypy" in tool:
                found.append(tool["mypy"].get("strict") is True)
            if "pyright" in tool:
                found.append(tool["pyright"].get("typeCheckingMode") == "strict")
            if "ty" in tool:
                found.append(ty_strict(tool["ty"]))
        if text := read(f"{d}ty.toml"):
            found.append(ty_strict(tomllib.loads(text)))
        if text := read(f"{d}mypy.ini"):
            ini = configparser.ConfigParser()
            ini.read_string(text)
            found.append(ini.getboolean("mypy", "strict", fallback=False))
        if text := read(f"{d}pyrightconfig.json"):
            found.append(parse_jsonc(text).get("typeCheckingMode") == "strict")
    return all(found) if found else None


def runtime_deps(read: Reader, dirs: tuple[str, ...] = PACKAGE_DIRS) -> int | None:
    """Runtime dependencies across each dir's package.json and pyproject [project]; dev tools don't count."""
    counts = []
    for d in dirs:
        if text := read(f"{d}package.json"):
            counts.append(len(json.loads(text).get("dependencies") or {}))
        if (text := read(f"{d}pyproject.toml")) and "project" in (py := tomllib.loads(text)):
            counts.append(len(py["project"].get("dependencies") or []))
    return sum(counts) if counts else None


def count_skills(root: Path) -> int:
    return len(list(root.glob("skills/*/SKILL.md")))


def count_eval_cases(root: Path) -> int:
    """Eval cases are numbered dirs under each suite (evals/<suite>/01-name); fixtures and scripts aren't cases."""
    return sum(1 for d in root.glob("evals/*/*") if d.is_dir() and re.match(r"\d+-", d.name))


def latest_full_eval(results: Path) -> dict | None:
    """The newest run of every case: not partial, not narrowed to some suites or cases. Results are local only."""
    for run_dir in sorted(results.glob("*/"), reverse=True):
        report = run_dir / "aggregate-result.json"
        if not report.exists():
            continue
        data = json.loads(report.read_text())
        suite = data.get("suite") or {}
        if data.get("partial") or suite.get("tagFilters") or suite.get("caseFilter"):
            continue
        agg = data["aggregates"]
        return {"passed": agg["casesPassed"], "total": agg["casesTotal"], "run": run_dir.name[:10]}
    return None


def plugin(clone: Path, repo: str, previous: dict | None) -> dict | None:
    """Skills and eval cases from the default branch; the eval pass rate needs my local results, so CI keeps it."""
    if not (clone / ".claude-plugin").is_dir():
        return None
    local = PROJECTS / repo / "evals/results"
    evals = latest_full_eval(local) if local.is_dir() else (previous or {}).get("evals")
    return {"skills": count_skills(clone), "eval_cases": count_eval_cases(clone), "evals": evals}


def quality(read: Reader, dirs: tuple[str, ...] = PACKAGE_DIRS) -> dict:
    return {
        "strict": strict_types(read, dirs),
        "deps": runtime_deps(read, dirs),
    }


def lighthouse(url: str) -> dict | None:
    """Median mobile performance, accessibility and best practices over a few runs, or None if Lighthouse can't run."""
    env = {**os.environ}
    if "CHROME_PATH" not in env and shutil.which("google-chrome"):
        env["CHROME_PATH"] = shutil.which("google-chrome") or ""
    perf, a11y, bp = [], [], []
    with tempfile.TemporaryDirectory() as tmp:
        for i in range(LIGHTHOUSE_RUNS):
            out = Path(tmp) / f"{i}.json"
            subprocess.run(
                [
                    "npx",
                    "-y",
                    LIGHTHOUSE,
                    url,
                    "--only-categories=performance,accessibility,best-practices",
                    "--output=json",
                    f"--output-path={out}",
                    "--quiet",
                    "--chrome-flags=--headless=new --no-sandbox",
                ],
                # Under WSL chrome-launcher makes its profile dirs in the cwd; keep them in tmp.
                env=env,
                cwd=tmp,
                capture_output=True,
                text=True,
                timeout=240,
                check=False,
            )
            if not out.exists():
                continue
            report = json.loads(out.read_text())
            cats = report.get("categories", {})
            if report.get("runtimeError") or cats.get("performance", {}).get("score") is None:
                continue
            perf.append(round(cats["performance"]["score"] * 100))
            a11y.append(round(cats["accessibility"]["score"] * 100))
            bp.append(round(cats["best-practices"]["score"] * 100))
    if not perf:
        print(f"lighthouse: no usable run for {url}")
        return None
    return {
        "performance": int(statistics.median(perf)),
        "accessibility": int(statistics.median(a11y)),
        "best_practices": int(statistics.median(bp)),
        "runs": len(perf),
    }


def check_claims(full: str, spec: dict, clone: Path, ref: str) -> None:
    """Stop the run if the card claims something the repo doesn't back up."""
    read = ref_reader(clone, ref)

    def merged(number: int) -> bool:
        status, pull = gh(f"repos/{full}/pulls/{number}")
        return status == 200 and isinstance(pull, dict) and pull.get("merged") is True

    if problems := unproven(spec, lambda path: read(path) is not None, merged):
        hint = f"If the proof merged recently, run: git -C {clone} fetch"
        raise SystemExit("\n".join([f"map.toml claims that {full} at {ref} doesn't back up:", *problems, hint]))


def private_card(owner: str, repo: str, spec: dict, previous: dict | None) -> dict | None:
    """CI can't see private repos, so without the local clone the last run's numbers are kept."""
    clone = PROJECTS / repo
    copy = {key: spec.get(key) for key in ("title", "blurb", "url", "live")} | {"demo": spec.get("demo", False)}
    if not (clone / ".git").exists():
        if not previous:
            return None
        print(f"keep {repo}: no local clone, claims not checked")
        return {**previous, **copy}
    ref = git(clone, "symbolic-ref", "--short", "refs/remotes/origin/HEAD").strip() or "HEAD"
    check_claims(f"{owner}/{repo}", spec, clone, ref)
    e2e = spec.get("e2e_dir")
    static = {"tests": count_tests(clone, ref, exclude=e2e), "e2e": count_tests(clone, ref, only=e2e) if e2e else None}
    dirs = tuple(f"{d}/" if d else "" for d in spec.get("code_dirs", ["", "web"]))
    return {
        **test_counts(repo, previous, static, dirs),
        "repo": repo,
        **copy,
        "private": True,
        "languages": local_languages(clone, ref),
        "quality": quality(ref_reader(clone, ref), dirs),
        "ci": ci_passing(f"{owner}/{repo}", ref.removeprefix("origin/")),
        "release": None,
    }


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument(
        "--no-lighthouse",
        action="store_true",
        help="keep the previous Lighthouse scores (new sites still get measured)",
    )
    args = ap.parse_args()
    cfg = tomllib.loads((ROOT / "map.toml").read_text())
    out_path = ROOT / "data.json"
    previous = json.loads(out_path.read_text()) if out_path.exists() else {}
    before = {p["repo"]: p for p in previous.get("projects", [])}
    cards = []
    for repo, spec in cfg.get("private", {}).items():
        card = private_card(cfg["owner"], repo, spec, before.get(repo))
        if card:
            cards.append(card)
    with tempfile.TemporaryDirectory() as tmp:
        for p in load_projects(cfg["projects_source"]):
            full = repo_for(p, cfg["owner"])
            if not full:
                print(f"skip {p['name']}: no public repo")
                continue
            _, meta = gh(f"repos/{full}")
            assert isinstance(meta, dict)
            clone = shallow_clone(full, Path(tmp))
            branch = meta["default_branch"]
            repo = full.split("/")[1]
            cards.append(
                {
                    **test_counts(repo, before.get(repo), {"tests": count_tests(clone, "HEAD"), "e2e": None}),
                    "repo": repo,
                    "title": p["name"],
                    "blurb": p.get("blurb") or p["description"],
                    "url": meta["html_url"],
                    "live": live_host(p, cfg.get("overrides", {}).get(repo, {})),
                    "private": False,
                    "languages": gh(f"repos/{full}/languages")[1],
                    "quality": quality(clone_reader(clone)),
                    "ci": ci_passing(full, branch),
                    "release": latest_tag(full),
                    "plugin": plugin(clone, repo, (before.get(repo) or {}).get("plugin")),
                }
            )
            print(f"{full}: done")
    for card in cards:
        old = (before.get(card["repo"]) or {}).get("lighthouse")
        if not card["live"]:
            card["lighthouse"] = None
        elif args.no_lighthouse and old:
            card["lighthouse"] = old
        else:
            card["lighthouse"] = lighthouse(f"https://{card['live']}")
            print(f"lighthouse {card['live']}: {card['lighthouse']}")
    out = {"built": dt.datetime.now(dt.UTC).date().isoformat(), "projects": cards}
    out_path.write_text(json.dumps(out, indent=2) + "\n")
    print(f"wrote data.json ({len(cards)} projects)")


if __name__ == "__main__":
    main()
