"""Claims on a card, each tied to the evidence that backs it.

A private repo's `replaces` entries in map.toml name files in that repo; its `reliability` entries name
merged PRs. build.py reads the names; gather.py checks the evidence wherever it has the repo's clone.
"""

import re
from collections.abc import Callable

# A file, never a folder: `git show ref:folder` succeeds, so a folder would prove anything inside it.
FILE = re.compile(r"(?!/)(?!.*\.\./)[\w./-]+\.\w+")


def is_file_path(value: object) -> bool:
    return isinstance(value, str) and bool(FILE.fullmatch(value))


def is_pr_number(value: object) -> bool:
    return type(value) is int and value > 0


FIELDS: dict[str, tuple[str, str, Callable[[object], bool]]] = {
    "replaces": ("proof", "file paths", is_file_path),
    "reliability": ("prs", "PR numbers", is_pr_number),
}


def malformed(field: str, entry: object) -> str | None:
    key, kind, valid = FIELDS[field]
    expected = f"{field} entry {entry!r} must be {{ name = ..., {key} = [{kind}] }}"
    if not isinstance(entry, dict) or set(entry) != {"name", key}:
        return expected
    name, evidence = entry["name"], entry[key]
    if not isinstance(name, str) or not name.strip():
        return expected
    if not isinstance(evidence, list) or not evidence or not all(valid(e) for e in evidence):
        return expected
    return None


def claims(spec: dict, field: str) -> dict[str, list]:
    """Claim name to its evidence, in card order. A malformed or repeated entry stops the build."""
    entries = spec.get(field, [])
    problems = [p for e in entries if (p := malformed(field, e))]
    if not problems:
        names = [e["name"] for e in entries]
        problems = [f"{field} lists {n!r} more than once" for n in dict.fromkeys(names) if names.count(n) > 1]
    if problems:
        raise SystemExit("map.toml: " + "\n".join(problems))
    key = FIELDS[field][0]
    return {e["name"]: e[key] for e in entries}


def unproven(spec: dict, exists: Callable[[str], bool], merged: Callable[[int], bool]) -> list[str]:
    """One line per piece of evidence that isn't there."""
    files = [
        f'"{name}" is not proven: {path} does not exist'
        for name, paths in claims(spec, "replaces").items()
        for path in paths
        if not exists(path)
    ]
    prs = [
        f'"{name}" is not proven: PR #{n} is not merged, or could not be read'
        for name, numbers in claims(spec, "reliability").items()
        for n in numbers
        if not merged(n)
    ]
    return files + prs
