"""A logged post-pass over the accepted documents of a generator run: the deterministic fixes found by the second reading of the benchmark.

An independent reading of the first 60 `bench_v3` documents (29.10.2026) found three families of defect, all of
which the generator now prevents:

* auditor labels with a bad boundary (a leading `at`, subject + `har`, a determiner, a whole sentence);
* personal data the sweeps did not label (a nested employer such as `Haukeland Universitetssjukehus`,
  `Spesialist`, the GENDER in `(kvinne, 57 år)`, `sin mann`, `fødde 2010`, the value after `Saksnummer:`);
* documents that contradict themselves or break a rule of the labels (two spouses, two accounts, two company
  numbers, a table cell against its header, non-Latin script, English words, a clause label inside a denial,
  an INSURANCE_NUMBER with no insurance word, two names run into one PERSON).

This script applies the same code to the accepted documents of a finished run, so that every document in the
benchmark passes the same gates: it normalises the auditor spans (and removes those that cannot be normalised),
runs the new sweeps, runs the new gates and drops the documents that fail one. The LLM restatement check is
not run on old documents.

    python tools/postpass_labels.py --run data/synthetic/bench_v3 --out data/synthetic/bench_v3/postpass_20261029
    python tools/postpass_labels.py --run ... --out ... --apply        # also rewrites the run's files in place

Without `--apply` nothing in the run is touched. With it the originals are copied to `<out>/backup/` first, and
the batch, labelled and meta files are rewritten (a temporary file, then a rename). The documents that are
dropped are appended to the run's `discarded.jsonl` (the resume logic counts a plan index as done only when it
is accepted or discarded). The output directory gets `changes.jsonl`, `dropped.jsonl`, `unresolved.jsonl` and
`postpass_report.json`.
"""

from __future__ import annotations

import argparse
import collections
import datetime
import glob
import json
import os
import re
import shutil
import sys
from typing import Dict, List, Optional, Sequence, Tuple

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import gendoc_consistency as consistency  # noqa: E402
import gendoc_gates as gates  # noqa: E402
import gendoc_genres as genres_mod  # noqa: E402
import gendoc_recall as recall  # noqa: E402
import gendoc_review as review  # noqa: E402
from validate_labels import load_types, validate_record  # noqa: E402

POSTPASS_TAG = "postpass_20261029"

RULE_SPEC = {
    "auditor_span_cut_at_the_fact": "B1/B2/B10",
    "auditor_span_refused": "B1/B2/B10, no whole sentence",
    "employer_inside_an_employment_span": "B12",
    "gender_appositive": "GENDER", "birth_year": "DATE_OF_BIRTH", "bare_kin_noun": "B39",
    "case_number_under_its_label": "B41", "person_role_word": "B12",
    "absence_is_not_a_finding": "B15", "insurance_number_retyped": "B20",
}


def read_run(run: str) -> Tuple[List[dict], Dict[str, dict], Dict[str, str]]:
    """The accepted documents in file order, their meta by id, and the shard file each came from."""
    docs, metas, origin = [], {}, {}
    for path in sorted(glob.glob(os.path.join(run, "benchmark_batch_[0-9][0-9][0-9][0-9][0-9].jsonl"))):
        for line in open(path, encoding="utf-8"):
            if line.strip():
                doc = json.loads(line)
                docs.append(doc)
                origin[doc["id"]] = os.path.basename(path)
        meta_path = path.replace(".jsonl", "_meta.jsonl")
        for line in open(meta_path, encoding="utf-8"):
            if line.strip():
                meta = json.loads(line)
                metas[meta["id"]] = meta
    return docs, metas, origin


def _document_date(meta: dict) -> Optional[datetime.date]:
    try:
        return datetime.date.fromisoformat(meta["document_date"])
    except (KeyError, TypeError, ValueError):
        return None


def _flat(prov_side: Dict[str, List[str]]) -> List[Tuple[str, str]]:
    return [(t, s) for t, spans in (prov_side or {}).items() for s in spans]


def _remove(output: Dict[str, List[str]], etype: str, span: str) -> None:
    output[etype] = [s for s in output.get(etype, []) if s != span]
    if not output[etype]:
        del output[etype]


def _add(output: Dict[str, List[str]], etype: str, span: str) -> bool:
    if span in output.get(etype, []):
        return False
    output.setdefault(etype, []).append(span)
    return True


def _embedded(text: str, span: str) -> bool:
    for a, b in review.occurrences(text, span):
        if (a > 0 and text[a - 1].isalnum() and span[0].isalnum()) or (b < len(text) and text[b].isalnum() and span[-1].isalnum()):
            return True
    return False


def postpass_document(doc: dict, meta: dict, types: Sequence[str]) -> dict:
    """Run every deterministic part-5 fix and gate on one accepted document.

    Returns:
        `{"doc", "meta", "changes", "unresolved", "drop"}`: the document and meta as they should now be
        (None for both when dropped), the label changes, findings that could not be fixed, and the list of
        reasons the document is dropped (empty when it is kept).
    """
    text = doc["text_input"]
    old_output = {k: list(v) for k, v in (doc.get("output") or {}).items()}
    output = {k: list(v) for k, v in old_output.items()}
    prov = {src: {t: list(v) for t, v in (side or {}).items()} for src, side in (meta.get("provenance") or {}).items()}
    changes: List[dict] = []
    unresolved: List[dict] = []

    def log(etype, old, new, rule, new_type=None, **extra):
        row = {"type": etype, "old": old, "new": new, "rule": rule, **extra}
        if new_type:
            row["new_type"] = new_type
        changes.append(row)

    def prov_remove(etype, span):
        for side in prov.values():
            if span in side.get(etype, []):
                side[etype] = [s for s in side[etype] if s != span]

    def prov_add(source, etype, span):
        prov.setdefault(source, {}).setdefault(etype, [])
        if span not in prov[source][etype]:
            prov[source][etype].append(span)

    # 1. the auditor's spans go through the clause-start normaliser; the ones it refuses are removed
    for etype, span in _flat(prov.get("auditor")):
        if span not in output.get(etype, []):
            continue
        sentence = review._sentence_containing(text, span)
        new_type, new, rule = review.normalise_auditor_span(etype, span, sentence)
        also_other = any(span in prov.get(src, {}).get(etype, []) for src in ("planned", "sweep", "restatement"))
        if new is None:
            if not also_other:
                _remove(output, etype, span)
            prov["auditor"][etype] = [s for s in prov["auditor"].get(etype, []) if s != span]
            log(etype, span, None, "auditor_span_refused", reason=rule)
        elif new != span or new_type != etype:
            if not also_other:
                _remove(output, etype, span)
            prov["auditor"][etype] = [s for s in prov["auditor"].get(etype, []) if s != span]
            _add(output, new_type, new)
            prov_add("auditor", new_type, new)
            log(etype, span, new, rule or "auditor_span_cut_at_the_fact", new_type if new_type != etype else None)
    for side in prov.values():
        for t in [t for t, v in side.items() if not v]:
            del side[t]

    # 2. the label conventions (absence wrapper, nested employer ...) on the labels as they now are
    output, convention_changes, convention_problems = review.apply_conventions(text, output)
    for c in convention_changes:
        extra = {k: v for k, v in c.items() if k not in ("type", "old", "new", "rule", "new_type")}
        log(c["type"], c["old"], c["new"], c["rule"], c.get("new_type"), **extra)
        if c["new"] is None and c["old"] is not None:
            prov_remove(c["type"], c["old"])
        elif c["new"] and c["old"] is None:
            prov_add("sweep", c.get("new_type") or c["type"], c["new"])
        elif c["new"] and c["old"]:
            prov_add("sweep", c.get("new_type") or c["type"], c["new"])
    for p in convention_problems:
        unresolved.append({"code": p["code"], "match": p.get("match")})

    # 3. the sweeps: ages, GENDER, birth years, kin, employers, case numbers; role words of named professionals
    negatives = [n.get(k) for n in meta.get("planted_negatives", []) for k in ("surface", "text") if n.get(k)]
    protected = gates._covered_intervals(text, negatives)
    findings = review.sweep_text(text, output, protected)
    role_findings = gates.sweep_unplanned_roles(
        text, output.get("PERSON", []), genres_mod.professional_lexicon(),
        [r["word"] for r in meta.get("role_words", [])], output.get("EMPLOYMENT", []))
    role_labels = [f for f in role_findings if f["action"] == "label"]
    for f in findings + role_labels:
        etype, match = f["label_type"], f["match"]
        if match in output.get(etype, []):
            continue
        if f not in role_labels and _embedded(text, match) and etype not in ("GENDER",):
            unresolved.append({"code": "sweep_string_inside_a_longer_word", "type": etype, "match": match})
            continue
        if any(lo < b and a < hi for lo, hi in protected for a, b in review.occurrences(text, match)):
            continue
        if _add(output, etype, match):
            prov_add("sweep", etype, match)
            log(etype, None, match, f["pattern"])
    role_rejects = [f for f in role_findings if f["action"] == "reject"]
    output = review.prune_redundant_nested(text, {k: v for k, v in output.items() if v})

    # 4. the gates
    drop: List[str] = []
    detail: List[dict] = []
    ok, hits = gates.gate_placeholders(text)
    if not ok:
        drop.append("placeholder_value")
        detail.append({"code": "placeholder_value", "match": hits[0]})
    for f in role_rejects:
        drop.append("role_word_also_used_generically")
        detail.append({"code": "role_word_also_used_generically", "match": f["match"]})
    persons = output.get("PERSON", [])
    defects = review.document_defects(text, persons=persons, national_ids=output.get("NATIONAL_ID", []),
                                      document_date=_document_date(meta))
    for d in defects:
        drop.append(d["code"])
        detail.append(d)
    lists = gates.degenerate_lists(text)
    if lists:
        drop.append("degenerate_list")
    planned_pairs = _flat(prov.get("planned"))
    restated = review.restated_clauses(text, recall.restatement_clauses(output, planned_pairs))
    if restated:
        drop.append("restated_clause")
        detail += [{"code": "restated_clause", **r} for r in restated[:3]]
    for f in consistency.text_checks(text, persons):
        drop.append(f["code"])
        detail.append(f)
    # the label gates; an INSURANCE_NUMBER that sits under a case word is retyped, one under neither is dropped
    for f in review.label_gate_defects(text, output):
        if f["code"] == "insurance_number_without_cue" and f.get("retype"):
            value = f["match"]
            _remove(output, "INSURANCE_NUMBER", value)
            _add(output, f["retype"], value)
            prov_remove("INSURANCE_NUMBER", value)
            prov_add("sweep", f["retype"], value)
            log("INSURANCE_NUMBER", value, value, "insurance_number_retyped", f["retype"])
            continue
        drop.append(f["code"])
        detail.append(f)

    output = {k: v for k, v in output.items() if v}
    violations = validate_record({"text_input": text, "output": output}, list(types))
    if violations:
        drop.append("validate_labels_after_postpass")
        detail.append({"code": "validate_labels_after_postpass", "violations": [v["code"] for v in violations][:5]})

    if drop:
        return {"doc": None, "meta": None, "changes": changes, "unresolved": unresolved,
                "drop": sorted(set(drop)), "detail": detail}
    new_doc = dict(doc)
    new_doc["output"] = output
    new_meta = dict(meta)
    new_meta["provenance"] = prov
    new_meta["realised_types"] = sorted(output)
    new_meta["distinct_spans"] = sum(len(v) for v in output.values())
    if changes:
        new_meta["postpass"] = {POSTPASS_TAG: [{"type": c["type"], "old": c["old"], "new": c["new"], "rule": c["rule"]}
                                               for c in changes]}
    return {"doc": new_doc, "meta": new_meta, "changes": changes, "unresolved": unresolved, "drop": [], "detail": []}


def write_jsonl(path: str, rows: Sequence[dict]) -> None:
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as handle:
        for row in rows:
            handle.write(json.dumps(row, ensure_ascii=False) + "\n")
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(tmp, path)


def label_counts(docs: Sequence[dict]) -> Dict[str, int]:
    counts: Dict[str, int] = collections.Counter()
    for d in docs:
        for t, spans in (d.get("output") or {}).items():
            counts[t] += len(spans)
    return dict(counts)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--run", default="data/synthetic/bench_v3")
    parser.add_argument("--out", default=None, help="default: <run>/" + POSTPASS_TAG)
    parser.add_argument("--types-config", default="data/synthetic/types_config.yaml")
    parser.add_argument("--apply", action="store_true", help="back up the originals, then rewrite the run's files in place")
    args = parser.parse_args()
    out_dir = args.out or os.path.join(args.run, POSTPASS_TAG)
    types = load_types(args.types_config)
    docs, metas, origin = read_run(args.run)
    if not docs:
        print(f"no accepted documents in {args.run}")
        return 2
    os.makedirs(out_dir, exist_ok=True)

    kept, kept_meta, changes_log, dropped, unresolved_log = [], [], [], [], []
    for doc in docs:
        meta = metas[doc["id"]]
        result = postpass_document(doc, meta, types)
        for c in result["changes"]:
            changes_log.append({"id": doc["id"], **c, "spec": RULE_SPEC.get(c["rule"], ""),
                                "dropped_document": bool(result["drop"])})
        for u in result["unresolved"]:
            unresolved_log.append({"id": doc["id"], **u})
        if result["drop"]:
            dropped.append({"id": doc["id"], "reasons": result["drop"], "detail": result["detail"][:6],
                            "profile": meta.get("profile"), "genre": meta.get("genre"), "form": meta.get("form"),
                            "shard_file": origin[doc["id"]]})
            continue
        kept.append(result["doc"])
        kept_meta.append(result["meta"])

    bad = [(d["id"], t, s) for d in kept for t, v in d["output"].items() for s in v if s not in d["text_input"]]
    if bad:
        print("spans that are not substrings:", bad[:5])
        return 1

    kept_changes = [c for c in changes_log if not c["dropped_document"]]
    by_rule = collections.Counter(c["rule"] for c in kept_changes)
    docs_by_rule: Dict[str, set] = collections.defaultdict(set)
    for c in kept_changes:
        docs_by_rule[c["rule"]].add(c["id"])
    reasons = collections.Counter(r for d in dropped for r in d["reasons"])
    profile_in = collections.Counter(metas[d["id"]].get("profile") for d in docs)
    profile_out = collections.Counter(m.get("profile") for m in kept_meta)
    report = {
        "run": args.run, "documents_in": len(docs), "documents_kept": len(kept), "documents_dropped": len(dropped),
        "dropped_by_reason": dict(reasons),
        "dropped_documents_by_profile": {p: profile_in[p] - profile_out.get(p, 0) for p in profile_in},
        "changes_in_kept_documents": len(kept_changes), "changes_by_rule": dict(by_rule),
        "documents_changed_by_rule": {k: len(v) for k, v in docs_by_rule.items()},
        "changes_by_rule_and_type": [{"rule": r, "type": t, "new_type": n, "count": c} for (r, t, n), c in sorted(
            collections.Counter((c["rule"], c["type"], c.get("new_type")) for c in kept_changes).items(), key=lambda kv: -kv[1])],
        "unresolved": dict(collections.Counter(u["code"] for u in unresolved_log)),
        "labels_per_type_before": label_counts(docs), "labels_per_type_after": label_counts(kept),
        "applied": bool(args.apply),
    }
    write_jsonl(os.path.join(out_dir, "changes.jsonl"), changes_log)
    write_jsonl(os.path.join(out_dir, "dropped.jsonl"), dropped)
    write_jsonl(os.path.join(out_dir, "unresolved.jsonl"), unresolved_log)

    if args.apply:
        backup = os.path.join(out_dir, "backup")
        if os.path.exists(backup):
            print(f"{backup} exists: the post-pass was applied before; refusing to apply twice")
            return 2
        os.makedirs(backup)
        for path in sorted(glob.glob(os.path.join(args.run, "benchmark_batch_*.jsonl"))) + [os.path.join(args.run, "discarded.jsonl")]:
            if os.path.exists(path):
                shutil.copy2(path, os.path.join(backup, os.path.basename(path)))
        by_file: Dict[str, List[Tuple[dict, dict]]] = collections.defaultdict(list)
        for d, m in zip(kept, kept_meta):
            by_file[origin[d["id"]]].append((d, m))
        for name in sorted({origin[d["id"]] for d in docs}):
            rows = by_file.get(name, [])
            write_jsonl(os.path.join(args.run, name), [d for d, _m in rows])
            write_jsonl(os.path.join(args.run, name.replace(".jsonl", "_labelled.jsonl")), [d for d, _m in rows if d["output"]])
            write_jsonl(os.path.join(args.run, name.replace(".jsonl", "_meta.jsonl")), [m for _d, m in rows])
        # a plan index counts as done when it is accepted or discarded
        with open(os.path.join(args.run, "discarded.jsonl"), "a", encoding="utf-8") as handle:
            for d in dropped:
                meta = metas[d["id"]]
                handle.write(json.dumps({
                    "index": int(d["id"].rsplit("-", 1)[1]), "genre": meta.get("genre"), "variant": meta.get("variant"),
                    "form": meta.get("form"), "profile": meta.get("profile"), "pii_free": meta.get("pii_free"),
                    "near_miss_only": meta.get("near_miss_only"), "dataset": meta.get("dataset"),
                    "reason": POSTPASS_TAG, "gate_log": [{"stage": POSTPASS_TAG, "ok": False, "detail": d["detail"][:6]}],
                    "dropped_after_acceptance": True, "dropped_reasons": d["reasons"]}, ensure_ascii=False, default=str) + "\n")
    json.dump(report, open(os.path.join(out_dir, "postpass_report.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=2)
    print(f"documents in {len(docs)}, kept {len(kept)}, dropped {len(dropped)}; {len(kept_changes)} label changes "
          f"in kept documents; applied={bool(args.apply)}")
    print("dropped by reason:", dict(reasons))
    print("changes by rule:", dict(by_rule))
    return 0


if __name__ == "__main__":
    sys.exit(main())
