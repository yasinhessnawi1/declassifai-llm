"""Does `requested_entities` change what the FAST engine finds, or only filter it?
Runs the engine class on a few documents (a) with all 26 labels, (b) once per label, and compares the sets."""

import asyncio
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
os.environ.setdefault("ADVANCED_MODEL_MODE", "none")
os.environ.setdefault("INIT_ADVANCED_ON_STARTUP", "false")
for v in ("OMP_NUM_THREADS", "MKL_NUM_THREADS"):
    os.environ.setdefault(v, "6")
sys.path.insert(0, os.path.expanduser("~/safemedia"))
from common import extracted_data, load_gold  # noqa: E402


def main(n):
    from detection_service.configs.fast_config import FAST_AVAILABLE_ENTITIES as L
    from detection_service.domain.document_models import DocumentProcessingModels as M, ExtractedData
    from detection_service.services.initialization_service import initialization_service as init

    init._background_init_fast()
    det = init.get_fast_detector()
    diff_docs, tall, tone, extra, lost = 0, 0.0, 0.0, 0, 0
    docs = load_gold("gold_v2", n)
    for d in docs:
        ed = extracted_data(d)
        pages = [M.PageData(page_number=1, words=[M.WordInfo(text=w["text"], bbox=M.BoundingBox(x0=w["x0"], y0=w["y0"], x1=w["x1"], y1=w["y1"])) for w in ed["pages"][0]["words"]])]
        data = ExtractedData(pages=pages, total_document_pages=1, empty_pages=[], operation_id=d["id"], file_name=d["id"], metadata=None, error=None)
        t = d["text_input"]
        t0 = time.perf_counter()
        a = {(e.entity_type, t[e.start:e.end]) for e in asyncio.run(det.detect_sensitive_data_async(data, L)).entities}
        tall += time.perf_counter() - t0
        b = set()
        t0 = time.perf_counter()
        for lab in L:
            det.cache.clear() if hasattr(det.cache, "clear") else None
            b |= {(e.entity_type, t[e.start:e.end]) for e in asyncio.run(det.detect_sensitive_data_async(data, [lab])).entities}
        tone += time.perf_counter() - t0
        diff_docs += a != b
        extra += len(b - a)
        lost += len(a - b)
    print(f"{len(docs)} docs: ALL {tall / len(docs):.2f} s/doc, PER-ENTITY {tone / len(docs):.2f} s/doc ({len(L)} calls); documents whose sets differ: {diff_docs}; strings only per-entity: {extra}; only ALL: {lost}")


if __name__ == "__main__":
    main(int(sys.argv[1]))
