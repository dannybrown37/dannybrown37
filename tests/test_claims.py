import subprocess
import tomllib
from pathlib import Path

import pytest

import gather
from claims import claims, unproven

ROOT = Path(__file__).parent.parent
NOTES = {"name": "notes", "proof": ["server/notes.ts"]}
READER = {"name": "RSS reader", "proof": ["server/routes/reader.ts", "web/ReaderView.tsx"]}
ROLLBACK = {"name": "deploys roll back", "prs": [137]}


@pytest.mark.parametrize(
    ("spec", "expected"),
    [
        ({}, []),
        ({"replaces": [NOTES]}, []),
        ({"reliability": [ROLLBACK]}, []),
        (
            {"replaces": [NOTES, READER]},
            [
                '"RSS reader" is not proven: server/routes/reader.ts does not exist',
                '"RSS reader" is not proven: web/ReaderView.tsx does not exist',
            ],
        ),
        (
            {"reliability": [ROLLBACK, {"name": "reviewed", "prs": [137, 999]}]},
            ['"reviewed" is not proven: PR #999 is not merged, or could not be read'],
        ),
    ],
)
def test_unproven_names_each_claim_without_evidence(spec: dict, expected: list[str]) -> None:
    assert unproven(spec, {"server/notes.ts"}.__contains__, {137}.__contains__) == expected


@pytest.mark.parametrize(
    ("field", "entry"),
    [
        ("replaces", "notes"),
        ("replaces", {"name": "notes"}),
        ("replaces", {"name": " ", "proof": ["a.ts"]}),
        ("replaces", {"name": "notes", "proof": []}),
        ("replaces", {"name": "notes", "proof": "a.ts"}),
        ("replaces", {"name": "notes", "proof": [""]}),
        ("replaces", {"name": "notes", "proof": ["server/routes"]}),
        ("replaces", {"name": "notes", "proof": ["/etc/hosts.conf"]}),
        ("replaces", {"name": "notes", "proof": ["../other/a.ts"]}),
        ("replaces", {"name": "notes", "proof": ["a.ts"], "prooof": ["b.ts"]}),
        ("reliability", "security-reviewed"),
        ("reliability", {"name": "security-reviewed", "prs": []}),
        ("reliability", {"name": "security-reviewed", "prs": ["#80"]}),
        ("reliability", {"name": "security-reviewed", "prs": [0]}),
        ("reliability", {"name": "security-reviewed", "prs": [True]}),
    ],
)
def test_malformed_entry_stops_the_build(field: str, entry: object) -> None:
    with pytest.raises(SystemExit, match=f"map.toml: {field} entry .* must be"):
        claims({field: [entry]}, field)


def test_repeated_claim_stops_the_build() -> None:
    with pytest.raises(SystemExit, match="'notes' more than once"):
        claims({"replaces": [NOTES, NOTES]}, "replaces")


def test_map_toml_claims_are_well_formed() -> None:
    tarn = tomllib.loads((ROOT / "map.toml").read_text())["private"]["tarn"]
    assert len(claims(tarn, "replaces")) == 22
    assert len(claims(tarn, "reliability")) == 3


@pytest.fixture
def tarn_clone(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    clone = tmp_path / "tarn"
    (clone / "server").mkdir(parents=True)
    (clone / "server/notes.ts").write_text("export {};\n")
    identity = ["-c", "user.name=t", "-c", "user.email=t@example.com", "-c", "commit.gpgsign=false"]
    for args in (
        ["init", "-q"],
        ["add", "."],
        [*identity, "commit", "-q", "--no-verify", "-m", "x"],
        ["update-ref", "refs/remotes/origin/main", "HEAD"],
        ["symbolic-ref", "refs/remotes/origin/HEAD", "refs/remotes/origin/main"],
    ):
        subprocess.run(["git", "-C", str(clone), *args], check=True)
    monkeypatch.setattr(gather, "PROJECTS", tmp_path)
    return clone


@pytest.mark.parametrize(
    ("spec", "pull", "problem"),
    [
        ({"replaces": [NOTES], "reliability": [ROLLBACK]}, (200, {"merged": True}), None),
        ({"replaces": [NOTES, READER]}, (200, {"merged": True}), '"RSS reader" is not proven'),
        ({"reliability": [ROLLBACK]}, (200, {"merged": False}), "PR #137 is not merged"),
        ({"reliability": [ROLLBACK]}, (404, {"message": "Not Found"}), "PR #137 is not merged"),
        ({"reliability": [ROLLBACK]}, (0, None), "PR #137 is not merged"),
    ],
)
def test_check_claims_reads_the_committed_ref(
    tarn_clone: Path, monkeypatch: pytest.MonkeyPatch, spec: dict, pull: tuple[int, object], problem: str | None
) -> None:
    (tarn_clone / "server/routes").mkdir()
    (tarn_clone / "server/routes/reader.ts").write_text("uncommitted")
    monkeypatch.setattr(gather, "gh", lambda path: pull)
    if problem is None:
        gather.check_claims("me/tarn", spec, tarn_clone, "origin/main")
        return
    with pytest.raises(SystemExit, match=problem):
        gather.check_claims("me/tarn", spec, tarn_clone, "origin/main")


def test_private_card_fails_on_an_unproven_claim(tarn_clone: Path) -> None:
    with pytest.raises(SystemExit, match="RSS reader"):
        gather.private_card("me", "tarn", {"title": "tarn", "replaces": [READER]}, {"repo": "tarn"})


def test_private_card_without_clone_says_claims_went_unchecked(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(gather, "PROJECTS", tmp_path)
    gather.private_card("me", "tarn", {"replaces": [NOTES]}, {"repo": "tarn"})
    assert "claims not checked" in capsys.readouterr().out
