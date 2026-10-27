"""Add decided spans to a relabelled benchmark and log them.

`relabel_benchmark.py` fixes what the generator labelled. A fact that the language model restated in other
words is not in the generator's labels at all, so a reader has to find it. This script applies the result of
such a reading: a JSONL file with one decision per line,

    {"id": "SYB-000041", "type": "HEALTH", "span": "...", "decision": "RESTATEMENT", "rule": "B6", "note": "..."}

and adds every span whose decision is `RESTATEMENT` or `DIFFERENT FACT, SHOULD BE LABELLED` to the labels of
that document in `benchmark_batch_NNNNN.jsonl` and `benchmark_batch_NNNNN_labelled.jsonl`. Other decisions
(`NOT A SPAN`, `AMBIGUOUS`) are counted and ignored.

    python tools/apply_benchmark_additions.py --decisions restatement_sweep_decisions.jsonl \
        --dir data/synthetic/full_bench_v2

Rules the script holds to:

* a span must be an exact substring of its document, else nothing is written;
* a span whose string is already labelled under the same type is not added again;
* a span every occurrence of which already sits inside a longer span of the same type is not added (the
  validator calls that redundant);
* an existing shorter span of the same type that the new span now covers entirely is dropped, as
  `relabel_benchmark.py` does, and logged as `covered_by_longer_span`;
* every change is appended to `changes.jsonl` (`rule: "restatement_sweep"`), so the pass is replayable;
* a year or date inside an added span that is not yet a DATE_TIME / DATE_OF_BIRTH label of the document is
  added as DATE_TIME (rule `restatement_sweep_date`, spec B13);
* running it twice adds nothing the second time;
* `validate_labels.py` is run on every labelled file afterwards and a violation makes the exit code 1.

Only the directory given with `--dir` is written; the source run of `relabel_benchmark.py` is never opened.
"""

from __future__ import annotations

import argparse
import collections
import glob
import json
import os
import re
import subprocess
import sys
from typing import Dict, List, Tuple

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import gendoc_review as review  # noqa: E402
from validate_labels import load_types  # noqa: E402

ADD_DECISIONS = ("RESTATEMENT", "DIFFERENT FACT, SHOULD BE LABELLED")
RULE = "restatement_sweep"
# a year that is part of an identifier (2018/45678, 2018-12345) is not a date in its own right (B13)
_YEAR_RE = re.compile(r"(?<![\d/])(?<!\d-)(?:1[89]|20)\d\d(?![\d/]|-\d)")
_DATE_RE = re.compile(r"\b\d{1,2}\.\d{1,2}\.(?:1[89]|20)?\d\d\b")


def read_batches(directory: str) -> Tuple[Dict[str, List[dict]], Dict[str, str]]:
    """Every `benchmark_batch_NNNNN.jsonl` of the directory: rows per file name and the file of each id."""
    rows, origin = {}, {}
    for path in sorted(glob.glob(os.path.join(directory, "benchmark_batch_[0-9][0-9][0-9][0-9][0-9].jsonl"))):
        name = os.path.basename(path)
        rows[name] = [json.loads(line) for line in open(path, encoding="utf-8") if line.strip()]
        for doc in rows[name]:
            origin[doc["id"]] = name
    return rows, origin


def write_jsonl(path: str, rows: List[dict]) -> None:
    with open(path, "w", encoding="utf-8") as handle:
        for row in rows:
            handle.write(json.dumps(row, ensure_ascii=False) + "\n")


def fully_covered(text: str, span: str, spans: List[str]) -> bool:
    """True when every occurrence of `span` lies inside an occurrence of a longer span in `spans`."""
    wide = [iv for s in spans if s != span and span in s for iv in review.occurrences(text, s)]
    spots = review.occurrences(text, span)
    return bool(wide) and bool(spots) and all(any(lo <= a and b <= hi for lo, hi in wide) for a, b in spots)


def dates_in(span: str) -> List[str]:
    """Calendar dates and bare years that stand as their own tokens inside a span."""
    found = [m.group(0) for m in _DATE_RE.finditer(span)]
    covered = [m.span() for m in _DATE_RE.finditer(span)]
    for m in _YEAR_RE.finditer(span):
        if not any(a <= m.start() and m.end() <= b for a, b in covered):
            found.append(m.group(0))
    return found


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--decisions", required=True, help="JSONL with one decision per line")
    parser.add_argument("--dir", default="data/synthetic/full_bench_v2", help="the relabelled benchmark to edit")
    parser.add_argument("--types-config", default="data/synthetic/types_config.yaml")
    args = parser.parse_args()

    decisions = [json.loads(line) for line in open(args.decisions, encoding="utf-8") if line.strip()]
    batches, origin = read_batches(args.dir)
    if not batches:
        print(f"no benchmark_batch_NNNNN.jsonl in {args.dir}")
        return 2
    docs = {d["id"]: d for rows in batches.values() for d in rows}
    types = set(load_types(args.types_config))

    wanted = [d for d in decisions if d.get("decision") in ADD_DECISIONS and d.get("span")]
    ignored = collections.Counter(d.get("decision") for d in decisions if d not in wanted)

    # every span is checked before anything is written
    bad = []
    for d in wanted:
        doc = docs.get(d["id"])
        if doc is None:
            bad.append((d["id"], d["type"], "unknown document"))
        elif d["span"] not in doc["text_input"]:
            bad.append((d["id"], d["type"], d["span"]))
        elif d["type"] not in types:
            bad.append((d["id"], d["type"], "unknown type"))
        elif d["span"] != d["span"].strip() or d["span"][-1] in ".,;:":
            bad.append((d["id"], d["type"], "padded span or terminal punctuation: " + d["span"]))
    if bad:
        print("refusing to write; bad decisions:", bad[:10])
        return 1

    log: List[dict] = []
    skipped: List[dict] = []
    touched = set()
    for d in wanted:
        doc = docs[d["id"]]
        text, output = doc["text_input"], doc.setdefault("output", {})
        spans = output.setdefault(d["type"], [])
        if d["span"] in spans:
            skipped.append({"id": d["id"], "type": d["type"], "span": d["span"], "why": "already labelled"})
            continue
        if fully_covered(text, d["span"], spans):
            skipped.append({"id": d["id"], "type": d["type"], "span": d["span"], "why": "inside a longer span"})
            if not spans:
                del output[d["type"]]
            continue
        spans.append(d["span"])
        touched.add(d["id"])
        log.append({"id": d["id"], "type": d["type"], "old": None, "new": d["span"], "rule": RULE,
                    "spec": d.get("rule", "B6")})
        # B13: a date inside a narrative clause is also a DATE_TIME span of the document
        for date in dates_in(d["span"]):
            held = output.get("DATE_TIME", []) + output.get("DATE_OF_BIRTH", [])
            if date not in held and not fully_covered(text, date, held):
                output.setdefault("DATE_TIME", []).append(date)
                log.append({"id": d["id"], "type": "DATE_TIME", "old": None, "new": date,
                            "rule": RULE + "_date", "spec": "B13"})

    # a shorter span that a new one now covers entirely is redundant
    added = {(c["id"], c["type"], c["new"]) for c in log}
    for doc_id in sorted(touched):
        doc = docs[doc_id]
        pruned_log: List[dict] = []
        doc["output"] = review.prune_redundant_nested(doc["text_input"], doc["output"], pruned_log)
        for p in pruned_log:
            if (doc_id, p["type"], p["old"]) in added:
                # an added span was itself covered: put it back out of the log instead
                log[:] = [c for c in log if not (c["id"] == doc_id and c["type"] == p["type"] and c["new"] == p["old"])]
                skipped.append({"id": doc_id, "type": p["type"], "span": p["old"], "why": "inside a longer span"})
            else:
                log.append({"id": doc_id, **p, "spec": "validate_labels"})

    bad = [(d["id"], t, s) for d in docs.values() for t, v in d["output"].items() for s in v
           if s not in d["text_input"]]
    if bad:
        print("spans that are not substrings:", bad[:5])
        return 1

    changed_files = sorted({origin[i] for i in touched})
    for name in changed_files:
        write_jsonl(os.path.join(args.dir, name), batches[name])
        write_jsonl(os.path.join(args.dir, name.replace(".jsonl", "_labelled.jsonl")),
                    [r for r in batches[name] if r["output"]])
    if log:
        with open(os.path.join(args.dir, "changes.jsonl"), "a", encoding="utf-8") as handle:
            for row in log:
                handle.write(json.dumps(row, ensure_ascii=False) + "\n")

    added_rows = [c for c in log if c["rule"] == RULE]
    print(f"decisions: {len(decisions)} read, {len(wanted)} to add, ignored {dict(ignored)}")
    print(f"added {len(added_rows)} spans in {len(touched)} documents; "
          f"{sum(1 for c in log if c['rule'] == RULE + '_date')} date spans, "
          f"{sum(1 for c in log if c['rule'] == 'covered_by_longer_span')} covered spans dropped; "
          f"{len(skipped)} skipped")
    for s in skipped:
        print("  skipped", s["id"], s["type"], repr(s["span"]), "-", s["why"])
    print("added per type:", dict(collections.Counter(c["type"] for c in added_rows)))

    validator = os.path.join(os.path.dirname(os.path.abspath(__file__)), "validate_labels.py")
    code = 0
    for name in sorted(batches):
        path = os.path.join(args.dir, name.replace(".jsonl", "_labelled.jsonl"))
        proc = subprocess.run([sys.executable, validator, path, "--config", args.types_config],
                              capture_output=True, text=True)
        print(f"validate_labels {os.path.basename(path)}: exit {proc.returncode}")
        if proc.returncode != 0:
            print(proc.stdout[-1500:])
            code = 1
    return code


if __name__ == "__main__":
    sys.exit(main())
