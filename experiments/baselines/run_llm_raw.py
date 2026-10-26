"""Raw LLM rows: the model called directly with the 59-type prompt of the repository's own evaluation
(build_inference_messages with configs/config_v2.yaml), thinking off, greedy, 4-bit NF4.

    python run_llm_raw.py --model {2b,9b,e0} --sample sample_gold2_v2.json --out preds.jsonl
"""

import argparse
import json
import time

from llm_models import REPO, generate, load, torch
from common import load_gold

import os


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", choices=["2b", "9b", "e0"], required=True)
    ap.add_argument("--sample", nargs="+", required=True, help="sample json files (one per gold set)")
    ap.add_argument("--out", required=True, help="path with {gold}")
    ap.add_argument("--max-new-tokens", type=int, default=2048)
    ap.add_argument("--mode", choices=["all", "tiers", "entity"], default="all", help="all types in one prompt; one prompt per tier (3 calls); one prompt per type (59 calls)")
    ap.add_argument("--subset", type=int, help="seeded random subset of each sample's ids")
    ap.add_argument("--limit", type=int)
    a = ap.parse_args()

    from src.config_loader import load_config
    from src.evaluator import _parse_output
    from src.prompt_builder import build_inference_messages

    cfg = load_config(os.path.join(REPO, "configs", "config_v2.yaml"))
    import json as _j

    TIER = {t["name"]: t["tier"] for t in _j.load(open(os.path.join(REPO, "data/synthetic/taxonomy.json"), encoding="utf-8"))["types"]}
    model, tok = load(a.model)
    for sp in a.sample:
        s = json.load(open(sp))
        ids = s["ids"]
        if a.subset:
            import random

            ids = sorted(random.Random(20261025).sample(ids, a.subset))
        if a.limit:
            ids = ids[: a.limit]
        docs = load_gold(s["gold"], ids=ids)
        path = a.out.format(gold=s["gold"])
        rows = [json.loads(l) for l in open(path, encoding="utf-8") if l.strip()] if os.path.exists(path) else []  # resume
        done = {x["id"] for x in rows}
        for d in docs:
            if d["id"] in done:
                continue
            t0 = time.perf_counter()
            if a.mode == "all":
                scopes = [None]
            elif a.mode == "tiers":
                scopes = [[t for t in cfg.entity_types if TIER[t] == k] for k in "ABC"]
            else:
                scopes = [[t] for t in cfg.entity_types]
            out, ntok, cap, text, per_call = {}, 0, False, "", []
            for scope in scopes:
                msgs = build_inference_messages(d["text_input"], cfg, scope)
                tx, nt, cp = generate(model, tok, msgs, a.max_new_tokens)
                part = _parse_output(tx, cfg, scope)
                for k, v in part.items():
                    if v:
                        out.setdefault(k, [])
                        out[k].extend(x for x in v if x not in out[k])
                ntok += nt
                cap = cap or cp
                text = text or tx
                per_call.append(nt)
            parsed = any(out.values())
            rows.append({"id": d["id"], "output": {k: v for k, v in out.items() if v}, "seconds": time.perf_counter() - t0,
                         "completion_tokens": ntok, "cap_hit": cap, "any_entity": parsed, "think_in_output": "<think>" in text, "head": text[:200], "calls": len(scopes), "tokens_per_call": per_call, "mode": a.mode})
            with open(path + ".tmp", "w", encoding="utf-8") as f:
                for x in rows:
                    f.write(json.dumps(x, ensure_ascii=False) + "\n")
            os.replace(path + ".tmp", path)
            print(a.model, s["gold"], d["id"], f"{rows[-1]['seconds']:.0f}s", ntok, "cap" if cap else "", sum(len(v) for v in out.values()), flush=True)
    print("peak GPU GB", torch.cuda.max_memory_allocated() / 1e9)


if __name__ == "__main__":
    main()
