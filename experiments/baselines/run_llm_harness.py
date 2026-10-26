"""LLM rows in the product's harness (POST /detect/advanced, in process, only detect_router mounted).

  --model 2b : the service's own `local` mode (Qwen3.5-2B, compact prompt, 4-bit on CUDA), as the product runs it
  --model 9b / e0 : `custom` mode -> CustomEndpointAdapter -> the localhost shim over the 4-bit model
                    (the product's full prompt and system instruction reach the model)

    python run_llm_harness.py --model 9b --sample sample_gold2_v2.json sample_gold_v2.json --out H_{gold}.jsonl
"""

import argparse
import json
import os
import sys
import time

from gpu_common import torch  # noqa: F401

PORT = 8765


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", choices=["2b", "9b", "e0"], required=True)
    ap.add_argument("--sample", nargs="+", required=True)
    ap.add_argument("--out", required=True, help="path with {gold}")
    ap.add_argument("--limit", type=int)
    ap.add_argument("--keep-limits", action="store_true", help="leave the product's time limits as they are (170 s deadline, 120 s request timeout, 200 s service timeout)")
    a = ap.parse_args()
    if a.model == "2b":
        os.environ["ADVANCED_MODEL_MODE"] = "local"
    else:
        os.environ["ADVANCED_MODEL_MODE"] = "custom"
        os.environ["ADVANCED_CUSTOM_URL"] = f"http://127.0.0.1:{PORT}/v1"
        os.environ["ADVANCED_CUSTOM_MODEL_NAME"] = a.model
        os.environ["ADVANCED_CUSTOM_API_KEY"] = ""
    from common import extracted_data, load_gold
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from detection_service.api.routes.detect_routes import router
    from detection_service.services.initialization_service import initialization_service as init

    if not a.keep_limits:
        # Runner-only: the service's time limits assume a fast serving stack. Lifted so that the model's own output is measured
        # (the pinned checkout is not touched; module attributes are rebound in this process).
        import asyncio
        import types
        from detection_service.entity_detection import advanced_engine_base as aeb
        from detection_service.utils.helpers import ai_provider_adapters as apa
        from detection_service.services import base_detect_service as bds

        aeb.ADVANCED_DETECTION_DEADLINE = 36000.0
        apa.ADVANCED_CUSTOM_TIMEOUT = 36000
        proxy = types.SimpleNamespace(**{k: getattr(asyncio, k) for k in dir(asyncio) if not k.startswith("__")})

        def wait_for(aw, timeout=None):
            return asyncio.wait_for(aw, None)

        proxy.wait_for = wait_for
        bds.asyncio = proxy
    shim = None
    if a.model == "2b":
        from detection_service.utils.dependencies.transformers_library_setup import transformers_manager as mgr
        from detection_service.utils.helpers.ai_response_parser import parse_ai_json_response

        init._background_init_advanced()
        assert mgr.is_available() and mgr.device == "cuda"
        log = []
        orig = mgr.generate_response

        async def traced(prompt, system_instruction=None, **kw):
            t0 = time.perf_counter()
            resp = await orig(prompt=prompt, system_instruction=system_instruction, **kw)
            n = len(mgr.tokenizer.encode(resp, add_special_tokens=False)) if resp else 0
            log.append({"seconds": time.perf_counter() - t0, "completion_tokens": n, "finish_reason": "length" if n >= 4091 else "stop",
                        "think_in_output": bool(resp and ("<think>" in resp or "</think>" in resp)), "json_parsed": bool(resp and parse_ai_json_response(resp) is not None), "head": (resp or "")[:200]})
            return resp

        mgr.generate_response = traced
    else:
        from llm_models import load
        from shim import Shim

        model, tok = load(a.model)
        shim = Shim(model, tok, port=PORT)
        shim.start()
        log = shim.log
        init._background_init_advanced_provider("custom")
    assert init.is_model_ready(__import__("detection_service.entity_detection", fromlist=["EntityDetectionEngine"]).EntityDetectionEngine.ADVANCED), "advanced engine not ready"

    app = FastAPI()
    app.include_router(router, prefix="/detect")
    client = TestClient(app)
    for sp in a.sample:
        s = json.load(open(sp))
        ids = s["ids"][: a.limit] if a.limit else s["ids"]
        path = a.out.format(gold=s["gold"])
        rows = [json.loads(l) for l in open(path, encoding="utf-8") if l.strip()] if os.path.exists(path) else []  # resume
        done = {r["id"] for r in rows}
        for d in load_gold(s["gold"], ids=[i for i in ids if i not in done]):
            log.clear()
            body = {"extracted_data": extracted_data(d), "requested_entities": '["ALL_ADVANCED"]', "threshold": 0.0, "include_text": True}
            t0 = time.perf_counter()
            r = client.post("/detect/advanced", json=body)
            row = {"id": d["id"], "seconds": time.perf_counter() - t0, "http": r.status_code, "requests": [dict(x) for x in log], "entities": []}
            if r.status_code == 200:
                res = r.json()["file_results"][0]["results"]
                seen = set()
                for p in res["redaction_mapping"]["pages"]:
                    for it in p["sensitive"]:
                        k = (it["entity_type"], it["original_text"])
                        if k not in seen:
                            seen.add(k)
                            row["entities"].append({"label": it["entity_type"], "text": it["original_text"], "start": it["start"], "end": it["end"], "score": it["score"]})
                row["incomplete"] = res.get("incomplete")
            rows.append(row)
            print(a.model, s["gold"], d["id"], f"{row['seconds']:.0f}s", row["http"], len(row["entities"]), [(q["completion_tokens"], q["finish_reason"]) for q in row["requests"]], row.get("incomplete"), flush=True)
            with open(path + ".tmp", "w", encoding="utf-8") as f:
                for x in rows:
                    f.write(json.dumps(x, ensure_ascii=False) + "\n")
            os.replace(path + ".tmp", path)
    if shim:
        shim.stop()
    print("peak GPU GB", torch.cuda.max_memory_allocated() / 1e9)


if __name__ == "__main__":
    main()
