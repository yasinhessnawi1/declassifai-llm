"""Raw GLiNER baselines next to the product's fine-tuned one and the taggers, one grouping (STANDARD's, 56 groups).

    python report_o15.py RUN_DIR > o15.md
"""

import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "..", "..", "tools"))

import mapping  # noqa: E402
from common import load_gold, read_jsonl  # noqa: E402
from score_predictions import score  # noqa: E402
from to_scored import collapse_gold, collapse_preds  # noqa: E402
from report import fmt, THRESHOLDS  # noqa: E402

GROUP_ENGINE = "standard"
COMP = set(mapping.groups_for(GROUP_ENGINE))


def native(rows, g, label_engine, thr):
    docs = load_gold(g, ids=[r["id"] for r in rows])
    gold = {d["id"]: d for d in collapse_gold(docs, COMP, GROUP_ENGINE)}
    # labels of engine "plain" map onto the same group names as STANDARD's
    preds, dropped = collapse_preds(rows, label_engine, COMP, thr)
    return score(gold, {p["id"]: p for p in preds}), dropped


def typed(rows, g):
    t2g = mapping.type_to_group(GROUP_ENGINE)
    docs = load_gold(g, ids=[r["id"] for r in rows])
    gold = {d["id"]: d for d in collapse_gold(docs, COMP, GROUP_ENGINE)}
    preds = {}
    for r in rows:
        o = {}
        for t, spans in r["output"].items():
            if t2g[t] in COMP:
                o.setdefault(t2g[t], [])
                o[t2g[t]].extend(s for s in spans if s not in o[t2g[t]])
        preds[r["id"]] = {"id": r["id"], "output": o}
    return score(gold, preds)


def main(d):
    out = []
    P = lambda s="": out.append(s)
    for g in ("gold_v2", "gold2_v2"):
        P(f"### {g} - 56 groups of the STANDARD grouping, exact span F1")
        P()
        P("| model | label set | threshold | exact F1 | lenient F1 | tier A / B / C exact | exact P / R | s/doc |")
        P("|---|---|---|---|---|---|---|---|")

        def sec(rows):
            return f"{sum(r['seconds'] for r in rows) / len(rows):.2f}"

        def put(name, labels, rows, engine, thrs, secs=True):
            for thr in thrs:
                res, _ = native(rows, g, engine, thr)
                P(f"| {name} | {labels} | {thr if thr else 'as called (0.40)'} | {fmt(res)} | {sec(rows) if secs else ''} |")

        p = lambda n: os.path.join(d, f"{n}_{g}.jsonl")
        for f, name, labels, eng, thrs in (
            ("urchade_R0prod", "urchade/gliner_multi_pii-v1 R0", "product's 66", "standard", (None, 0.5, 0.8)),
            ("urchade_R0plain", "urchade/gliner_multi_pii-v1 R0", "plain English", "plain", (None, 0.5, 0.8)),
            ("urchade_H0", "urchade/gliner_multi_pii-v1 H (route)", "product's 66", "standard", (0.8, 0.5, 0.4)),
            ("gliner2_R0", "fastino/gliner2.5-multi-v1 R0 (no harness slot)", "plain English", "plain", (None, 0.5, 0.8)),
            ("standard_R0", "product's fine-tuned GLiNER R0 [in-sample upper bound]", "product's 66", "standard", (None, 0.8)),
            ("standard_H0", "product's fine-tuned GLiNER H [in-sample upper bound]", "product's 66", "standard", (0.8, 0.5, 0.4)),
        ):
            if os.path.exists(p(f)):
                put(name, labels, read_jsonl(p(f)), eng, thrs)
        for t, name in (("small", "T1 NorBERT3-small"), ("xs", "T2 NorBERT3-xs")):
            f = os.path.join(d, f"tagger_{t}_{g}_pred.jsonl")
            if os.path.exists(f):
                rows = read_jsonl(f)
                P(f"| {name} (held-out clean) | the 59 types | - | {fmt(typed(rows, g))} | {sec(rows)} |")
        P()
        # per-group for the two out-of-sample raw GLiNERs vs T1 (support >= 20)
        P(f"#### {g} per group, exact F1 (support >= 20): urchade R0 plain / urchade H@0.8 / GLiNER2.5 R0 plain / T1")
        P()
        P("| group | support | urchade R0 plain | urchade H 0.8 | GLiNER2.5 R0 plain | T1 |")
        P("|---|---|---|---|---|---|")
        res = {}
        if os.path.exists(p("urchade_R0plain")):
            res["a"] = native(read_jsonl(p("urchade_R0plain")), g, "plain", None)[0]
        if os.path.exists(p("urchade_H0")):
            res["b"] = native(read_jsonl(p("urchade_H0")), g, "standard", 0.8)[0]
        if os.path.exists(p("gliner2_R0")):
            res["c"] = native(read_jsonl(p("gliner2_R0")), g, "plain", None)[0]
        ft = os.path.join(d, f"tagger_small_{g}_pred.jsonl")
        if os.path.exists(ft):
            res["d"] = typed(read_jsonl(ft), g)
        base = next(iter(res.values()))
        for t, m in sorted(base["per_type"].items(), key=lambda kv: -kv[1]["support"]):
            if m["support"] < 20:
                continue
            cells = [f"{res[k]['per_type'][t]['exact'][2]:.2f}" if k in res and t in res[k]["per_type"] else "-" for k in "abcd"]
            P(f"| {t} | {m['support']} | " + " | ".join(cells) + " |")
        P()
    return "\n".join(out)


if __name__ == "__main__":
    print(main(sys.argv[1]))
