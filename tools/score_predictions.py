"""Score any model's predictions against the v2 gold set, model-agnostically.

Every candidate -- a fine-tuned LLM, an encoder tagger, GLiNER -- writes one JSONL line
per document, `{"id": ..., "output": {TYPE: [span strings]}}`, and this scores it the same
way, so models of different families are compared on identical terms.

Two matches, per type:

* **exact**   -- the predicted string equals a gold string.
* **lenient** -- case-insensitive containment either way (the src/evaluator.py rule).

Each gold string and each predicted string is matched at most once. Scores are reported
per type, per taxonomy tier (A mechanical / B contextual / C judgement), and overall
(micro-averaged). Types with no gold support are listed separately, because gold cannot
measure them.

Usage:
    python tools/score_predictions.py preds.jsonl
    python tools/score_predictions.py preds.jsonl --gold 'data/gold_v2/*.jsonl' --json out.json
"""

from __future__ import annotations

import argparse
import collections
import glob
import json
from typing import Dict, List, Tuple

import re

from v2_schema import TAXONOMY_PATH, NON_PII_TYPES
import field_labels

# The headline is over the 59 PII types. A non-PII type (FIELD_LABEL, B45) is easy to find and
# would inflate it, so it is scored as its own row and kept out of every tier and the total.


def load(patterns: List[str]) -> Dict[str, dict]:
    out = {}
    for pattern in patterns:
        for path in sorted(glob.glob(pattern)):
            for line in open(path, encoding="utf-8"):
                if line.strip():
                    r = json.loads(line)
                    out[r["id"]] = r
    return out


def _match(gold: List[str], pred: List[str], lenient: bool) -> int:
    used, hits = set(), 0
    for g in gold:
        gl = g.lower().strip()
        for j, p in enumerate(pred):
            if j in used:
                continue
            ok = (g == p) if not lenient else (gl in p.lower().strip() or p.lower().strip() in gl)
            if ok:
                used.add(j); hits += 1
                break
    return hits


def prf(tp: int, n_pred: int, n_gold: int) -> Tuple[float, float, float]:
    p = tp / n_pred if n_pred else 0.0
    r = tp / n_gold if n_gold else 0.0
    return p, r, (2 * p * r / (p + r) if p + r else 0.0)


def score(gold: Dict[str, dict], preds: Dict[str, dict]) -> dict:
    tiers = {t["name"]: t["tier"] for t in json.load(open(TAXONOMY_PATH, encoding="utf-8"))["types"]}
    c = collections.defaultdict(lambda: collections.Counter())
    missing = [i for i in gold if i not in preds]
    for doc_id, g in gold.items():
        pout = (preds.get(doc_id) or {}).get("output") or {}
        for t in set(g["output"]) | set(pout):
            gs, ps = list(dict.fromkeys(g["output"].get(t, []))), list(dict.fromkeys(pout.get(t, [])))
            c[t]["gold"] += len(gs); c[t]["pred"] += len(ps)
            c[t]["exact"] += len(set(gs) & set(ps))
            c[t]["lenient"] += _match(gs, ps, True)
    res = {"per_type": {}, "per_tier": {}, "missing_docs": len(missing)}
    agg = collections.defaultdict(collections.Counter)
    for t, k in c.items():
        if t in NON_PII_TYPES:
            res.setdefault("non_pii", {})[t] = {
                "support": k["gold"], "predicted": k["pred"],
                "exact": prf(k["exact"], k["pred"], k["gold"]),
                "lenient": prf(k["lenient"], k["pred"], k["gold"])}
            continue
        tier = tiers.get(t, "?")
        res["per_type"][t] = {
            "tier": tier, "support": k["gold"], "predicted": k["pred"],
            "exact": prf(k["exact"], k["pred"], k["gold"]),
            "lenient": prf(k["lenient"], k["pred"], k["gold"]),
        }
        for key in ("gold", "pred", "exact", "lenient"):
            agg[tier][key] += k[key]; agg["ALL"][key] += k[key]
    for tier, k in agg.items():
        res["per_tier"][tier] = {"support": k["gold"],
                                 "exact": prf(k["exact"], k["pred"], k["gold"]),
                                 "lenient": prf(k["lenient"], k["pred"], k["gold"])}
    res.update(extra_reports(gold, preds))
    return res


# -- extra reports: values in field lines, masked or malformed values ---------------------

_PLACEHOLDER_VALUE = re.compile(
    r"^(?:\[[^\]]*\]|\([^)]*\)|[xX*#_\-]{2,}[\dxX*#_ -]*|ukjent|redacted|sladdet|n/?a)$", re.I)
_DIGITS = {"NATIONAL_ID": (11,), "ORG_NUMBER": (9,), "PHONE": (8, 10), "POSTAL_CODE": (4,),
           "BANK_ACCOUNT": (11,)}


def value_class(etype: str, value: str) -> str:
    """`masked` for a stand-in (`[sladdet]`, `XXXXXX-XXXXX`, `(blank)`), `malformed` for an
    identifier whose digit count is not that of its type, else `plain`."""
    v = value.strip()
    if _PLACEHOLDER_VALUE.match(v):
        return "masked"
    want = _DIGITS.get(etype)
    if want and any(ch.isdigit() for ch in v):
        n = sum(ch.isdigit() for ch in v)
        if n not in want and not (etype == "PHONE" and v.startswith("+")):
            return "malformed"
    return "plain"


def _field_line_values(text: str, output: Dict[str, List[str]]) -> set:
    """Value strings that have an occurrence right after a closed-list `Label:`."""
    ends = field_labels.value_starts(text)
    out = set()
    for etype, spans in output.items():
        if etype in NON_PII_TYPES:
            continue
        for sp in spans:
            i = text.find(sp)
            while i >= 0:
                if i in ends:
                    out.add((etype, sp))
                    break
                i = text.find(sp, i + 1)
    return out


def extra_reports(gold: Dict[str, dict], preds: Dict[str, dict]) -> dict:
    """Micro P/R/F1 (exact, lenient) over the 59 types, restricted to a class of values.

    * `field_line_values`: values that stand right after a field label (`Telefon: 97512483`).
    * `masked_or_malformed_values`: stand-ins and wrong-length identifiers, wherever they stand.
    A predicted string is put in a class by the same test as a gold one (by its text position
    in the document for the field-line class, by its shape for the other).
    """
    sets = {"field_line_values": collections.Counter(), "masked_or_malformed_values": collections.Counter()}
    for doc_id, g in gold.items():
        text = g["text_input"]
        pout = (preds.get(doc_id) or {}).get("output") or {}
        fl_g, fl_p = _field_line_values(text, g["output"]), _field_line_values(text, pout)
        for t in (set(g["output"]) | set(pout)) - set(NON_PII_TYPES):
            gs, ps = list(dict.fromkeys(g["output"].get(t, []))), list(dict.fromkeys(pout.get(t, [])))
            for name, keep in (
                    ("field_line_values", lambda ty, v: (ty, v) in (fl_g | fl_p)),
                    ("masked_or_malformed_values", lambda ty, v: value_class(ty, v) != "plain")):
                gk, pk = [v for v in gs if keep(t, v)], [v for v in ps if keep(t, v)]
                c = sets[name]
                c["gold"] += len(gk); c["pred"] += len(pk)
                c["exact"] += len(set(gk) & set(pk)); c["lenient"] += _match(gk, pk, True)
    return {name: {"support": c["gold"], "predicted": c["pred"],
                   "exact": prf(c["exact"], c["pred"], c["gold"]),
                   "lenient": prf(c["lenient"], c["pred"], c["gold"])} for name, c in sets.items()}


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("predictions")
    ap.add_argument("--gold", nargs="*", default=["data/gold_v2/batch_*_gold.jsonl"])
    ap.add_argument("--json", help="write the full result here")
    args = ap.parse_args()
    gold, preds = load(args.gold), load([args.predictions])
    res = score(gold, preds)
    print(f"{'type':22} tier support   exact P/R/F1          lenient P/R/F1")
    for t, m in sorted(res["per_type"].items(), key=lambda kv: (kv[1]["tier"], -kv[1]["support"])):
        if not m["support"]:
            continue
        e, l = m["exact"], m["lenient"]
        print(f"{t:22} {m['tier']:4} {m['support']:7}   {e[0]:.3f} {e[1]:.3f} {e[2]:.3f}   {l[0]:.3f} {l[1]:.3f} {l[2]:.3f}")
    fp_only = sorted(t for t, m in res["per_type"].items() if not m["support"] and m["predicted"])
    if fp_only:
        print(f"\npredicted but absent from gold (unmeasurable here): {', '.join(fp_only)}")
    print()
    for tier in ("A", "B", "C", "ALL"):
        if tier in res["per_tier"]:
            m = res["per_tier"][tier]
            print(f"{'tier ' + tier:22}      {m['support']:7}   exact F1 {m['exact'][2]:.3f}   lenient F1 {m['lenient'][2]:.3f}")
    print("\nnon-PII and extra reports (not part of the headline)")
    rows = list((res.get("non_pii") or {}).items()) + [(k, res[k]) for k in
                                                       ("field_line_values", "masked_or_malformed_values")]
    for name, m in rows:
        e, l = m["exact"], m["lenient"]
        print(f"{name:26} support {m['support']:6}   exact {e[0]:.3f} {e[1]:.3f} {e[2]:.3f}   "
              f"lenient {l[0]:.3f} {l[1]:.3f} {l[2]:.3f}")
    if res["missing_docs"]:
        print(f"\nWARNING: {res['missing_docs']} gold documents have no prediction (scored as empty)")
    if args.json:
        json.dump(res, open(args.json, "w"), indent=1)


if __name__ == "__main__":
    main()
