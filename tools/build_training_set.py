"""Assemble train/val/test from sources that must not be mixed carelessly.

The training data comes from several places of very different quality:

* **The gold sets** (gold_v2 400 + gold2_v2 200 documents) -- annotated to spec and
  adjudicated. This is the measuring stick. They go to **test** and nowhere else.
* **The relabel slices** (slice_v2 1,000 + slice2_v2 500 documents) -- annotated to the
  same spec in a single pass. Full v2 supervision, and the only fully human source for
  the types the corpus gets wrong or never had.
* **Teacher labels** (`--teacher`, ~27.7k documents) -- the fine-tuned teacher model's
  labels for the corpus, all 59 types asked per document, an empty list meaning "none
  found". Used per type: a type is *trusted* only where its measured span rate matches the
  length-matched slice (see `trust_table`); every other type is scoped out of every
  teacher example, so the example neither asks for it nor teaches that it is absent.
* **The cleaned legacy corpus** (`--corpus`) -- Gemini's labels, converted to v2 names.
  Scored against the gold set it reaches 0.966 relaxed F1 on seven legacy types and
  0.26-0.55 on five others. Without `--teacher`, only the v2 images of the trusted types
  (`v2_schema.CORPUS_TRUSTED`) are taken from it. With `--teacher`, it is not a source of
  examples; `--corpus-override` can replace the teacher's labels for chosen types.
* **Generated documents** (optional, `--synthetic`) -- from the synthetic generator,
  already in v2. Their annotation scope is taken from a record's own `types` field when
  it has one, otherwise all v2 types.

Two failure modes this script exists to prevent:

1. **Leaking held-out documents into training.** `src/data_processor.py` splits by random
   shuffle. Pointed at a merged file it would put most of the gold documents in
   train, and the resulting test score would measure memorisation. Splits here are
   assigned by source and then asserted disjoint by text digest, because the corpus
   physically contains the gold and slice documents. Held out of train and val: every
   gold document, every benchmark document (`--benchmark`), and every document whose
   word 5-gram Jaccard similarity to one of those reaches 0.7 (the generator's own
   near-duplicate threshold).

2. **Teaching absence that was never annotated.** A teacher example that carries no
   ECONOMIC_STATUS spans -- not because the document has none, but because the teacher
   misses a third of them -- would train the model to stay silent. Instead each example
   declares the type list it was annotated against, and the prompt names only those types.

Output: `train.jsonl`, `val.jsonl`, `test.jsonl` (records `{text_input, output, types,
source, label_source}`; `python main.py prepare` turns them into chat format and
up-weights every record whose `source` is not "corpus", i.e. the slices), and
`manifest.json`.

Usage:
    python tools/build_training_set.py --out-dir data/processed          # D1 behaviour
    python tools/build_training_set.py --out-dir data/processed_d2 \\
        --teacher data/corpus_v2_teacher/labels_all.jsonl
"""

from __future__ import annotations

import argparse
import collections
import datetime
import glob
import hashlib
import json
import math
import os
import random
import re
import subprocess
import sys
from typing import Dict, Iterable, List, Optional, Sequence, Set, Tuple

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from clean_corpus import RELIABLE_TYPES, clean  # noqa: E402
from qa_teacher_labels import rates  # noqa: E402
from v2_schema import CORPUS_ANNOTATED, CORPUS_TRUSTED, NON_PII_TYPES, v2_types  # noqa: E402
import field_labels  # noqa: E402

V2_TYPES = set(v2_types())
# What an annotated file may carry: the 59 PII types and the non-PII ones (FIELD_LABEL, B45).
ANNOTATED_TYPES = V2_TYPES | set(NON_PII_TYPES)

# A type is trusted on the teacher's labels when it occurs at least this often per
# document and its rate is within this band of the length-matched slice.
TRUST_MIN_RATE = 0.02
TRUST_BAND = (0.85, 1.15)
NEARDUP_THRESHOLD = 0.7
NGRAM = 5
# Applied downstream (tagger --upsample, config dataset.upsample_annotated) to every
# record whose source is not "corpus"; recorded in the manifest, not applied here.
SLICE_UPSAMPLE_NOTE = 3

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def digest(text: str) -> str:
    """Return the md5 digest of a document's text."""
    return hashlib.md5(text.encode()).hexdigest()


# -- files and hashes ---------------------------------------------------------------

def expand(patterns: Sequence[str]) -> List[str]:
    """Return the sorted files matched by glob patterns, without duplicates."""
    seen, files = set(), []
    for pattern in patterns:
        for path in sorted(glob.glob(pattern)):
            if path not in seen:
                seen.add(path)
                files.append(path)
    return files


def sha256_file(path: str) -> str:
    """Return the sha256 of a file's bytes."""
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def source_record(files: Sequence[str], docs: int) -> dict:
    """Describe a source for the manifest: its files, one combined hash, document count."""
    outer = hashlib.sha256()
    for path in files:
        outer.update(f"{path}\t{sha256_file(path)}\n".encode())
    return {"files": len(files), "sha256": outer.hexdigest(), "documents": docs,
            "paths": list(files) if len(files) <= 8 else [files[0], "...", files[-1]],
            "git": paths_git(files)}


def git_state() -> dict:
    """Return the repository's HEAD commit and whether tracked files differ from it."""
    def run(*cmd: str) -> str:
        return subprocess.run(["git", "-C", ROOT, *cmd], capture_output=True, text=True).stdout.strip()
    return {"commit": run("rev-parse", "HEAD"), "branch": run("rev-parse", "--abbrev-ref", "HEAD"),
            "dirty_tracked_files": [l[3:] for l in run("status", "--porcelain", "--untracked-files=no").splitlines()]}


def paths_git(files: Sequence[str]) -> dict:
    """Return the last commit that touched these files, and the ones that differ from it."""
    def run(*cmd: str) -> str:
        return subprocess.run(["git", "-C", ROOT, *cmd], capture_output=True, text=True).stdout.strip()
    if not files:
        return {}
    dirty = [l[3:] for l in run("status", "--porcelain", "--", *files).splitlines()]
    return {"last_commit": run("log", "-1", "--format=%h %cd %s", "--date=short", "--", *files),
            "files_changed_since_commit": dirty}


# -- readers ------------------------------------------------------------------------

def load_annotated(patterns: List[str], label_source: str = "annotated",
                   keep_non_pii: bool = True) -> List[dict]:
    """Read v2 annotation files (gold, slice or generated).

    A type outside the v2 taxonomy is a hard error: it means a file was written
    against an old schema and would silently teach the wrong label set.

    Args:
        patterns: Glob patterns for JSONL files of `{id, text_input, output[, types]}`.
        label_source: Tag stored on each record (`slice`, `synthetic`, `gold`).
        keep_non_pii: Keep the non-PII types (FIELD_LABEL) of the files; False drops them, which
            rebuilds a set as it was before FIELD_LABEL existed.

    Returns:
        Records carrying their annotation scope: the record's own `types` if present,
        else all v2 types.
    """
    records = []
    for path in expand(patterns):
        for line in open(path, encoding="utf-8"):
            line = line.strip()
            if not line:
                continue
            record = json.loads(line)
            output = {k: v for k, v in (record.get("output") or {}).items()
                      if v and (keep_non_pii or k not in NON_PII_TYPES)}
            unknown = set(output) - ANNOTATED_TYPES
            if unknown:
                raise SystemExit(f"FATAL: {path} {record.get('id')}: types not in the v2 "
                                 f"taxonomy: {sorted(unknown)}")
            scope = record.get("types") or sorted(ANNOTATED_TYPES if keep_non_pii else V2_TYPES)
            records.append({
                "text_input": record["text_input"],
                "output": output,
                "types": sorted(scope),
                "source": record.get("id", "?"),
                "label_source": label_source,
            })
    return records


def load_texts(patterns: List[str]) -> Tuple[List[str], List[str]]:
    """Read the `text_input` of every record in files matched by the patterns.

    Run-metadata files (`*_meta.jsonl`) and lines without a `text_input` are skipped.

    Returns:
        (texts, files).
    """
    texts, files = [], [f for f in expand(patterns) if not f.endswith("_meta.jsonl")]
    for path in files:
        for line in open(path, encoding="utf-8"):
            line = line.strip()
            if line:
                text = json.loads(line).get("text_input")
                if text:
                    texts.append(text)
    return texts, files


def load_teacher(path: str) -> Tuple[List[dict], dict]:
    """Read teacher labels `{digest, text_input, output:{TYPE:[spans]}}`.

    Types outside the taxonomy are a hard error. Spans that are not a substring of the
    document are dropped and counted. A repeated digest keeps its first line.

    Returns:
        (records with `output` limited to non-empty types, counts).
    """
    out, seen = [], set()
    counts = collections.Counter()
    for line in open(path, encoding="utf-8"):
        line = line.strip()
        if not line:
            continue
        record = json.loads(line)
        text = record["text_input"]
        dg = digest(text)
        if record.get("digest") not in (None, dg):
            raise SystemExit(f"FATAL: teacher record digest does not match its text: {record.get('digest')}")
        if dg in seen:
            counts["repeated_digest_dropped"] += 1
            continue
        seen.add(dg)
        unknown = set(record["output"]) - V2_TYPES
        if unknown:
            raise SystemExit(f"FATAL: teacher record {dg}: types not in the taxonomy: {sorted(unknown)}")
        output = {}
        for etype, spans in record["output"].items():
            kept = []
            for span in dict.fromkeys(s for s in spans if isinstance(s, str) and s.strip()):
                if span in text:
                    kept.append(span)
                else:
                    counts["non_verbatim_spans_dropped"] += 1
            if kept:
                output[etype] = kept
        out.append({"text_input": text, "output": output, "digest": dg})
        counts["documents"] += 1
        counts["spans"] += sum(len(v) for v in output.values())
    return out, dict(counts)


# -- per-type trust -----------------------------------------------------------------

def trust_table(teacher: List[dict], slice_recs: List[dict], types: Sequence[str],
                scope_out: Sequence[str] = ()) -> dict:
    """Decide, per type, whether the teacher's labels can be trusted as positives and negatives.

    The method is `qa_teacher_labels`: spans per document in the teacher labels against the
    slice documents inside the teacher's length range. A type is trusted when the teacher
    labels it at least TRUST_MIN_RATE spans per document and its rate is within TRUST_BAND of
    the slice's. The ratio is also given against slice_v2 alone, and with a 95% interval
    from the slice's span count (the teacher side has thousands of documents).

    Args:
        teacher: Teacher records.
        slice_recs: Human-annotated slice records.
        types: The types to decide on.
        scope_out: Types scoped out by choice even where the rule trusts them; they are
            marked untrusted with the reason, and the rule's own verdict is kept in `trusted_by_rule`.

    Returns:
        `{reference, thresholds, table, trusted, scoped_out}`.
    """
    lengths = [len(r["text_input"]) for r in teacher]
    lo, hi = min(lengths), max(lengths)
    matched = [r for r in slice_recs if lo <= len(r["text_input"]) <= hi]
    matched_v1 = [r for r in matched if r["source"].startswith("X")]
    rt, rs, rs1 = rates(teacher), rates(matched), rates(matched_v1)
    n_slice = len(matched)
    table = {}
    for etype in types:
        s, t = rs.get(etype, (0.0, 0.0))[0], rt.get(etype, (0.0, 0.0))[0]
        s1 = rs1.get(etype, (0.0, 0.0))[0]
        ratio = t / s if s else None
        ratio1 = t / s1 if s1 else None
        n_sp = round(s * n_slice)
        ci = None
        if ratio and n_sp > 0:
            f = math.exp(1.96 / math.sqrt(n_sp))
            ci = [round(ratio / f, 3), round(ratio * f, 3)]
        if t < TRUST_MIN_RATE:
            trusted, why = False, f"teacher rate {t:.4f} < {TRUST_MIN_RATE}"
        elif ratio is None:
            trusted, why = False, "no slice spans to compare with"
        elif not TRUST_BAND[0] <= ratio <= TRUST_BAND[1]:
            trusted, why = False, f"ratio {ratio:.2f} outside {TRUST_BAND[0]}-{TRUST_BAND[1]}"
        else:
            trusted, why = True, "ok"
        by_rule = trusted
        if trusted and etype in scope_out:
            trusted, why = False, "scoped out explicitly (--scope-out); trusted by the rule"
        table[etype] = {
            "teacher_spans_per_doc": round(t, 4), "slice_spans_per_doc": round(s, 4),
            "slice_spans": n_sp, "ratio": None if ratio is None else round(ratio, 3),
            "ratio_ci95": ci, "ratio_slice_v2_only": None if ratio1 is None else round(ratio1, 3),
            "trusted": trusted, "trusted_by_rule": by_rule, "reason": why,
        }
    return {
        "method": "tools/qa_teacher_labels.py rates(): distinct spans per document; teacher docs "
                  "vs slice documents inside the teacher's character-length range",
        "thresholds": {"min_teacher_spans_per_doc": TRUST_MIN_RATE, "ratio_band": list(TRUST_BAND)},
        "scope_out_explicit": sorted(scope_out),
        "reference": {"teacher_documents": len(teacher), "length_range_chars": [lo, hi],
                      "slice_documents": n_slice, "slice_v2_documents": len(matched_v1),
                      "slice_sets": "slice_v2 + slice2_v2 (annotator1 files)"},
        "table": table,
        "trusted": [t for t in types if table[t]["trusted"]],
        "scoped_out": [t for t in types if not table[t]["trusted"]],
    }


def rate_check(examples: List[dict], slice_recs: List[dict], types: Sequence[str]) -> dict:
    """Spans per document of `examples` against the length-matched slice, per type.

    Only examples whose scope contains the type count, so a scoped-out type never dilutes
    the rate. Returns `{type: {examples, spans_per_doc, slice_spans_per_doc, ratio, in_band}}`.
    """
    out = {}
    lengths = [len(r["text_input"]) for r in examples]
    lo, hi = min(lengths), max(lengths)
    rs = rates([r for r in slice_recs if lo <= len(r["text_input"]) <= hi])
    for etype in types:
        scoped = [r for r in examples if etype in r["types"]]
        if not scoped:
            continue
        spans = sum(len(set(r["output"].get(etype, ()))) for r in scoped) / len(scoped)
        s = rs.get(etype, (0.0, 0.0))[0]
        ratio = spans / s if s else None
        out[etype] = {"examples": len(scoped), "spans_per_doc": round(spans, 4),
                      "slice_spans_per_doc": round(s, 4),
                      "ratio": None if ratio is None else round(ratio, 3),
                      "in_band": ratio is not None and TRUST_BAND[0] <= ratio <= TRUST_BAND[1]}
    return out


# -- near-duplicate holdout ---------------------------------------------------------

def word_ngrams(text: str, n: int = NGRAM) -> Set[int]:
    """Hashed lowercase word n-grams (same tokenisation as the generator's G6 gate)."""
    words = re.findall(r"\w+", text.lower())
    if len(words) < n:
        return {hash(tuple(words))} if words else set()
    return {hash(tuple(words[i:i + n])) for i in range(len(words) - n + 1)}


def find_near_duplicates(candidates: Sequence[str], held: Sequence[str],
                         threshold: float = NEARDUP_THRESHOLD) -> Dict[int, float]:
    """Find candidate documents whose 5-gram Jaccard similarity to a held-out one is >= threshold.

    Exact, not approximate: prefix filtering over n-grams ordered rarest first. Two sets with
    Jaccard >= t overlap in at least t*max(|A|,|B|) elements, so they share one of the first
    |X| - ceil(t|X|) + 1 elements of each set's rarity ordering; only those pairs are compared.

    Returns:
        `{candidate index: highest similarity found}` for the flagged candidates.
    """
    held_sets = [word_ngrams(t) for t in held]
    cand_sets = [word_ngrams(t) for t in candidates]
    freq: collections.Counter = collections.Counter()
    for s in held_sets:
        freq.update(s)
    for s in cand_sets:
        freq.update(s)

    def prefix(s: Set[int]) -> List[int]:
        k = max(1, len(s) - math.ceil(threshold * len(s)) + 1)
        return sorted(s, key=lambda g: (freq[g], g))[:k]

    index: Dict[int, List[int]] = collections.defaultdict(list)
    for i, s in enumerate(held_sets):
        for g in prefix(s):
            index[g].append(i)
    flagged = {}
    for j, s in enumerate(cand_sets):
        if not s:
            continue
        best = 0.0
        pool: Set[int] = set()
        for g in prefix(s):
            pool.update(index.get(g, ()))
        for i in pool:
            union = len(s | held_sets[i])
            best = max(best, len(s & held_sets[i]) / union if union else 0.0)
        if best >= threshold:
            flagged[j] = round(best, 3)
    return flagged


# -- old corpus labels vs teacher on a held-out slice sample --------------------------

def _match(pred: Set[str], gold: Set[str], lenient: bool) -> Tuple[int, int, int]:
    """Return (true positives, false positives, false negatives) for one type in one document."""
    if not lenient:
        tp = len(pred & gold)
        return tp, len(pred) - tp, len(gold) - tp
    tp_pred = sum(1 for p in pred if any(p in g or g in p for g in gold))
    tp_gold = sum(1 for g in gold if any(p in g or g in p for p in pred))
    return tp_gold, len(pred) - tp_pred, len(gold) - tp_gold


def compare_label_sources(slice_recs: List[dict], teacher_files: Sequence[str], corpus_path: str,
                          types: Sequence[str]) -> dict:
    """Do the old corpus labels beat the teacher, per type, on slice documents? (gold is not used)

    The teacher labels the corpus, not the slices, so the only slice documents with teacher
    labels are those it labelled early and that were drawn into slice2 afterwards. Those
    documents (the shortest of the corpus) are the sample. Both label sources are scored
    against the slice's human labels: exact span match and lenient match (one span contains
    the other), per type, over the sample. Slice2 was never trained on by the teacher.

    Returns:
        Per-type tp/fp/fn and F1 for both sources, the sample size and a verdict per type.
    """
    slice_by = {digest(r["text_input"]): r for r in slice_recs}
    early: Dict[str, dict] = {}
    for path in teacher_files:
        for line in open(path, encoding="utf-8"):
            line = line.strip()
            if not line:
                continue
            record = json.loads(line)
            dg = record.get("digest") or digest(record["text_input"])
            if dg in slice_by and dg not in early:
                early[dg] = record["output"]
    cleaned, _ = clean(corpus_path, None)
    old_by = {digest(r["text_input"]): r["output"] for r in cleaned}

    def f1(tp: int, fp: int, fn: int) -> float:
        return round(2 * tp / (2 * tp + fp + fn), 3) if (2 * tp + fp + fn) else 0.0

    result = {}
    for etype in types:
        row: Dict[str, dict] = {}
        for name, getter, docs in (
            ("teacher_sample", lambda dg: early[dg].get(etype, ()), list(early)),
            ("old_corpus_sample", lambda dg: old_by.get(dg, {}).get(etype, ()), list(early)),
            ("old_corpus_all_slice", lambda dg: old_by.get(dg, {}).get(etype, ()), list(slice_by)),
        ):
            counts = {"exact": [0, 0, 0], "lenient": [0, 0, 0]}
            for dg in docs:
                gold = set(slice_by[dg]["output"].get(etype, ()))
                pred = {s for s in getter(dg) if isinstance(s, str)}
                for kind in counts:
                    for i, v in enumerate(_match(pred, gold, kind == "lenient")):
                        counts[kind][i] += v
            row[name] = {"documents": len(docs),
                         **{f"{k}_tp_fp_fn": v for k, v in counts.items()},
                         "f1_exact": f1(*counts["exact"]), "f1_lenient": f1(*counts["lenient"])}
        gold_spans = sum(len(set(slice_by[dg]["output"].get(etype, ()))) for dg in early)
        if not gold_spans and not row["teacher_sample"]["exact_tp_fp_fn"][1] \
                and not row["old_corpus_sample"]["exact_tp_fp_fn"][1]:
            continue
        delta = row["old_corpus_sample"]["f1_lenient"] - row["teacher_sample"]["f1_lenient"]
        row["gold_spans_in_sample"] = gold_spans
        row["old_minus_teacher_f1_lenient"] = round(delta, 3)
        row["verdict"] = ("old corpus better" if delta >= 0.02 and gold_spans >= 10
                          else "teacher better" if delta <= -0.02 and gold_spans >= 10
                          else "tie or too few spans (<10)")
        result[etype] = row
    return {"sample_documents": len(early),
            "sample_note": "slice2 documents the teacher labelled early (shortest-first), hence short "
                           "and template-heavy; the teacher never trained on slice2; gold not used",
            "types": result}


# -- main ---------------------------------------------------------------------------

def parse_override(value: str) -> Set[str]:
    """Parse --corpus-override: `none`, `trusted`, or a comma list of v2 types."""
    if value == "none":
        return set()
    if value == "trusted":
        return set(CORPUS_TRUSTED)
    types = {t.strip() for t in value.split(",") if t.strip()}
    if types - V2_TYPES:
        raise SystemExit(f"FATAL: --corpus-override: not v2 types: {sorted(types - V2_TYPES)}")
    return types


def main() -> None:
    """CLI entry point."""
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--gold", nargs="*", default=["data/gold_v2/batch_*_gold.jsonl", "data/gold2_v2/batch_*_gold.jsonl"])
    parser.add_argument("--slice", nargs="*", default=["data/slice_v2/batch_*_annotator1.jsonl", "data/slice2_v2/batch_*_annotator1.jsonl"])
    parser.add_argument("--benchmark", nargs="*", default=["data/synthetic/archive/bench_20261027_v1/benchmark_batch_*.jsonl",
                                 "data/synthetic/archive/bench_20261027_v1_relabelled/benchmark_batch_*.jsonl",
                                 "/home/coder/data/opus_bench/final/gold_120.jsonl"],
                        help="benchmark documents to hold out (digest and near-duplicate); "
                             "files without text (run metadata) are skipped")
    parser.add_argument("--synthetic", nargs="*", default=[],
                        help="generated v2 documents for train (off by default)")
    parser.add_argument("--teacher", default=None,
                        help="teacher labels JSONL {digest, text_input, output:{type:[spans]}}")
    parser.add_argument("--teacher-sample", nargs="*",
                        default=["data/corpus_v2_teacher/labels.jsonl",
                                 "data/corpus_v2_teacher/labels_remote_half1.jsonl",
                                 "data/kaggle_out/run*/labels_*.jsonl"],
                        help="raw teacher outputs searched for slice documents, for the old-corpus-vs-"
                             "teacher comparison")
    parser.add_argument("--corpus-override", default="none",
                        help="with --teacher: v2 types (comma list, or `trusted`) whose teacher labels "
                             "are replaced by the cleaned legacy corpus labels; default none")
    parser.add_argument("--scope-out", default="",
                        help="with --teacher: comma list of v2 types to scope out of every teacher example "
                             "even though the trust rule passes them (recorded in the manifest)")
    parser.add_argument("--field-labels", action="store_true",
                        help="build with FIELD_LABEL (B45): keep it in the annotated files and add it to every "
                             "teacher example with tools/field_labels.py (value need not be labelled, since "
                             "the teacher labels only some types) and to the example scope. Without the flag "
                             "FIELD_LABEL is dropped from the annotated files and the set is the one built "
                             "before the type existed")
    parser.add_argument("--corpus", default="data/combined_data.jsonl")
    parser.add_argument("--out-dir", default="data/processed")
    parser.add_argument(
        "--corpus-types", choices=["reliable", "all", "none"], default="reliable",
        help="without --teacher: which of the legacy corpus's types to trust (default: the v2 "
             "images of the legacy types scoring >=0.91)",
    )
    parser.add_argument("--corpus-max", type=int, default=None,
                        help="cap the corpus/teacher documents taken (random, seeded), e.g. for a "
                             "first run that has to fit in a day of GPU time")
    parser.add_argument("--no-neardup", action="store_true", help="skip the near-duplicate holdout")
    parser.add_argument("--skip-compare", action="store_true",
                        help="skip the old-corpus-vs-teacher comparison on the slice sample")
    parser.add_argument("--val-share", type=float, default=0.05)
    parser.add_argument("--seed", type=int, default=42)
    args = parser.parse_args()
    os.makedirs(args.out_dir, exist_ok=True)
    manifest: dict = {"built_at": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds"),
                      "git": git_state(), "seed": args.seed,
                      "args": {k: v for k, v in vars(args).items()}}

    # -- sources and the held-out sets -------------------------------------------------
    gold = load_annotated(args.gold, "gold", args.field_labels)
    sliced = load_annotated(args.slice, "slice", args.field_labels)
    synthetic = load_annotated(args.synthetic, "synthetic", args.field_labels) if args.synthetic else []
    bench_texts, bench_files = load_texts(args.benchmark)
    bench_texts = list(dict.fromkeys(bench_texts))  # the labelled files repeat the accepted ones
    gold_digests = {digest(r["text_input"]) for r in gold}
    slice_digests = {digest(r["text_input"]) for r in sliced}
    if args.benchmark and not bench_texts:
        raise SystemExit(f"FATAL: --benchmark {args.benchmark} matched no documents; refusing to build "
                         "without the benchmark held out (pass --benchmark with no values to skip it)")
    bench_digests = {digest(t) for t in bench_texts}
    held_digests = gold_digests | bench_digests

    print(f"gold  (-> test)         : {len(gold):,} documents")
    print(f"slice (-> train)        : {len(sliced):,} documents")
    print(f"benchmark (held out)    : {len(bench_texts):,} distinct documents in {len(bench_files)} files")
    if synthetic:
        print(f"synthetic (-> train)    : {len(synthetic):,} documents")
    if gold_digests & slice_digests:
        raise SystemExit(
            f"FATAL: {len(gold_digests & slice_digests)} documents appear in both the "
            "gold set and the slice. The slice must be drawn with --exclude."
        )
    if gold_digests & bench_digests:
        print(f"note: {len(gold_digests & bench_digests)} documents are in both gold and the benchmark")

    sources = {
        "gold": source_record(expand(args.gold), len(gold)),
        "slice": source_record(expand(args.slice), len(sliced)),
        "benchmark": source_record(bench_files, len(bench_texts)),
    }
    if synthetic:
        sources["synthetic"] = source_record(expand(args.synthetic), len(synthetic))

    # -- the large source: teacher examples, or the legacy corpus ----------------------
    large: List[dict] = []
    large_name = "none"
    if args.teacher:
        large_name = "teacher"
        teacher, tcounts = load_teacher(args.teacher)
        sources["teacher"] = source_record([args.teacher], len(teacher)) | {"read": tcounts}
        print(f"teacher (-> train)      : {len(teacher):,} documents, {tcounts.get('spans', 0):,} spans "
              f"({tcounts.get('non_verbatim_spans_dropped', 0)} non-verbatim dropped)")
        scope_out = {t.strip() for t in args.scope_out.split(",") if t.strip()}
        if scope_out - V2_TYPES:
            raise SystemExit(f"FATAL: --scope-out: not v2 types: {sorted(scope_out - V2_TYPES)}")
        trust = trust_table(teacher, sliced, sorted(V2_TYPES), sorted(scope_out))
        manifest["trust"] = trust
        override = parse_override(args.corpus_override)
        scope = sorted(set(trust["trusted"]) | override)
        old_by: Dict[str, dict] = {}
        if override:
            cleaned, _ = clean(args.corpus, None)
            old_by = {digest(r["text_input"]): r["output"] for r in cleaned}
            sources["corpus_old"] = source_record([args.corpus], len(old_by))
        drop = collections.Counter()
        fl_stats: collections.Counter = collections.Counter()
        for rec in teacher:
            dg = rec["digest"]
            if dg in held_digests:
                drop["held_out_digest"] += 1
                continue
            if dg in slice_digests:
                drop["superseded_by_slice"] += 1
                continue
            output = {t: rec["output"][t] for t in scope if t in rec["output"] and t not in override}
            for t in override:
                spans = old_by.get(dg, {}).get(t)
                if spans:
                    output[t] = list(spans)
            ex_scope = scope
            if args.field_labels:
                labels = field_labels.add_field_labels(rec["text_input"], output, any_value=True)
                if labels:
                    output = {**output, field_labels.LABEL_TYPE: labels}
                    fl_stats["documents_with_labels"] += 1; fl_stats["labels"] += len(labels)
                ex_scope = sorted(set(scope) | set(NON_PII_TYPES))
            large.append({"text_input": rec["text_input"], "output": output, "types": ex_scope,
                          "source": "corpus", "label_source": "teacher"})
        if drop:
            print(f"  teacher documents removed before splitting: {dict(drop)}")
        manifest["teacher_scope"] = {
            "trusted": trust["trusted"], "scoped_out": trust["scoped_out"],
            "corpus_override": sorted(override),
            "example_scope": sorted(set(scope) | (set(NON_PII_TYPES) if args.field_labels else set())),
            "removed_spans_of_scoped_out_types": sum(
                len(v) for r in teacher for t, v in r["output"].items() if t not in scope),
        }
        manifest["teacher_removed_before_split"] = dict(drop)
        if args.field_labels:
            manifest["teacher_field_labels"] = dict(fl_stats) | {"mode": "any value (teacher)"}
            print(f"  FIELD_LABEL added to teacher examples: {dict(fl_stats)}")
        if scope_out:
            print(f"  scoped out explicitly: {', '.join(sorted(scope_out))}")
        print(f"  trusted types ({len(trust['trusted'])}): {', '.join(trust['trusted'])}")
        print(f"  scoped out    ({len(trust['scoped_out'])}): {', '.join(trust['scoped_out'])}")
        if not args.skip_compare:
            files = expand(args.teacher_sample)
            manifest["corpus_vs_teacher"] = compare_label_sources(
                sliced, files, args.corpus, sorted(CORPUS_ANNOTATED))
            print(f"  old-corpus vs teacher compared on {manifest['corpus_vs_teacher']['sample_documents']} "
                  "held-out slice documents")
    elif args.corpus_types != "none":
        large_name = "corpus"
        types = RELIABLE_TYPES if args.corpus_types == "reliable" else CORPUS_ANNOTATED
        cleaned, _stats = clean(args.corpus, types)
        sources["corpus_old"] = source_record([args.corpus], len(cleaned))
        superseded = 0
        for record in cleaned:
            if digest(record["text_input"]) in slice_digests:
                superseded += 1  # the corpus physically contains the slice; the slice's labels win
                continue
            large.append({"text_input": record["text_input"], "output": record["output"],
                          "types": sorted(types), "source": "corpus", "label_source": "corpus"})
        manifest["corpus_removed_before_split"] = {"superseded_by_slice": superseded}
        print(f"corpus (-> train)       : {len(large):,} documents ({len(types)} types, "
              f"{superseded:,} superseded by the slice)")

    # -- holdout: by digest, then by near-duplicate -----------------------------------
    holdout = {"digest": collections.Counter(), "near_duplicate": collections.Counter()}
    trainable_all = [("slice", r) for r in sliced] + [("synthetic", r) for r in synthetic] \
        + [(large_name, r) for r in large]
    kept = []
    for name, r in trainable_all:
        if digest(r["text_input"]) in held_digests:
            holdout["digest"][name] += 1
        else:
            kept.append((name, r))
    if any(holdout["digest"].values()):
        print(f"held out by digest      : {dict(holdout['digest'])}")

    near_examples = []
    if not args.no_neardup:
        held_texts = [r["text_input"] for r in gold] + bench_texts
        flagged = find_near_duplicates([r["text_input"] for _, r in kept], held_texts)
        for j, sim in sorted(flagged.items(), key=lambda kv: -kv[1])[:10]:
            near_examples.append({"source": kept[j][0], "id": kept[j][1]["source"], "similarity": sim})
        for j in flagged:
            holdout["near_duplicate"][kept[j][0]] += 1
        kept = [x for j, x in enumerate(kept) if j not in flagged]
        print(f"held out near-duplicate : {dict(holdout['near_duplicate'])} (5-gram Jaccard >= {NEARDUP_THRESHOLD})")
    manifest["holdout"] = {
        "held_documents": {"gold": len(gold), "benchmark": len(bench_texts)},
        "removed_by_digest": dict(holdout["digest"]),
        "removed_near_duplicate": dict(holdout["near_duplicate"]),
        "near_duplicate": {"checked": not args.no_neardup, "threshold": NEARDUP_THRESHOLD,
                           "measure": f"Jaccard of lowercase word {NGRAM}-gram sets, as the generator's G6",
                           "highest_removed": near_examples},
    }

    # -- cap, shuffle, split ----------------------------------------------------------
    pool = [r for name, r in kept]
    if args.corpus_max is not None:
        big = [r for r in pool if r["source"] == "corpus"]
        small = [r for r in pool if r["source"] != "corpus"]
        if len(big) > args.corpus_max:
            random.Random(args.seed).shuffle(big)
            big = big[: args.corpus_max]
        pool = small + big
    rng = random.Random(args.seed)
    rng.shuffle(pool)
    n_val = int(len(pool) * args.val_share)
    val, train = pool[:n_val], pool[n_val:]
    test = gold

    # The corpus physically contains the gold and slice documents, so overlap here
    # is a live risk rather than a theoretical one. Fail loudly instead of quietly
    # producing a test score that measures memorisation.
    for name, split in (("train", train), ("val", val)):
        overlap = held_digests & {digest(r["text_input"]) for r in split}
        if overlap:
            raise SystemExit(f"FATAL: {len(overlap)} held-out documents leaked into {name}")

    counts = {}
    for name, split in (("train", train), ("val", val), ("test", test)):
        path = f"{args.out_dir}/{name}.jsonl"
        with open(path, "w", encoding="utf-8") as out:
            for record in split:
                out.write(json.dumps(record, ensure_ascii=False) + "\n")
        spans = sum(len(v) for r in split for v in r["output"].values())
        mix = collections.Counter(r.get("label_source", "?") for r in split)
        counts[name] = {"documents": len(split), "spans": spans, "by_label_source": dict(mix)}
        print(f"{name:6} : {len(split):>7,} documents  {spans:>9,} spans  {dict(mix)} -> {path}")

    # -- rates against the slice, manifest ---------------------------------------------
    if args.teacher:
        d2_teacher = [r for r in train + val if r["label_source"] == "teacher"]
        manifest["span_rates_vs_slice"] = {
            "teacher_examples": rate_check(d2_teacher, sliced, manifest["trust"]["trusted"]),
            "all_examples": rate_check(train + val, sliced, manifest["trust"]["trusted"]),
        }
        bad = {t: v["ratio"] for t, v in manifest["span_rates_vs_slice"]["teacher_examples"].items()
               if not v["in_band"]}
        print(f"teacher examples' span rate vs slice outside {TRUST_BAND}: {bad or 'none'}")
    manifest["sources"] = sources
    manifest["counts"] = counts
    manifest["slice_upsample"] = {
        "factor": SLICE_UPSAMPLE_NOTE, "measured": False,
        "applied_by": "the consumers, to every record whose source is not 'corpus' "
                      "(tagger --upsample, config dataset.upsample_annotated); not applied in these files",
        "note": "no training run was made to compare factors; x3 is the value D1 used for the tagger"}
    with open(f"{args.out_dir}/manifest.json", "w", encoding="utf-8") as fh:
        json.dump(manifest, fh, indent=1, ensure_ascii=False)
    print(f"\nmanifest -> {args.out_dir}/manifest.json")
    print("no held-out document appears in train or val (checked by text digest)")


if __name__ == "__main__":
    main()
