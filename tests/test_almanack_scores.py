#!/usr/bin/env python3
"""
Tests for compute_almanack_scores.py: GitHub URL parsing, the Sustainability
Index descriptor cutoffs, and the four binary repo checks CCKP shows.
Runs offline; the Almanack itself is imported lazily and never needed here.
"""

from __future__ import annotations

import importlib.util
import sys
import warnings
from pathlib import Path

import pandas as pd
import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = REPO_ROOT / "scripts"


def _load_module(name: str):
    spec = importlib.util.spec_from_file_location(name, SCRIPTS / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


scores = _load_module("compute_almanack_scores")
publish = _load_module("publish_almanack_scores")


def test_parse_github():
    assert scores.parse_github("https://github.com/a/b") == ("a", "b")
    assert scores.parse_github("https://github.com/a/b.git") == ("a", "b")
    assert scores.parse_github("https://github.com/a/b/blob/main/README.md") == ("a", "b")
    assert scores.parse_github("https://gitlab.com/a/b") is None
    assert scores.parse_github(float("nan")) is None


def test_descriptor_matches_cckp_observed_ranges():
    assert [scores.descriptor(n, 11) for n in (1, 5, 6, 7, 8, 10, 11)] == [
        "Foundational", "Foundational", "Developing", "Developing",
        "Maturing", "Maturing", "Stable",
    ]


def test_descriptor_uses_denominator_and_warns_when_not_11():
    # 10/22 is the same share as 5/11, so the same band, but the changed denominator is flagged.
    with pytest.warns(UserWarning, match="22 checks"):
        assert scores.descriptor(10, 22) == "Foundational"
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        scores.descriptor(6, 11)  # the expected denominator must not warn


def test_repo_checks(tmp_path):
    (tmp_path / "README.md").write_text("x")
    (tmp_path / "requirements-dev.txt").write_text("x")
    assert scores.repo_checks(tmp_path) == {
        "CloneRepository": True, "CheckReadme": True,
        "CheckDependencies": True, "CheckTests": False,
    }
    (tmp_path / "tests").mkdir()
    assert scores.repo_checks(tmp_path)["CheckTests"] is True


def _rows(*ids):
    return pd.DataFrame({
        "resourceId": list(ids), "resourceName": list(ids), "toolName": list(ids),
        "CloneRepository": True, "CheckReadme": True, "CheckDependencies": False,
        "CheckTests": False, "AlmanackScore": "0.5455", "AlmanackScoreDescriptor": "Developing",
    })


def test_merge_keeps_previous_row_only_for_throttled_tools():
    new, existing = _rows("a"), _rows("a", "b", "c")
    existing.loc[existing.resourceId == "a", "AlmanackScore"] = "0.1"
    merged = publish.merge_rows(new, existing, retain_ids={"b"})
    # "a" is replaced by the new row, "b" (throttled) is kept, "c" (not retained) is dropped
    assert dict(zip(merged.resourceId, merged.AlmanackScore)) == {"a": "0.5455", "b": "0.5455"}


def test_merge_never_duplicates_a_tool_that_has_a_new_row():
    merged = publish.merge_rows(_rows("a"), _rows("a"), retain_ids={"a"})
    assert list(merged.resourceId) == ["a"]


def test_read_scores_csv_refuses_rows_without_resource_id(tmp_path):
    df = _rows("a", "b")
    df.loc[1, "resourceId"] = None
    f = tmp_path / "s.csv"
    df.to_csv(f, index=False)
    with pytest.raises(SystemExit, match="resourceId"):
        publish.read_scores_csv(f)
    _rows("a", "b").to_csv(f, index=False)
    assert list(publish.read_scores_csv(f).resourceId) == ["a", "b"]


# --- publish_almanack_scores.py write logic, against a fake Synapse client (no network) ---

class _FakeSyn:
    def __init__(self, existing, fail_snapshot=False):
        self.existing, self.fail_snapshot, self.calls = existing, fail_snapshot, []

    def tableQuery(self, q):
        self.calls.append("query")
        return type("R", (), {"asDataFrame": lambda _s: self.existing.copy()})()

    def create_snapshot_version(self, table_id, comment=None):
        self.calls.append("snapshot")
        if self.fail_snapshot:
            raise RuntimeError("snapshot failed")

    def delete(self, _result):
        self.calls.append("delete")

    def store(self, obj):
        self.calls.append("store")
        self.stored = obj


@pytest.fixture
def fake_synapseclient(monkeypatch):
    import types
    mod = types.SimpleNamespace(Table=lambda table_id, df: types.SimpleNamespace(table_id=table_id, df=df))
    monkeypatch.setitem(sys.modules, "synapseclient", mod)
    monkeypatch.setattr(publish, "SCORES_TABLE_ID", "syn1")


def _write_csv(tmp_path, df, retain=()):
    f = tmp_path / "scores_to_publish.csv"
    df.to_csv(f, index=False)
    pd.DataFrame({"resourceId": list(retain)}).to_csv(tmp_path / "retain_previous.csv", index=False)
    return f


def test_update_order_is_snapshot_delete_write_snapshot(fake_synapseclient, tmp_path):
    syn = _FakeSyn(_rows("old"))
    publish.update(syn, _write_csv(tmp_path, _rows("a", "b")), apply=True)
    assert syn.calls == ["query", "snapshot", "query", "delete", "store", "snapshot"]
    assert syn.stored.table_id == "syn1" and list(syn.stored.df.resourceId) == ["a", "b"]


def test_update_dry_run_writes_nothing(fake_synapseclient, tmp_path):
    syn = _FakeSyn(_rows("old"))
    publish.update(syn, _write_csv(tmp_path, _rows("a")), apply=False)
    assert syn.calls == ["query"]


def test_update_does_not_delete_if_first_snapshot_fails(fake_synapseclient, tmp_path):
    syn = _FakeSyn(_rows("old"), fail_snapshot=True)
    with pytest.raises(RuntimeError):
        publish.update(syn, _write_csv(tmp_path, _rows("a")), apply=True)
    assert "delete" not in syn.calls and "store" not in syn.calls


def test_update_keeps_previous_row_for_throttled_tool(fake_synapseclient, tmp_path):
    syn = _FakeSyn(_rows("a", "b"))
    publish.update(syn, _write_csv(tmp_path, _rows("a"), retain=["b"]), apply=True)
    assert sorted(syn.stored.df.resourceId) == ["a", "b"]


def test_update_refuses_to_empty_a_populated_table(fake_synapseclient, tmp_path):
    syn = _FakeSyn(_rows("old"))
    with pytest.raises(SystemExit, match="zero rows"):
        publish.update(syn, _write_csv(tmp_path, _rows()), apply=True)
    assert "delete" not in syn.calls


def test_table_ids_are_hardcoded():
    import re
    assert re.fullmatch(r"syn\d+", publish.SCORES_TABLE_ID)
    assert re.fullmatch(r"syn\d+", publish.METRICS_TABLE_ID)
    assert publish.SCORES_TABLE_ID != publish.METRICS_TABLE_ID


def test_update_requires_bootstrapped_table_id(fake_synapseclient, monkeypatch, tmp_path):
    monkeypatch.setattr(publish, "SCORES_TABLE_ID", None)
    with pytest.raises(SystemExit, match="--bootstrap"):
        publish.update(_FakeSyn(_rows()), _write_csv(tmp_path, _rows("a")), apply=True)


@pytest.mark.parametrize("taken", [publish.SCORES_TABLE_NAME, publish.METRICS_TABLE_NAME])
def test_bootstrap_refuses_if_either_table_exists(fake_synapseclient, monkeypatch, taken):
    monkeypatch.setattr(publish, "find_table", lambda syn, name: "syn9" if name == taken else None)
    syn = _FakeSyn(_rows())
    with pytest.raises(SystemExit, match="Refusing to bootstrap"):
        publish.bootstrap(syn, apply=True)
    assert "store" not in syn.calls


def test_bootstrap_dry_run_creates_nothing(fake_synapseclient, monkeypatch):
    monkeypatch.setattr(publish, "find_table", lambda syn, name: None)
    syn = _FakeSyn(_rows())
    publish.bootstrap(syn, apply=False)
    assert "store" not in syn.calls


def test_compute_with_nothing_scoreable_writes_empty_outputs(tmp_path, monkeypatch):
    out = tmp_path / "out"
    monkeypatch.setattr(sys, "argv", ["x", "--urls", "https://gitlab.com/x/y", "--out", str(out)])
    scores.main()
    assert list(pd.read_csv(out / "scores_to_publish.csv").columns) == publish.SCORES_NAMES
    assert len(pd.read_csv(out / "scores_to_publish.csv")) == 0
    assert len(pd.read_csv(out / "retain_previous.csv")) == 0


# --- pacing and second pass for ecosyste.ms throttling ---

def _fake_run_one(script, sleeps):
    """run_one stand-in: `script` maps repo name -> list of statuses returned on successive calls."""
    calls = {}

    def fake(tool, url, workdir, outdir, resource_id=None, resource_name=None):
        n = calls[tool] = calls.get(tool, 0) + 1
        status = script[tool][min(n - 1, len(script[tool]) - 1)]
        row = {"resourceId": resource_id, "resourceName": resource_name, "tool": tool,
               "sourceRepository": url, "status": status}
        if status != "skipped":
            row.update(CloneRepository=True, CheckReadme=True, CheckDependencies=False, CheckTests=False,
                       almanack_score=6 / 11, checks_passed=6, checks_total=11)
        return row

    return fake, calls


def _run_main(monkeypatch, tmp_path, urls, script, *extra):
    sleeps = []
    fake, calls = _fake_run_one(script, sleeps)
    monkeypatch.setattr(scores, "run_one", fake)
    monkeypatch.setattr(scores.time, "sleep", sleeps.append)
    monkeypatch.setattr(sys, "argv", ["x", "--urls", ",".join(urls), "--out", str(tmp_path), *extra])
    scores.main()
    return sleeps, calls


def test_second_pass_rescues_a_throttled_tool(monkeypatch, tmp_path):
    ok, bad = "ok", scores.STATUS_REMOTE_MISSING
    sleeps, calls = _run_main(monkeypatch, tmp_path, ["https://github.com/o/a", "https://github.com/o/b"],
                              {"a": [ok], "b": [bad, ok]})
    assert calls == {"a": 1, "b": 2}
    assert sorted(pd.read_csv(tmp_path / "scores_to_publish.csv").toolName) == ["a", "b"]
    assert len(pd.read_csv(tmp_path / "retain_previous.csv")) == 0
    assert sleeps == [10, 120]  # pause between the two repos, then the wait before the second pass


def test_still_throttled_after_second_pass_is_flagged_not_published(monkeypatch, tmp_path):
    bad = scores.STATUS_REMOTE_MISSING
    # Keeps the reviewer's guarantee: excluded from the publish file, listed so publishing keeps the old row.
    _run_main(monkeypatch, tmp_path, ["https://github.com/o/a"], {"a": [bad]})
    assert len(pd.read_csv(tmp_path / "scores_to_publish.csv")) == 0
    assert list(pd.read_csv(tmp_path / "almanack_scores.csv").status) == [bad]


def test_retry_passes_zero_disables_second_pass(monkeypatch, tmp_path):
    sleeps, calls = _run_main(monkeypatch, tmp_path, ["https://github.com/o/a"],
                              {"a": [scores.STATUS_REMOTE_MISSING, "ok"]}, "--retry-passes", "0")
    assert calls == {"a": 1} and sleeps == []


def test_no_pause_before_first_repo_or_around_skipped_ones(monkeypatch, tmp_path):
    sleeps, _ = _run_main(monkeypatch, tmp_path,
                          ["https://gitlab.com/o/skip", "https://github.com/o/a"],
                          {"skip": ["skipped"], "a": ["ok"]})
    assert sleeps == []


def test_run_one_can_rerun_in_the_same_workdir(monkeypatch, tmp_path):
    """The second pass reuses workdir; the clone target must not already exist (git refuses)."""
    def fake_git(cmd, **kw):
        target = Path(cmd[-1])
        assert not target.exists(), "clone target left over from the previous pass"
        target.mkdir()
        (target / "README.md").write_text("x")

    metrics = [{"name": "repo-stargazers-count", "result": 1},
               {"name": "repo-almanack-score", "result": {"almanack-score": 0.5, "almanack-score-numerator": 5,
                                                          "almanack-score-denominator": 10}}]
    monkeypatch.setattr(scores.subprocess, "run", fake_git)
    monkeypatch.setattr(scores, "table_with_retry", lambda path: (metrics, {m["name"]: m["result"] for m in metrics}, True))
    work, out = tmp_path / "w", tmp_path / "o"
    work.mkdir(), out.mkdir()
    for _ in range(2):
        assert scores.run_one("t", "https://github.com/o/t", work, out)["status"] == "ok"


def test_errored_tools_with_a_resource_id_are_retained_but_skipped_ones_are_not(monkeypatch, tmp_path):
    fake, _ = _fake_run_one({"boom": ["error: clone timed out"], "nogh": ["skipped"], "fine": ["ok"],
                             "noid": ["error: boom"]}, [])
    monkeypatch.setattr(scores, "run_one", fake)
    monkeypatch.setattr(scores.time, "sleep", lambda s: None)
    tools = pd.DataFrame({"resourceId": ["id-boom", "id-nogh", "id-fine", None],
                          "resourceName": ["boom", "nogh", "fine", "noid"],
                          "tool": ["boom", "nogh", "fine", "noid"],
                          "url": ["https://github.com/o/boom", "https://example.com/x",
                                  "https://github.com/o/fine", "https://github.com/o/noid"]})
    monkeypatch.setattr(scores, "tools_from_synapse", lambda table_id: tools)
    monkeypatch.setattr(sys, "argv", ["x", "--from-synapse", "--out", str(tmp_path), "--retry-passes", "0"])
    scores.main()
    kept = pd.read_csv(tmp_path / "retain_previous.csv", dtype=str)
    assert list(kept.resourceId) == ["id-boom"]  # not skipped, not ok, not the one without a resourceId


def test_failed_retry_keeps_the_throttled_row_so_the_old_scorecard_survives(monkeypatch, tmp_path):
    bad = scores.STATUS_REMOTE_MISSING
    fake, _ = _fake_run_one({"a": [bad, "error: clone failed"]}, [])
    monkeypatch.setattr(scores, "run_one", fake)
    monkeypatch.setattr(scores.time, "sleep", lambda s: None)
    monkeypatch.setattr(scores, "tools_from_synapse", lambda table_id: pd.DataFrame({
        "resourceId": ["id-a"], "resourceName": ["a"], "tool": ["a"], "url": ["https://github.com/o/a"]}))
    monkeypatch.setattr(sys, "argv", ["x", "--from-synapse", "--out", str(tmp_path)])
    scores.main()
    df = pd.read_csv(tmp_path / "almanack_scores.csv")
    assert list(df.status) == [bad]  # not replaced by the retry's error
    assert len(pd.read_csv(tmp_path / "retain_previous.csv", dtype=str)) == 1  # so publishing keeps the old row


def test_user_agent_is_set_for_ecosystems_hosts_only(monkeypatch):
    requests = pytest.importorskip("requests")
    seen = []
    monkeypatch.setattr(requests.Session, "request",
                        lambda self, method, url, **kw: seen.append((url, kw.get("headers"))))
    scores.identify_to_ecosystems()
    scores.identify_to_ecosystems()  # idempotent: must not double-wrap
    s = requests.Session()
    s.request("GET", "https://repos.ecosyste.ms/api/v1/repositories/lookup", headers={"accept": "application/json"})
    s.request("GET", "https://packages.ecosyste.ms/api/v1/packages/lookup")
    s.request("GET", "https://api.github.com/repos/o/r", headers={"Authorization": "Bearer secret"})
    s.request("GET", "https://notecosyste.ms/x")
    eco, pkg, gh, lookalike = seen
    assert eco[1] == {"accept": "application/json", "User-Agent": scores.USER_AGENT}
    assert pkg[1] == {"User-Agent": scores.USER_AGENT}
    assert gh[1] == {"Authorization": "Bearer secret"}  # untouched: nothing added, token not altered
    assert lookalike[1] is None
