"""Tables for one baseline run directory: every stage, every threshold, both gold sets (string-level scorer).

    python report.py RUN_DIR > tables.md

Files in RUN_DIR (native format): {engine}_R0_{gold}, {engine}_{R1,V,B}_{gold}, {engine}_H0_{gold}.jsonl (H run at
threshold 0; the threshold is applied here by rule score >= t), tagger_{small,xs}_{gold}_pred.jsonl.
"""

from __future__ import annotations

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
from to_scored import collapse_gold, collapse_preds  # noqa: E402
import coverage  # noqa: E402

THRESHOLDS = (0.8, 0.5, 0.4)
OUT_OF_TAXONOMY = {"CONTEXT_SENSITIVE", "IDENTIFIABLE_IMAGE", "MISC", "EVENT", "PRODUCT", "CONTEXT_SENSITIVE_F", "IDENTIFIABLE_IMAGE_F", "MISC_F", "CONTEXT_SENSITIVE_S", "IDENTIFIABLE_IMAGE_S"}
ZERO_GOLD = {"URL", "IP_ADDRESS", "CRYPTO"}


def run(rows, gold_name, engine, comparable, threshold):
    docs = load_gold(gold_name, ids=[r["id"] for r in rows])
    gold = {d["id"]: d for d in collapse_gold(docs, comparable, engine)}
    preds, dropped = collapse_preds(rows, engine, comparable, threshold)
    return score(gold, {p["id"]: p for p in preds}), dropped


def f1s(res):
    a = res["per_tier"]["ALL"]
    t = {k: res["per_tier"][k]["exact"][2] for k in "ABC" if k in res["per_tier"]}
    return a["exact"][2], a["lenient"][2], t, a["exact"][0], a["exact"][1]


def fmt(res):
    e, l, t, p, r = f1s(res)
    return f"{e:.3f} | {l:.3f} | {t.get('A', 0):.3f} / {t.get('B', 0):.3f} / {t.get('C', 0):.3f} | {p:.3f} / {r:.3f}"


def any_type(rows, gold_name, threshold):
    """Cross-check figure: type ignored, every gold span pooled per document, every predicted span of every
    label pooled, relaxed (containment either way) match, each span used once. Returns (recall, precision)."""
    from score_predictions import _match
    docs = {d["id"]: d for d in load_gold(gold_name)}
    tp = ng = npred = 0
    for r in rows:
        gold = list(dict.fromkeys(s for v in docs[r["id"]]["output"].values() for s in v))
        pred = list(dict.fromkeys(e["text"] for e in r["entities"] if threshold is None or e.get("score") is None or e["score"] >= threshold))
        tp += _match(gold, pred, True); ng += len(gold); npred += len(pred)
    return tp / ng, tp / npred


def main(d):
    out = []
    P = lambda s="": out.append(s)
    summary = {}
    for engine, r0engine in (("fast", "spacy"), ("standard", "standard")):
        for g in ("gold_v2", "gold2_v2"):
            if not os.path.exists(os.path.join(d, f"{engine}_H0_{g}.jsonl")):
                continue

            def load(name):
                return read_jsonl(os.path.join(d, f"{engine}_{name}_{g}.jsonl"))
            r0, r1, v, b, h0 = load("R0"), load("R1"), load("V"), load("B"), load("H0")
            comp_engine = set(mapping.groups_for(engine))
            comp_r0 = set(mapping.groups_for(r0engine))
            for label, comp in (("groups of the model alone (R0), for the R0 vs H effect", comp_r0), ("all groups the engine has labels for", comp_engine)):
                if label.startswith("all") and comp == comp_r0:
                    continue
                tag = " [in-sample upper bound]" if engine == "standard" else ""
                P(f"### {engine.upper()}{tag} on {g} - {label} ({len(comp)} groups; {coverage.header(r0engine if comp == comp_r0 and r0engine != engine else engine, comp, g)})")
                P()
                P("| step | threshold | exact F1 | lenient F1 | tier A / B / C exact | exact P / R |")
                P("|---|---|---|---|---|---|")
                if r0engine == engine or comp == comp_r0:
                    res, _ = run(r0, g, r0engine, comp, None)
                    P(f"| R0 model alone | as called | {fmt(res)} |")
                for thr in THRESHOLDS:
                    if engine == "standard":
                        res, _ = run(r0, g, r0engine, comp, thr)
                        P(f"| R0 model alone | {thr} | {fmt(res)} |")
                for name, rows in (("R1 engine class", r1), ("V after verification", v), ("B after pattern backstop", b), ("H route (= B + threshold)", h0)):
                    for thr in THRESHOLDS:
                        res, dropped = run(rows, g, engine, comp, thr)
                        P(f"| {name} | {thr} | {fmt(res)} |")
                P()
            # per-group table at the headline threshold, restricted to the R0 groups
            comp = comp_r0 & comp_engine if r0engine != engine else comp_engine
            res0, _ = run(r0, g, r0engine, comp, None)
            resh, _ = run(h0, g, engine, comp, 0.8)
            P(f"### {engine.upper()}{tag} on {g} - per group, R0 vs H at 0.8 (exact; TP not shown; support = gold spans)")
            P()
            P("| group | support | R0 P/R/F1 | H P/R/F1 | dF1 |")
            P("|---|---|---|---|---|")
            rows_ = []
            for t in resh["per_type"]:
                a, c = res0["per_type"].get(t), resh["per_type"][t]
                if not c["support"] and not c["predicted"] and not (a and a["predicted"]):
                    continue
                af = a["exact"] if a else (0, 0, 0)
                rows_.append((c["exact"][2] - af[2], t, c, af, a["predicted"] if a else 0))
            for dlt, t, c, af, _ in sorted(rows_, key=lambda x: -x[0]):
                P(f"| {t} | {c['support']} | {af[0]:.2f}/{af[1]:.2f}/{af[2]:.2f} | {c['exact'][0]:.2f}/{c['exact'][1]:.2f}/{c['exact'][2]:.2f} | {dlt:+.3f} |")
            P()
            # out-of-taxonomy and zero-gold lines (at 0.8 for H, raw for R0)
            cnt0, cnth = collections.Counter(), collections.Counter()
            for rows, cnt, thr in ((r0, cnt0, None), (h0, cnth, 0.8)):
                for r in rows:
                    for e in r["entities"]:
                        if thr is not None and e.get("score") is not None and e["score"] < thr:
                            continue
                        if e["label"] in OUT_OF_TAXONOMY:
                            cnt[e["label"]] += 1
            l2g = mapping.label_to_group(engine)
            zero = collections.Counter()
            for r in h0:
                for e in r["entities"]:
                    if e["score"] is None or e["score"] >= 0.8:
                        if l2g.get(e["label"]) in ZERO_GOLD:
                            zero[e["label"]] += 1
            P(f"Out-of-taxonomy labels, not in any F1 - R0: {dict(cnt0)}; H at 0.8: {dict(cnth)}. Predictions in zero-gold groups (counted as false positives) in H at 0.8: {dict(zero)}.")
            P()
            secs = {n: sum(r['seconds'] for r in rows) / len(rows) for n, rows in (("R0", r0), ("R1", r1), ("V", v), ("B", b), ("H", h0))}
            P(f"Mean seconds per document ({g}, CPU, 6 threads): " + ", ".join(f"{k} {v_:.2f}" for k, v_ in secs.items()) + ". (V and B are the added step only.)")
            P()
    P("### Coverage and whole-taxonomy recall (unsupported types counted as misses; exact / lenient recall over ALL gold spans; headline stays supported-only F1)")
    P()
    P("| engine, step | gold | scored on | supported-only exact recall | whole-taxonomy exact / lenient recall |")
    P("|---|---|---|---|---|")
    for engine, r0engine in (("fast", "spacy"), ("standard", "standard")):
        for g in ("gold_v2", "gold2_v2"):
            if not os.path.exists(os.path.join(d, f"{engine}_H0_{g}.jsonl")):
                continue
            for step, rows, eng_, thr in ((f"{r0engine} R0", read_jsonl(os.path.join(d, f"{engine}_R0_{g}.jsonl")), r0engine, None), (f"{engine} H @0.8", read_jsonl(os.path.join(d, f"{engine}_H0_{g}.jsonl")), engine, 0.8)):
                comp = set(mapping.groups_for(eng_))
                res, _ = run(rows, g, eng_, comp, thr)
                we, wl = coverage.whole_recall(res, eng_, comp, g)
                P(f"| {step}{' [in-sample upper bound]' if engine == 'standard' else ''} | {g} | {coverage.header(eng_, comp, g)} | {res['per_tier']['ALL']['exact'][1]:.3f} | {we:.3f} / {wl:.3f} |")
    P()
    P("### Cross-check: any-type relaxed recall / precision, in-harness (H), by threshold (standard rows are in-sample upper bounds)")
    P()
    P("| engine | gold | 0.8 R / P | 0.5 R / P | 0.4 R / P | 0.0 R / P |")
    P("|---|---|---|---|---|---|")
    for engine in ("fast", "standard"):
        for g in ("gold_v2", "gold2_v2"):
            h0 = read_jsonl(os.path.join(d, f"{engine}_H0_{g}.jsonl"))
            cells = []
            for thr in (0.8, 0.5, 0.4, 0.0):
                r_, p_ = any_type(h0, g, thr)
                cells.append(f"{100 * r_:.1f} / {100 * p_:.1f}")
            P(f"| {engine} | {g} | " + " | ".join(cells) + " |")
    P()
    P("### Taggers (already in the 59 types; scored unmerged)")
    P()
    P("| model | gold | exact F1 | lenient F1 | tier A / B / C exact | exact P / R | s/doc |")
    P("|---|---|---|---|---|---|---|")
    for t in ("small", "xs"):
        for g in ("gold_v2", "gold2_v2"):
            rows = read_jsonl(os.path.join(d, f"tagger_{t}_{g}_pred.jsonl"))
            gold = {x["id"]: x for x in load_gold(g)}
            res = score(gold, {r["id"]: r for r in rows})
            P(f"| T1 NorBERT3-small | {g} | {fmt(res)} | {sum(r['seconds'] for r in rows) / len(rows):.2f} |".replace("T1 NorBERT3-small", "T1 NorBERT3-small" if t == "small" else "T2 NorBERT3-xs"))
    return "\n".join(out)


if __name__ == "__main__":
    print(main(sys.argv[1]))
