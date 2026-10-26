"""Native predictions -> scorer-format predictions in comparison-group space, plus the matching gold.

    python to_scored.py preds_native.jsonl --engine fast --out preds.jsonl \
        --gold gold_v2 --gold-out gold_grouped.jsonl [--threshold 0.8] [--groups A B ...]

Then:  python tools/score_predictions.py preds.jsonl --gold gold_grouped.jsonl

* gold: each 59-type span list is moved into its group; types of groups the engine has no label for are
  dropped (not comparable, never zero) and listed in the summary.
* predictions: each native label goes to its group; labels with no equivalent are counted and left out.
* --threshold keeps entities with score >= threshold (an entity without a score is kept).
"""

from __future__ import annotations

import argparse
import collections
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from common import load_gold, read_jsonl  # noqa: E402
import mapping  # noqa: E402


def collapse_gold(docs, comparable, engine):
    t2g = mapping.type_to_group(engine)
    out = []
    for d in docs:
        grouped = collections.defaultdict(list)
        for t, spans in d["output"].items():
            g = t2g[t]
            if g in comparable:
                grouped[g].extend(s for s in spans if s not in grouped[g])
        out.append({"id": d["id"], "output": dict(grouped)})
    return out


def collapse_preds(rows, engine, comparable, threshold):
    l2g = mapping.label_to_group(engine)
    dropped = collections.Counter()
    out = []
    for r in rows:
        grouped = collections.defaultdict(list)
        for e in r["entities"]:
            if threshold is not None and e.get("score") is not None and e["score"] < threshold:
                continue
            g = l2g.get(e["label"])
            if g is None:
                dropped[e["label"]] += 1
                continue
            if g not in comparable:
                dropped[f"(group not requested) {g}"] += 1
                continue
            if e["text"] not in grouped[g]:
                grouped[g].append(e["text"])
        out.append({"id": r["id"], "output": dict(grouped)})
    return out, dropped


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("native")
    ap.add_argument("--engine", choices=["spacy", "fast", "standard", "advanced", "types", "plain"], required=True)
    ap.add_argument("--gold", choices=["gold_v2", "gold2_v2"], default="gold_v2")
    ap.add_argument("--out", required=True)
    ap.add_argument("--gold-out", required=True)
    ap.add_argument("--threshold", type=float)
    ap.add_argument("--groups", nargs="*", help="restrict to these groups (default: every group the engine has a label for)")
    a = ap.parse_args()
    comparable = set(a.groups) if a.groups else set(mapping.groups_for(a.engine))
    rows = read_jsonl(a.native)
    ids = [r["id"] for r in rows]
    docs = load_gold(a.gold, ids=ids)
    gold = collapse_gold(docs, comparable, a.engine)
    preds, dropped = collapse_preds(rows, a.engine, comparable, a.threshold)
    for path, data in ((a.out, preds), (a.gold_out, gold)):
        os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            for x in data:
                f.write(json.dumps(x, ensure_ascii=False) + "\n")
    not_comparable = sorted(t for t, g in mapping.type_to_group(a.engine).items() if g not in comparable)
    print(f"{len(preds)} docs; comparable groups {len(comparable)}; not comparable 59-types {len(not_comparable)}")
    print("predictions left out (label -> count):", dict(dropped))


if __name__ == "__main__":
    main()
