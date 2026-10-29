"""Build the chat-format training data for the teacher retrain from a prebuilt split.

Reads train.jsonl / val.jsonl of a tools/build_training_set.py output, renders every
record with the same prompt builder as the first teacher (per-example type scope), repeats
the annotated (non-corpus) records `upsample_annotated` times, measures token lengths
with the model's tokenizer, drops records longer than --max-seq, and writes:
  train.jsonl  {"messages", "tier": "slice"|"teacher", "n_tok"}
  val.jsonl    a fixed random subset of the validation split
  meta.json    counts, token statistics, recipe
"""
import argparse, json, os, random, sys
from collections import Counter

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, ROOT)
from src.config_loader import load_config            # noqa: E402
from src.prompt_builder import build_chat_messages   # noqa: E402

ap = argparse.ArgumentParser()
ap.add_argument("--src", default=os.path.join(ROOT, "data/processed_d2_2"))
ap.add_argument("--out", default=os.path.join(ROOT, "data/kaggle_e1"))
ap.add_argument("--config", default=os.path.join(ROOT, "experiments/e1/config_e1.yaml"))
ap.add_argument("--max-seq", type=int, default=2048)
ap.add_argument("--val-n", type=int, default=200)
ap.add_argument("--upsample", type=int, default=None)
args = ap.parse_args()

cfg = load_config(args.config)
factor = args.upsample or cfg.dataset.upsample_annotated
seed = cfg.dataset.seed
from transformers import AutoTokenizer
tok = AutoTokenizer.from_pretrained(cfg.model.name, trust_remote_code=True)


def render(r):
    m = build_chat_messages(r["text_input"], r["output"], cfg, r.get("types"))
    ids = tok.apply_chat_template(m, tokenize=True, add_generation_prompt=False)
    n = len(ids["input_ids"] if hasattr(ids, "keys") else ids)
    return {"messages": m, "tier": "teacher" if r.get("source") == "corpus" else "slice", "n_tok": n}


def load(name):
    with open(os.path.join(args.src, name), encoding="utf-8") as f:
        return [json.loads(l) for l in f if l.strip()]


train = [render(r) for r in load("train.jsonl")]
val = [render(r) for r in load("val.jsonl")]
over = Counter(x["tier"] for x in train if x["n_tok"] > args.max_seq)
train = [x for x in train if x["n_tok"] <= args.max_seq]
val = [x for x in val if x["n_tok"] <= args.max_seq]
base = Counter(x["tier"] for x in train)
rows = train + [x for x in train if x["tier"] == "slice"] * (factor - 1)
random.Random(seed).shuffle(rows)
random.Random(seed + 1).shuffle(val)
val = val[: args.val_n]

os.makedirs(args.out, exist_ok=True)
for name, data in (("train.jsonl", rows), ("val.jsonl", val)):
    with open(os.path.join(args.out, name), "w", encoding="utf-8") as f:
        for x in data:
            f.write(json.dumps(x, ensure_ascii=False) + "\n")
q = sorted(x["n_tok"] for x in rows)
meta = {
    "source": os.path.relpath(args.src, ROOT), "max_seq": args.max_seq, "upsample": factor,
    "dropped_over_max_seq": dict(over), "unique_kept": dict(base),
    "train_rows": len(rows), "val_rows": len(val),
    "train_tokens": sum(q), "mean_tokens": sum(q) / len(q),
    "p50": q[len(q) // 2], "p95": q[int(len(q) * .95)], "max": q[-1],
    "tier_rows": dict(Counter(x["tier"] for x in rows)),
    "model": cfg.model.name, "recipe": {"lora": vars(cfg.lora), "training": vars(cfg.training)},
}
json.dump(meta, open(os.path.join(args.out, "meta.json"), "w"), indent=1, default=str)
print(json.dumps({k: v for k, v in meta.items() if k != "recipe"}, indent=1))
