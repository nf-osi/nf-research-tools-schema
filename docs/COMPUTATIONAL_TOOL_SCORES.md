# Computational Tool Sustainability Scores

Scores computational tools with the [Software Gardening Almanack](https://github.com/software-gardening/almanack)
and publishes them in the same format the Cancer Complexity Knowledge Portal (CCKP) uses on its tool pages: a
Sustainability Index, four binary checks, and a link to a full report. Tracked in
[#330](https://github.com/nf-osi/nf-research-tools-schema/issues/330).

Two scripts:
- `scripts/compute_almanack_scores.py` reads tool repos, runs the Almanack, writes CSVs. Read-only against Synapse.
- `scripts/publish_almanack_scores.py` creates two new Synapse tables from the results. Dry run by default.

The Computational Tool table (`syn73709226`) is only read, never written.

## Setup
The Almanack requires Python >=3.10,<3.14. The PyPI `almanack` release is a placeholder without
`almanack.table()`, so install it from GitHub:
```bash
pip install git+https://github.com/software-gardening/almanack.git pandas pyarrow synapseclient
export GITHUB_TOKEN=...    # avoids GitHub API rate limits
```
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
table generated from `syn73709226` on 2026-12-10 is in
[`examples/computational_tool_scores_snapshot.csv`](examples/computational_tool_scores_snapshot.csv) for review; it is
not kept up to date, so regenerate it with the command above. Outputs in `out/`:

| File | Contents |
|---|---|
| `almanack_scores.csv` | One row per tool: status, composite score, checks passed/total, summary metrics, the four binary checks |
| `<repo>_almanack.json` | Full raw Almanack output per tool |
| `scores_to_publish.csv` | Publishable rows in CCKP's table format (below) |

## What gets published
`scores_to_publish.csv` matches CCKP's toolkit table (`syn68561794`), so CCKP's `SustainabilityScorecard`
component can be reused as is:

| Column | Meaning |
|---|---|
| `toolName` | Tool name |
| `AlmanackScore` | Almanack composite, 0-1 (fraction of its 11 boolean checks passed), 4 decimal places |
| `AlmanackScoreDescriptor` | Sustainability Index: Foundational (<=5/11), Developing (6-7), Maturing (8-10), Stable (11) |
| `CloneRepository` | Repo cloned successfully |
| `CheckReadme` | Root-level README present |
| `CheckDependencies` | Recognized dependency file at the repo root (requirements*, pyproject.toml, setup.py, Pipfile, package.json, pom.xml, build.gradle, DESCRIPTION, renv.lock, Cargo.toml, Gemfile, go.mod, ...) |
| `CheckTests` | `tests/` or `test/` directory, or `*.test.js/py/java` at the root |

The four binary checks replicate the logic in CCKP's
[`ProcessRepo.nf`](https://github.com/mc2-center/cckp-toolkit-workflow/blob/main/modules/ProcessRepo.nf).
The "full report" link on the CCKP page is portal UI code, not data, so it needs a portal (PORTALS) ticket
rather than a column.

Differences from CCKP to confirm with them:
- Descriptor cutoffs are inferred from CCKP's published data; no tool has reached Stable, so 11/11 is assumed.
- `CheckReadme` is README presence; CCKP derives it from a JOSS README analysis. No JOSS score is produced here.

### Known issue: scores depend on ecosyste.ms
The Almanack fetches stars, forks, license and language from ecosyste.ms. When it returns HTTP 429 those metrics
silently come back empty and the score drops (the same repo has scored 6/11, then 4/11). The script retries up to
3 times, sets `remote_metrics_ok`, and marks affected rows in `status`. Those rows are excluded from
`scores_to_publish.csv`; rerun later to pick them up. This is not caused by `GITHUB_TOKEN`.

## 2. Publish to Synapse
```bash
# dry run: prints schemas and rows, writes nothing
python scripts/publish_almanack_scores.py out/scores_to_publish.csv
# create the tables
python scripts/publish_almanack_scores.py out/scores_to_publish.csv --parent <project-or-folder-id> --create
```
Creates two new tables under the parent you give (the parent is still to be decided):
1. `NF Tools Sustainability - Scores`: the rows from `scores_to_publish.csv`.
2. `NF Tools Sustainability - Metrics Config`: a copy of CCKP's label and tooltip text table (`syn68722545`).

`--create` requires `--parent`. Both tables are new; existing tables are never modified.

## Not included yet
- A workflow to run this on a schedule.
- Portal changes to display the scorecard (needs a PORTALS ticket).
- The NF database currently has few computational tools (3 at time of writing, 2 with a GitHub repo).

## CCKP reference implementation
- Pipeline: [mc2-center/cckp-toolkit-workflow](https://github.com/mc2-center/cckp-toolkit-workflow) (Almanack step in `modules/RunAlmanack.nf`, file checks in `modules/ProcessRepo.nf`). It only uploads raw result files to a Synapse folder.
- UI: `SustainabilityScorecard` in [synapse-web-monorepo](https://github.com/Sage-Bionetworks/synapse-web-monorepo); CCKP wiring in `apps/portals/cancercomplexity/src/pages/ToolsDetailsPage/ToolsDetailsPageUtils.tsx`.
- Data: `syn68561794` (scores) and `syn68722545` (labels and tooltips), both in the project "Cancer Complexity Knowledge Portal - Database" (`syn21498902`).
- Not found: the step that turns the workflow's JSON into the scores table.
