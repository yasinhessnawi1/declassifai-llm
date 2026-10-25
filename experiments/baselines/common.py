"""Shared helpers for the baseline runs: gold loading, the product's input shape, prediction files.

The product's detection routes take extracted words with a bounding box per word, per page. The gold
documents are plain text, so each is turned into one page of words with synthetic boxes laid out in lines
(monospace-like grid, fixed page width). The page text the product rebuilds from those words
(single spaces between words) equals the gold text exactly, so the product's character offsets are offsets
into the gold text.
"""

from __future__ import annotations

import glob
import json
import os
import sys
from typing import Dict, Iterable, List

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
GOLD_PATTERNS = {"gold_v2": "data/gold_v2/*_gold.jsonl", "gold2_v2": "data/gold2_v2/*_gold.jsonl"}

CHAR_W, LINE_H, PAGE_W, MARGIN = 6.0, 14.0, 600.0, 20.0


def load_gold(name: str, limit: int | None = None, ids: Iterable[str] | None = None) -> List[dict]:
    docs = []
    for path in sorted(glob.glob(os.path.join(REPO, GOLD_PATTERNS[name]))):
        for line in open(path, encoding="utf-8"):
            if line.strip():
                docs.append(json.loads(line))
    if ids is not None:
        keep = set(ids)
        docs = [d for d in docs if d["id"] in keep]
    return docs[:limit] if limit else docs


def to_words(text: str) -> List[dict]:
    """Words with boxes for one page: greedy line wrap on a fixed grid, y grows downwards."""
    words, x, line = [], MARGIN, 0
    for tok in text.split():
        w = len(tok) * CHAR_W
        if x + w > PAGE_W - MARGIN and x > MARGIN:
            x, line = MARGIN, line + 1
        y0 = MARGIN + line * LINE_H
        words.append({"text": tok, "x0": x, "y0": y0, "x1": x + w, "y1": y0 + LINE_H - 2})
        x += w + CHAR_W
    return words


def extracted_data(doc: dict) -> dict:
    return {"pages": [{"page_number": 1, "words": to_words(doc["text_input"])}], "operation_id": doc["id"]}


def write_native(path: str, rows: List[dict]) -> None:
    """Native predictions: one line per document, {"id", "entities": [{label, text, start, end, score}], ...}."""
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")


def read_jsonl(path: str) -> List[dict]:
    return [json.loads(l) for l in open(path, encoding="utf-8") if l.strip()]
