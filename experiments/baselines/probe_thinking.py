"""Thinking probe: the service's local advanced mode (Qwen3.5-2B) through POST /detect/advanced on a few documents,
(a) exactly as the product runs it and (b) with enable_thinking=False injected here, in the runner only
(the tokenizer's apply_chat_template is wrapped; the checkout is untouched).

Per request: completion tokens, whether the 4096 cap was hit, whether a think block appears, JSON parse success, entity count.

    python probe_thinking.py --gold gold2_v2 --ids ID1 ID2 ... --out probe.json
"""

import argparse
import asyncio
import json
import os
import sys
import time

from gpu_common import torch  # noqa: F401  (sets the memory fraction before anything loads)

os.environ["ADVANCED_MODEL_MODE"] = "local"
from common import extracted_data, load_gold  # noqa: E402


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--gold", default="gold2_v2")
    ap.add_argument("--ids", nargs="+", required=True)
    ap.add_argument("--out", required=True)
    a = ap.parse_args()

    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from detection_service.api.routes.detect_routes import router
    from detection_service.services.initialization_service import initialization_service as init
    from detection_service.utils.dependencies.transformers_library_setup import transformers_manager as mgr
    from detection_service.utils.helpers.ai_response_parser import parse_ai_json_response

    init._background_init_advanced()
    assert mgr.is_available(), "the local model did not load"
    status = mgr.get_status()
    print("manager status:", {k: status.get(k) for k in ("device", "dtype", "model_name")}, flush=True)
    assert mgr.device == "cuda", "model fell back to the CPU"

    records = []   # one per model call that finished in the executor thread (the pipeline call)
    engine = []    # one per call as the engine saw it: did it get the answer, or was it cancelled first

    orig_pipe = mgr.pipeline

    def traced_pipe(prompt, **gen):
        t0 = time.perf_counter()
        res = orig_pipe(prompt, **gen)
        resp = res[0]["generated_text"] if isinstance(res, list) and res else None
        rec = {"pipeline_seconds": time.perf_counter() - t0, "max_new_tokens": gen.get("max_new_tokens")}
        try:
            ntok = len(mgr.tokenizer.encode(resp, add_special_tokens=False)) if resp else 0
            parsed = parse_ai_json_response(resp.strip()) if resp else None
            rec.update({"completion_tokens": ntok, "cap_hit": ntok >= gen.get("max_new_tokens", 4096) - 5,
                        "think_in_output": bool(resp and ("<think>" in resp or "</think>" in resp)),
                        "json_parsed": parsed is not None, "response_head": (resp or "")[:300], "response_tail": (resp or "")[-200:]})
        except Exception as exc:  # the probe must not change the engine's behaviour
            rec["probe_error"] = repr(exc)
        records.append(rec)
        return res

    mgr.pipeline = traced_pipe
    orig_generate = mgr.generate_response

    async def traced(prompt, system_instruction=None, **kw):
        t0 = time.perf_counter()
        try:
            resp = await orig_generate(prompt=prompt, system_instruction=system_instruction, **kw)
        except BaseException as exc:  # cancelled by the engine's own timeout
            engine.append({"engine_got_answer": False, "waited_seconds": time.perf_counter() - t0, "exc": type(exc).__name__})
            raise
        engine.append({"engine_got_answer": True, "waited_seconds": time.perf_counter() - t0})
        return resp

    mgr.generate_response = traced
    app = FastAPI()
    app.include_router(router, prefix="/detect")
    client = TestClient(app)
    docs = load_gold(a.gold, ids=a.ids)
    out = {"model": status.get("model_name"), "device": mgr.device, "variants": {}}
    orig_template = mgr.tokenizer.apply_chat_template

    for variant in ("a_as_product", "b_thinking_off"):
        if variant.startswith("b"):
            def patched(*args, **kw):
                kw.setdefault("enable_thinking", False)
                return orig_template(*args, **kw)
            mgr.tokenizer.apply_chat_template = patched
        else:
            mgr.tokenizer.apply_chat_template = orig_template
        rows = []
        for d in docs:
            records.clear(); engine.clear()
            body = {"extracted_data": extracted_data(d), "requested_entities": '["ALL_ADVANCED"]', "threshold": 0.0, "include_text": True}
            t0 = time.perf_counter()
            r = client.post("/detect/advanced", json=body)
            route_seconds = time.perf_counter() - t0
            # a cancelled call keeps running in its executor thread: wait for it to finish before the next document
            waited = 0
            while len(records) < max(1, len(engine)) and waited < 900:
                time.sleep(2); waited += 2
            row = {"id": d["id"], "http": r.status_code, "seconds": route_seconds, "extra_wait_for_thread": waited, "requests": list(records), "engine_view": list(engine)}
            if r.status_code == 200:
                res = r.json()["file_results"][0]["results"]
                items = [it for p in res["redaction_mapping"]["pages"] for it in p["sensitive"]]
                row["entities"] = len(items)
                row["labels"] = sorted({it["entity_type"] for it in items})
                row["incomplete"] = res.get("incomplete")
            rows.append(row)
            print(variant, d["id"], {k: row[k] for k in ("http", "seconds")}, row.get("entities"), [(q.get("completion_tokens"), q.get("cap_hit"), q.get("think_in_output"), q.get("json_parsed")) for q in row["requests"]], row["engine_view"], row.get("incomplete"), flush=True)
        out["variants"][variant] = rows
    json.dump(out, open(a.out, "w"), indent=1, ensure_ascii=False)
    print("peak GPU GB", torch.cuda.max_memory_allocated() / 1e9)


if __name__ == "__main__":
    main()
