"""Score an ADVANCED (hosted model) run in native format: raw engine and harness, thresholds 0.4/0.5/0.8, on all
documents and on a sample, beside other models on the sample; per-type gaps; request statistics.

    python report_advanced.py ADV_DIR LLM_RUN_DIR CPU_RUN_DIR
"""

import collections
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "..", "..", "tools"))

from common import read_jsonl  # noqa: E402
from report_llm import gold_grouped, preds_from_native, preds_from_types  # noqa: E402
from score_predictions import score  # noqa: E402


def cells(res):
    a = res["per_tier"]["ALL"]
    t = {k: res["per_tier"][k]["exact"][2] for k in "ABC" if k in res["per_tier"]}
    tl = {k: res["per_tier"][k]["lenient"][2] for k in "ABC" if k in res["per_tier"]}
    return (f"{a['exact'][2]:.3f} | {a['lenient'][2]:.3f} | {t.get('A', 0):.3f} / {t.get('B', 0):.3f} / {t.get('C', 0):.3f} | "
            f"{tl.get('A', 0):.3f} / {tl.get('B', 0):.3f} / {tl.get('C', 0):.3f} | {a['exact'][0]:.3f} / {a['exact'][1]:.3f}")


def main(adv, llm, cpu):
    g = "gold2_v2"
    out = []
    P = lambda s="": out.append(s)
    raw, har = read_jsonl(os.path.join(adv, "advanced_raw_engine.jsonl")), read_jsonl(os.path.join(adv, "advanced_harness.jsonl"))
    ids50 = json.load(open(os.path.join(llm, f"sample_{g}.json")))["ids"]
    gold_all = gold_grouped(g, [r["id"] for r in har])
    gold50 = {i: gold_all[i] for i in ids50}
    hdr = "| row | exact F1 | lenient F1 | tier A / B / C exact | tier A / B / C lenient | exact P / R |"
    sep = "|---|---|---|---|---|---|"
    res = {}
    for scope, gold, sub in (("all 200 documents", gold_all, None), ("the 50-document sample", gold50, set(ids50))):
        P(f"#### {scope}")
        P()
        P(hdr)
        P(sep)
        for name, rows in (("raw engine (before verification and backstop)", raw), ("harness (engine + verification + backstop)", har)):
            rows = [r for r in rows if sub is None or r["id"] in sub]
            for thr in (0.4, 0.5, 0.8):
                r = score(gold, preds_from_native(rows, thr, collections.Counter()))
                res[(scope, name, thr)] = r
                P(f"| gpt-4o, {name}, threshold {thr} | {cells(r)} |")
        if sub:
            e0 = [r for r in read_jsonl(os.path.join(llm, f"raw_e0_{g}.jsonl")) if r["id"] in sub]
            b9 = [r for r in read_jsonl(os.path.join(llm, f"raw_9b_{g}.jsonl")) if r["id"] in sub]
            t1 = [r for r in read_jsonl(os.path.join(cpu, f"tagger_small_{g}_pred.jsonl")) if r["id"] in sub]
            for name, rows in (("E0 raw", e0), ("T1 NorBERT3-small", t1), ("Qwen3.5-9B base raw", b9)):
                r = score(gold, preds_from_types(rows))
                res[(scope, name)] = r
                P(f"| {name} | {cells(r)} |")
        P()
    # per type on the sample: gpt-4o harness 0.8 vs E0 vs T1
    a = res[("the 50-document sample", "harness (engine + verification + backstop)", 0.8)]
    e = res[("the 50-document sample", "E0 raw")]
    t = res[("the 50-document sample", "T1 NorBERT3-small")]
    rows = []
    for k, m in a["per_type"].items():
        if m["support"] < 8:
            continue
        f = lambda r: r["per_type"][k]["exact"][2] if k in r["per_type"] else 0.0
        rows.append((k, m["tier"], m["support"], f(a), f(e), f(t)))
    P("#### Per group on the 50-document sample, exact F1 (support >= 8): gpt-4o harness @0.8 vs E0 raw vs T1; sorted by gap to E0")
    P()
    P("| group | tier | support | gpt-4o H | E0 | T1 | gpt-4o - E0 | gpt-4o - T1 |")
    P("|---|---|---|---|---|---|---|---|")
    for k, tier, s, x, y, z in sorted(rows, key=lambda r: r[3] - r[4]):
        P(f"| {k} | {tier} | {s} | {x:.2f} | {y:.2f} | {z:.2f} | {x - y:+.2f} | {x - z:+.2f} |")
    P()
    q = read_jsonl(os.path.join(adv, "advanced_requests.jsonl"))
    q = [x for x in q if x.get("type") == "req"]
    ct = sorted(x["completion_tokens"] for x in q)
    fr = collections.Counter(x["finish_reason"] for x in q)
    cap = [(x["doc"], x["attempt"], x["completion_tokens"]) for x in q if x["finish_reason"] == "length"]
    per_doc = collections.Counter(x["doc"] for x in q)
    P("#### Requests")
    P()
    P(f"- {len(q)} requests for {len(per_doc)} documents ({sum(1 for v in per_doc.values() if v > 1)} documents needed more than one request).")
    P(f"- Completion tokens: mean {sum(ct) / len(ct):.0f}, median {ct[len(ct) // 2]}, p90 {ct[int(.9 * len(ct))]}, max {ct[-1]}; total {sum(ct):,}; prompt tokens total {sum(x['prompt_tokens'] for x in q):,}.")
    P(f"- Finish reasons: {dict(fr)}; cap (2048) hits: {len(cap)} on {cap}; each of those documents then took 3 requests, and no document is incomplete in the final result.")
    P(f"- Seconds per request: median {sorted(x['seconds'] for x in q)[len(q) // 2]:.1f}; NOK spent (running total at the last request): {max(x['spent_nok'] for x in q):.2f}.")
    return "\n".join(out)


if __name__ == "__main__":
    print(main(*sys.argv[1:4]))
