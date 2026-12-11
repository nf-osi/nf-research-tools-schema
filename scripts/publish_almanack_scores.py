#!/usr/bin/env python3
"""Create the two CCKP-format tables in Synapse from scores_to_publish.csv.

Dry run by default: prints the schemas and rows and writes nothing. Pass --create with
--parent <project/folder id> to write. Always creates NEW tables; never touches syn73709226.

  publish_almanack_scores.py out/scores_to_publish.csv                       # dry run
  publish_almanack_scores.py out/scores_to_publish.csv --parent synXXX --create
"""
import argparse

import pandas as pd

METRICS_SOURCE = "syn68722545"  # CCKP's tooltip/label table, copied as-is
SCORES_COLUMNS = [  # mirrors CCKP's toolkit table syn68561794 (minus JOSSScore, which the UI does not need)
    ("toolName", "STRING"), ("CloneRepository", "BOOLEAN"), ("CheckReadme", "BOOLEAN"),
    ("CheckDependencies", "BOOLEAN"), ("CheckTests", "BOOLEAN"),
    ("AlmanackScore", "STRING"), ("AlmanackScoreDescriptor", "STRING"),
]
METRICS_COLUMNS = [("key", "MEDIUMTEXT"), ("summaryText", "LARGETEXT"),
                   ("tooltipText", "LARGETEXT"), ("label", "MEDIUMTEXT")]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("scores_csv")
    ap.add_argument("--parent", help="Synapse project/folder id for the new tables")
    ap.add_argument("--create", action="store_true", help="actually write to Synapse")
    ap.add_argument("--name-prefix", default="NF Tools Sustainability")
    args = ap.parse_args()
    if args.create and not args.parent:
        ap.error("--create needs --parent")

    scores = pd.read_csv(args.scores_csv)
    assert list(scores.columns) == [c for c, _ in SCORES_COLUMNS], scores.columns

    import synapseclient
    from synapseclient import Column, Schema, Table
    syn = synapseclient.Synapse()
    syn.login(silent=True)
    metrics = syn.tableQuery(f"SELECT key, summaryText, tooltipText, label FROM {METRICS_SOURCE}").asDataFrame()

    plan = [(f"{args.name_prefix} - Scores", SCORES_COLUMNS, scores),
            (f"{args.name_prefix} - Metrics Config", METRICS_COLUMNS, metrics)]
    for name, cols, df in plan:
        print(f"\n== {name}: {len(df)} rows\n  columns: {cols}")
        print(df.drop(columns=[c for c in ("summaryText", "tooltipText") if c in df]).to_string(index=False))
        if args.create:
            schema = syn.store(Schema(name=name, columns=[Column(name=n, columnType=t) for n, t in cols],
                                      parent=args.parent))
            syn.store(Table(schema, df.reset_index(drop=True)))
            print(f"  created {schema.id}")
    if not args.create:
        print("\nDry run: nothing written. Re-run with --parent <id> --create.")


if __name__ == "__main__":
    main()
