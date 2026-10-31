"""A logged post-pass over labelled documents: the two naturalness fixes that are deterministic edits of the text.

* `født <national id>` is written with its own word (`gendoc_naturalness.rewrite_birth_cue`): `er født
  13090389143` becomes `har fødselsnummer 13090389143`, `, født 13090389143` becomes `, fødselsnummer
  13090389143`, and the same for Nynorsk `fødd`. A six-digit `ddmmyy`, a date and any other number after `født`
  stay as they are.
* a cast parenthetical with role, gender or age (`(vitne til hendelsen; kvinne, 17 år)`) is kept at its first
  occurrence and taken out of every later one (`strip_repeated_cast_parentheticals`).

Neither edit changes a labelled value: the labels of a document are copied as they are, and every span is
checked to still be an exact substring of the new text. The input files are read, never written; the edited
copies, a log of every change and a report go to `--out`.

    python tools/postpass_naturalness.py --in data/synthetic/bench_v3/benchmark_batch_00000_labelled.jsonl \\
        data/synthetic/bench_v3/benchmark_batch_00000.jsonl --out data/synthetic/postpass_20261031

A file without `text_input` (the meta file) is copied unchanged.
"""

from __future__ import annotations

import argparse
import collections
import json
import os
import re
import sys
from typing import Dict, List, Sequence

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import gendoc_naturalness as natural  # noqa: E402
from validate_labels import load_types, validate_record  # noqa: E402

_FNR_RE = re.compile(r"\b\d{11}\b")


def postpass_text(text: str, national_ids: Sequence[str]) -> Dict[str, object]:
    """Apply both edits to one document text.

    Args:
        text: The document.
        national_ids: The document's labelled NATIONAL_ID values; when empty, any eleven-digit run after `født` is
            rewritten.

    Returns:
        `{"text", "changes"}`: the new text and one `{"rule", "before", "after"}` per edit.
    """
    changes: List[dict] = []
    new, birth = natural.rewrite_birth_cue(text, national_ids)
    for c in birth:
        changes.append({"rule": "birth_cue_to_national_id", "before": c["from"], "after": c["to"]})
    new, removed = natural.strip_repeated_cast_parentheticals(new)
    for r in removed:
        changes.append({"rule": "repeated_cast_parenthetical", "before": r, "after": ""})
    return {"text": new, "changes": changes}


def postpass_file(path: str, out_dir: str, types: Sequence[str]) -> Dict[str, object]:
    """Edit one JSONL file into `out_dir`; returns its counts, the change log and the validation problems."""
    rows = [json.loads(line) for line in open(path, encoding="utf-8") if line.strip()]
    base = os.path.basename(path)
    log: List[dict] = []
    problems: List[dict] = []
    out_rows = []
    changed = 0
    for row in rows:
        if "text_input" not in row:
            out_rows.append(row)
            continue
        ids = (row.get("output") or {}).get("NATIONAL_ID", [])
        res = postpass_text(row["text_input"], ids)
        if res["changes"]:
            changed += 1
            for c in res["changes"]:
                log.append({"file": base, "id": row.get("id"), **c})
        new_row = {**row, "text_input": res["text"]}
        out_rows.append(new_row)
        if "output" in new_row:
            for p in validate_record(new_row, list(types)):
                problems.append({"file": base, "id": row.get("id"), **{k: p[k] for k in p if k != "fix"}})
    os.makedirs(out_dir, exist_ok=True)
    with open(os.path.join(out_dir, base), "w", encoding="utf-8") as handle:
        for row in out_rows:
            handle.write(json.dumps(row, ensure_ascii=False) + "\n")
    return {"file": base, "documents": len(rows), "documents_changed": changed, "log": log, "problems": problems}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--in", dest="inputs", nargs="+", required=True, help="labelled JSONL file(s) to edit")
    parser.add_argument("--out", required=True, help="directory for the edited copies, changes.jsonl and the report")
    parser.add_argument("--types-config", default="data/synthetic/types_config.yaml")
    args = parser.parse_args()
    for path in args.inputs:
        if os.path.abspath(os.path.dirname(path)) == os.path.abspath(args.out):
            print(f"refusing to write next to the input: {path}")
            return 2
    types = load_types(args.types_config)
    results = [postpass_file(path, args.out, types) for path in args.inputs]
    log = [c for r in results for c in r["log"]]
    with open(os.path.join(args.out, "changes.jsonl"), "w", encoding="utf-8") as handle:
        for c in log:
            handle.write(json.dumps(c, ensure_ascii=False) + "\n")
    report = {
        "files": [{k: r[k] for k in ("file", "documents", "documents_changed")} | {"validation_problems": len(r["problems"])}
                  for r in results],
        "changes_by_rule": dict(collections.Counter(c["rule"] for c in log)),
        "documents_changed_by_rule": {
            rule: len({(c["file"], c["id"]) for c in log if c["rule"] == rule}) for rule in {c["rule"] for c in log}},
        "validation_problems": [p for r in results for p in r["problems"]][:50],
    }
    with open(os.path.join(args.out, "postpass_report.json"), "w", encoding="utf-8") as handle:
        json.dump(report, handle, ensure_ascii=False, indent=2)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 1 if any(r["problems"] for r in results) else 0


if __name__ == "__main__":
    sys.exit(main())
