# /// script
# requires-python = ">=3.12"
# ///
"""Collect real numbers for the profile into data.json.

Projects come from dannybrown.dev's projects.ts (the portfolio is the source of truth); each one
with a public GitHub repo gets a card. Public repos are shallow-cloned fresh, so the numbers match
the default branch and CI can run this.

Some numbers need a local clone under PROJECTS_DIR (default ~/projects), and CI has none:
- test counts come from the repo's own test runners, which need installed deps;
- private projects listed in map.toml come only from their clone.
Without a clone the last run's values are kept; a test count with no previous value falls back to
counting test definitions in the source. The prompt count comes from ccgarden's ccstats.db
(CCSTATS_DB) and is kept from the last run when the db isn't there. Merged PRs in public repos come
from GitHub search; the private-repo count needs my gh login, so CI keeps the last one.

    uv run gather.py                    # everything, including Lighthouse (about 10 minutes)
    uv run gather.py --no-lighthouse    # keep the previous Lighthouse scores
"""

import argparse
import datetime as dt
import json
import os
import re
import shutil
import sqlite3
import statistics
import subprocess
import sys
import tempfile
import time
import tomllib
import urllib.error
import urllib.request
from pathlib import Path
from urllib.parse import urlparse

ROOT = Path(__file__).parent
PROJECTS = Path(os.environ.get("PROJECTS_DIR") or Path.home() / "projects")
CCSTATS = Path(os.environ.get("CCSTATS_DB") or Path.home() / ".claude/ccstats.db")
LOCAL_PROJECTS = PROJECTS / "dannybrown-dev/src/lib/projects.ts"
RUNNER_TIMEOUT = 900
LIGHTHOUSE = "lighthouse@13.8.0"
LIGHTHOUSE_RUNS = 3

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


def get_json(url: str) -> dict | None:
    """None on 404 or bad JSON; pypistats rate-limits (429), so that is retried."""
    for attempt in range(5):
        try:
            with urllib.request.urlopen(
                urllib.request.Request(url, headers={"User-Agent": "profile-gather"}), timeout=30
            ) as resp:
                return json.load(resp)
        except urllib.error.HTTPError as e:
            if e.code != 429:
                return None
            time.sleep(5 * (attempt + 1))
        except (urllib.error.URLError, json.JSONDecodeError):
            return None
    print(f"rate-limited, gave up: {url}")
    return None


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


def weekly_commits(full: str, weeks: int) -> list[int]:
    for _ in range(12):
        status, data = gh(f"repos/{full}/stats/commit_activity")
        if status == 200 and isinstance(data, list):
            return [w["total"] for w in data][-weeks:]
        time.sleep(5)
    sys.exit(f"{full}: GitHub never finished computing commit stats")


def today() -> dt.date:
    """GitHub buckets commit_activity by UTC weeks, so the build date is UTC too."""
    return dt.datetime.now(dt.UTC).date()


def week_starts(day: dt.date, n: int) -> list[dt.date]:
    """Same buckets as GitHub's commit_activity: weeks start on Sunday, the last holds day."""
    last = day - dt.timedelta(days=(day.weekday() + 1) % 7)
    return [last - dt.timedelta(weeks=n - 1 - i) for i in range(n)]


def local_weekly(repo: Path, ref: str, weeks: int) -> list[int]:
    """My commits per week on the default branch; other authors (bots) don't count."""
    email = git(repo, "config", "user.email").strip()
    starts = week_starts(today(), weeks)
    out = git(repo, "log", ref, f"--author={email}", f"--since={starts[0].isoformat()}", "--format=%ct")
    counts = [0] * weeks
    for line in out.split():
        i = (dt.datetime.fromtimestamp(int(line), dt.UTC).date() - starts[0]).days // 7
        if 0 <= i < weeks:
            counts[i] += 1
    return counts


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


def vitest_count(pkg_dir: Path) -> int | None:
    """vitest run's own total; `vitest list` doesn't expand test.each, so the suite has to run."""
    out = Path(tempfile.mkdtemp()) / "vitest.json"
    run([str(pkg_dir / "node_modules/.bin/vitest"), "run", "--reporter=json", f"--outputFile={out}"], pkg_dir)
    if not out.exists():
        return None
    return json.loads(out.read_text()).get("numTotalTests")


def node_test_count(clone: Path, script: str) -> int | None:
    """node --test, the built-in runner: its TAP summary has the total."""
    r = run(["sh", "-c", script.replace("node --test", "node --test --test-reporter=tap", 1)], clone)
    m = re.search(r"^# tests (\d+)", r.stdout if r else "", re.MULTILINE)
    return int(m.group(1)) if m else None


def playwright_count(clone: Path) -> int | None:
    r = run([str(clone / "node_modules/.bin/playwright"), "test", "--list"], clone)
    m = re.search(r"Total: (\d+) tests?", r.stdout if r else "")
    return int(m.group(1)) if m else None


def runner_counts(clone: Path) -> dict | None:
    """Tests as the repo's runners count them, in a local clone with deps installed. None if any runner fails."""
    if not (clone / ".git").exists():
        return None
    unit, e2e, found = 0, None, False
    n = pytest_count(clone)
    if n is not None:
        unit, found = unit + n, True
    for pkg_dir in (clone, clone / "web"):
        package = pkg_dir / "package.json"
        if not package.exists():
            continue
        if (pkg_dir / "node_modules/.bin/vitest").exists():
            n = vitest_count(pkg_dir)
        elif (script := json.loads(package.read_text()).get("scripts", {}).get("test", "")).startswith("node --test"):
            n = node_test_count(pkg_dir, script)
        else:
            continue
        if n is None:
            return None
        unit, found = unit + n, True
    if (clone / "playwright.config.ts").exists() and (clone / "node_modules/.bin/playwright").exists():
        e2e = playwright_count(clone)
        if e2e is None:
            return None
    return {"tests": unit, "e2e": e2e} if found else None


def test_counts(repo: str, previous: dict | None, static: dict) -> dict:
    """Runner counts from the local clone, else last run's, else the static count."""
    counted = runner_counts(PROJECTS / repo)
    if counted:
        return {**counted, "tests_from": "runner"}
    if previous and previous.get("tests_from") == "runner":
        return {"tests": previous["tests"], "e2e": previous.get("e2e"), "tests_from": "runner"}
    print(f"{repo}: no runner count, using test definitions in the source")
    return {**static, "tests_from": "static"}


def shallow_clone(full: str, into: Path) -> Path:
    dest = into / full.replace("/", "__")
    subprocess.run(["git", "clone", "-q", "--depth", "1", f"https://github.com/{full}.git", str(dest)], check=True)
    return dest


def ci_passing(full: str, branch: str) -> bool:
    """The latest finished push run on the default branch is green. Dependabot's own jobs don't count."""
    _, runs = gh(f"repos/{full}/actions/runs?branch={branch}&event=push&status=completed&per_page=1")
    latest = runs.get("workflow_runs") or [] if isinstance(runs, dict) else []
    return bool(latest) and latest[0]["conclusion"] == "success"


def last_shipped(full: str, owner: str, branch: str) -> tuple[str, str]:
    """The later of my last merged PR and my last commit on the default branch.

    Some repos get direct pushes after their last PR; bot commits (Dependabot) don't count.
    """
    out = subprocess.run(
        ["gh", "pr", "list", "-R", full, "--state", "merged", "--author", owner, "-L", "30", "--json", "mergedAt"],
        capture_output=True,
        text=True,
        check=False,
    )
    candidates = [
        (max(p["mergedAt"] for p in prs)[:10], "merged PR") for prs in [json.loads(out.stdout or "[]")] if prs
    ]
    _, commits = gh(f"repos/{full}/commits?sha={branch}&author={owner}&per_page=1")
    if isinstance(commits, list) and commits:
        candidates.append((commits[0]["commit"]["committer"]["date"][:10], "push to default branch"))
    return max(candidates, key=lambda c: (c[0], c[1] == "merged PR")) if candidates else ("", "unknown")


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


def downloads(clone: Path, full: str) -> dict | None:
    """Last month's downloads, only for a package whose registry page links back to this repo."""
    back = f"github.com/{full}".lower()
    pyproject = clone / "pyproject.toml"
    if pyproject.exists():
        name = tomllib.loads(pyproject.read_text()).get("project", {}).get("name")
        meta = get_json(f"https://pypi.org/pypi/{name}/json") if name else None
        urls = [
            *((meta or {}).get("info", {}).get("project_urls") or {}).values(),
            (meta or {}).get("info", {}).get("home_page") or "",
        ]
        if meta and any(back in (u or "").lower() for u in urls):
            stats = get_json(f"https://pypistats.org/api/packages/{name}/recent")
            if stats:
                return {"registry": "PyPI", "package": name, "last_month": stats["data"]["last_month"]}
    package = clone / "package.json"
    if package.exists():
        pkg = json.loads(package.read_text())
        repo = pkg.get("repository")
        repo_url = repo.get("url", "") if isinstance(repo, dict) else repo or ""
        if not pkg.get("private") and back in repo_url.lower():
            stats = get_json(f"https://api.npmjs.org/downloads/point/last-month/{pkg['name']}")
            if stats and "downloads" in stats:
                return {"registry": "npm", "package": pkg["name"], "last_month": stats["downloads"]}
    return None


def coverage(clone: Path) -> float | None:
    """Line coverage from a vitest/istanbul summary the repo already wrote. Never estimated."""
    summary = clone / "coverage" / "coverage-summary.json"
    if not summary.exists():
        return None
    return json.loads(summary.read_text())["total"]["lines"]["pct"]


def lighthouse(url: str) -> dict | None:
    """Median mobile performance and accessibility over a few runs, or None if Lighthouse can't run."""
    env = {**os.environ}
    if "CHROME_PATH" not in env and shutil.which("google-chrome"):
        env["CHROME_PATH"] = shutil.which("google-chrome") or ""
    perf, a11y = [], []
    with tempfile.TemporaryDirectory() as tmp:
        for i in range(LIGHTHOUSE_RUNS):
            out = Path(tmp) / f"{i}.json"
            subprocess.run(
                [
                    "npx",
                    "-y",
                    LIGHTHOUSE,
                    url,
                    "--only-categories=performance,accessibility",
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
    if not perf:
        print(f"lighthouse: no usable run for {url}")
        return None
    return {
        "performance": int(statistics.median(perf)),
        "accessibility": int(statistics.median(a11y)),
        "runs": len(perf),
    }


def private_card(repo: str, spec: dict, weeks: int, previous: dict | None) -> dict | None:
    """CI can't see private repos, so without the local clone the last run's numbers are kept."""
    clone = PROJECTS / repo
    if not (clone / ".git").exists():
        if previous:
            print(f"keep {repo}: no local clone")
        return previous
    ref = git(clone, "symbolic-ref", "--short", "refs/remotes/origin/HEAD").strip() or "HEAD"
    e2e = spec.get("e2e_dir")
    static = {"tests": count_tests(clone, ref, exclude=e2e), "e2e": count_tests(clone, ref, only=e2e) if e2e else None}
    return {
        **test_counts(repo, previous, static),
        "repo": repo,
        "title": spec["title"],
        "blurb": spec["blurb"],
        "url": spec["url"],
        "live": spec.get("live"),
        "private": True,
        "languages": local_languages(clone, ref),
        "coverage": coverage(clone),
        "ci": None,
        "shipped": git(clone, "log", "-1", "--format=%cs", ref).strip(),
        "shipped_from": "merge to main",
        "release": None,
        "downloads": None,
        "prs_merged": repo_prs_merged(clone),
        "weekly": local_weekly(clone, ref, weeks),
    }


def pr_stats(prs: list[dict]) -> dict:
    """How many PRs, and the median hours from open to merge. A merged PR's closedAt is its merge time."""
    hours = [
        (dt.datetime.fromisoformat(p["closedAt"]) - dt.datetime.fromisoformat(p["createdAt"])).total_seconds() / 3600
        for p in prs
    ]
    return {"count": len(prs), "median_hours": statistics.median(hours) if hours else None}


def merged_prs(owner: str, since: str, visibility: str) -> list[dict]:
    out = subprocess.run(
        [
            "gh",
            "search",
            "prs",
            "--author",
            owner,
            "--merged",
            "--merged-at",
            f">={since}",
            "--visibility",
            visibility,
            "-L",
            "1000",
            "--json",
            "createdAt,closedAt",
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    return json.loads(out.stdout)


def pr_totals(owner: str, since: str, local: bool, previous: dict | None) -> dict:
    """My merged PRs since the window opened. CI's token can't see private repos, so that count needs my machine."""
    public = pr_stats(merged_prs(owner, since, "public"))
    if local:
        private = pr_stats(merged_prs(owner, since, "private"))["count"]
    else:
        private = (previous or {}).get("private", 0)
    return {"since": since, "public": public["count"], "private": private, "median_merge_hours": public["median_hours"]}


def repo_prs_merged(clone: Path) -> int:
    out = subprocess.run(
        ["gh", "pr", "list", "--state", "merged", "-L", "5000", "--json", "number"],
        cwd=clone,
        capture_output=True,
        text=True,
        check=True,
    )
    return len(json.loads(out.stdout))


def prompts(previous: dict | None) -> dict:
    if not CCSTATS.exists():
        if not previous:
            sys.exit(f"{CCSTATS} missing and no previous data.json to keep the prompt count from")
        return previous
    db = sqlite3.connect(f"file:{CCSTATS}?mode=ro", uri=True)
    first, n = db.execute("select min(day), sum(prompts) from daily_totals where sessions > 0").fetchone()
    return {"first": first, "prompts": n}


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--no-lighthouse", action="store_true", help="keep the previous Lighthouse scores")
    args = ap.parse_args()
    cfg = tomllib.loads((ROOT / "map.toml").read_text())
    out_path = ROOT / "data.json"
    previous = json.loads(out_path.read_text()) if out_path.exists() else {}
    before = {p["repo"]: p for p in previous.get("projects", [])}
    weeks = cfg["weeks"]
    cards = []
    for repo, spec in cfg.get("private", {}).items():
        card = private_card(repo, spec, weeks, before.get(repo))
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
            shipped, shipped_from = last_shipped(full, cfg["owner"], branch)
            host = urlparse(p["url"]).netloc.removeprefix("www.")
            repo = full.split("/")[1]
            cards.append(
                {
                    **test_counts(repo, before.get(repo), {"tests": count_tests(clone, "HEAD"), "e2e": None}),
                    "repo": repo,
                    "title": p["name"],
                    "blurb": p.get("blurb") or p["description"],
                    "url": meta["html_url"],
                    "live": host if p.get("live") else None,
                    "private": False,
                    "languages": gh(f"repos/{full}/languages")[1],
                    "coverage": coverage(clone),
                    "ci": ci_passing(full, branch),
                    "shipped": shipped,
                    "shipped_from": shipped_from,
                    "release": latest_tag(full),
                    "downloads": downloads(clone, full),
                    "weekly": weekly_commits(full, weeks),
                }
            )
            print(f"{full}: done")
    for card in cards:
        old = (before.get(card["repo"]) or {}).get("lighthouse")
        if not card["live"]:
            card["lighthouse"] = None
        elif args.no_lighthouse:
            card["lighthouse"] = old
        else:
            card["lighthouse"] = lighthouse(f"https://{card['live']}")
            print(f"lighthouse {card['live']}: {card['lighthouse']}")
    week_start = week_starts(today(), weeks)[0].isoformat()
    local = any((PROJECTS / repo / ".git").exists() for repo in cfg.get("private", {}))
    out = {
        "built": today().isoformat(),
        "week_start": week_start,
        "projects": cards,
        "prs": pr_totals(cfg["owner"], week_start, local, previous.get("prs")),
        "claude": prompts(previous.get("claude")),
    }
    out_path.write_text(json.dumps(out, indent=2) + "\n")
    print(f"wrote data.json ({len(cards)} projects)")


if __name__ == "__main__":
    main()
