"""Loading the LLM rows (4-bit NF4 as in training/eval) and the one generation function they share."""

import os
import sys

from gpu_common import torch

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, REPO)

NAMES = {"2b": "Qwen/Qwen3.5-2B", "9b": "Qwen/Qwen3.5-9B", "e0": "Qwen/Qwen3.5-9B"}
ADAPTER = os.path.join(REPO, "models", "qlora_adapter_v2")


def load(which):
    from transformers import AutoModelForCausalLM, AutoTokenizer, BitsAndBytesConfig

    bnb = BitsAndBytesConfig(load_in_4bit=True, bnb_4bit_compute_dtype=torch.float16, bnb_4bit_quant_type="nf4", bnb_4bit_use_double_quant=True)
    tok = AutoTokenizer.from_pretrained(NAMES[which], trust_remote_code=True)
    model = AutoModelForCausalLM.from_pretrained(NAMES[which], quantization_config=bnb, device_map={"": 0}, trust_remote_code=True, dtype=torch.float16)
    if which == "e0":
        from peft import PeftModel

        model = PeftModel.from_pretrained(model, ADAPTER)
    if tok.pad_token is None:
        tok.pad_token = tok.eos_token
    model.eval()
    return model, tok


def stop_ids(tok):
    ids = {tok.eos_token_id}
    for t in ("<|im_end|>", "<|endoftext|>"):
        i = tok.convert_tokens_to_ids(t)
        if isinstance(i, int) and i >= 0 and i != tok.unk_token_id:
            ids.add(i)
    return sorted(i for i in ids if i is not None)


def generate(model, tok, messages, max_new_tokens, thinking=False):
    """Greedy generation from chat messages. Returns (text, completion_tokens, hit_cap)."""
    formatted = tok.apply_chat_template(messages, tokenize=False, add_generation_prompt=True, enable_thinking=thinking)
    inputs = tok(formatted, return_tensors="pt").to(model.device)
    n_in = inputs.input_ids.shape[1]
    with torch.no_grad():
        out = model.generate(**inputs, do_sample=False, max_new_tokens=max_new_tokens, pad_token_id=tok.pad_token_id, eos_token_id=stop_ids(tok))
    new = out[0][n_in:]
    text = tok.decode(new, skip_special_tokens=True).strip()
    return text, int(new.shape[0]), int(new.shape[0]) >= max_new_tokens
