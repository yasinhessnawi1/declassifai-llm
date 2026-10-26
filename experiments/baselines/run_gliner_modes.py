"""Request modes for the GLiNER models on the 50-document samples (CPU, 6 threads, threshold 0.40, <=1000-char chunks).

Modes: all (every label in one call), entity (one label per call), tier (the labels of tier A, B, C: three calls per chunk),
six (within a tier, batches of about 6 labels in taxonomy order).

    python run_gliner_modes.py --model {product_ft,urchade,gliner2} --labels {product,plain} --modes all tier six entity \
        --sample sample_gold_v2.json sample_gold2_v2.json --out "modes_{model}_{mode}_{gold}.jsonl"

`gliner2` must run in its own virtualenv (the `gliner2` package); the others in the service venv.
"""

import argparse
import json
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
for v in ("OMP_NUM_THREADS", "MKL_NUM_THREADS", "OPENBLAS_NUM_THREADS"):
    os.environ.setdefault(v, "6")
sys.path.insert(0, os.path.expanduser("~/safemedia"))
import torch  # noqa: E402

torch.set_num_threads(6)
import mapping  # noqa: E402
from common import load_gold, write_native  # noqa: E402
from run_baseline_chunks import whitespace_chunks  # noqa: E402

REPO = mapping.REPO


def label_sets(labels):
    """[(label, tier)] in taxonomy order, for the product's labels or the plain-English ones."""
    tax = json.load(open(os.path.join(REPO, "data/synthetic/taxonomy.json"), encoding="utf-8"))["types"]
    tier = {t["name"]: t["tier"] for t in tax}
    order = {t["name"]: i for i, t in enumerate(tax)}
    groups = mapping.engine_groups("standard" if labels == "product" else "plain")
    out = []
    for name, g in groups.items():
        for lab in g["labels"]:
            out.append((order[g["types"][0]], lab, tier[g["types"][0]]))
    if labels == "product":
        from detection_service.configs.standard_config import STANDARD_AVAILABLE_ENTITIES

        known = {l for _, l, _ in out}
        out += [(999, l, "C") for l in STANDARD_AVAILABLE_ENTITIES if l not in known]  # CONTEXT_SENSITIVE_S etc.: judgement tier
    out.sort()
    return [(l, t) for _, l, t in out]


def batches(mode, ls):
    labs = [l for l, _ in ls]
    if mode == "all":
        return [labs]
    if mode == "entity":
        return [[l] for l in labs]
    tiers = {}
    for l, t in ls:
        tiers.setdefault(t, []).append(l)
    if mode == "tier":
        return [tiers[t] for t in sorted(tiers)]
    return [tiers[t][i:i + 6] for t in sorted(tiers) for i in range(0, len(tiers[t]), 6)]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", choices=["product_ft", "urchade", "gliner2"], required=True)
    ap.add_argument("--labels", choices=["product", "plain"], required=True)
    ap.add_argument("--modes", nargs="+", default=["all", "tier", "six", "entity"])
    ap.add_argument("--sample", nargs="+", required=True)
    ap.add_argument("--limit", type=int)
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    if a.model == "gliner2":
        from gliner2 import AutoExtractor

        m = AutoExtractor.from_pretrained("fastino/gliner2.5-multi-v1", map_location="cpu")

        def predict(text, labs):
            res = m.extract_entities(text, labs, threshold=0.40, include_confidence=True, include_spans=True)
            return [{"label": l, "text": it["text"], "start": it["start"], "end": it["end"], "score": it.get("confidence")}
                    for l, items in res["entities"].items() for it in items]
    else:
        from gliner import GLiNER

        m = GLiNER.from_pretrained("yasin9999/gliner_finetuned_v1" if a.model == "product_ft" else "urchade/gliner_multi_pii-v1")
        m.eval()

        def predict(text, labs):
            return [{"label": p["label"], "text": p["text"], "start": p["start"], "end": p["end"], "score": p["score"]}
                    for p in m.predict_entities(text, labs, threshold=0.40)]

    ls = label_sets(a.labels)
    for sp in a.sample:
        s = json.load(open(sp))
        ids = s["ids"][: a.limit] if a.limit else s["ids"]
        docs = load_gold(s["gold"], ids=ids)
        for mode in a.modes:
            bs = batches(mode, ls)
            rows = []
            for d in docs:
                t0 = time.perf_counter()
                ents, calls = [], 0
                for cs, ce in whitespace_chunks(d["text_input"]):
                    chunk = d["text_input"][cs:ce]
                    for b in bs:
                        calls += 1
                        for e in predict(chunk, b):
                            e["start"] += cs
                            e["end"] += cs
                            ents.append(e)
                rows.append({"id": d["id"], "entities": ents, "seconds": time.perf_counter() - t0, "calls": calls})
            write_native(a.out.format(model=a.model, mode=mode, gold=s["gold"]), rows)
            print(a.model, mode, s["gold"], len(rows), "docs", f"{sum(r['seconds'] for r in rows) / len(rows):.1f} s/doc", f"{sum(r['calls'] for r in rows) / len(rows):.0f} calls/doc", flush=True)


if __name__ == "__main__":
    main()
