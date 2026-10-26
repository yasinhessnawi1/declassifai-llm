"""Shared set-up for the GPU runs: one process, 35 % of the card, threads capped, the service importable."""

import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
SERVICE_PARENT = os.path.expanduser("~/safemedia")
MODELS = os.path.expanduser("~/safemedia/detection_eval_models")
os.environ.setdefault("ADVANCED_MODEL_DIR", os.path.join(MODELS, "advanced"))
os.environ.setdefault("STANDARD_MODEL_DIR", os.path.join(MODELS, "standard"))
os.environ.setdefault("INIT_ADVANCED_ON_STARTUP", "false")
os.environ.setdefault("TOKENIZERS_PARALLELISM", "false")
for _v in ("OMP_NUM_THREADS", "MKL_NUM_THREADS", "OPENBLAS_NUM_THREADS"):
    os.environ.setdefault(_v, "6")
sys.path.insert(0, SERVICE_PARENT)

import torch  # noqa: E402

torch.set_num_threads(6)
if torch.cuda.is_available():
    torch.cuda.set_per_process_memory_fraction(0.35)
