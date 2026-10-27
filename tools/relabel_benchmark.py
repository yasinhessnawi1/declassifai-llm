"""A logged relabel pass over a finished generator run.

The generator's labels are correct by construction only for what it planned. An independent reading of
60 benchmark documents found classes of wrong or missing labels that repeat across the run and follow
rules of docs/ANNOTATION_SPEC.md (clause start, the attached employer, ages and years, kin clauses ...)
and a few documents that are broken as a whole (a truncated identifier field, a person born after the
document's date ...). This script applies the same code the generator now uses (`tools/gendoc_review.py`
and the sweeps in `tools/gendoc_gates.py`) to the text and labels of a finished run, so the run need not
be generated again:

    python tools/relabel_benchmark.py --src data/synthetic/full_bench --dst data/synthetic/full_bench_v2

It reads every `benchmark_batch_NNNNN.jsonl` (all documents, the PII-free ones too) with its `_meta`
file, and writes the corrected documents in the same layout, plus:

* `changes.jsonl`   one line per label change: `id`, `type`, `old`, `new`, `rule` (and `new_type` when the
                    type changed, `spec` for the rulebook rule, `decision` when `--rule-decisions` maps it);
* `dropped.jsonl`   the documents left out and the record defect that left each out;
* `unresolved.jsonl` findings the labels cannot repair (a string that would need two types);
* `relabel_report.json` counts per rule, per type before and after, and the remaining-pattern counts.

The source directory is never written. Spans stay exact substrings of their documents (the output is
checked), and `tools/validate_labels.py` is run on the result.

`--rule-decisions FILE` is a JSON object mapping a rule name (or `rule:TYPE`) to a decision reference;
it is read at run time and copied to the `decision` field of changes.jsonl, so the references live with the
run and not in this file.
"""

from __future__ import annotations

import argparse
import collections
import datetime
import glob
import json
import os
import re
import subprocess
import sys
from typing import Dict, List, Optional, Tuple

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import gendoc_gates as gates  # noqa: E402
import gendoc_review as review  # noqa: E402

# The rulebook rule behind each change, for the log.
RULE_SPEC = {
    "clause_starts_at_the_fact": "B1/B2",
    "reporting_frame_is_cut": "B1, reporting frames",
    "nationality_is_the_nationality": "NATIONALITY",
    "unlawful_strike_is_union_activity": "TRADE_UNION",
    "fax_needs_a_fax_label": "B20",
    "date_after_birth_cue_is_date_of_birth": "DATE_OF_BIRTH",
    "no_date_inside_an_identifier": "B13",
    "no_place_name_inside_an_organisation_name": "LOCATION",
    "role_of_an_unnamed_actor": "B12",
    "absence_is_not_a_finding": "B15",
    "age_runs_through_gammel": "AGE",
    "employer_is_part_of_the_employment_span": "B12",
    "workplace_of_a_named_person": "B19",
    "generic_url_is_not_personal_data": "URL",
    "org_number_with_mva_is_tax_id": "B20",
    "covered_by_longer_span": "validate_labels",
    "age_like": "AGE", "age_appositive": "AGE", "age_after_sex_noun": "AGE",
    "gender_appositive": "GENDER", "birth_year": "DATE_OF_BIRTH", "bare_year": "B13/B35",
    "year_range": "B35", "month_year": "B13", "kin_clause": "FAMILY_RELATION",
    "civil_status_clause": "MARITAL_STATUS",
}


def read_run(src: str) -> Tuple[List[dict], Dict[str, dict], Dict[str, str]]:
    """The run's documents in order, their meta by id, and the batch file each came from."""
    docs, metas, origin = [], {}, {}
    for path in sorted(glob.glob(os.path.join(src, "benchmark_batch_[0-9][0-9][0-9][0-9][0-9].jsonl"))):
        for line in open(path, encoding="utf-8"):
            if line.strip():
                doc = json.loads(line)
                docs.append(doc)
                origin[doc["id"]] = os.path.basename(path)
        meta_path = path.replace(".jsonl", "_meta.jsonl")
        if os.path.exists(meta_path):
            for line in open(meta_path, encoding="utf-8"):
                if line.strip():
                    meta = json.loads(line)
                    metas[meta["id"]] = meta
    return docs, metas, origin


def document_date(meta: dict) -> Optional[datetime.date]:
    try:
        return datetime.date.fromisoformat(meta["document_date"])
    except (KeyError, TypeError, ValueError):
        return None


def relabel_document(doc: dict, meta: dict) -> Tuple[Optional[dict], List[dict], List[dict], List[dict]]:
    """Relabel one document. Returns `(new doc or None when dropped, changes, unresolved, defects)`."""
    text, output = doc["text_input"], doc.get("output") or {}
    text, text_edits, blockers = review.strip_document_date_phrase(text, output)
    if blockers:
        return None, [], [], blockers
    persons = output.get("PERSON", [])
    defects = review.document_defects(text, persons=persons, national_ids=output.get("NATIONAL_ID", []),
                                      document_date=document_date(meta))
    ok, hits = gates.gate_placeholders(text)
    if not ok:
        defects.append({"code": "placeholder_value", "kind": "template_placeholder", "match": hits[0]})
    if defects:
        return None, [], [], defects
    new, changes, problems = review.apply_conventions(text, output)
    changes = [{"type": "TEXT", "old": e["old"], "new": e["new"], "rule": "document_date_phrase_removed"}
               for e in text_edits] + changes
    # an ORGANIZATION-less NUMBER with `MVA` after it is a TAX_ID
    for number in list(new.get("ORG_NUMBER", [])):
        spots = review.occurrences(text, number)
        tails = [re.match(r"[ \t]?MVA\b", text[b:]) for _a, b in spots]
        if spots and all(tails):
            forms = {number + t.group(0) for t in tails}
            new["ORG_NUMBER"].remove(number)
            for form in forms:
                review._add(new, "TAX_ID", form)
                changes.append({"type": "ORG_NUMBER", "old": number, "new": form,
                                "rule": "org_number_with_mva_is_tax_id", "new_type": "TAX_ID"})
    negatives = [n.get(k) for n in meta.get("planted_negatives", []) for k in ("surface", "text") if n.get(k)]
    protected = gates._covered_intervals(text, negatives)
    findings = review.sweep_text(text, new, protected)
    for f in findings:
        review._add(new, f["label_type"], f["match"])
        changes.append({"type": f["label_type"], "old": None, "new": f["match"], "rule": f["pattern"]})
    new = review.prune_redundant_nested(text, {k: v for k, v in new.items() if v}, changes)
    out = dict(doc)
    out["text_input"] = text
    out["output"] = new
    return out, changes, problems, []


# -- the reviewer's indicators, recomputed ------------------------------------------------------------------

_KIN_BEFORE_NAME = re.compile(
    r"\b(?:ektefellen|ektemannen|kona|moren|mora|faren|fara|sønnen|sonen|datteren|dottera|dotteren|søsteren|"
    r"broren|samboeren|sambuaren|onkelen|tanta)[ \t]+(?:til[ \t]+\S+[ \t]+\S+,[ \t]+)?$")


def indicators(docs: List[dict]) -> Dict[str, int]:
    """How many documents (or spans) still carry each pattern an independent reading of the documents found."""
    count: Dict[str, int] = collections.Counter()
    for doc in docs:
        text, out = doc["text_input"], doc.get("output") or {}
        persons = out.get("PERSON", [])
        spans = {t: list(v) for t, v in out.items()}

        def covered(a: int, b: int, types: Tuple[str, ...]) -> bool:
            return any(lo <= a and b <= hi for t in types for lo, hi in gates._covered_intervals(text, spans.get(t, [])))

        found = collections.Counter()
        # a person named right after a kin word, with no kin / civil-status span over the pair
        for name in {p for p in persons if " " in p}:
            for a, b in review.occurrences(text, name):
                if _KIN_BEFORE_NAME.search(text[max(0, a - 60):a]) and not covered(a, b, ("FAMILY_RELATION", "MARITAL_STATUS")):
                    found["kin_clause_with_a_person_not_labelled"] += 1
                    break
        # `gift med X` / `skilt frå X` with the person left out of the span
        if any(re.search(rf"\b(?:gift|skilt|skild|samboer|sambuar)[ \t]+(?:med|frå|fra)[ \t]+{re.escape(n)}", text)
               and not any(n in s for s in spans.get("MARITAL_STATUS", [])) for n in persons if " " in n):
            found["civil_status_without_its_person"] += 1
        if any(s.startswith(("har ", "Har ")) for t in ("DISABILITY", "ECONOMIC_STATUS", "BEHAVIORAL_PATTERN", "ETHNICITY")
               for s in spans.get(t, [])):
            found["clause_span_starting_with_har"] += 1
        # DATE_TIME directly after a birth cue
        if any(re.search(r"(?:født|fødd|f\.)[ \t]+(?:den[ \t]+)?" + re.escape(d), text) for d in spans.get("DATE_TIME", [])):
            found["date_time_after_birth_cue"] += 1
        if any(len(re.sub(r"\D", "", m.group("value"))) != 11 for m in review._ID_LABEL_RE.finditer(text)):
            found["truncated_fodselsnummer_field"] += 1
        fax_bad = [v for v in spans.get("FAX_NUMBER", []) if review.fax_retype(text, v)]
        if fax_bad:
            found["fax_number_without_fax_label"] += 1
        if any(any(loc in org for loc in spans.get("LOCATION", [])) for org in spans.get("ORGANIZATION", [])):
            found["organisation_containing_a_location_label"] += 1
        employment = spans.get("EMPLOYMENT", [])
        longer, _ = review.extend_employment_spans(text, employment, spans.get("ORGANIZATION", []))
        if longer:
            found["employment_followed_by_its_employer"] += 1
            found["employment_occurrences_followed_by_employer"] += sum(
                len(review.occurrences(text, s)) for s in longer)
        if re.search(r"\d{1,3} år gam(?:le|mel|mal|al)", text) and any(
                s.endswith(" år") for s in spans.get("AGE", [])) and any(
                re.search(re.escape(s) + r" gam(?:le|mel|mal|al)", text) for s in spans.get("AGE", []) if s.endswith(" år")):
            found["age_cut_before_gammel"] += 1
        if review.kin_self_references(text, persons):
            found["kin_clause_object_is_subject"] += 1
        everything = gates._covered_intervals(text, [s for v in spans.values() for s in v])
        if gates.sweep_ages(text, everything):
            found["age_or_sex_noun_not_labelled"] += 1
        if gates.sweep_birth_years(text, everything):
            found["birth_year_not_labelled"] += 1
        if gates.sweep_years(text, everything):
            found["year_or_year_list_not_labelled"] += 1
        if review.restated_clauses(text, [(t, s) for t, v in spans.items() for s in v]):
            found["clause_restated_in_other_words"] += 1
        if any(review.unnamed_role_only(text, s) for s in employment):
            found["employment_of_an_unnamed_actor"] += 1
        if any(review.absence_wrapped_only(text, s) for t in review._RESTATEMENT_TYPES for s in spans.get(t, [])):
            found["finding_wrapped_in_an_absence"] += 1
        if any(not review.url_tied_to_person(u, persons) for u in spans.get("URL", [])):
            found["generic_url_labelled"] += 1
        for k in found:
            count[k] += found[k]
    return dict(count)


def label_counts(docs: List[dict]) -> Tuple[Dict[str, int], Dict[str, int]]:
    """Distinct (document, string) labels per type, and documents per type."""
    labels, documents = collections.Counter(), collections.Counter()
    for doc in docs:
        for etype, spans in (doc.get("output") or {}).items():
            if spans:
                labels[etype] += len(spans)
                documents[etype] += 1
    return dict(labels), dict(documents)


def write_jsonl(path: str, rows: List[dict]) -> None:
    with open(path, "w", encoding="utf-8") as handle:
        for row in rows:
            handle.write(json.dumps(row, ensure_ascii=False) + "\n")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--src", default="data/synthetic/full_bench")
    parser.add_argument("--dst", default="data/synthetic/full_bench_v2")
    parser.add_argument("--types-config", default="data/synthetic/types_config.yaml")
    parser.add_argument("--rule-decisions", default=None, help="JSON file: rule (or rule:TYPE) -> decision reference")
    args = parser.parse_args()
    if os.path.abspath(args.src) == os.path.abspath(args.dst):
        print("refusing to write into the source directory")
        return 2
    decisions = json.load(open(args.rule_decisions, encoding="utf-8")) if args.rule_decisions else {}

    docs, metas, origin = read_run(args.src)
    if not docs:
        print(f"no benchmark_batch_NNNNN.jsonl in {args.src}")
        return 2
    os.makedirs(args.dst, exist_ok=True)

    kept, dropped, changes_log, unresolved = [], [], [], []
    for doc in docs:
        meta = metas.get(doc["id"], {})
        new, changes, problems, defects = relabel_document(doc, meta)
        if new is None:
            dropped.append({"id": doc["id"], "reasons": sorted({d["code"] for d in defects}),
                            "defects": defects[:6], "profile": meta.get("profile"), "genre": meta.get("genre"),
                            "form": meta.get("form")})
            continue
        kept.append(new)
        for c in changes:
            row = {"id": doc["id"], **c, "spec": RULE_SPEC.get(c["rule"], "")}
            ref = decisions.get(f"{c['rule']}:{c['type']}") or decisions.get(c["rule"])
            if ref:
                row["decision"] = ref
            changes_log.append(row)
        for p in problems:
            unresolved.append({"id": doc["id"], **p})

    # every span must still be an exact substring of its document
    bad = [(d["id"], t, s) for d in kept for t, v in d["output"].items() for s in v if s not in d["text_input"]]
    if bad:
        print("spans that are not substrings:", bad[:5])
        return 1

    kept_ids = {d["id"] for d in kept}
    by_file: Dict[str, List[dict]] = collections.defaultdict(list)
    for d in kept:
        by_file[origin[d["id"]]].append(d)
    for name, rows in by_file.items():
        write_jsonl(os.path.join(args.dst, name), rows)
        write_jsonl(os.path.join(args.dst, name.replace(".jsonl", "_labelled.jsonl")),
                    [r for r in rows if r["output"]])
        write_jsonl(os.path.join(args.dst, name.replace(".jsonl", "_meta.jsonl")),
                    [metas[r["id"]] for r in rows if r["id"] in metas])
    write_jsonl(os.path.join(args.dst, "changes.jsonl"), changes_log)
    write_jsonl(os.path.join(args.dst, "dropped.jsonl"), dropped)
    write_jsonl(os.path.join(args.dst, "unresolved.jsonl"), unresolved)

    before_docs = docs
    from validate_labels import load_types
    all_types = load_types(args.types_config)
    before_labels, before_doc_counts = label_counts(before_docs)
    kept_before = [d for d in docs if d["id"] in kept_ids]
    kept_before_labels, kept_before_doc_counts = label_counts(kept_before)
    after_labels, after_doc_counts = label_counts(kept)
    by_rule = collections.Counter((c["rule"], c["type"], c.get("new_type")) for c in changes_log)
    rules = collections.Counter(c["rule"] for c in changes_log)
    docs_by_rule = collections.defaultdict(set)
    for c in changes_log:
        docs_by_rule[c["rule"]].add(c["id"])
    report = {
        "source": args.src, "documents_in": len(docs), "documents_out": len(kept), "documents_dropped": len(dropped),
        "dropped_by_reason": dict(collections.Counter(r for d in dropped for r in d["reasons"])),
        "changes": len(changes_log),
        "changes_by_rule": dict(rules),
        "documents_changed_by_rule": {k: len(v) for k, v in docs_by_rule.items()},
        "changes_by_rule_and_type": [{"rule": r, "type": t, "new_type": n, "count": c} for (r, t, n), c in sorted(by_rule.items(), key=lambda kv: -kv[1])],
        "labels_per_type_before": before_labels, "labels_per_type_after": after_labels,
        "documents_per_type_before": before_doc_counts, "documents_per_type_after": after_doc_counts,
        "labels_per_type_kept_documents_before": kept_before_labels,
        "documents_per_type_kept_documents_before": kept_before_doc_counts,
        "indicators_before": indicators(before_docs), "indicators_after": indicators(kept),
        "unresolved": dict(collections.Counter(u["code"] for u in unresolved)),
        "types_with_fewer_than_3_documents_after": {t: after_doc_counts.get(t, 0) for t in all_types
                                                    if after_doc_counts.get(t, 0) < 3},
    }
    json.dump(report, open(os.path.join(args.dst, "relabel_report.json"), "w", encoding="utf-8"),
              ensure_ascii=False, indent=2)
    print(f"documents in {len(docs)}, kept {len(kept)}, dropped {len(dropped)}; {len(changes_log)} label changes")

    validator = os.path.join(os.path.dirname(os.path.abspath(__file__)), "validate_labels.py")
    code = 0
    for name in sorted(by_file):
        path = os.path.join(args.dst, name.replace(".jsonl", "_labelled.jsonl"))
        proc = subprocess.run([sys.executable, validator, path, "--config", args.types_config],
                              capture_output=True, text=True)
        print(f"validate_labels {os.path.basename(path)}: exit {proc.returncode}")
        if proc.returncode != 0:
            print(proc.stdout[-1500:])
            code = 1
    return code


if __name__ == "__main__":
    sys.exit(main())
