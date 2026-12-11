#!/usr/bin/env python3
"""
Tests for compute_almanack_scores.py: GitHub URL parsing, the Sustainability
Index descriptor cutoffs, and the four binary repo checks CCKP shows.
Runs offline; the Almanack itself is imported lazily and never needed here.
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = REPO_ROOT / "scripts"


def _load_module(name: str):
    spec = importlib.util.spec_from_file_location(name, SCRIPTS / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


scores = _load_module("compute_almanack_scores")


def test_parse_github():
    assert scores.parse_github("https://github.com/a/b") == ("a", "b")
    assert scores.parse_github("https://github.com/a/b.git") == ("a", "b")
    assert scores.parse_github("https://github.com/a/b/blob/main/README.md") == ("a", "b")
    assert scores.parse_github("https://gitlab.com/a/b") is None
    assert scores.parse_github(float("nan")) is None


def test_descriptor_matches_cckp_observed_ranges():
    assert [scores.descriptor(n / 11) for n in (1, 5, 6, 7, 8, 10, 11)] == [
        "Foundational", "Foundational", "Developing", "Developing",
        "Maturing", "Maturing", "Stable",
    ]


def test_repo_checks(tmp_path):
    (tmp_path / "README.md").write_text("x")
    (tmp_path / "requirements-dev.txt").write_text("x")
    assert scores.repo_checks(tmp_path) == {
        "CloneRepository": True, "CheckReadme": True,
        "CheckDependencies": True, "CheckTests": False,
    }
    (tmp_path / "tests").mkdir()
    assert scores.repo_checks(tmp_path)["CheckTests"] is True
