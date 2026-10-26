"""Raw GLiNER2.5 (fastino/gliner2.5-multi-v1): `extract_entities` with plain-English labels, one per mapped group,
on the same <=1000-character whitespace chunks as the GLiNER raw runs, threshold 0.40, CPU, 6 threads.
It has no slot in the service (the service loads `gliner`, not `gliner2`). Runs in its own virtualenv.

    python run_gliner2_raw.py --gold gold_v2 gold2_v2 --out "gliner2_R0_{gold}.jsonl"
"""

import argparse
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
for v in ("OMP_NUM_THREADS", "MKL_NUM_THREADS", "OPENBLAS_NUM_THREADS"):
    os.environ.setdefault(v, "6")

import torch  # noqa: E402

torch.set_num_threads(6)
from common import load_gold, write_native  # noqa: E402
from run_baseline_chunks import whitespace_chunks  # noqa: E402

PLAIN = None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--gold", nargs="+", default=["gold_v2"])
    ap.add_argument("--limit", type=int)
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    import mapping
    from gliner2 import AutoExtractor

    labels = sorted(set(mapping.PLAIN.values()))
    model = AutoExtractor.from_pretrained("fastino/gliner2.5-multi-v1", map_location="cpu")
    for g in a.gold:
        rows = []
        for d in load_gold(g, a.limit):
            t0 = time.perf_counter()
            ents = []
            for s, e in whitespace_chunks(d["text_input"]):
                res = model.extract_entities(d["text_input"][s:e], labels, threshold=0.40, include_confidence=True, include_spans=True)
                for lab, items in res["entities"].items():
                    for it in items:
                        ents.append({"label": lab, "text": it["text"], "start": s + it["start"], "end": s + it["end"], "score": it.get("confidence")})
            rows.append({"id": d["id"], "entities": ents, "seconds": time.perf_counter() - t0})
        write_native(a.out.format(gold=g), rows)
        print(g, len(rows), "docs", sum(len(r["entities"]) for r in rows), "entities", f"{sum(r['seconds'] for r in rows) / len(rows):.2f} s/doc", flush=True)


if __name__ == "__main__":
    main()
