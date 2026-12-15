import pytest

from gather import pr_stats


def pr(opened: str, merged: str) -> dict:
    return {"createdAt": opened, "closedAt": merged}


@pytest.mark.parametrize(
    ("prs", "expected"),
    [
        ([], {"count": 0, "median_hours": None}),
        ([pr("2026-07-01T10:00:00Z", "2026-07-01T10:30:00Z")], {"count": 1, "median_hours": 0.5}),
        (
            [
                pr("2026-07-01T00:00:00Z", "2026-07-01T01:00:00Z"),
                pr("2026-07-01T00:00:00Z", "2026-07-03T00:00:00Z"),
                pr("2026-07-01T00:00:00Z", "2026-07-01T03:00:00Z"),
            ],
            {"count": 3, "median_hours": 3.0},
        ),
        (
            [pr("2026-07-01T00:00:00Z", "2026-07-01T02:00:00Z"), pr("2026-07-01T00:00:00Z", "2026-07-01T04:00:00Z")],
            {"count": 2, "median_hours": 3.0},
        ),
    ],
)
def test_pr_stats(prs: list[dict], expected: dict) -> None:
    assert pr_stats(prs) == expected
