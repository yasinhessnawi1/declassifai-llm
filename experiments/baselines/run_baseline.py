"""Run a product engine on gold documents and write native predictions (CPU).

Modes
  raw_model    the model called directly: spaCy NER (fast) or GLiNER predict_entities (standard)
  stages       the product's engine class, then verification, then the pattern backstop, one step at a time
               (writes R1, V, B)
  harness      the product's own detection route (POST /detect/fast | /detect/standard), served from a
               minimal app that mounts only that router (no licence check, TLS or caller middleware)

Native output keeps the product's own labels; the mapping to the 59 types is applied afterwards
(to_scored.py), so one run serves every mapping.

    python run_baseline.py --engine fast --mode harness --gold gold_v2 --limit 5 --out /tmp/x.jsonl
"""

from __future__ import annotations

import argparse
import asyncio
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

# One place for the service's checkout and the model directories (outside the checkout).
SERVICE_PARENT = os.path.expanduser("~/safemedia")
MODELS = os.path.expanduser("~/safemedia/detection_eval_models")
os.environ.setdefault("STANDARD_MODEL_DIR", os.path.join(MODELS, "standard"))
os.environ.setdefault("ADVANCED_MODEL_DIR", os.path.join(MODELS, "advanced"))
os.environ.setdefault("ADVANCED_MODEL_MODE", "none")
os.environ.setdefault("INIT_ADVANCED_ON_STARTUP", "false")
os.environ.setdefault("TOKENIZERS_PARALLELISM", "false")
# The cgroup quota is 6 CPUs although the host reports 96.
for var in ("OMP_NUM_THREADS", "MKL_NUM_THREADS", "OPENBLAS_NUM_THREADS", "NUMEXPR_NUM_THREADS"):
    os.environ.setdefault(var, "6")
sys.path.insert(0, SERVICE_PARENT)

import torch  # noqa: E402

torch.set_num_threads(int(os.environ["OMP_NUM_THREADS"]))

from common import extracted_data, load_gold, write_native  # noqa: E402


def run_spacy_raw(docs):
    import spacy

    nlp = spacy.load("nb_declassifai_ner_pii")
    rows = []
    for d in docs:
        t0 = time.perf_counter()
        doc = nlp(d["text_input"])
        ents = [{"label": e.label_, "text": e.text, "start": e.start_char, "end": e.end_char, "score": None} for e in doc.ents]
        rows.append({"id": d["id"], "entities": ents, "seconds": time.perf_counter() - t0})
    return rows


from run_baseline_chunks import whitespace_chunks as _whitespace_chunks  # noqa: E402


def run_gliner_raw(docs, model_id="yasin9999/gliner_finetuned_v1", labels="product"):
    from gliner import GLiNER

    from detection_service.configs.standard_config import STANDARD_AVAILABLE_ENTITIES
    import mapping

    model = GLiNER.from_pretrained(model_id)
    model.eval()
    label_list = STANDARD_AVAILABLE_ENTITIES if labels == "product" else sorted({v for v in mapping.PLAIN.values()})
    rows = []
    for d in docs:
        t0 = time.perf_counter()
        ents = []
        for s, e in _whitespace_chunks(d["text_input"]):
            for p in model.predict_entities(d["text_input"][s:e], label_list, threshold=0.40):
                ents.append({"label": p["label"], "text": p["text"], "start": s + p["start"], "end": s + p["end"], "score": p["score"]})
        rows.append({"id": d["id"], "entities": ents, "seconds": time.perf_counter() - t0})
    return rows


def _init_service(engine):
    """Start the engine the way the service's startup does (its own initialisation steps, run in this thread)."""
    from detection_service.services.initialization_service import initialization_service as init

    if engine == "fast":
        init._background_init_fast()
    else:
        init._maybe_background_init_standard()
    return init


def _entities(result, text):
    """What the route would emit at this step: the redaction mapping's items (not the entity list: verification
    changes the scores of the entity list, while the route's response and its threshold use the items' scores)."""
    seen, out = set(), []
    for page in result.redaction_mapping.pages:
        for it in page.sensitive:
            key = (it.entity_type, it.original_text)
            if key not in seen:
                seen.add(key)
                out.append({"label": it.entity_type, "text": it.original_text, "start": it.start, "end": it.end, "score": it.score})
    return out


def run_stages(docs, engine):
    """The engine class, then the route's own later steps one at a time, with the product's functions:
    R1 = detector.detect_sensitive_data_async; V = after _apply_verification_filtering;
    B = after apply_pattern_backstop. The threshold (last step) is applied afterwards by score."""
    from detection_service.configs.fast_config import FAST_AVAILABLE_ENTITIES
    from detection_service.configs.standard_config import STANDARD_AVAILABLE_ENTITIES
    from detection_service.domain.document_models import DocumentProcessingModels as M
    from detection_service.domain.document_models import ExtractedData
    from detection_service.entity_detection import EntityDetectionEngine
    from detection_service.domain.detection_models import DetectorConfig
    from detection_service.entity_detection.pattern_backstop import apply_pattern_backstop
    from detection_service.services.base_detect_service import BaseDetectionService
    from detection_service.utils.system_utils.data_minimization import minimize_extracted_data

    init = _init_service(engine)
    labels = FAST_AVAILABLE_ENTITIES if engine == "fast" else STANDARD_AVAILABLE_ENTITIES
    det = init.get_fast_detector() if engine == "fast" else init.get_detector(
        EntityDetectionEngine.STANDARD, DetectorConfig(entities=labels, model_name="standard"))
    out = {"R1": [], "V": [], "B": []}
    for d in docs:
        ed = extracted_data(d)
        pages = [M.PageData(page_number=1, words=[M.WordInfo(text=w["text"], bbox=M.BoundingBox(x0=w["x0"], y0=w["y0"], x1=w["x1"], y1=w["y1"])) for w in ed["pages"][0]["words"]])]
        data = ExtractedData(pages=pages, total_document_pages=1, empty_pages=[], operation_id=d["id"], file_name=d["id"], metadata=None, error=None)
        mini = minimize_extracted_data(data)
        t = d["text_input"]
        t0 = time.perf_counter()
        raw = asyncio.run(det.detect_sensitive_data_async(mini, labels))
        t1 = time.perf_counter()
        r1 = _entities(raw, t)
        incomplete = [str(i) for i in (raw.incomplete or [])]
        ver = asyncio.run(BaseDetectionService._apply_verification_filtering(raw, mini, d["id"]))
        t2 = time.perf_counter()
        v = _entities(ver, t)
        ver.incomplete = list(raw.incomplete or [])
        bs = apply_pattern_backstop(ver, mini, labels)
        t3 = time.perf_counter()
        b = _entities(bs, t)
        out["R1"].append({"id": d["id"], "entities": r1, "seconds": t1 - t0, "incomplete": incomplete})
        out["V"].append({"id": d["id"], "entities": v, "seconds": t2 - t1, "incomplete": incomplete})
        out["B"].append({"id": d["id"], "entities": b, "seconds": t3 - t2, "incomplete": incomplete})
    return out


def run_harness(docs, engine, threshold):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from detection_service.api.routes.detect_routes import router

    _init_service(engine)
    app = FastAPI()
    app.include_router(router, prefix="/detect")
    client = TestClient(app)
    rows = []
    for d in docs:
        body = {"extracted_data": extracted_data(d), "requested_entities": '["ALL_FAST"]' if engine == "fast" else '["ALL_STANDARD"]',
                "threshold": threshold, "include_text": True}
        t0 = time.perf_counter()
        r = client.post(f"/detect/{engine}", json=body)
        sec = time.perf_counter() - t0
        if r.status_code != 200:
            rows.append({"id": d["id"], "entities": [], "seconds": sec, "error": f"HTTP {r.status_code}"})
            continue
        res = r.json()["file_results"][0]["results"]
        seen, ents = set(), []
        for page in res["redaction_mapping"]["pages"]:
            for it in page["sensitive"]:
                key = (it["entity_type"], it["original_text"])
                if key not in seen:
                    seen.add(key)
                    ents.append({"label": it["entity_type"], "text": it["original_text"], "start": it["start"], "end": it["end"], "score": it["score"], "engine": it.get("engine")})
        rows.append({"id": d["id"], "entities": ents, "seconds": sec, "incomplete": res.get("incomplete")})
    return rows


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--engine", choices=["fast", "standard"], required=True)
    ap.add_argument("--mode", choices=["raw_model", "stages", "harness"], required=True)
    ap.add_argument("--gold", nargs="+", choices=["gold_v2", "gold2_v2"], default=["gold_v2"])
    ap.add_argument("--limit", type=int)
    ap.add_argument("--gliner-id", default="yasin9999/gliner_finetuned_v1", help="raw_model on standard: which GLiNER checkpoint")
    ap.add_argument("--labels", choices=["product", "plain"], default="product", help="raw_model on standard: label set")
    ap.add_argument("--threshold", type=float, default=0.0, help="harness only; 0 keeps every entity (filter later by score)")
    ap.add_argument("--out", required=True, help="path template with {gold} (and {stage} for --mode stages)")
    a = ap.parse_args()
    for g in a.gold:
        docs = load_gold(g, a.limit)
        if a.mode == "raw_model":
            res = {None: run_spacy_raw(docs) if a.engine == "fast" else run_gliner_raw(docs, a.gliner_id, a.labels)}
        elif a.mode == "stages":
            res = run_stages(docs, a.engine)
        else:
            res = {None: run_harness(docs, a.engine, a.threshold)}
        for stage, rows in res.items():
            path = a.out.format(gold=g, stage=stage)
            write_native(path, rows)
            print(f"{a.engine}/{a.mode}/{stage} {g}: {len(rows)} docs, {sum(len(r['entities']) for r in rows)} entities, {sum(r['seconds'] for r in rows):.1f}s -> {path}", flush=True)


if __name__ == "__main__":
    main()
