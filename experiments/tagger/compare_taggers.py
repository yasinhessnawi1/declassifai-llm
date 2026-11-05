"""Score two tagger prediction files on bench_v3_s100 with the A13 comparison harness and apply the per-type recall rule.

    SET=<bench_v3_s100 (default) | gold_v2 | gold2_v2> BENCH_DIR=<comparison harness dir, holds compare.py, common and bench_v3_s100/> \
    python experiments/tagger/compare_taggers.py OLD_PRED.jsonl NEW_PRED.jsonl OUT.json [OLD_NAME NEW_NAME]

Both arms are "tagger + pattern rules, widen-only" exactly as score_arms.py builds the tagger arm. Per arm: tiers (exact and
lenient P/R/F1), coverage, characters hidden, over-redaction, false alarms on the documents without PII, and per type n, recall
(exact, lenient, coverage) and F1. Gate (new against old): a type with 10 or more gold spans fails when its lenient recall is
lower at all; a type with fewer fails when the new model has 2 or more misses more than the old one on the same spans.
"""
import json
import os
import sys

A13 = os.environ["BENCH_DIR"]
os.chdir(A13)
sys.path.insert(0, A13)
SET = os.environ.get("SET", "bench_v3_s100")
import compare as C   # noqa: E402
import common         # noqa: E402

if SET == "bench_v3_s100":
    common.GOLD_PATTERNS[SET] = os.path.join(A13, SET, f"{SET}_gold.jsonl")
NON_PII = C.NON_PII


def gmap(d):
    import ast
    o = d["output"]
    o = ast.literal_eval(o) if isinstance(o, str) else o
    return {t: v for t, v in o.items() if t not in NON_PII}


def mark(text, strings):
    m = bytearray(len(text)); low = text.lower()
    for s in strings:
        s = " ".join(s.split()).lower()
        i = low.find(s) if s else -1
        while i >= 0:
            m[i:i + len(s)] = b"\x01" * len(s); i = low.find(s, i + 1)
    return m


def char_view(gold, texts, allstr):
    hit = tot = over = rest = fpd = fps = empty = 0
    for d in gold:
        text = texts[d["id"]]; gm = gmap(d); strs = allstr.get(d["id"], [])
        g = mark(text, [s for v in gm.values() for s in v]); pm = mark(text, strs)
        hit += sum(1 for i in range(len(text)) if g[i] and pm[i]); tot += sum(g)
        over += sum(1 for i in range(len(text)) if pm[i] and not g[i]); rest += len(text) - sum(g)
        if not any(gm.values()):
            empty += 1; n = len(strs); fps += n; fpd += 1 if n else 0
    return {"hidden": hit / tot, "over": over / rest, "empty_docs": empty, "empty_docs_with_fp": fpd, "fp_strings": fps}


def span_hits(gold, preds):
    """Per gold span (doc, type, string): found by a lenient one-to-one match? Mirrors score_predictions._match."""
    gg, comp, t2g = C.gold_groups(gold, "types")
    hits = {}
    for d in gold:
        p = preds.get(d["id"], {})
        for t, spans in d["output"].items():
            if t in NON_PII:
                continue
            gname = t2g[t]
            ps = C.uniq(p.get(gname, [])) if gname in comp else []
            used = set()
            for g in C.uniq(spans):
                gl = g.lower().strip(); ok = False
                for j, q in enumerate(ps):
                    if j in used:
                        continue
                    ql = q.lower().strip()
                    if gl in ql or ql in gl:
                        used.add(j); ok = True; break
                hits[(d["id"], t, g)] = ok
    return hits


def main():
    old_p, new_p, out = sys.argv[1:4]
    names = sys.argv[4:6] if len(sys.argv) >= 6 else ["T5", "T6"]
    gold = C.load_gold(SET)
    texts = {d["id"]: " ".join(d["text_input"].split()) for d in gold}
    ids = set(texts)
    rrows = {r["id"]: r["entities"] for r in C.read_jsonl(os.path.join(A13, f"rules_{SET}.jsonl")) if r["id"] in ids}
    arms, hits, res = {}, {}, {"docs": len(gold), "arms": {}}
    for name, path in zip(names, (old_p, new_p)):
        rows = [r for r in C.read_jsonl(path) if r["id"] in ids]
        t5p, _ = C.from_types(rows)
        p, a = C.t5_widen(t5p, rrows, texts)
        ev = C.evaluate(gold, p, a, "types")
        cv = char_view(gold, texts, a)
        n = sum(x["n"] for x in ev["per_type"].values())
        cov = sum(x["R_cover"] * x["n"] for x in ev["per_type"].values()) / n
        res["arms"][name] = {"tiers": ev["tiers"], "per_type": ev["per_type"], "coverage": cov, **cv}
        hits[name] = span_hits(gold, p)
    o, n_ = names
    rule = {}
    for t, x in sorted(res["arms"][o]["per_type"].items(), key=lambda kv: -kv[1]["n"]):
        y = res["arms"][n_]["per_type"][t]
        keys = [h for h in hits[o] if h[1] == t]
        miss_o = sum(1 for h in keys if not hits[o][h]); miss_n = sum(1 for h in keys if not hits[n_][h])
        lost = sum(1 for h in keys if hits[o][h] and not hits[n_][h]); gained = sum(1 for h in keys if hits[n_][h] and not hits[o][h])
        fail = (y["R_lenient"] < x["R_lenient"]) if x["n"] >= 10 else ((miss_n - miss_o) >= 2)
        rule[t] = {"tier": x["tier"], "n": x["n"], "R_exact": [x["R_exact"], y["R_exact"]], "R_lenient": [x["R_lenient"], y["R_lenient"]],
                   "R_cover": [x["R_cover"], y["R_cover"]], "F1_exact": [(x["group_exact"] or [0, 0, 0])[2], (y["group_exact"] or [0, 0, 0])[2]],
                   "F1_lenient": [(x["group_lenient"] or [0, 0, 0])[2], (y["group_lenient"] or [0, 0, 0])[2]], "miss": [miss_o, miss_n], "lost": lost, "gained": gained, "fail": bool(fail)}
    res["rule"] = rule
    json.dump(res, open(out, "w"), indent=1, ensure_ascii=False)
    for name, a in res["arms"].items():
        t = a["tiers"]
        print(f"{name:6} ALL F1 {t['ALL']['exact'][2]:.3f}/{t['ALL']['lenient'][2]:.3f}  A {t['A']['exact'][2]:.3f}/{t['A']['lenient'][2]:.3f}  B {t['B']['exact'][2]:.3f}/{t['B']['lenient'][2]:.3f}  C {t['C']['exact'][2]:.3f}/{t['C']['lenient'][2]:.3f}  cov {a['coverage']:.3f} hidden {a['hidden']:.3f} over {a['over']:.3f} FP {a['empty_docs_with_fp']}/{a['empty_docs']} docs {a['fp_strings']} str")
    print("failing the gate:", [t for t, r in rule.items() if r["fail"]])


if __name__ == "__main__":
    main()
