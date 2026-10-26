"""Stratified fixed-seed sample of gold documents: strata = template family x length tercile, proportional allocation.

    python make_sample.py --gold gold_v2 --n 50 --seed 20261025 --out sample_gold_v2.json
"""

import argparse
import json
import random

from common import load_gold


def family(text):
    t = text.lower()
    if t.startswith("inspeksjonsrapport"):
        return "inspection"
    if "bekymringsmelding" in t[:40]:
        return "concern"
    return "other"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--gold", required=True)
    ap.add_argument("--n", type=int, default=50)
    ap.add_argument("--seed", type=int, default=20261025)
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    docs = load_gold(a.gold)
    by_len = sorted(docs, key=lambda d: len(d["text_input"]))
    tercile = {d["id"]: min(2, i * 3 // len(docs)) for i, d in enumerate(by_len)}
    strata = {}
    for d in docs:
        strata.setdefault((family(d["text_input"]), tercile[d["id"]]), []).append(d["id"])
    rng = random.Random(a.seed)
    # largest-remainder proportional allocation
    quota = {k: len(v) * a.n / len(docs) for k, v in strata.items()}
    alloc = {k: int(q) for k, q in quota.items()}
    for k in sorted(quota, key=lambda k: quota[k] - alloc[k], reverse=True)[: a.n - sum(alloc.values())]:
        alloc[k] += 1
    ids = []
    for k in sorted(strata):
        ids += rng.sample(sorted(strata[k]), alloc[k])
    json.dump({"gold": a.gold, "seed": a.seed, "n": len(ids), "strata": {f"{k[0]}/len{k[1]}": [len(strata[k]), alloc[k]] for k in sorted(strata)}, "ids": sorted(ids)}, open(a.out, "w"), indent=1)
    print(a.gold, len(ids), {f"{k[0]}/len{k[1]}": alloc[k] for k in sorted(alloc)})


if __name__ == "__main__":
    main()
