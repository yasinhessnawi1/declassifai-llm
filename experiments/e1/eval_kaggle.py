"""Teacher inference on the gold documents for Kaggle (one process per GPU, one adapter per process).

Same generation as data/kaggle_relabel/run_relabel_kaggle.py (shortest-first, greedy, stop on
<|im_end|>/<|endoftext|>, outer-JSON parse, non-verbatim spans dropped, CUDA OOM -> split the batch),
so that E0 and E1 are compared through one harness. Writes `{"id", "output", "seconds"}` lines that
tools/score_predictions.py reads, and skips ids already in --out, so a rerun resumes.

    python eval_kaggle.py --meta eval_meta.json --docs eval_docs.jsonl --adapter <dir> --out preds.jsonl
"""
import argparse, json, os, re, time
import torch
from transformers import AutoModelForCausalLM, AutoTokenizer, BitsAndBytesConfig
from peft import PeftModel

ap = argparse.ArgumentParser()
ap.add_argument("--meta", required=True)
ap.add_argument("--docs", required=True)
ap.add_argument("--adapter", required=True)
ap.add_argument("--out", required=True)
ap.add_argument("--batch", type=int, default=4)
ap.add_argument("--max-new-tokens", type=int, default=1536)
ap.add_argument("--hours", type=float, default=11.0, help="stop cleanly before Kaggle's limit")
args = ap.parse_args()
t_start = time.time()
meta = json.load(open(args.meta))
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
if os.path.exists(args.out):
    for l in open(args.out, encoding="utf-8"):
        try:
            done.add(json.loads(l)["id"])
        except (json.JSONDecodeError, KeyError):
            pass  # a line cut off by a session ending mid-write
todo = [r for r in (json.loads(l) for l in open(args.docs, encoding="utf-8")) if r["id"] not in done]
todo.sort(key=lambda r: (len(r["text_input"]), r["id"]))
print(f"[{args.adapter}] {len(done)} done, {len(todo)} to go", flush=True)

q = meta["quant"]
bnb = BitsAndBytesConfig(load_in_4bit=True, bnb_4bit_compute_dtype=torch.float16,
                         bnb_4bit_quant_type=q["quant_type"], bnb_4bit_use_double_quant=q["double_quant"])
tok = AutoTokenizer.from_pretrained(meta["model"], trust_remote_code=True)
base = AutoModelForCausalLM.from_pretrained(meta["model"], quantization_config=bnb, device_map={"": 0},
                                            trust_remote_code=True, torch_dtype=torch.float16)
model = PeftModel.from_pretrained(base, args.adapter).eval()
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
            print(f"OOM on a single document; skipped: {chunk[0]['id']}", flush=True)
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
        s = time.time()
        raws = generate(chunk)
        per_doc = round((time.time() - s) / len(chunk), 2)
        for r, raw in zip(chunk, raws):
            if raw is None:
                continue
            text = r["text_input"]; output = {}
            for t, spans in parse(raw).items():
                ok = [x for x in dict.fromkeys(spans) if x and x in text]
                dropped += len(set(spans)) - len(ok); kept += len(ok)
                if ok:
                    output[t] = ok
            out.write(json.dumps({"id": r["id"], "output": output, "seconds": per_doc}, ensure_ascii=False) + "\n")
        out.flush()
        n = i + len(chunk); rate = (time.time() - t0) / n
        if n % 40 < args.batch:
            print(f"{n}/{len(todo)}  {rate:.1f}s/doc  eta {rate * (len(todo) - n) / 3600:.1f}h  "
                  f"kept {kept} dropped {dropped}", flush=True)
print("finished", flush=True)
