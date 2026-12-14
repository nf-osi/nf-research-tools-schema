#!/usr/bin/env python3
"""Compute Software Gardening Almanack scores for NF computational tools.

Read-only against Synapse: pulls resourceId/resourceName/softwareName/sourceRepository
from the Computational Tool table, shallow-clones each GitHub repo, runs
almanack.table(), and writes flat CSVs (+ per-tool raw JSON). Nothing is written back to
Synapse; publish_almanack_scores.py does that.

Needs Python <3.14 and `pip install git+https://github.com/software-gardening/almanack.git`
(the PyPI release is a 0.0.1 placeholder without `table`). Export GITHUB_TOKEN to avoid
GitHub API rate limits on the remote metrics.

Usage:
  compute_almanack_scores.py --from-synapse syn73709226 --out out/
  compute_almanack_scores.py --urls https://github.com/a/b,https://github.com/c/d --out out/
"""
import argparse
import json
import re
import shutil
import subprocess
import tempfile
import time
import warnings
from pathlib import Path
from urllib.parse import urlparse

import pandas as pd

TABLE_ID = "syn73709226"
# ecosyste.ms throttles by client identity. The Almanack sends the default "python-requests" User-Agent,
# a bucket shared with every Python user that is often already drained (about 4 in 10 requests got a 429
# in testing; 0 in 20 with a descriptive name), which silently drops 2 of the 11 checks.
USER_AGENT = "nf-research-tools-schema-almanack-scoring/1.0 (+https://github.com/nf-osi/nf-research-tools-schema)"
EXPECTED_CHECKS = 11  # boolean checks behind repo-almanack-score at the time the cutoffs were set
STATUS_REMOTE_MISSING = "ok: remote metrics missing, score understated"
RESULT_COLUMNS = ["CloneRepository", "CheckReadme", "CheckDependencies", "CheckTests",
                  "almanack_score", "checks_passed", "checks_total"]
GITHUB_RE = re.compile(r"github\.com[:/]([^/\s]+)/([^/\s#?]+?)(?:\.git)?(?:/.*)?$")

# Scalar metrics surfaced in the summary CSV (full results are kept in the JSON files).
SUMMARY_METRICS = [
    "repo-includes-readme", "repo-includes-license", "repo-includes-contributing",
    "repo-includes-code-of-conduct", "repo-is-citable", "repo-includes-common-docs",
    "repo-has-declared-dependencies", "repo-has-managed-environment",
    "repo-unique-contributors", "repo-unique-contributors-past-year",
    "repo-commits", "repo-days-of-development", "repo-tags-count-past-year",
    "repo-stargazers-count", "repo-forks-count", "repo-issues-open-count",
    "repo-gh-workflow-success-ratio", "repo-code-coverage-percent",
    "repo-primary-license", "repo-primary-language",
]


def tools_from_synapse(table_id):
    import synapseclient
    syn = synapseclient.Synapse()
    syn.login(silent=True)
    df = syn.tableQuery(
        f"SELECT resourceId, resourceName, softwareName, sourceRepository FROM {table_id}"
    ).asDataFrame()
    return df.rename(columns={"softwareName": "tool", "sourceRepository": "url"})


def parse_github(url):
    m = GITHUB_RE.search(url) if isinstance(url, str) else None
    return (m.group(1), m.group(2)) if m else None


# Dependency files checked at the repo root, mirroring CCKP's ProcessRepo.nf.
DEP_FILES = [
    "setup.py", "Pipfile", "pyproject.toml", "package.json", "package-lock.json", "yarn.lock",
    "pom.xml", "build.gradle", "settings.gradle", "DESCRIPTION", "renv.lock",
    "Cargo.toml", "Cargo.lock", "Gemfile", "Gemfile.lock", "go.mod", "go.sum",
]


def identify_to_ecosystems():
    """Send USER_AGENT on requests to *.ecosyste.ms only (the Almanack offers no hook for this)."""
    import requests

    if getattr(requests.Session.request, "_identifies_to_ecosystems", False):
        return
    original = requests.Session.request

    def request(self, method, url, **kwargs):
        host = urlparse(str(url)).hostname or ""
        if host == "ecosyste.ms" or host.endswith(".ecosyste.ms"):
            kwargs["headers"] = {**(kwargs.get("headers") or {}), "User-Agent": USER_AGENT}
        return original(self, method, url, **kwargs)

    request._identifies_to_ecosystems = True
    requests.Session.request = request


def descriptor(checks_passed, checks_total):
    """Sustainability Index label from the share of Almanack checks passed.

    Cutoffs are fixed fractions of 11 (Foundational <=5/11, Developing 6-7/11, Maturing 8-10/11,
    Stable above). They reproduce all 291 labels in CCKP's published table (syn68561794); Stable
    (11/11) is the only score above the observed Maturing maximum of 10/11 but has itself never been
    observed. CCKP's analysis script uses cohort percentiles instead, which does not reproduce its
    own published table, so fixed bands are used here (a 2-3 tool cohort has no meaningful percentiles).
    Uses the Almanack's own denominator and warns if it is no longer 11, since a release that adds or
    drops a check shifts what each cutoff means.
    """
    if checks_total != EXPECTED_CHECKS:
        warnings.warn(
            f"Almanack reported {checks_total} checks, not {EXPECTED_CHECKS}; "
            "Sustainability Index cutoffs may need revisiting"
        )
    f = checks_passed / checks_total
    return "Foundational" if f <= 5 / 11 else "Developing" if f <= 7 / 11 else "Maturing" if f <= 10 / 11 else "Stable"


def repo_checks(repo):
    """The four binary checks CCKP shows, replicated from its ProcessRepo.nf (root-level only).

    shortcut: CCKP's CheckReadme comes from JOSS README analysis; here it is README presence.
    """
    r = Path(repo)
    names = {f.name for f in r.iterdir()}
    return {
        "CloneRepository": True,  # we only get here if the clone succeeded
        "CheckReadme": any(n.lower().startswith("readme") for n in names),
        "CheckDependencies": bool(names & set(DEP_FILES)) or any("requirements" in n.lower() for n in names)
        or (r / "packrat" / "packrat.lock").exists(),
        "CheckTests": (r / "tests").is_dir() or (r / "test").is_dir()
        or any(n.endswith((".test.js", ".test.py", ".test.java")) for n in names),
    }


def table_with_retry(repo_path, tries=3, wait=30):
    """almanack.table(), retried while ecosyste.ms-backed metrics come back empty.

    Almanack swallows ecosyste.ms 429s and silently scores without stars/forks/license,
    which lowers the score (seen: 6/11 -> 4/11 on the same repo). Returns (metrics, remote_ok).
    """
    import almanack  # lazy: needs Python <3.14 + GitHub install, absent from the offline test env

    for i in range(tries):
        result = almanack.table(repo_path=repo_path)
        metrics = {m["name"]: m["result"] for m in result}
        remote_ok = metrics.get("repo-stargazers-count") is not None
        if remote_ok or i == tries - 1:
            return result, metrics, remote_ok
        time.sleep(wait)


def run_one(tool, url, workdir, outdir, resource_id=None, resource_name=None):
    gh = parse_github(url)
    row = {"resourceId": resource_id, "resourceName": resource_name, "tool": tool,
           "sourceRepository": url, "status": None}
    if not gh:
        row["status"] = "skipped: no GitHub repo URL"
        return row
    dest = Path(workdir) / f"{gh[0]}__{gh[1]}"
    shutil.rmtree(dest, ignore_errors=True)  # a retry pass reuses workdir; git refuses a non-empty target
    try:
        # Depth is deliberately not 1, but 500 undercounts commits/days of development on longer
        # histories. Only the summary columns use those, not the 11 checks behind the score.
        subprocess.run(
            ["git", "clone", "-q", "--depth", "500", f"https://github.com/{gh[0]}/{gh[1]}", str(dest)],
            check=True, capture_output=True, text=True, timeout=300,
        )
        result, metrics, remote_ok = table_with_retry(str(dest))
    except Exception as e:  # keep going: one bad repo shouldn't stop a batch
        row["status"] = f"error: {str(e)[:200]}"
        return row
    (outdir / f"{gh[0]}__{gh[1]}_almanack.json").write_text(json.dumps(result, indent=1, default=str))
    score = metrics.get("repo-almanack-score") or {}
    row.update(repo_checks(dest))
    row.update(
        status="ok" if remote_ok else STATUS_REMOTE_MISSING,
        remote_metrics_ok=remote_ok,
        almanack_version=metrics.get("almanack-version"),
        almanack_score=score.get("almanack-score"),
        checks_passed=score.get("almanack-score-numerator"),
        checks_total=score.get("almanack-score-denominator"),
        almanack_run=metrics.get("almanack-table-datetime"),
    )
    row.update({k: metrics.get(k) for k in SUMMARY_METRICS})
    return row


def main():
    ap = argparse.ArgumentParser()
    src = ap.add_mutually_exclusive_group(required=True)
    src.add_argument("--from-synapse", metavar="TABLE_ID", nargs="?", const=TABLE_ID)
    src.add_argument("--urls", help="comma-separated GitHub URLs")
    ap.add_argument("--out", default="out")
    # ecosyste.ms throttles bursts, and a throttled tool scores ~2 checks too low, so pace the
    # requests and give throttled tools one more try after a delay.
    ap.add_argument("--pause", type=float, default=10, help="seconds between repos (default 10)")
    ap.add_argument("--retry-passes", type=int, default=1,
                    help="extra passes over tools whose remote metrics came back empty (default 1; 0 disables)")
    ap.add_argument("--retry-wait", type=float, default=120, help="seconds before each extra pass (default 120)")
    args = ap.parse_args()

    outdir = Path(args.out)
    outdir.mkdir(parents=True, exist_ok=True)
    identify_to_ecosystems()
    if args.urls:
        urls = args.urls.split(",")
        tools = pd.DataFrame({"resourceId": None, "resourceName": None,
                              "tool": [u.rstrip("/").split("/")[-1] for u in urls], "url": urls})
    else:
        tools = tools_from_synapse(args.from_synapse)

    workdir = tempfile.mkdtemp(prefix="almanack_")
    try:
        records = list(tools.itertuples())
        rows, ran = [], False
        for r in records:
            if ran and args.pause and parse_github(r.url):
                time.sleep(args.pause)
            rows.append(run_one(r.tool, r.url, workdir, outdir, r.resourceId, r.resourceName))
            ran = ran or bool(parse_github(r.url))
        for _ in range(args.retry_passes):
            todo = [i for i, row in enumerate(rows) if row["status"] == STATUS_REMOTE_MISSING]
            if not todo:
                break
            print(f"{len(todo)} tool(s) throttled; retrying in {args.retry_wait:g}s", flush=True)
            time.sleep(args.retry_wait)
            for n, i in enumerate(todo):
                if n and args.pause:
                    time.sleep(args.pause)
                r = records[i]
                retry = run_one(r.tool, r.url, workdir, outdir, r.resourceId, r.resourceName)
                if retry["status"] == "ok":  # a retry may only improve a row, never replace it with an error
                    rows[i] = retry
    finally:
        shutil.rmtree(workdir, ignore_errors=True)

    df = pd.DataFrame(rows)
    # A run where nothing was scoreable (all skipped/errored) has none of the result columns.
    df = df.reindex(columns=[*df.columns, *(c for c in RESULT_COLUMNS if c not in df.columns)])
    df.to_csv(outdir / "almanack_scores.csv", index=False)
    # Publishable rows in CCKP's toolkit-table format (syn68561794), reliable scores only.
    ok = df[df["status"] == "ok"]
    pub = pd.DataFrame({
        "resourceId": ok["resourceId"],
        "resourceName": ok["resourceName"],
        "toolName": ok["tool"],
        "CloneRepository": ok["CloneRepository"],
        "CheckReadme": ok["CheckReadme"],
        "CheckDependencies": ok["CheckDependencies"],
        "CheckTests": ok["CheckTests"],
        "AlmanackScore": ok["almanack_score"].round(4).astype(str),
        "AlmanackScoreDescriptor": [descriptor(p, t) for p, t in zip(ok["checks_passed"], ok["checks_total"])],
    })
    pub.to_csv(outdir / "scores_to_publish.csv", index=False)
    # Tools throttled or errored (clone timeout, Almanack exception) this run: publish keeps their previous row
    # instead of dropping the scorecard. Skipped tools (no GitHub URL) and rows without a resourceId still drop out.
    status = df["status"].fillna("")
    retain = df[(status == STATUS_REMOTE_MISSING) | status.str.startswith("error:")]
    retain = retain[retain["resourceId"].notna() & (retain["resourceId"].astype(str).str.strip() != "")]
    retain[["resourceId"]].to_csv(outdir / "retain_previous.csv", index=False)
    print(df[["tool", "status", "almanack_score", "checks_passed", "checks_total"]].to_string(index=False))


if __name__ == "__main__":
    main()
