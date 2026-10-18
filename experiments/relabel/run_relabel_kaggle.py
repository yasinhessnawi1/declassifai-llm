"""Teacher relabelling worker for Kaggle (one process per GPU).

Reads meta.json, docs.jsonl and adapter/ from --input (read-only Kaggle dataset), writes
labels to --out. Skips documents already present in --out or in any --prior file, so a new
session resumes where the last one stopped. Same behaviour as experiments/relabel/teacher_label.py:
shortest-first, greedy, stop on <|im_end|>/<|endoftext|>, outer-JSON parse, non-verbatim spans
dropped, CUDA OOM -> split the batch.
"""
import argparse, glob, json, os, re, time
import torch
from transformers import AutoModelForCausalLM, AutoTokenizer, BitsAndBytesConfig
from peft import PeftModel

ap = argparse.ArgumentParser()
ap.add_argument("--input", required=True)
ap.add_argument("--out", required=True)
ap.add_argument("--prior", nargs="*", default=[], help="globs of earlier labels files to skip")
ap.add_argument("--shard", default="0/1", metavar="I/N")
ap.add_argument("--batch", type=int, default=4)
ap.add_argument("--max-new-tokens", type=int, default=1024)
ap.add_argument("--hours", type=float, default=11.3, help="stop cleanly before Kaggle's 12 h limit")
args = ap.parse_args()
t_start = time.time()
meta = json.load(open(os.path.join(args.input, "meta.json")))
TYPES = meta["types"]


def parse(raw):
    cleaned = re.sub(r"<think>.*?</think>", "", raw, flags=re.S).replace("</think>", "").strip()
    a, b = cleaned.find("{"), cleaned.rfind("}")
    if a >= 0 and b > a:
        cleaned = cleaned[a:b + 1]
    out = {t: [] for t in TYPES}
    try:
        p = json.loads(cleaned)
        if isinstance(p, dict):
            for t in TYPES:
                v = p.get(t, [])
                if isinstance(v, list):
                    out[t] = [str(x) for x in v]
                elif isinstance(v, str) and v:
                    out[t] = [v]
    except json.JSONDecodeError:
        pass
    return out


done = set()
for pat in [args.out] + args.prior:
    for p in glob.glob(pat):
        for l in open(p, encoding="utf-8"):
            if l.strip():
                try:
                    done.add(json.loads(l)["digest"])
                except (json.JSONDecodeError, KeyError):
                    pass  # a line cut off by a session ending mid-write
i_shard, n_shard = map(int, args.shard.split("/"))
todo = [r for r in (json.loads(l) for l in open(os.path.join(args.input, "docs.jsonl"), encoding="utf-8"))
        if r["digest"] not in done]
todo.sort(key=lambda r: (len(r["text_input"]), r["digest"]))
# interleave by position, not digest, so every GPU gets an equal share of short and long documents
todo = todo[i_shard::n_shard]
print(f"[shard {args.shard}] {len(done)} already labelled overall, {len(todo)} to go", flush=True)

q = meta["quant"]
bnb = BitsAndBytesConfig(load_in_4bit=True, bnb_4bit_compute_dtype=torch.float16,
                         bnb_4bit_quant_type=q["quant_type"], bnb_4bit_use_double_quant=q["double_quant"])
tok = AutoTokenizer.from_pretrained(meta["model"], trust_remote_code=True)
base = AutoModelForCausalLM.from_pretrained(meta["model"], quantization_config=bnb, device_map={"": 0},
                                            trust_remote_code=True, torch_dtype=torch.float16)
model = PeftModel.from_pretrained(base, os.path.join(args.input, "adapter")).eval()
tok.padding_side = "left"
if tok.pad_token is None:
    tok.pad_token = tok.eos_token
stops = {tok.eos_token_id}
for s in ("<|im_end|>", "<|endoftext|>"):
    tid = tok.convert_tokens_to_ids(s)
    if isinstance(tid, int) and tid >= 0 and tid != tok.unk_token_id:
        stops.add(tid)
stops = sorted(i for i in stops if i is not None)


def generate(chunk):
    prompts = [tok.apply_chat_template(
        [{"role": "system", "content": meta["system"]},
         {"role": "user", "content": meta["user_prefix"] + r["text_input"]}],
        tokenize=False, add_generation_prompt=True, enable_thinking=False) for r in chunk]
    enc = None
    try:
        enc = tok(prompts, return_tensors="pt", padding=True).to(model.device)
        with torch.no_grad():
            gen = model.generate(**enc, do_sample=False, max_new_tokens=args.max_new_tokens,
                                 pad_token_id=tok.pad_token_id, eos_token_id=stops)
        return [tok.decode(s, skip_special_tokens=True) for s in gen[:, enc.input_ids.shape[1]:]]
    except torch.cuda.OutOfMemoryError:
        enc = None
        torch.cuda.empty_cache()
        if len(chunk) == 1:
            print("OOM on a single document; skipped (it stays unlabelled)", flush=True)
            return [None]
        h = len(chunk) // 2
        return generate(chunk[:h]) + generate(chunk[h:])


kept = dropped = 0
t0 = time.time()
with open(args.out, "a", encoding="utf-8") as out:
    for i in range(0, len(todo), args.batch):
        if (time.time() - t_start) / 3600 > args.hours:
            print("time budget reached; stopping cleanly (rerun to resume)", flush=True)
            break
        chunk = todo[i:i + args.batch]
        for r, raw in zip(chunk, generate(chunk)):
            if raw is None:
                continue
            text = r["text_input"]; output = {}
            for t, spans in parse(raw).items():
                ok = [s for s in dict.fromkeys(spans) if s and s in text]
                dropped += len(set(spans)) - len(ok); kept += len(ok)
                if ok:
                    output[t] = ok
            out.write(json.dumps({"digest": r["digest"], "text_input": text, "output": output},
                                 ensure_ascii=False) + "\n")
        out.flush()
        n = i + len(chunk); rate = (time.time() - t0) / n
        if n % 40 < args.batch:
            print(f"[shard {args.shard}] {n}/{len(todo)}  {rate:.1f}s/doc  eta {rate * (len(todo) - n) / 3600:.1f}h  "
                  f"kept {kept} dropped {dropped}", flush=True)
print(f"[shard {args.shard}] finished this session", flush=True)
