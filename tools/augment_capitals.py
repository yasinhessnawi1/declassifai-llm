"""Add upper-cased copies of a share of the train documents to a processed set.

    python tools/augment_capitals.py --base data/processed_d2_6_pre --out-dir data/processed_d2_6 --share 0.03

Every PERSON string of a chosen document is upper-cased in the text and in the labels (`Per Hansen` -> `PER HANSEN`), so a
tagger sees names in capitals, as in subject lines and forms. Offsets stay valid because only strings of equal length are
changed (a character whose upper case has another length, such as `ß`, drops the document). A document is also dropped
when the change would alter a label of another type than PERSON (a PERSON string that is part of an organisation name, say),
and a copy is kept only when every label string still occurs in the new text. The originals stay; val and test are copied
unchanged. The counts go to the manifest.
"""

from __future__ import annotations

import argparse
import collections
import datetime
import json
import os
import random
import shutil
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import build_training_set as bts  # noqa: E402


def upper_copy(rec: dict):
    """Return (copy, None) or (None, reason)."""
    persons = sorted({s for s in rec["output"].get("PERSON", []) if s}, key=len, reverse=True)
    if not persons:
        return None, "no_person"
    text = rec["text_input"]
    if any(len(p.upper()) != len(p) for p in persons):
        return None, "length_changing_case"
    if all(p == p.upper() for p in persons):
        return None, "already_upper"

    def conv(s: str) -> str:
        for p in persons:
            s = s.replace(p, p.upper())
        return s

    new_text = conv(text)
    if len(new_text) != len(text):
        return None, "length_changed"
    output = {}
    for t, spans in rec["output"].items():
        new = list(dict.fromkeys(conv(s) for s in spans))
        if t not in ("PERSON", "FIELD_LABEL") and new != list(dict.fromkeys(spans)):
            return None, "other_type_changed"
        output[t] = new
    for t, spans in output.items():
        for s in spans:
            if s not in new_text:
                return None, "label_missing_after_change"
    return {**rec, "text_input": new_text, "output": output, "label_source": rec["label_source"]}, None


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--base", required=True)
    ap.add_argument("--out-dir", required=True)
    ap.add_argument("--share", type=float, default=0.03)
    ap.add_argument("--seed", type=int, default=42)
    args = ap.parse_args()
    if os.path.exists(args.out_dir) and os.listdir(args.out_dir):
        raise SystemExit(f"FATAL: {args.out_dir} exists and is not empty")
    os.makedirs(args.out_dir, exist_ok=True)
    read = lambda n: [json.loads(l) for l in open(os.path.join(args.base, n), encoding="utf-8") if l.strip()]
    train = read("train.jsonl")
    target = round(args.share * len(train))
    order = list(range(len(train)))
    random.Random(args.seed).shuffle(order)
    copies, skipped, by_src, persons_changed = [], collections.Counter(), collections.Counter(), 0
    for i in order:
        if len(copies) >= target:
            break
        c, why = upper_copy(train[i])
        if c is None:
            skipped[why] += 1
            continue
        c["augmentation"] = "person_upper"
        copies.append(c)
        by_src[train[i]["label_source"]] += 1
        persons_changed += len(c["output"].get("PERSON", []))
    held = {bts.digest(r["text_input"]) for r in read("test.jsonl")}
    assert not held & {bts.digest(r["text_input"]) for r in copies}
    with open(os.path.join(args.out_dir, "train.jsonl"), "w", encoding="utf-8") as f:
        for r in train + copies:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    for n in ("val.jsonl", "test.jsonl"):
        shutil.copyfile(os.path.join(args.base, n), os.path.join(args.out_dir, n))
    m = json.load(open(os.path.join(args.base, "manifest.json"), encoding="utf-8"))
    m["base_of_augmentation"] = args.base
    m["capitals_augmentation"] = {
        "built_at": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds"), "git": bts.git_state(),
        "share_requested": args.share, "seed": args.seed, "train_documents_before": len(train),
        "copies_added": len(copies), "copies_by_label_source": dict(by_src),
        "person_strings_upper_cased": persons_changed,
        "candidates_skipped_before_target_reached": dict(skipped),
        "note": "copies keep the source and label_source of the original (so annotated copies are upsampled like their originals); "
                "field `augmentation` marks them",
    }
    m["train_documents_final"] = len(train) + len(copies)
    json.dump(m, open(os.path.join(args.out_dir, "manifest.json"), "w", encoding="utf-8"), indent=1, ensure_ascii=False)
    print(f"train {len(train):,} + {len(copies):,} upper-case copies; persons {persons_changed:,}; skipped {dict(skipped)}")


if __name__ == "__main__":
    main()
