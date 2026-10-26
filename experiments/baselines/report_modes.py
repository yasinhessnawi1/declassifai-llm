"""Request modes side by side: ALL vs TIER batches vs SIX-label batches vs PER-ENTITY, overall and entity by entity.

    python report_modes.py gliner LLM_RUN_DIR CPU_RUN_DIR      # the GLiNER models on the 50-document samples
    python report_modes.py llm    LLM_RUN_DIR                  # the LLMs: ALL vs tier batches on the seeded 20 of 50

Grouping: STANDARD's (56 comparable groups). ALL rows are the existing full runs restricted to the same documents.
"""

import json
import os
import random
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "..", "..", "tools"))

import mapping  # noqa: E402
from common import load_gold, read_jsonl  # noqa: E402
from score_predictions import score  # noqa: E402
from to_scored import collapse_gold, collapse_preds  # noqa: E402

COMP = set(mapping.groups_for("standard"))
T2G = mapping.type_to_group("standard")


def gold_for(g, ids):
    return {d["id"]: d for d in collapse_gold(load_gold(g, ids=ids), COMP, "standard")}


def score_native(rows, g, ids, label_engine):
    ids = [i for i in ids if i in {r["id"] for r in rows}]
    rows = [r for r in rows if r["id"] in ids]
    preds, _ = collapse_preds(rows, label_engine, COMP, None)
    return score(gold_for(g, ids), {p["id"]: p for p in preds}), rows


def score_typed(rows, g, ids):
    rows = [r for r in rows if r["id"] in ids]
    preds = {}
    for r in rows:
        o = {}
        for t, spans in r["output"].items():
            if T2G.get(t) in COMP:
                o.setdefault(T2G[t], [])
                o[T2G[t]].extend(x for x in spans if x not in o[T2G[t]])
        preds[r["id"]] = {"id": r["id"], "output": o}
    return score(gold_for(g, [r["id"] for r in rows]), preds), rows


def cells(res):
    a = res["per_tier"]["ALL"]
    t = {k: res["per_tier"][k]["exact"][2] for k in "ABC" if k in res["per_tier"]}
    return f"{a['exact'][2]:.3f} | {a['lenient'][2]:.3f} | {t.get('A', 0):.3f} / {t.get('B', 0):.3f} / {t.get('C', 0):.3f} | {a['exact'][0]:.3f} / {a['exact'][1]:.3f}"


def per_group(results, names, min_support=15):
    out = ["| group | support | " + " | ".join(names) + " |", "|---|---|" + "---|" * len(names)]
    base = results[0]["per_type"]
    for t, m in sorted(base.items(), key=lambda kv: -kv[1]["support"]):
        if m["support"] < min_support:
            continue
        out.append(f"| {t} | {m['support']} | " + " | ".join(f"{r['per_type'][t]['exact'][2]:.2f}" if t in r["per_type"] else "-" for r in results) + " |")
    return out


def gliner(llm_dir, cpu_dir):
    out = []
    P = lambda s="": out.append(s)
    models = (("product_ft", "product's fine-tuned GLiNER [in-sample upper bound]", "standard", os.path.join(cpu_dir, "standard_R0_{gold}.jsonl")),
              ("urchade", "urchade/gliner_multi_pii-v1, plain labels", "plain", os.path.join(cpu_dir, "urchade_R0plain_{gold}.jsonl")),
              ("gliner2", "fastino/gliner2.5-multi-v1, plain labels", "plain", os.path.join(cpu_dir, "gliner2_R0_{gold}.jsonl")))
    for mkey, name, eng, allpath in models:
        P(f"### {name}")
        P()
        for sub, label in ((None, "all 50 documents per set (ALL, TIER, SIX)"), (10, "first 10 documents per set (all four modes incl. PER-ENTITY)")):
            P(f"#### {label}")
            P()
            P("| gold | mode | calls per document (3 chunks) | s/doc | exact F1 | lenient F1 | tier A / B / C exact | exact P / R |")
            P("|---|---|---|---|---|---|---|---|")
            per = {}
            for g in ("gold_v2", "gold2_v2"):
                ids = json.load(open(os.path.join(llm_dir, f"sample_{g}.json")))["ids"]
                ids = ids[:sub] if sub else ids
                per[g] = {}
                for mode in ("all", "tier", "six", "entity"):
                    if mode == "entity" and not sub:
                        continue
                    f = allpath.format(gold=g) if mode == "all" else os.path.join(llm_dir, "modes", f"{mkey}_{mode}_{g}.jsonl")
                    if not os.path.exists(f):
                        continue
                    res, rows = score_native(read_jsonl(f), g, ids, eng)
                    per[g][mode] = res
                    calls = f"{sum(r.get('calls', 3) for r in rows) / len(rows):.0f}" if mode != "all" else "3"
                    P(f"| {g} | {mode.upper()} | {calls} | {sum(r['seconds'] for r in rows) / len(rows):.1f} | {cells(res)} |")
            P()
            for g in ("gold_v2", "gold2_v2"):
                modes = [m for m in ("all", "tier", "six", "entity") if m in per[g]]
                if len(modes) > 1:
                    P(f"Per entity group, exact F1, {g} (support >= 15; {'first 10' if sub else '50'} documents):")
                    P()
                    out.extend(per_group([per[g][m] for m in modes], [m.upper() for m in modes], 15 if not sub else 8))
                    P()
    return out


def llm(llm_dir):
    out = []
    P = lambda s="": out.append(s)
    for m, name in (("2b", "Qwen3.5-2B base"), ("9b", "Qwen3.5-9B base"), ("e0", "E0 (9B QLoRA)")):
        P(f"### {name}: ALL vs TIER batches (3 calls per document), seeded 20 of the 50 per set")
        P()
        P("| gold | mode | calls | s/doc | mean completion tokens (all calls) | exact F1 | lenient F1 | tier A / B / C exact | exact P / R |")
        P("|---|---|---|---|---|---|---|---|---|")
        per = {}
        for g in ("gold_v2", "gold2_v2"):
            f_t = os.path.join(llm_dir, f"tiers_{m}_{g}.jsonl")
            f_a = os.path.join(llm_dir, f"raw_{m}_{g}.jsonl")
            if not (os.path.exists(f_t) and os.path.exists(f_a)):
                continue
            tiers = read_jsonl(f_t)
            ids = {r["id"] for r in tiers}
            allr = [r for r in read_jsonl(f_a) if r["id"] in ids]
            per[g] = {}
            for mode, rows in (("ALL", allr), ("TIERS", tiers)):
                res, rows = score_typed(rows, g, ids)
                per[g][mode] = res
                P(f"| {g} | {mode} | {sum(r.get('calls', 1) for r in rows) / len(rows):.0f} | {sum(r['seconds'] for r in rows) / len(rows):.0f} | {sum(r['completion_tokens'] for r in rows) / len(rows):.0f} | {cells(res)} |")
        P()
        for g, d in per.items():
            P(f"Per entity group, exact F1, {g}:")
            P()
            out.extend(per_group([d["ALL"], d["TIERS"]], ["ALL", "TIERS"], 8))
            P()
    return out


if __name__ == "__main__":
    print("\n".join(gliner(sys.argv[2], sys.argv[3]) if sys.argv[1] == "gliner" else llm(sys.argv[2])))
