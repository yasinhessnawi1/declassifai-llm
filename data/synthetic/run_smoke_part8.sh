#!/bin/sh
# Runs the part 8 case-file smoke (12 documents weighted to case files and dense) when the V100 has been free of other
# processes for two minutes; steps aside when a second GPU process appears, and resumes.
cd /home/coder/llm_finetune
OUT=data/synthetic/smoke_part8/
tries=0
while [ $tries -lt 30 ]; do
  tries=$((tries+1))
  n=0
  while [ $n -lt 12 ]; do
    if [ -z "$(nvidia-smi --query-compute-apps=pid --format=csv,noheader)" ]; then n=$((n+1)); else n=0; fi
    sleep 10
  done
  if [ -f ${OUT}run_manifest.json ]; then
    myenv/bin/python tools/generate_documents.py --backend hf --model Qwen/Qwen3.5-9B --load-in-4bit --gpu-fraction 0.6 --resume --resume-force --yield-when-gpu-busy 300 --out $OUT >> data/synthetic/smoke_part8.stdout 2>&1
  else
    myenv/bin/python tools/generate_documents.py --backend hf --model Qwen/Qwen3.5-9B --load-in-4bit --gpu-fraction 0.6 --dataset benchmark --n 12 --batch-size 3 --coverage-target 1 --seed 808 --shard-size 250 --profile-shares case_file=0.5,dense=0.4,typical=0.1 --yield-when-gpu-busy 300 --out $OUT >> data/synthetic/smoke_part8.stdout 2>&1
  fi
  if grep -q '"status": "finished"' ${OUT}run_manifest.json 2>/dev/null; then break; fi
  sleep 30
done
