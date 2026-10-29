"""Publish a checkpoint directory as a new version of a private Kaggle dataset.

Used by the trainer's --after-ckpt hook when KAGGLE_USERNAME / KAGGLE_KEY are set (from
the notebook's secrets). Without them it does nothing and the checkpoint survives only as
the kernel's output. Never prints the key.
"""
import json, os, shutil, subprocess, sys, tempfile

src, slug = sys.argv[1], sys.argv[2]
if not (os.environ.get("KAGGLE_USERNAME") and os.environ.get("KAGGLE_KEY")):
    print("publish_ckpt: no Kaggle credentials in the environment; skipped")
    sys.exit(0)
user = os.environ["KAGGLE_USERNAME"]
tmp = tempfile.mkdtemp()
dst = os.path.join(tmp, "ckpt", os.path.basename(src))
shutil.copytree(src, dst)
json.dump({"title": slug, "id": f"{user}/{slug}", "licenses": [{"name": "other"}]},
          open(os.path.join(tmp, "dataset-metadata.json"), "w"))
cmd = ["kaggle", "datasets", "version", "-p", tmp, "-m", os.path.basename(src), "--dir-mode", "tar"]
r = subprocess.run(cmd, capture_output=True, text=True)
if "Dataset not found" in (r.stdout + r.stderr) or r.returncode:
    r = subprocess.run(["kaggle", "datasets", "create", "-p", tmp, "--dir-mode", "tar"], capture_output=True, text=True)
print("publish_ckpt:", (r.stdout + r.stderr)[-300:])
shutil.rmtree(tmp, ignore_errors=True)
