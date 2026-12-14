#!/usr/bin/env python3
"""Publish Almanack sustainability scores to Synapse.

Two tables live under NF Research Tools Central (PARENT_ID), next to ToolCompletenessScores:
  - ToolSustainabilityScores:        replaced on every run (one row per scored tool)
  - ToolSustainabilityMetricsConfig: our own copy of CCKP's label/tooltip table (syn68722545),
                                     copied once at bootstrap; edit it in Synapse afterwards.
                                     Runs never touch it.

Dry run by default; nothing is written without --apply.

  # one-off: create both tables (refuses if either already exists), then hardcode the
  # printed ids as SCORES_TABLE_ID / METRICS_TABLE_ID below
  publish_almanack_scores.py --bootstrap [--apply]

  # every run: replace the rows in the scores table
  publish_almanack_scores.py out/scores_to_publish.csv [--apply]

The update follows tool_scoring.py's store_results_to_synapse: snapshot -> delete rows ->
write -> snapshot. A tool whose remote metrics came back empty keeps its previous row (listed
in retain_previous.csv next to the scores csv) rather than losing its scorecard.
"""
import argparse
from pathlib import Path

import pandas as pd

PARENT_ID = "syn26338068"  # Neurofibromatosis Research Tools Central
SCORES_TABLE_ID = "syn79109348"   # created by --bootstrap (2026-12-14)
METRICS_TABLE_ID = "syn79109349"  # created by --bootstrap; runs never touch it
SCORES_TABLE_NAME = "ToolSustainabilityScores"
METRICS_TABLE_NAME = "ToolSustainabilityMetricsConfig"
METRICS_SOURCE_ID = "syn68722545"  # CCKP's label/tooltip table, copied once at bootstrap

# (name, Synapse column type, maximumSize). Mirrors CCKP's toolkit table, plus resourceId and
# resourceName: NF tool pages are keyed by resourceId, and tool names don't always match
# resourceName (e.g. softwareName "Central AI-enabled Volumetric Service for NF1" vs "CAVS-NF1").
SCORES_COLUMNS = [
    ("resourceId", "STRING", 50), ("resourceName", "STRING", 255), ("toolName", "STRING", 255),
    ("CloneRepository", "BOOLEAN", None), ("CheckReadme", "BOOLEAN", None),
    ("CheckDependencies", "BOOLEAN", None), ("CheckTests", "BOOLEAN", None),
    ("AlmanackScore", "STRING", 20), ("AlmanackScoreDescriptor", "STRING", 50),
]
SCORES_NAMES = [c[0] for c in SCORES_COLUMNS]
METRICS_COLUMNS = [("key", "MEDIUMTEXT", None), ("summaryText", "LARGETEXT", None),
                   ("tooltipText", "LARGETEXT", None), ("label", "MEDIUMTEXT", None)]


def merge_rows(new, existing, retain_ids):
    """New rows, plus the previous row of any tool in retain_ids that has no new row."""
    keep = existing[existing["resourceId"].isin(retain_ids) & ~existing["resourceId"].isin(new["resourceId"])]
    return pd.concat([new, keep], ignore_index=True)[SCORES_NAMES]


def read_scores_csv(path):
    df = pd.read_csv(path, dtype={"AlmanackScore": str, "resourceId": str})
    assert list(df.columns) == SCORES_NAMES, f"unexpected columns: {list(df.columns)}"
    if df["resourceId"].isna().any() or (df["resourceId"].str.strip() == "").any():
        raise SystemExit("Refusing to publish: some rows have no resourceId (the portal keys tool pages on it). "
                         "Score tools with --from-synapse, not --urls.")
    return df


def find_table(syn, name):
    from synapseclient.core.exceptions import SynapseNotFoundError
    try:
        return syn.findEntityId(name, PARENT_ID)
    except SynapseNotFoundError:
        return None


def bootstrap(syn, apply):
    import synapseclient
    existing = {n: find_table(syn, n) for n in (SCORES_TABLE_NAME, METRICS_TABLE_NAME)}
    if any(existing.values()):
        raise SystemExit(f"Refusing to bootstrap: already exists under {PARENT_ID}: "
                         f"{ {n: i for n, i in existing.items() if i} }")
    metrics = syn.tableQuery(
        f"SELECT key, summaryText, tooltipText, label FROM {METRICS_SOURCE_ID}").asDataFrame()
    print(f"Would create under {PARENT_ID}:\n  {SCORES_TABLE_NAME}: empty, columns {SCORES_NAMES}\n"
          f"  {METRICS_TABLE_NAME}: {len(metrics)} rows copied from {METRICS_SOURCE_ID}")
    if not apply:
        print("\nDry run: nothing written. Re-run with --apply.")
        return

    def cols(spec):
        return [synapseclient.Column(name=n, columnType=t, **({"maximumSize": m} if m else {}))
                for n, t, m in spec]

    scores = syn.store(synapseclient.Schema(name=SCORES_TABLE_NAME, columns=cols(SCORES_COLUMNS), parent=PARENT_ID))
    schema = syn.store(synapseclient.Schema(name=METRICS_TABLE_NAME, columns=cols(METRICS_COLUMNS), parent=PARENT_ID))
    syn.store(synapseclient.Table(schema, metrics.reset_index(drop=True)))
    print(f"\nCreated {SCORES_TABLE_NAME}: {scores.id}\nCreated {METRICS_TABLE_NAME}: {schema.id}\n"
          "Set SCORES_TABLE_ID and METRICS_TABLE_ID in this script to these ids.")


def update(syn, scores_csv, apply):
    import synapseclient
    if not SCORES_TABLE_ID:
        raise SystemExit("SCORES_TABLE_ID is not set. Run --bootstrap once and hardcode the printed ids.")
    new = read_scores_csv(scores_csv)
    retain_path = Path(scores_csv).with_name("retain_previous.csv")
    retain_ids = set(pd.read_csv(retain_path, dtype=str)["resourceId"]) if retain_path.exists() else set()
    current = syn.tableQuery(f"SELECT {', '.join(SCORES_NAMES)} FROM {SCORES_TABLE_ID}").asDataFrame()
    current["resourceId"] = current["resourceId"].astype(str)
    merged = merge_rows(new, current, retain_ids)
    kept = len(merged) - len(new)
    print(f"{SCORES_TABLE_ID}: {len(current)} rows now -> {len(merged)} rows "
          f"({len(new)} new, {kept} previous rows kept for throttled tools)")
    print(merged.to_string(index=False))
    if merged.empty and not current.empty:
        raise SystemExit("Refusing to replace a populated table with zero rows.")
    if not apply:
        print("\nDry run: nothing written. Re-run with --apply.")
        return
    # Snapshot first: all rows are deleted and rewritten. Raises (no delete) if it fails.
    syn.create_snapshot_version(SCORES_TABLE_ID, comment="before publish_almanack_scores.py rewrite")
    if not current.empty:
        syn.delete(syn.tableQuery(f"SELECT * FROM {SCORES_TABLE_ID}"))
    syn.store(synapseclient.Table(SCORES_TABLE_ID, merged))
    syn.create_snapshot_version(SCORES_TABLE_ID)
    print(f"\nUpdated {SCORES_TABLE_ID}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("scores_csv", nargs="?", help="scores_to_publish.csv from compute_almanack_scores.py")
    ap.add_argument("--bootstrap", action="store_true", help="one-off: create both tables")
    ap.add_argument("--apply", action="store_true", help="actually write to Synapse (default: dry run)")
    args = ap.parse_args()
    if not args.bootstrap and not args.scores_csv:
        ap.error("scores_csv is required unless --bootstrap")

    import synapseclient
    syn = synapseclient.Synapse()
    syn.login(silent=True)
    bootstrap(syn, args.apply) if args.bootstrap else update(syn, args.scores_csv, args.apply)


if __name__ == "__main__":
    main()
