# Agent annotation pipeline (gold2 / slice2)

Sonnet subagents annotate corpus documents against `docs/ANNOTATION_SPEC.md`.

- `annot_v2_prompt.md`: annotator instructions. Fill `{TAG} {BATCH} {SRC} {IDS} {PURPOSE}`; 10 docs per agent.
  Agents work blind (no gold/slice/corpus labels) and write `<scratch>/{TAG}.jsonl`.
- gold2: two independent annotators per chunk → `make_adj_diff.py ann1 ann2 docs out_prefix` builds an
  agreed file + dispute worksheet → `adj_v2_prompt.md` adjudicator → `{TAG}_gold.jsonl` + rulings.
- slice2: one annotator per chunk, used as training data.
- Docs are sampled with `tools/sample_gold.py --exclude <all existing sets>` and relabelled with fresh
  ids (G2A…, S2A…); the original corpus labels are stripped so annotators cannot see them.

Calibration: two blind annotators agree at strict 0.93-0.95 / relaxed 0.98 before adjudication, and a single agent
re-annotating existing gold blind scores strict 0.795 / relaxed 0.922 against it (the strict gap is Tier C boundaries).
