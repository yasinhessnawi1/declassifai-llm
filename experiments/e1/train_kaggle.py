"""Resumable QLoRA trainer for Kaggle (one process per GPU under torchrun).

Recipe of the first teacher: Qwen3.5-9B, NF4 + fp16 compute, LoRA r64/a128 on all linear
layers, one epoch, lr 1e-4 cosine with 3 % warmup, 32 sequences per optimiser step, max
grad norm 0.3, 8-bit AdamW, gradient checkpointing, max sequence 2048.

Differences, all forced by the T4 (15 GB) or by resumability:
  * the loss is cut into chunks (vocabulary 248k x 2048 tokens does not fit as one tensor);
  * the embeddings and lm_head stay fp16 (prepare_model_for_kbit_training would upcast them);
  * a hand-written loop, so the batch order is a pure function of (seed, step) and a
    checkpoint is adapter + optimiser + scaler + step.

Checkpoints: <out>/ckpt/step_NNNNNN/{adapter,optim.pt,state.json}, written to a temp dir
and renamed, so a kill mid-write leaves the previous one intact. On start, the newest valid
checkpoint under --resume-glob or <out> is loaded. With --hours the run saves and exits 0
before the session limit.
"""
import argparse, glob, json, math, os, random, shutil, signal, subprocess, sys, time

import ctypes
import torch
import torch.distributed as dist
from torch.utils.checkpoint import checkpoint

ap = argparse.ArgumentParser()
ap.add_argument("--data", required=True, help="dir with train.jsonl, val.jsonl, meta.json")
ap.add_argument("--out", required=True)
ap.add_argument("--resume-glob", nargs="*", default=[], help="globs of dirs holding step_*/ checkpoints")
ap.add_argument("--hours", type=float, default=11.0, help="stop cleanly after this many hours of wall time")
ap.add_argument("--ckpt-min", type=float, default=30.0)
ap.add_argument("--min-host-gb", type=float, default=4.0, help="save and exit for a restart below this much free host memory")
ap.add_argument("--max-steps", type=int, default=0, help="stop after this many steps in total (probe)")
ap.add_argument("--teacher-docs", type=int, default=0, help="0 = all; else sample this many teacher rows, length-stratified; all slice rows kept")
ap.add_argument("--loss", choices=["full", "assistant"], default="full", help="full = every token (as the first teacher), assistant = answer tokens only")
ap.add_argument("--fla", choices=["auto", "off"], default="auto")
ap.add_argument("--kernel", choices=["auto", "torch"], default="auto", help="torch = force the pure-torch linear-attention path (speed comparison)")
ap.add_argument("--check-fla", action="store_true", help="compare fla and torch linear attention on one sample, then exit")
ap.add_argument("--accum", type=int, default=32, help="sequences per optimiser step, over all GPUs")
ap.add_argument("--lr", type=float, default=1e-4)
ap.add_argument("--warmup", type=float, default=0.03)
ap.add_argument("--max-seq", type=int, default=2048)
ap.add_argument("--seed", type=int, default=42)
ap.add_argument("--after-ckpt", default="", help="shell command run (non-blocking) after each checkpoint; {dir} is the checkpoint")
ap.add_argument("--log-every", type=int, default=1)
args = ap.parse_args()

T0 = time.time()
RESTART_RC = 75
_libc = ctypes.CDLL("libc.so.6")
rank = int(os.environ.get("RANK", 0)); world = int(os.environ.get("WORLD_SIZE", 1))
local = int(os.environ.get("LOCAL_RANK", 0))
torch.cuda.set_device(local if not os.environ.get("E1_SAME_GPU") else 0)
if world > 1:
    # a collective that waits longer than this raises instead of hanging until the session dies
    import datetime
    dist.init_process_group(os.environ.get("E1_BACKEND", "nccl"), timeout=datetime.timedelta(minutes=15))
dev = torch.device("cuda", local if not os.environ.get("E1_SAME_GPU") else 0)


def host_mem():  # GB available on the host, GB resident in this process
    mi = dict(l.split(":", 1) for l in open("/proc/meminfo"))
    st = dict(l.split(":", 1) for l in open("/proc/self/status"))
    return int(mi["MemAvailable"].split()[0]) / 2**20, int(st["VmRSS"].split()[0]) / 2**20


def log(*a):
    if rank == 0:
        print(time.strftime("%H:%M:%S"), *a, flush=True)


from transformers import AutoModelForCausalLM, AutoTokenizer, BitsAndBytesConfig
from peft import LoraConfig, get_peft_model, set_peft_model_state_dict
import bitsandbytes as bnb

meta = json.load(open(os.path.join(args.data, "meta.json")))
MODEL = meta["model"]
rec = meta["recipe"]["lora"]

# ---- data and the step -> batch map -------------------------------------------------
rows = [json.loads(l) for l in open(os.path.join(args.data, "train.jsonl"), encoding="utf-8")]
if args.teacher_docs:
    slice_rows = [r for r in rows if r["tier"] == "slice"]
    teach = sorted((r for r in rows if r["tier"] == "teacher"), key=lambda r: r["n_tok"])
    k = min(args.teacher_docs, len(teach))
    rng = random.Random(args.seed + 7)
    # length-stratified: split the sorted list into k equal strata, one random pick from each
    picked = [teach[int(i * len(teach) / k) + rng.randrange(max(1, int((i + 1) * len(teach) / k) - int(i * len(teach) / k)))] for i in range(k)]
    rows = slice_rows + picked
    random.Random(args.seed).shuffle(rows)
N = len(rows)
total_steps = N // args.accum
if args.max_steps:
    total_steps_run = min(total_steps, args.max_steps)
else:
    total_steps_run = total_steps
order = list(range(N))
random.Random(args.seed + 1).shuffle(order)
per_rank = args.accum // world
log(f"rows {N}  steps/epoch {total_steps}  world {world}  per-rank micro-steps {per_rank}")

tok = AutoTokenizer.from_pretrained(MODEL, trust_remote_code=True)


def encode(r):
    full = tok.apply_chat_template(r["messages"], tokenize=True, add_generation_prompt=False)
    ids = full["input_ids"] if hasattr(full, "keys") else full
    ids = ids[: args.max_seq]
    if args.loss == "assistant":
        p = tok.apply_chat_template(r["messages"][:-1], tokenize=True, add_generation_prompt=True, enable_thinking=False)
        p = len(p["input_ids"] if hasattr(p, "keys") else p)
    else:
        p = 0
    return torch.tensor(ids, device=dev), p


# ---- model ----------------------------------------------------------------------------
if args.fla == "off":  # make the modelling code fall back to torch
    sys.modules["fla"] = None
if os.environ.get("E1_TINY"):  # logic smoke test only: a small random model, no quantisation
    from transformers import AutoConfig
    c = AutoConfig.from_pretrained(MODEL, trust_remote_code=True)
    tc = getattr(c, "text_config", c)
    tc.hidden_size, tc.intermediate_size, tc.num_hidden_layers = 128, 256, 4
    tc.num_attention_heads, tc.num_key_value_heads, tc.head_dim = 4, 2, 32
    for k, v in (("linear_num_key_heads", 2), ("linear_num_value_heads", 4), ("linear_key_head_dim", 32), ("linear_value_head_dim", 32)):
        if hasattr(tc, k):
            setattr(tc, k, v)
    if hasattr(tc, "layer_types"):
        tc.layer_types = tc.layer_types[:4]
    base = AutoModelForCausalLM.from_config(tc if tc is not c else c, torch_dtype=torch.float16).to(dev)
else:
    bnb_cfg = BitsAndBytesConfig(load_in_4bit=True, bnb_4bit_compute_dtype=torch.float16,
                                 bnb_4bit_quant_type="nf4", bnb_4bit_use_double_quant=True)
    base = AutoModelForCausalLM.from_pretrained(MODEL, quantization_config=bnb_cfg, device_map={"": local},
                                                trust_remote_code=True, torch_dtype=torch.float16)
base.config.use_cache = False
base.gradient_checkpointing_enable(gradient_checkpointing_kwargs={"use_reentrant": False})
base.enable_input_require_grads()
lcfg = LoraConfig(r=rec["r"], lora_alpha=rec["lora_alpha"], lora_dropout=rec["lora_dropout"],
                  target_modules=rec["target_modules"], task_type="CAUSAL_LM", bias="none")
model = get_peft_model(base, lcfg)
inner = model.get_base_model()
params = [p for p in model.parameters() if p.requires_grad]
n_tr = sum(p.numel() for p in params)
log(f"trainable {n_tr/1e6:.1f}M  dtype {params[0].dtype}  load {time.time()-T0:.0f}s  "
    f"mem {torch.cuda.memory_allocated()/2**30:.1f} GB")
import transformers
lin = [m for m in inner.modules() if "deltanet" in type(m).__name__.lower() or "linearattn" in type(m).__name__.lower()]
lin_mod = sys.modules[type(lin[0]).__module__] if lin else None
fast = [m for m in lin if "chunk_gated_delta_rule" in vars(m)]
_orig = {"inst": [vars(m).get("chunk_gated_delta_rule") for m in fast],
         "glob": getattr(lin_mod, "chunk_gated_delta_rule", None) if lin_mod else None}
_torch_fn = getattr(lin_mod, "torch_chunk_gated_delta_rule", None) if lin_mod else None


def set_kernel(use_torch):
    """Switch the gated-delta-rule kernel of every linear-attention layer between fla and the torch path."""
    for m, o in zip(fast, _orig["inst"]):
        m.chunk_gated_delta_rule = _torch_fn if use_torch else o
    if lin_mod is not None and hasattr(lin_mod, "chunk_gated_delta_rule"):
        lin_mod.chunk_gated_delta_rule = _torch_fn if use_torch else _orig["glob"]


def kernel_name():
    f = (vars(fast[0]).get("chunk_gated_delta_rule") if fast else None) or (getattr(lin_mod, "chunk_gated_delta_rule", None) if lin_mod else None)
    return f"{getattr(f, '__module__', None)}.{getattr(f, '__name__', None)}"


log(f"transformers {transformers.__version__}  linear layers {len(lin)} ({type(lin[0]).__name__ if lin else None}, "
    f"module {type(lin[0]).__module__ if lin else None})  instance-kernel layers {len(fast)}  kernel {kernel_name()}")
if args.kernel == "torch":
    set_kernel(True)
    log("forced torch linear-attention path; kernel now", kernel_name())


def hidden(ids):
    return inner.model(input_ids=ids[None]).last_hidden_state[0]


def chunk_loss(h, w, labels):
    logits = torch.nn.functional.linear(h, w).float()
    return torch.nn.functional.cross_entropy(logits, labels, reduction="sum")


def seq_loss(ids, p):
    h = hidden(ids)[:-1]
    tgt = ids[1:]
    lo = max(p - 1, 0)  # first predicted position that counts
    h, tgt = h[lo:], tgt[lo:]
    w = inner.lm_head.weight
    tot = h.new_zeros((), dtype=torch.float32)
    for i in range(0, h.shape[0], 512):
        tot = tot + checkpoint(chunk_loss, h[i:i + 512], w, tgt[i:i + 512], use_reentrant=False)
    return tot / max(1, tgt.numel())


if args.check_fla:
    r = rows[0]
    ids, p = encode(r)
    ids = ids[:1024]
    out = {}
    for m_ in model.modules():  # no LoRA dropout, so the two kernels see identical computation;
        if isinstance(m_, torch.nn.Dropout):  # stay in train mode so gradient checkpointing keeps memory low
            m_.p = 0.0
    model.train()
    for mode in ("fla", "torch"):
        set_kernel(mode == "torch")
        log("mode", mode, "kernel", kernel_name())
        model.zero_grad(set_to_none=True)
        with torch.autocast("cuda", dtype=torch.float16):
            h = hidden(ids).float()
            loss = seq_loss(ids, 0)
        loss.backward()
        g = torch.cat([q.grad.flatten().float() for n, q in model.named_parameters() if q.requires_grad and q.grad is not None])
        out[mode] = (h.detach().cpu(), loss.item(), g.cpu())
        log(mode, "loss", loss.item(), "grad norm", g.norm().item())
    res_k = kernel_name()
    dh = (out["fla"][0] - out["torch"][0]).abs()
    cos = torch.nn.functional.cosine_similarity(out["fla"][2], out["torch"][2], dim=0).item()
    res = {"hidden_max_abs_diff": dh.max().item(), "hidden_mean_abs_diff": dh.mean().item(),
           "hidden_mean_abs": out["torch"][0].abs().mean().item(), "loss_fla": out["fla"][1],
           "loss_torch": out["torch"][1], "grad_cosine": cos,
           "kernel_fla_mode": res_k}
    # worst case for memory: the longest sequence, fla path, forward + backward
    set_kernel(False)
    model.train(); model.zero_grad(set_to_none=True); torch.cuda.reset_peak_memory_stats()
    longest = max(rows, key=lambda r: r["n_tok"]); lid, lp = encode(longest)
    t = time.time()
    with torch.autocast("cuda", dtype=torch.float16):
        l2 = seq_loss(lid, lp)
    l2.backward(); torch.cuda.synchronize()
    res.update({"longest_tokens": int(lid.numel()), "longest_fwd_bwd_s": time.time() - t,
                "longest_peak_gb": torch.cuda.max_memory_allocated() / 2**30})
    log("FLA CHECK", json.dumps(res))
    if rank == 0:
        os.makedirs(args.out, exist_ok=True)
        json.dump(res, open(os.path.join(args.out, "fla_check.json"), "w"))
    sys.exit(0)

opt = bnb.optim.AdamW8bit(params, lr=args.lr, weight_decay=0.01, betas=(0.9, 0.999))
# trainer-version: kernel-switch watchdog memexit
scaler = torch.amp.GradScaler("cuda", init_scale=2.0 ** 8)
warm = max(1, int(round(args.warmup * total_steps)))


def lr_at(step):  # step is 0-based count of finished optimiser steps
    if step < warm:
        return args.lr * (step + 1) / warm
    pr = (step - warm) / max(1, total_steps - warm)
    return 0.5 * args.lr * (1 + math.cos(math.pi * pr))


# ---- checkpoints -----------------------------------------------------------------------
ckroot = os.path.join(args.out, "ckpt")
state = {"step": 0, "train_seconds": 0.0, "tokens": 0, "loss_log": []}


def valid(d):
    return all(os.path.exists(os.path.join(d, f)) for f in ("adapter/adapter_model.safetensors", "optim.pt", "state.json", "COMPLETE"))


def find_resume():
    cands = []
    for g in [os.path.join(ckroot, "step_*")] + [os.path.join(x, "**", "step_*") for x in args.resume_glob]:
        for d in glob.glob(g, recursive=True):
            if os.path.isdir(d) and valid(d):
                cands.append((json.load(open(os.path.join(d, "state.json")))["step"], d))
    return max(cands) if cands else None


res = find_resume()
if res:
    from safetensors.torch import load_file
    d = res[1]
    st = json.load(open(os.path.join(d, "state.json")))
    assert st["total_steps"] == total_steps and st["seed"] == args.seed and st["n_rows"] == N, \
        f"checkpoint {d} was made for a different run: {st['total_steps']}/{st['seed']}/{st['n_rows']}"
    set_peft_model_state_dict(model, load_file(os.path.join(d, "adapter/adapter_model.safetensors"), device=f"cuda:{local}"))
    o = torch.load(os.path.join(d, "optim.pt"), map_location=dev)
    opt.load_state_dict(o["opt"]); scaler.load_state_dict(o["scaler"])
    state.update({k: st[k] for k in ("step", "train_seconds", "tokens", "loss_log")})
    log(f"RESUMED from {d}: step {state['step']}  (train {state['train_seconds']/3600:.2f} h so far)")
else:
    log("fresh start")


def save_ckpt(final=False):
    if rank == 0:
        name = f"step_{state['step']:06d}"
        tmp = os.path.join(ckroot, "tmp_" + name); dst = os.path.join(ckroot, name)
        shutil.rmtree(tmp, ignore_errors=True); os.makedirs(tmp)
        t = time.time()
        model.save_pretrained(os.path.join(tmp, "adapter"))
        torch.save({"opt": opt.state_dict(), "scaler": scaler.state_dict()}, os.path.join(tmp, "optim.pt"))
        json.dump({**state, "total_steps": total_steps, "seed": args.seed, "n_rows": N, "loss_mode": args.loss,
                   "teacher_docs": args.teacher_docs, "saved_at": time.time()}, open(os.path.join(tmp, "state.json"), "w"))
        open(os.path.join(tmp, "COMPLETE"), "w").write("ok")
        shutil.rmtree(dst, ignore_errors=True); os.rename(tmp, dst)
        for old in sorted(glob.glob(os.path.join(ckroot, "step_*")))[:-1]:
            shutil.rmtree(old, ignore_errors=True)
        log(f"checkpoint {name} written in {time.time()-t:.0f}s")
        if args.after_ckpt:
            subprocess.Popen(args.after_ckpt.replace("{dir}", dst), shell=True)
    if world > 1:
        dist.barrier()


stop = {"flag": False}
signal.signal(signal.SIGTERM, lambda *a: stop.update(flag=True))

# ---- loop ------------------------------------------------------------------------------
os.makedirs(ckroot, exist_ok=True)
model.train()
budget = args.hours * 3600
last_ckpt = time.time()
step_times = []
while state["step"] < total_steps_run:
    s = state["step"]
    avg = (sum(step_times[-5:]) / len(step_times[-5:])) if step_times else 0
    if time.time() - T0 + avg * 1.5 + 120 > budget or stop["flag"]:
        log("time budget reached (or SIGTERM); saving and stopping cleanly")
        break
    # host memory grows ~3 GB/h per rank on Kaggle (seen 30.10); before it runs out, save and exit with
    # RESTART_RC so the notebook starts a fresh process from this checkpoint (both ranks agree on it)
    low = torch.tensor(float(host_mem()[0] < args.min_host_gb), device=dev)
    if world > 1:
        dist.all_reduce(low)
    if low.item() > 0:
        log(f"host memory below {args.min_host_gb} GB; saving and exiting for a restart")
        save_ckpt()
        if world > 1:
            dist.destroy_process_group()
        sys.exit(RESTART_RC)
    t_step = time.time()
    for g in opt.param_groups:
        g["lr"] = lr_at(s)
    batch = [rows[i] for i in order[s * args.accum:(s + 1) * args.accum]][rank::world]
    loss_sum = torch.zeros((), device=dev); ntok = 0
    for r in batch:
        ids, p = encode(r)
        with torch.autocast("cuda", dtype=torch.float16):
            loss = seq_loss(ids, p)
        scaler.scale(loss / per_rank).backward()
        loss_sum += loss.detach(); ntok += ids.numel()
    if world > 1:
        flat = torch.cat([q.grad.flatten() if q.grad is not None else torch.zeros_like(q).flatten() for q in params])
        dist.all_reduce(flat); flat /= world
        o = 0
        for q in params:
            n = q.numel(); q.grad = flat[o:o + n].view_as(q).clone(); o += n
        dist.all_reduce(loss_sum); t = torch.tensor(float(ntok), device=dev); dist.all_reduce(t); ntok = int(t.item())
    scaler.unscale_(opt)
    gn = torch.nn.utils.clip_grad_norm_(params, 0.3)
    scaler.step(opt); scaler.update(); opt.zero_grad(set_to_none=True)
    _libc.malloc_trim(0)
    dt = time.time() - t_step; step_times.append(dt)
    state["step"] += 1; state["train_seconds"] += dt; state["tokens"] += ntok
    ml = loss_sum.item() / args.accum
    state["loss_log"].append([state["step"], round(ml, 4)])
    if state["step"] % args.log_every == 0:
        log(f"step {state['step']}/{total_steps}  loss {ml:.4f}  gn {float(gn):.2f}  lr {lr_at(s):.2e}  "
            f"{dt:.1f}s/step  {ntok/dt:.0f} tok/s  scale {scaler.get_scale():.0f}  "
            f"peak {torch.cuda.max_memory_allocated()/2**30:.1f} GB  host avail {host_mem()[0]:.1f} GB rss {host_mem()[1]:.1f} GB  "
            f"elapsed {(time.time()-T0)/3600:.2f} h")
    if time.time() - last_ckpt > args.ckpt_min * 60:
        save_ckpt(); last_ckpt = time.time()

save_ckpt()
if state["step"] >= total_steps and rank == 0:
    model.save_pretrained(os.path.join(args.out, "adapter_final"))
    log("epoch complete; adapter_final written")
summary = {"step": state["step"], "total_steps": total_steps, "train_seconds": state["train_seconds"],
           "tokens": state["tokens"], "peak_gb": torch.cuda.max_memory_allocated() / 2**30,
           "s_per_step": sum(step_times) / max(1, len(step_times)),
           "tok_per_s": state["tokens"] / max(1e-9, state["train_seconds"]), "world": world}
if rank == 0:
    json.dump(summary, open(os.path.join(args.out, f"summary_{int(T0)}.json"), "w"))
log("SUMMARY", json.dumps(summary))
if world > 1:
    dist.destroy_process_group()
