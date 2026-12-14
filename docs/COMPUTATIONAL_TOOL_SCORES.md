# Computational Tool Sustainability Scores

Scores computational tools with the [Software Gardening Almanack](https://github.com/software-gardening/almanack)
and publishes them in the same format the Cancer Complexity Knowledge Portal (CCKP) uses on its tool pages: a
Sustainability Index, four binary checks, and a link to a full report. Tracked in
[#330](https://github.com/nf-osi/nf-research-tools-schema/issues/330).

Two scripts and a workflow:
- `scripts/compute_almanack_scores.py` reads tool repos, runs the Almanack, writes CSVs. Read-only against Synapse.
- `scripts/publish_almanack_scores.py` replaces the rows in the scores table. Dry run by default. A one-off
  `--bootstrap` creates the two tables.
- `.github/workflows/score-computational-tools.yml` runs both (see [Workflow](#workflow)).

The Computational Tool table (`syn73709226`) is only read, never written.

## Synapse tables
Both live in NF Research Tools Central (`syn26338068`), alongside `ToolCompletenessScores`:

| Table | Written by | Contents |
|---|---|---|
| `ToolSustainabilityScores` | Every run replaces its rows | One row per scored tool (below) |
| `ToolSustainabilityMetricsConfig` | Bootstrap only | Our own copy of CCKP's label/tooltip text table (`syn68722545`); after bootstrap it is ours to edit in Synapse and runs never touch it |

Table ids: `ToolSustainabilityScores` = `syn79109348`, `ToolSustainabilityMetricsConfig` = `syn79109349`
(hardcoded as `SCORES_TABLE_ID` / `METRICS_TABLE_ID` in `publish_almanack_scores.py`, the same way
`tool_scoring.py` hardcodes `syn71218777`). These are standalone tables, not inputs to the FinalMV
(`syn51730943`). The bootstrap has already been run (2026-12-14); it refuses to run again.

## Setup
The Almanack requires Python >=3.10,<3.14. The PyPI `almanack` release is a placeholder without
`almanack.table()`, so install it from GitHub, pinned to the commit the workflow uses:
```bash
pip install git+https://github.com/software-gardening/almanack.git@212571d88af1a0b00c593d31027edd2829795b39 pandas pyarrow synapseclient
export GITHUB_TOKEN=...    # avoids GitHub API rate limits
```

### Pinned Almanack version
The workflow installs the Almanack at a fixed commit (`212571d88`, version `0.1.18.dev44`, which is
44 commits past the v0.1.17 release), the same one the published rows were computed with (see the
`almanack_version` column of `almanack_scores.csv`). Without a pin, each monthly run would install whatever is on
`main`, and an upstream change to a check could move every score with no change on our side; the
denominator warning only catches added or removed checks. Bumping the pin is a deliberate change: update the
commit in `.github/workflows/score-computational-tools.yml` and the command above, run the compute step, review
how the scores moved, and note it in the PR.
Synapse access uses your Synapse credentials (e.g. `~/.synapseConfig` or `SYNAPSE_AUTH_TOKEN`).
The Almanack is imported lazily, so the offline tests (`tests/test_almanack_scores.py`) run without it.

## 1. Compute scores
```bash
# tools from the Computational Tool table (syn73709226)
python scripts/compute_almanack_scores.py --from-synapse --out out/
# or arbitrary repos
python scripts/compute_almanack_scores.py --urls https://github.com/icbi-lab/infercnvpy --out out/
```
Only tools with a GitHub `sourceRepository` are scored; others are skipped. A snapshot of the publishable
table generated from `syn73709226` is in
[`examples/computational_tool_scores_snapshot.csv`](examples/computational_tool_scores_snapshot.csv) for review; it is
not kept up to date, so regenerate it with the command above. Outputs in `out/`:

| File | Contents |
|---|---|
| `almanack_scores.csv` | One row per tool: status, composite score, checks passed/total, summary metrics, the four binary checks |
| `<owner>__<repo>_almanack.json` | Full raw Almanack output per tool (owner included so same-named repos can't collide) |
| `scores_to_publish.csv` | Publishable rows in CCKP's table format plus `resourceId`/`resourceName` (below) |
| `retain_previous.csv` | `resourceId`s that were throttled or errored this run; publishing keeps their previous row |

## What gets published
`scores_to_publish.csv` matches CCKP's toolkit table (`syn68561794`) plus `resourceId` and `resourceName`, so
CCKP's `SustainabilityScorecard` component can be reused with a different filter column:

| Column | Meaning |
|---|---|
| `resourceId` | Tool id; NF tool pages are keyed by `resourceId`, so the portal filters on this |
| `resourceName` | Tool name as shown in NF Tools Central |
| `toolName` | `softwareName` from the Computational Tool table (can differ from `resourceName`, e.g. "Central AI-enabled Volumetric Service for NF1" vs "CAVS-NF1") |
| `AlmanackScore` | Almanack composite, 0-1 (fraction of its 11 boolean checks passed), 4 decimal places |
| `AlmanackScoreDescriptor` | Sustainability Index: Foundational (<=5/11), Developing (6-7), Maturing (8-10), Stable (11). Computed from the Almanack's own `checks_passed / checks_total`; a warning is logged if `checks_total` is not 11, since a release that adds or drops a check shifts the cutoffs |
| `CloneRepository` | Repo cloned successfully |
| `CheckReadme` | Root-level README present |
| `CheckDependencies` | Recognized dependency file at the repo root (requirements*, pyproject.toml, setup.py, Pipfile, package.json, pom.xml, build.gradle, DESCRIPTION, renv.lock, Cargo.toml, Gemfile, go.mod, ...) |
| `CheckTests` | `tests/` or `test/` directory, or `*.test.js/py/java` at the root |

The four binary checks replicate the logic in CCKP's
[`ProcessRepo.nf`](https://github.com/mc2-center/cckp-toolkit-workflow/blob/main/modules/ProcessRepo.nf).
The "full report" link on the CCKP page is portal UI code, not data, so it needs a portal (PORTALS) ticket
rather than a column.

Differences from CCKP to confirm with them:
- **Descriptor cutoffs.** These are fixed bands on the 11 checks. They reproduce all 291 labels in CCKP's published
  table (`syn68561794`). Stable (11/11) has never been observed, but it is the only score above the highest observed
  Maturing score (10/11). CCKP's own analysis script (`benchmark_analysis.py`) assigns grades by percentile rank within
  its cohort (bottom 50% Foundational, to 75% Developing, to 90% Maturing, top 10% Stable) and does not reproduce its
  published table (41% agreement), so the published table was evidently built with fixed bands. Percentiles are not
  used here because a cohort of 2-3 tools has no meaningful ranking. Worth confirming with the CCKP team.
- `CheckReadme` is README presence; CCKP derives it from a JOSS README analysis. No JOSS score is produced here.

### Clone depth
Repos are cloned with `--depth 500`, so `repo-commits` and `repo-days-of-development` in `almanack_scores.csv` are
undercounted for repos with longer histories. They only feed those summary columns: none of the 11 checks behind
`repo-almanack-score` use commit history, so the score, descriptor and published table are unaffected.

### Known issue: scores depend on ecosyste.ms
The Almanack fetches repo metadata (stars, forks, license, whether issues and pull requests are enabled) from
ecosyste.ms. When it returns HTTP 429 those values silently come back empty. Two of the 11 checks
(`repo-uses-issues` and `repo-pull-requests-enabled`) then fail, so the score drops by about two checks (the same
repo has scored 5/11 clean and 3/11 throttled). The Almanack itself only retries a 429 for a few seconds.

**Root cause:** ecosyste.ms throttles by client identity, and the Almanack identifies itself only as the default
`python-requests` User-Agent, a bucket shared with every Python user that is often already drained. In testing,
4 of 10 requests with that User-Agent got a 429 (rate-limit remaining 0), against 0 of 20 with a descriptive client
name or `curl`. `compute_almanack_scores.py` therefore sends a descriptive User-Agent (`USER_AGENT`, naming this
repo and containing no personal contact details) on requests to `*.ecosyste.ms` only; other hosts and headers are
untouched. After this change, four consecutive full runs scored both tools cleanly with identical scores
(about 17 seconds each), where previously most runs were throttled.

ecosyste.ms also documents a "polite pool" for clients that identify themselves with a contact email. We haven't
needed it. If throttling returns, that and their paid plans are the next options.

The remaining safeguards, in case it does:
- **Pacing:** `--pause` (default 10s) between repos, so requests don't arrive in a burst.
- **Retries:** each tool is retried up to 3 times 30s apart, then tools still throttled get one more pass after
  `--retry-wait` (default 120s). `--retry-passes 0` disables the extra pass.
- **Flagging:** tools still throttled are marked in `status` (`remote_metrics_ok` false) and excluded from
  `scores_to_publish.csv`; they are listed in `retain_previous.csv`.
- **Never dropping a scorecard:** because each publish replaces all rows, publishing keeps the previous row for
  the tools in `retain_previous.csv`. That list covers tools that were throttled and tools whose run errored
  (clone timeout, an exception from the Almanack) and that have a `resourceId`. Tools with no GitHub URL, or
  that are no longer in `syn73709226`, still drop out. A tool with no previous row has none until a later run succeeds.

This is not caused by `GITHUB_TOKEN` (same result with and without it).

## 2. Publish to Synapse
Everything is a dry run unless `--apply` is passed.

**One-off bootstrap** (creates both tables; refuses to run if either already exists):
```bash
python scripts/publish_almanack_scores.py --bootstrap            # preview
python scripts/publish_almanack_scores.py --bootstrap --apply    # create
```
Already done once; shown for reference. The account needs CREATE permission on `syn26338068`. It creates `ToolSustainabilityScores` (empty) and
`ToolSustainabilityMetricsConfig` (copied from `syn68722545`), and prints the new ids, which are
hardcoded as `SCORES_TABLE_ID` and `METRICS_TABLE_ID` in the script.

**Every run** replaces the rows in the scores table only:
```bash
python scripts/publish_almanack_scores.py out/scores_to_publish.csv           # preview
python scripts/publish_almanack_scores.py out/scores_to_publish.csv --apply   # write
```
It follows `tool_scoring.py`'s `store_results_to_synapse`: snapshot, delete rows, write, snapshot. The first
snapshot raises on failure, so nothing is deleted without a restore point. It refuses to publish rows without a
`resourceId`, and refuses to replace a populated table with zero rows. The Metrics Config table is never touched.

## Workflow
`.github/workflows/score-computational-tools.yml` computes and publishes in one run. It is separate from
`score-tools.yml` so a failure here (Almanack install, ecosyste.ms rate limits) cannot affect
`ToolCompletenessScores`, which the FinalMV joins. Triggers:
- after a successful "Upsert Tools to Synapse" run on `main`, so new computational tools get scored when they land
- monthly (the 1st, 09:00 UTC), because scores change as maintainers change their repos
- manual (`workflow_dispatch`), with an `apply` option; unchecked is a dry run

It needs `SYNAPSE_AUTH_TOKEN` and the built-in `GITHUB_TOKEN`, and uploads `out/` as a run artifact.

## Not included yet
- Portal changes to display the scorecard (needs a PORTALS ticket).
- The NF database currently has few computational tools (3 at time of writing, 2 with a GitHub repo).

## CCKP reference implementation
- Pipeline: [mc2-center/cckp-toolkit-workflow](https://github.com/mc2-center/cckp-toolkit-workflow) (Almanack step in `modules/RunAlmanack.nf`, file checks in `modules/ProcessRepo.nf`). It only uploads raw result files to a Synapse folder.
- UI: `SustainabilityScorecard` in [synapse-web-monorepo](https://github.com/Sage-Bionetworks/synapse-web-monorepo); CCKP wiring in `apps/portals/cancercomplexity/src/pages/ToolsDetailsPage/ToolsDetailsPageUtils.tsx`.
- Data: `syn68561794` (scores) and `syn68722545` (labels and tooltips), both in the project "Cancer Complexity Knowledge Portal - Database" (`syn21498902`).
- Not found: the step that turns the workflow's JSON into the scores table.
