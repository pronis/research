"""S5: did the owner ever touch what he accepted, and how the ranking hears about it."""

from __future__ import annotations

import json
from pathlib import Path

from pronis_research.scientist import adoption, gaps
from pronis_research.scientist.plan import DECISION_ACCEPTED, PROVENANCE_OWNER, Ledger, PlanItem

ADOPTED_AT = "2026-08-01T00:00:00+00:00"
NOW = adoption._parse_at("2026-09-06T00:00:00+00:00")


def item(item_id: str, kind: str, name: str) -> PlanItem:
    return PlanItem(
        id=item_id,
        kind=kind,
        name=name,
        does="does a thing",
        why_this_user="because",
        evidence=("load_bearing=3",),
        install="do the thing",
        undo="undo the thing",
        provenance=PROVENANCE_OWNER,
    )


def accepted_ledger(tmp_path: Path, *items: PlanItem) -> Ledger:
    ledger = Ledger.load(tmp_path / "ledger.json")
    for one in items:
        ledger.record(one, DECISION_ACCEPTED, at=ADOPTED_AT)
    return ledger


def write_jsonl(path: Path, lines: list[dict], *, mtime: float | None = None) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(json.dumps(line) for line in lines) + "\n", encoding="utf-8")
    if mtime is not None:
        import os

        os.utime(path, (mtime, mtime))
    return path


def home_for(tmp_path: Path, **over) -> adoption.Home:
    fields = {
        "claude_projects": tmp_path / "projects",
        "github_dir": tmp_path / "github",
        "history_paths": (tmp_path / "no_history",),
    }
    fields.update(over)
    return adoption.Home(**fields)


# --- the synthetic transcript tree ----------------------------------------------


def test_a_skill_mentioned_after_adoption_is_used_and_one_never_mentioned_is_not(tmp_path: Path):
    ledger = accepted_ledger(
        tmp_path,
        item("skill:used-skill", "skill", "used-skill"),
        item("skill:never-skill", "skill", "never-skill"),
    )
    after_adoption = adoption._parse_at("2026-08-10T00:00:00+00:00").timestamp()
    write_jsonl(
        tmp_path / "projects" / "proj-a" / "session.jsonl",
        [
            {"type": "user", "timestamp": "2026-08-10T00:00:00Z", "text": "unrelated"},
            {
                "type": "assistant",
                "timestamp": "2026-08-11T00:00:00Z",
                "text": "used used-skill here",
            },
        ],
        mtime=after_adoption,
    )

    records = adoption.assess(ledger, home=home_for(tmp_path), now=NOW)
    by_id = {r.item_id: r for r in records}

    used = by_id["skill:used-skill"]
    assert used.used == adoption.USED
    assert used.times_seen == 1
    assert used.first_used == "2026-08-11T00:00:00Z"
    assert used.days_since_adoption is None

    never = by_id["skill:never-skill"]
    assert never.used == adoption.NEVER_USED
    assert never.times_seen == 0
    assert never.first_used is None
    assert never.days_since_adoption == 36  # 2026-08-01 -> 2026-09-06


def test_a_mention_before_adoption_does_not_count_as_use(tmp_path: Path):
    ledger = accepted_ledger(tmp_path, item("skill:old-skill", "skill", "old-skill"))
    before_adoption = adoption._parse_at("2026-07-01T00:00:00+00:00").timestamp()
    write_jsonl(
        tmp_path / "projects" / "proj-a" / "session.jsonl",
        [
            {
                "type": "user",
                "timestamp": "2026-07-01T00:00:00Z",
                "text": "old-skill mentioned early",
            }
        ],
        mtime=before_adoption,
    )

    (record,) = adoption.assess(ledger, home=home_for(tmp_path), now=NOW)

    assert record.used == adoption.NEVER_USED


def test_an_mcp_server_is_used_when_one_of_its_tools_is_called(tmp_path: Path):
    ledger = accepted_ledger(tmp_path, item("mcp_server:playwright", "mcp_server", "playwright"))
    after_adoption = adoption._parse_at("2026-08-15T00:00:00+00:00").timestamp()
    write_jsonl(
        tmp_path / "projects" / "proj-a" / "session.jsonl",
        [
            {
                "type": "tool_use",
                "timestamp": "2026-08-15T00:00:00Z",
                "name": "mcp__playwright__navigate",
            }
        ],
        mtime=after_adoption,
    )

    (record,) = adoption.assess(ledger, home=home_for(tmp_path), now=NOW)

    assert record.used == adoption.USED
    assert record.times_seen == 1


def test_a_cli_invoked_in_shell_history_is_used(tmp_path: Path):
    ledger = accepted_ledger(tmp_path, item("cli:rg", "cli", "rg"))
    history = tmp_path / "zsh_history"
    history.write_text(": 1786000000:0;rg --files\nls -la\n", encoding="utf-8")

    records = adoption.assess(
        ledger,
        home=home_for(tmp_path, history_paths=(history,)),
        which=lambda name: "/usr/bin/rg" if name == "rg" else None,
        now=NOW,
    )

    (record,) = records
    assert record.used == adoption.USED
    assert record.times_seen == 1
    assert record.first_used == "2026-08-06T07:06:40+00:00"


def test_a_cli_invoked_only_before_adoption_is_never_used(tmp_path: Path):
    ledger = accepted_ledger(tmp_path, item("cli:oldtool", "cli", "oldtool"))
    history = tmp_path / "zsh_history"
    # Undated lines still count as evidence; only a stamp predating adoption
    # (here, the epoch billennium — 2001-09-09) excludes a line.
    history.write_text(": 1000000000:0;oldtool run\n", encoding="utf-8")

    records = adoption.assess(
        ledger,
        home=home_for(tmp_path, history_paths=(history,)),
        which=lambda name: None,
        now=NOW,
    )

    (record,) = records
    assert record.used == adoption.NEVER_USED
    assert record.first_used is None
    assert record.times_seen == 0


def test_a_cli_on_path_but_never_invoked_with_no_readable_history_is_weak_evidence(
    tmp_path: Path,
):
    ledger = accepted_ledger(tmp_path, item("cli:fd", "cli", "fd"))

    records = adoption.assess(
        ledger,
        home=home_for(tmp_path),  # history_paths points at a file that does not exist
        which=lambda name: "/usr/bin/fd" if name == "fd" else None,
        now=NOW,
    )

    assert records[0].used == adoption.USED


def test_a_cli_neither_on_path_nor_invoked_is_never_used(tmp_path: Path):
    ledger = accepted_ledger(tmp_path, item("cli:zoxide", "cli", "zoxide"))

    records = adoption.assess(
        ledger, home=home_for(tmp_path), which=lambda name: None, now=NOW
    )

    assert records[0].used == adoption.NEVER_USED


def test_a_staged_skill_directory_touched_since_adoption_counts_as_used(tmp_path: Path):
    staged = tmp_path / "library" / "staged" / "some-skill"
    staged.mkdir(parents=True)
    ledger = Ledger.load(tmp_path / "ledger.json")
    plan_item = item("skill:some-skill", "plugin", "some-skill")
    entry = ledger.record(plan_item, DECISION_ACCEPTED, at=ADOPTED_AT, staged_path=str(staged))
    assert entry["staged_path"] == str(staged)
    import os

    os.utime(staged, (adoption._parse_at("2026-08-20T00:00:00+00:00").timestamp(),) * 2)

    (record,) = adoption.assess(ledger, home=home_for(tmp_path), now=NOW)

    assert record.used == adoption.USED
    assert record.first_used == "2026-08-20T00:00:00+00:00"


def test_a_staged_file_touched_only_before_adoption_is_never_used(tmp_path: Path):
    staged = tmp_path / "library" / "staged" / "stale-skill"
    staged.mkdir(parents=True)
    before_adoption = adoption._parse_at("2026-07-01T00:00:00+00:00").timestamp()
    import os

    os.utime(staged, (before_adoption, before_adoption))
    ledger = Ledger.load(tmp_path / "ledger.json")
    plan_item = item("skill:stale-skill", "plugin", "stale-skill")
    ledger.record(plan_item, DECISION_ACCEPTED, at=ADOPTED_AT, staged_path=str(staged))

    (record,) = adoption.assess(ledger, home=home_for(tmp_path), now=NOW)

    assert record.used == adoption.NEVER_USED


def test_a_repo_level_addition_whose_file_no_longer_exists_is_never_used(tmp_path: Path):
    ledger = accepted_ledger(tmp_path, item("git_repo:gone-repo", "git_repo", "gone-repo"))

    (record,) = adoption.assess(ledger, home=home_for(tmp_path), now=NOW)

    assert record.used == adoption.NEVER_USED


# --- writing the finding back, and feeding S1 -----------------------------------


def test_apply_writes_the_finding_back_into_the_ledger_on_disk(tmp_path: Path):
    ledger = accepted_ledger(tmp_path, item("skill:x", "skill", "x"))
    records = adoption.assess(ledger, home=home_for(tmp_path), now=NOW)

    adoption.apply(ledger, records)

    assert ledger.decisions["skill:x"]["used"] == adoption.NEVER_USED
    reloaded = json.loads((tmp_path / "ledger.json").read_text(encoding="utf-8"))
    (on_disk,) = reloaded["decisions"]
    assert on_disk["used"] == adoption.NEVER_USED
    assert on_disk["days_since_adoption"] == 36


def test_usage_observable_feeds_gaps_ranking_as_a_signed_nudge():
    used = adoption.AdoptionRecord(
        item_id="cli:used-tool", kind="cli", name="used-tool", adopted_on=ADOPTED_AT,
        used=adoption.USED, times_seen=5,
    )
    never = adoption.AdoptionRecord(
        item_id="cli:dead-tool", kind="cli", name="dead-tool", adopted_on=ADOPTED_AT,
        used=adoption.NEVER_USED, days_since_adoption=40,
    )

    weights = adoption.usage_observable([used, never])

    assert weights == {
        "cli:used-tool": adoption.USAGE_BONUS,
        "cli:dead-tool": adoption.USAGE_PENALTY,
    }

    entry = gaps.CatalogEntry(
        id="cli:dead-tool", kind="cli", name="dead-tool", install="i", undo="u", load_bearing=3,
    )
    baseline, _ = gaps._score(entry, repo_languages=[], config_blobs=[], setups=())
    penalized, observables = gaps._score(
        entry, repo_languages=[], config_blobs=[], setups=(), usage_weight=weights["cli:dead-tool"]
    )
    assert penalized == baseline + adoption.USAGE_PENALTY
    assert "usage_observed=-1" in observables

    # find_gaps without `usage` is unaffected by any of this — additive only.
    unaffected = gaps.find_gaps({"entries": []}, gaps.Catalog(setups=(), entries=(entry,)))
    with_usage = gaps.find_gaps(
        {"entries": []}, gaps.Catalog(setups=(), entries=(entry,)), usage=weights
    )
    assert unaffected[0].score > with_usage[0].score


# --- privacy: counts only, never the transcript's own text ----------------------


def test_the_report_never_carries_transcript_text_only_counts(tmp_path: Path):
    ledger = accepted_ledger(tmp_path, item("skill:used-skill", "skill", "used-skill"))
    secret = "a private line the owner wrote that must never be copied anywhere"
    after_adoption = adoption._parse_at("2026-08-10T00:00:00+00:00").timestamp()
    write_jsonl(
        tmp_path / "projects" / "proj-a" / "session.jsonl",
        [{"type": "user", "timestamp": "2026-08-10T00:00:00Z", "text": f"used-skill: {secret}"}],
        mtime=after_adoption,
    )

    records = adoption.assess(ledger, home=home_for(tmp_path), now=NOW)
    rendered = adoption.render_markdown(records) + json.dumps([r.to_dict() for r in records])

    assert secret not in rendered
    assert records[0].used == adoption.USED


# --- streaming: a transcript far bigger than this process ever holds ------------


def test_scan_transcripts_streams_a_large_file_without_reading_it_whole(tmp_path, monkeypatch):
    projects = tmp_path / "projects" / "proj-a"
    big = projects / "session.jsonl"
    filler_row = {"type": "assistant", "timestamp": "2026-01-01T00:00:00Z", "text": "x" * 400}
    filler = json.dumps(filler_row) + "\n"
    needle_row = {"type": "user", "timestamp": "2026-02-01T00:00:00Z", "text": "found-me"}
    needle_line = json.dumps(needle_row) + "\n"
    projects.mkdir(parents=True)
    target_bytes = 50 * 1024 * 1024
    with big.open("w", encoding="utf-8") as handle:
        written = 0
        while written < target_bytes:
            handle.write(filler)
            written += len(filler)
        handle.write(needle_line)

    def _forbidden_read_text(self, *a, **kw):
        raise AssertionError("must stream a transcript, never load it whole with read_text()")

    monkeypatch.setattr(Path, "read_text", _forbidden_read_text)

    evidence = adoption.scan_transcripts("found-me", tmp_path / "projects")

    assert evidence.times_seen == 1
    assert evidence.first_seen == "2026-02-01T00:00:00Z"
