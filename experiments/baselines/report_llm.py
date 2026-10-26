"""Tables for the LLM rows on the 50-document samples (string-level scorer, ADVANCED grouping = unmerged).

    python report_llm.py LLM_RUN_DIR FAST_STANDARD_RUN_DIR > tables.md

LLM_RUN_DIR: sample_{gold}.json, raw_{2b,9b,e0}_{gold}.jsonl (scorer format + run metadata),
H_{2b,9b,e0}_{gold}.jsonl (native: entities with the route's labels, requests with tokens / finish reasons).
Taggers (full-set predictions in FAST_STANDARD_RUN_DIR) are scored on the same 50 ids.
"""

import collections
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "..", "..", "tools"))

import mapping  # noqa: E402
from common import load_gold, read_jsonl  # noqa: E402
from score_predictions import score  # noqa: E402

ENGINE = "advanced"
GROUPS = mapping.engine_groups(ENGINE)
COMP = set(mapping.groups_for(ENGINE))
T2G = mapping.type_to_group(ENGINE)
L2G = mapping.label_to_group(ENGINE)


def label_group(label):
    if label in L2G:
        return L2G[label]
    if label + "_A" in L2G:
        return L2G[label + "_A"]
    return None


def gold_grouped(gold_name, ids):
    out = {}
    for d in load_gold(gold_name, ids=ids):
        g = collections.defaultdict(list)
        for t, spans in d["output"].items():
            if T2G[t] in COMP:
                g[T2G[t]].extend(s for s in spans if s not in g[T2G[t]])
        out[d["id"]] = {"id": d["id"], "output": dict(g)}
    return out


def preds_from_types(rows):
    out = {}
    for r in rows:
        g = collections.defaultdict(list)
        for t, spans in r["output"].items():
            if T2G.get(t) in COMP:
                g[T2G[t]].extend(s for s in spans if s not in g[T2G[t]])
        out[r["id"]] = {"id": r["id"], "output": dict(g)}
    return out


def preds_from_native(rows, thr, dropped):
    out = {}
    for r in rows:
        g = collections.defaultdict(list)
        for e in r["entities"]:
            if thr and e.get("score") is not None and e["score"] < thr:
                continue
            grp = label_group(e["label"])
            if grp is None or grp not in COMP:
                dropped[e["label"]] += 1
                continue
            if e["text"] not in g[grp]:
                g[grp].append(e["text"])
        out[r["id"]] = {"id": r["id"], "output": dict(g)}
    return out


def line(res):
    a = res["per_tier"]["ALL"]
    t = {k: res["per_tier"][k]["exact"][2] for k in "ABC" if k in res["per_tier"]}
    return f"{a['exact'][2]:.3f} | {a['lenient'][2]:.3f} | {t.get('A', 0):.3f} / {t.get('B', 0):.3f} / {t.get('C', 0):.3f} | {a['exact'][0]:.3f} / {a['exact'][1]:.3f}"


def stats(rows, kind):
    n = len(rows)
    if kind == "raw":
        toks = [r["completion_tokens"] for r in rows]
        caps = sum(r["cap_hit"] for r in rows)
        empty = sum(not r["any_entity"] for r in rows)
        return f"{sum(r['seconds'] for r in rows) / n:.0f} | {sum(toks) / n:.0f} | {caps} | {empty}"
    reqs = [q for r in rows for q in r["requests"]]
    toks = [q["completion_tokens"] for q in reqs] or [0]
    caps = sum(q.get("finish_reason") == "length" for q in reqs)
    bad = sum(1 for r in rows if r.get("incomplete") or r["http"] != 200)
    return f"{sum(r['seconds'] for r in rows) / n:.0f} | {sum(toks) / len(toks):.0f} | {caps} | {bad}"


def main(d, d_cpu):
    out = []
    P = lambda s="": out.append(s)
    for g in ("gold_v2", "gold2_v2"):
        sp = os.path.join(d, f"sample_{g}.json")
        if not os.path.exists(sp):
            continue
        ids = json.load(open(sp))["ids"]
        gold = gold_grouped(g, ids)
        P(f"### {g}: {len(ids)} stratified documents, ADVANCED grouping ({len(COMP)} comparable groups)")
        P()
        P("| row | exact F1 | lenient F1 | tier A / B / C exact | exact P / R | s/doc | mean completion tokens | cap hits | docs with no entity / incomplete |")
        P("|---|---|---|---|---|---|---|---|---|")
        for m, name in (("2b", "Qwen3.5-2B base"), ("9b", "Qwen3.5-9B base"), ("e0", "E0 (9B QLoRA)")):
            p = os.path.join(d, f"raw_{m}_{g}.jsonl")
            if os.path.exists(p):
                rows = [r for r in read_jsonl(p) if r["id"] in gold]
                P(f"| {name}, raw (59-type prompt, thinking off) | {line(score({i: gold[i] for i in {r['id'] for r in rows}}, preds_from_types(rows)))} | {stats(rows, 'raw')} |")
            p = os.path.join(d, f"H_{m}_{g}.jsonl")
            if os.path.exists(p):
                rows = [r for r in read_jsonl(p) if r["id"] in gold]
                sub = {i: gold[i] for i in {r["id"] for r in rows}}
                for thr in (0.8, None):
                    dropped = collections.Counter()
                    res = score(sub, preds_from_native(rows, thr, dropped))
                    P(f"| {name}, harness (H){' threshold 0.8' if thr else ' threshold 0'} | {line(res)} | {stats(rows, 'h')} |")
                    if thr is None and dropped:
                        P(f"|  | labels not in the grouping, left out: {dict(dropped)} | | | | | | | |")
        for t, name in (("small", "T1 NorBERT3-small"), ("xs", "T2 NorBERT3-xs")):
            p = os.path.join(d_cpu, f"tagger_{t}_{g}_pred.jsonl")
            if os.path.exists(p):
                rows = [r for r in read_jsonl(p) if r["id"] in gold]
                P(f"| {name} (same documents) | {line(score(gold, preds_from_types(rows)))} | {sum(r['seconds'] for r in rows) / len(rows):.2f} | | | |")
        P()
    return "\n".join(out)


if __name__ == "__main__":
    print(main(sys.argv[1], sys.argv[2]))
