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
