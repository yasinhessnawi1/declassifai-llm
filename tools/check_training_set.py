"""Self-check for a training set written by `tools/build_training_set.py`.

Re-derives the held-out sets from the files named in the output directory's manifest and
checks, over the written splits (not over the builder's own bookkeeping):

1. no gold or benchmark document (by digest) in train or val, test is exactly the gold set,
   and train and val share no document;
2. no train or val document is a near-duplicate (5-gram Jaccard >= 0.7) of a gold or
   benchmark document;
3. every example's scope is consistent with its labels: scope inside the taxonomy, label
   types inside the scope, spans verbatim in the text;
4. teacher examples carry exactly the manifest's example scope, and no label of a
   scoped-out type remains in any of them;
5. (needs PyYAML, e.g. `myenv/bin/python`) the chat prompt built from an example names
   exactly its scope and its target holds only scoped types;
6. report, not failure unless `--strict-rates`: per-type span rate of teacher examples vs
   the slice, listing any trusted type outside the band.

Usage:
    myenv/bin/python tools/check_training_set.py --dir data/processed_d2
Exit status 0 only when checks 1-5 pass.
"""

from __future__ import annotations

import argparse
import json
import os
import random
import re
import sys
from typing import List

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import build_training_set as b  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def read(path: str) -> List[dict]:
    """Read a JSONL split."""
    with open(path, encoding="utf-8") as fh:
        return [json.loads(l) for l in fh if l.strip()]


def main() -> int:
    """Run the checks; return the process exit status."""
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--dir", required=True)
    ap.add_argument("--strict-rates", action="store_true")
    ap.add_argument("--chat-config", default=os.path.join(ROOT, "configs/config_v2.yaml"))
    ap.add_argument("--chat-sample", type=int, default=400)
    args = ap.parse_args()
    os.chdir(ROOT)

    manifest = json.load(open(os.path.join(args.dir, "manifest.json"), encoding="utf-8"))
    train, val, test = (read(os.path.join(args.dir, f"{n}.jsonl")) for n in ("train", "val", "test"))
    margs = manifest["args"]
    failures: List[str] = []

    def check(name: str, ok: bool, detail: str = "") -> None:
        print(f"[{'ok' if ok else 'FAIL'}] {name}{(': ' + detail) if detail else ''}")
        if not ok:
            failures.append(name)

    # 1. digests -----------------------------------------------------------------------
    gold_texts, _ = b.load_texts(margs["gold"])
    bench_texts, _ = b.load_texts(margs["benchmark"])
    bench_texts = list(dict.fromkeys(bench_texts))
    gold_d = {b.digest(t) for t in gold_texts}
    held = gold_d | {b.digest(t) for t in bench_texts}
    train_d = [b.digest(r["text_input"]) for r in train]
    val_d = [b.digest(r["text_input"]) for r in val]
    test_d = {b.digest(r["text_input"]) for r in test}
    check("no held-out digest in train", not (held & set(train_d)), f"{len(held & set(train_d))} found")
    check("no held-out digest in val", not (held & set(val_d)), f"{len(held & set(val_d))} found")
    check("test is exactly the gold set", test_d == gold_d, f"{len(test_d)} test vs {len(gold_d)} gold documents")
    check("train and val are disjoint, no repeated document",
          len(set(train_d) | set(val_d)) == len(train_d) + len(val_d),
          f"{len(train_d) + len(val_d) - len(set(train_d) | set(val_d))} repeated")
    print(f"     held-out: {len(gold_d)} gold and {len(held)} gold+benchmark distinct documents")

    # 2. near-duplicates ---------------------------------------------------------------
    if margs.get("no_neardup"):
        print("[skip] near-duplicate check: the build ran with --no-neardup")
    else:
        flagged = b.find_near_duplicates([r["text_input"] for r in train + val], gold_texts + bench_texts)
        check("no train/val document is a near-duplicate of a gold or benchmark document",
              not flagged, f"{len(flagged)} at Jaccard >= {b.NEARDUP_THRESHOLD}")

    # 3 + 4. scopes and labels -----------------------------------------------------------
    taxonomy = set(b.v2_types())
    non_pii = set(b.NON_PII_TYPES)  # FIELD_LABEL: allowed in a scope, not part of the 59-type taxonomy
    bad_scope = bad_keys = bad_span = 0
    for r in train + val + test:
        scope = set(r["types"])
        if not scope <= taxonomy | non_pii:
            bad_scope += 1
        if not set(r["output"]) <= scope:
            bad_keys += 1
        if any(s not in r["text_input"] for v in r["output"].values() for s in v):
            bad_span += 1
    check("every scope is inside the taxonomy", bad_scope == 0, f"{bad_scope} examples")
    check("every label type is inside its example's scope", bad_keys == 0, f"{bad_keys} examples")
    check("every span is verbatim in its text", bad_span == 0, f"{bad_span} examples")

    ts = manifest.get("teacher_scope")
    if ts:
        teacher_ex = [r for r in train + val if r["label_source"] == "teacher"]
        out_types = set(ts["scoped_out"]) - set(ts["corpus_override"])
        check("teacher examples exist", bool(teacher_ex), f"{len(teacher_ex)}")
        check("every teacher example carries exactly the manifest's scope",
              all(r["types"] == ts["example_scope"] for r in teacher_ex))
        check("no scoped-out type in any teacher example's scope",
              not any(set(r["types"]) & out_types for r in teacher_ex))
        leaked = sum(1 for r in teacher_ex if set(r["output"]) & out_types)
        check("no label of a scoped-out type in any teacher example", leaked == 0, f"{leaked} examples")
        check("scope = trusted + override, scoped-out = the rest of the taxonomy",
              set(ts["example_scope"]) - non_pii == set(manifest["trust"]["trusted"]) | set(ts["corpus_override"])
              and set(manifest["trust"]["trusted"]) | set(manifest["trust"]["scoped_out"]) == taxonomy)
        nonteacher_scoped_out = sum(1 for r in train + val if r["label_source"] != "teacher"
                                    for t in r["output"] if t in out_types)
        print(f"     scoped-out types still come from slices/synthetic: {nonteacher_scoped_out} spans there")

    # 5. chat prompts ---------------------------------------------------------------------
    try:
        from src.config_loader import load_config
        from src.prompt_builder import build_chat_messages
        cfg = load_config(args.chat_config)
    except Exception as exc:  # noqa: BLE001 -- PyYAML or the config may be missing under system python
        print(f"[skip] chat prompt check: {type(exc).__name__}: {exc} (run with myenv/bin/python)")
        cfg = None
    if cfg is not None:
        rng = random.Random(0)
        sample = rng.sample(train, min(args.chat_sample, len(train)))
        bad = 0
        for r in sample:
            # The chat (LLM) prompt carries the 59 PII types only; FIELD_LABEL is a tagger type.
            types = [t for t in r["types"] if t not in non_pii]
            output = {k: v for k, v in r["output"].items() if k not in non_pii}
            msgs = build_chat_messages(r["text_input"], output, cfg, types)
            listed = set(re.findall(r"^- ([A-Z_]+):", msgs[1]["content"], flags=re.M))
            target = json.loads(msgs[2]["content"])
            if (listed and listed != set(types)) or not set(target) <= set(types) \
                    or output != target:
                bad += 1
        check(f"chat prompt names exactly the scope and the target equals the labels ({len(sample)} sampled)",
              bad == 0, f"{bad} bad")

    # 6. rates ----------------------------------------------------------------------------
    rates = manifest.get("span_rates_vs_slice")
    if rates:
        sliced = b.load_annotated(margs["slice"], "slice")
        teacher_ex = [r for r in train + val if r["label_source"] == "teacher"]
        fresh = b.rate_check(teacher_ex, sliced, manifest["trust"]["trusted"])
        out = {t: v["ratio"] for t, v in fresh.items() if not v["in_band"]}
        same = all(abs(fresh[t]["spans_per_doc"] - rates["teacher_examples"][t]["spans_per_doc"]) < 1e-3
                   for t in fresh)
        check("manifest's span rates match the written files", same)
        print(f"     trusted types' teacher-example rate vs slice outside {b.TRUST_BAND}: {out or 'none'}"
              f" ({len(fresh)} types checked)")
        if args.strict_rates and out:
            failures.append("rates")

    print("\n" + ("ALL CHECKS PASSED" if not failures else f"FAILED: {failures}"))
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
