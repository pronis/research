"""The review directory: git-backed, one commit per pass, since-query, restore round-trip."""

from __future__ import annotations

from pronis_research.hai_changes import format_changes, main
from pronis_research.review import ReviewDir


def test_write_creates_one_commit_per_pass(tmp_path):
    review = ReviewDir(tmp_path / "review")
    review.write("wiki", "widgets.md", "v1", note="widgets")
    review.write("skills", "deploy/SKILL.md", "v1", note="deploy")
    changes = review.since("1970-01-01")
    assert sum(len(v) for v in changes.values()) == 2
    assert set(changes) == {"wiki", "skills"}


def test_unchanged_write_commits_nothing_new(tmp_path):
    review = ReviewDir(tmp_path / "review")
    review.write("wiki", "widgets.md", "same content")
    head_after_first = review.head()
    review.write("wiki", "widgets.md", "same content")
    assert review.head() == head_after_first
    assert len(review.since("1970-01-01")["wiki"]) == 1


def test_since_groups_by_kind_for_four_fake_passes(tmp_path):
    """R2 wiki, R4 staged skill, AL2 identity draft, BG1 proposal — one owner's-week read."""
    review = ReviewDir(tmp_path / "review")
    review.write("wiki", "octopus.md", "octopuses have three hearts", note="octopus")
    cursor = review.head()
    review.write("skills", "backup/SKILL.md", "# backup", note="backup")
    review.write("identity", "voice-tone.md", "warmer on weekends", note="voice-tone")
    review.write("proposals", "cache-layer.md", "add a cache in front of kb", note="cache-layer")

    changes = review.since(cursor)

    assert set(changes) == {"skills", "identity", "proposals"}
    assert changes["skills"][0].message == "skills: backup"
    assert changes["identity"][0].message == "identity: voice-tone"
    assert changes["proposals"][0].message == "proposals: cache-layer"

    text = format_changes(changes)
    assert "skills (1)" in text
    assert "identity (1)" in text
    assert "proposals (1)" in text
    assert "octopus" not in text  # before the cursor, not in this owner's read


def test_since_accepts_a_date_when_ref_does_not_resolve(tmp_path):
    review = ReviewDir(tmp_path / "review")
    review.write("wiki", "a.md", "v1")
    changes = review.since("1970-01-01")
    assert len(changes["wiki"]) == 1


def test_restore_round_trips_a_file_to_an_earlier_pass(tmp_path):
    review = ReviewDir(tmp_path / "review")
    first = review.write("wiki", "widgets.md", "draft one")
    review.write("wiki", "widgets.md", "draft two, rewritten")
    assert (tmp_path / "review" / "wiki" / "widgets.md").read_text() == "draft two, rewritten"

    review.restore("wiki/widgets.md", first)

    assert (tmp_path / "review" / "wiki" / "widgets.md").read_text() == "draft one"


def test_hai_changes_cli_prints_grouped_changes(tmp_path, capsys):
    review_dir = tmp_path / "review"
    review = ReviewDir(review_dir)
    review.write("wiki", "a.md", "v1", note="a")

    exit_code = main(["since", "1970-01-01", "--dir", str(review_dir)])

    assert exit_code == 0
    out = capsys.readouterr().out
    assert "wiki (1)" in out
    assert "wiki: a" in out
