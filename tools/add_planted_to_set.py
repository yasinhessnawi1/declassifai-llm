"""Add generated (planted) documents to an existing processed set without touching what is already in it.

    python tools/add_planted_to_set.py --base data/processed_d2_2 --out-dir data/processed_d2_4 \
        --synthetic 'a13_t5/gen_r*/synthetic_batch_*_labelled.jsonl' \
        --benchmark 'data/synthetic/bench_v3/benchmark_batch_*.jsonl' ...

The base set's val and test files are copied byte for byte and its train documents stay as they are, in the same order; the
generated documents are appended to train. A rebuild with tools/build_training_set.py would reshuffle the pool and move
documents between train and val, which would confound a before/after comparison with the data change.

Held out as in build_training_set.py: a generated document is dropped when its text equals a gold or benchmark document, or when
its word 5-gram Jaccard similarity to one reaches 0.7. Every document of the base's test file (the gold) and of every
--benchmark file counts as held. The generated documents must come from the generator's training partition
(`--dataset train`); that is checked by tools/check_dataset_leakage.py, which the caller runs on the result.
"""

from __future__ import annotations

import argparse
import collections
import hashlib
import json
import os
import shutil
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import build_training_set as bts  # noqa: E402


def read(path):
    return [json.loads(l) for l in open(path, encoding="utf-8") if l.strip()]


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--base", required=True)
    ap.add_argument("--out-dir", required=True)
    ap.add_argument("--synthetic", nargs="+", required=True)
    ap.add_argument("--benchmark", nargs="+", required=True)
    args = ap.parse_args()
    if os.path.exists(args.out_dir) and os.listdir(args.out_dir):
        raise SystemExit(f"FATAL: {args.out_dir} exists and is not empty")
    os.makedirs(args.out_dir, exist_ok=True)

    base_train = read(os.path.join(args.base, "train.jsonl"))
    base_val = read(os.path.join(args.base, "val.jsonl"))
    base_test = read(os.path.join(args.base, "test.jsonl"))
    assert not any(r.get("label_source") == "synthetic" for r in base_train + base_val), "base already holds generated documents"

    planted = bts.load_annotated(args.synthetic, "synthetic", True)
    bench_texts, bench_files = bts.load_texts(args.benchmark)
    bench_texts = list(dict.fromkeys(bench_texts))
    if not bench_texts:
        raise SystemExit("FATAL: --benchmark matched no documents")
    held_texts = [r["text_input"] for r in base_test] + bench_texts
    held_digests = {bts.digest(t) for t in held_texts}

    seen, kept, dropped = set(), [], collections.Counter()
    for r in planted:
        d = bts.digest(r["text_input"])
        if d in held_digests:
            dropped["digest"] += 1
        elif d in seen:
            dropped["duplicate"] += 1
        else:
            seen.add(d); kept.append(r)
    flagged = bts.find_near_duplicates([r["text_input"] for r in kept], held_texts)
    examples = [{"id": kept[j]["source"], "similarity": s} for j, s in sorted(flagged.items(), key=lambda kv: -kv[1])[:10]]
    dropped["near_duplicate_of_held"] += len(flagged)
    kept = [r for j, r in enumerate(kept) if j not in flagged]
    # planted against the existing training documents too: a near copy of one adds nothing and would hide in the count
    flagged_train = bts.find_near_duplicates([r["text_input"] for r in kept], [r["text_input"] for r in base_train])
    dropped["near_duplicate_of_train"] += len(flagged_train)
    kept = [r for j, r in enumerate(kept) if j not in flagged_train]

    held_all = held_digests
    for name, split in (("train", base_train + kept), ("val", base_val)):
        overlap = held_all & {bts.digest(r["text_input"]) for r in split}
        if overlap:
            raise SystemExit(f"FATAL: {len(overlap)} held-out documents in {name}")

    with open(os.path.join(args.out_dir, "train.jsonl"), "w", encoding="utf-8") as f:
        for r in base_train + kept:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    shutil.copyfile(os.path.join(args.base, "val.jsonl"), os.path.join(args.out_dir, "val.jsonl"))
    shutil.copyfile(os.path.join(args.base, "test.jsonl"), os.path.join(args.out_dir, "test.jsonl"))

    spans = collections.Counter()
    docs_with = collections.Counter()
    for r in kept:
        for t, v in r["output"].items():
            spans[t] += len(v); docs_with[t] += 1
    base_manifest = json.load(open(os.path.join(args.base, "manifest.json"), encoding="utf-8"))
    manifest = {
        "built_at": bts.datetime.datetime.now(bts.datetime.timezone.utc).isoformat(timespec="seconds"),
        "base": args.base, "git": bts.git_state(),
        "base_manifest_counts": base_manifest.get("counts"),
        "planted": {"files": bts.source_record(bts.expand(args.synthetic), len(planted)),
                    "documents_read": len(planted), "documents_added": len(kept), "dropped": dict(dropped),
                    "highest_held_similarity_dropped": examples,
                    "spans_added_by_type": dict(sorted(spans.items(), key=lambda kv: -kv[1])),
                    "documents_with_type": dict(docs_with)},
        "held_out_against": {"gold_test_documents": len(base_test), "benchmark_documents": len(bench_texts),
                             "benchmark_files": len(bench_files), "neardup_threshold": bts.NEARDUP_THRESHOLD},
        "train_documents": len(base_train) + len(kept), "val_documents": len(base_val), "test_documents": len(base_test),
        "upsample_note": "the tagger trains every record whose source is not 'corpus' three times (tagger.py train --upsample 3); "
                         "planted documents therefore count three times",
    }
    json.dump(manifest, open(os.path.join(args.out_dir, "manifest.json"), "w", encoding="utf-8"), indent=1, ensure_ascii=False)
    print(f"base train {len(base_train):,} + planted {len(kept):,} (read {len(planted):,}, dropped {dict(dropped)}) -> {args.out_dir}")
    print("spans added:", dict(sorted(spans.items(), key=lambda kv: -kv[1])))


if __name__ == "__main__":
    main()
