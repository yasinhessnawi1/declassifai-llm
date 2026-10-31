"""G19_recall, the recall auditor: find the personal data a document states and nothing labels.

Labels by construction cannot see a fact the model wrote on its own. The restatement gate and the regex
sweeps keep losing to paraphrase: an independent reading of 60 benchmark documents still found 4.5 % of
the personal data unlabelled, with restatements alone at 28 of 59 misses. This module adds a pass after
every other gate has accepted a document, in three steps.

1. **Candidates, on the CPU.** A trained span tagger (`experiments/tagger`, checkpoint chosen by
   `--recall-tagger`) reads the accepted text. Every predicted string that no label of a compatible type
   covers marks its *sentence* as a candidate. The tagger's span boundaries are never written as labels:
   on the benchmark that would make the benchmark agree with the tagger and inflate its score.
2. **A decision, by the generator's own model.** The same backend that audits (G11) is shown the
   candidate sentence, a sentence of context on each side, the rulebook definition of the candidate
   types and the boundary rules B1, B2 and B18, and answers with `{"type", "span"}` lines written
   verbatim from the sentence, or `NOT_PII`.
3. **Accept or reject.** A span is accepted only when it is a verbatim substring of the sentence, its
   type is in the taxonomy, no occurrence of it lies inside a longer word, and the document still passes
   `validate_labels`. A candidate the model cannot decide (an empty reply, a reply that is not the
   format, `NOT_PII` together with spans) or decides inconsistently (a string it accepts in one sentence
   and calls not-PII in another) rejects the document: gate `G19_recall`.

Every label the run writes records where it came from, `planned`, `sweep` or `auditor`, so that the
share of the benchmark that depends on this pass can be read off per type (`provenance`, `recall_report`).

The module holds no state of its own beyond the loaded tagger. `RecallTagger` loads the checkpoint once
per run on the CPU with the thread count capped; `MockTagger` is the deterministic stand-in the harness
uses.
"""

from __future__ import annotations

import json
import os
import re
import time
from typing import Dict, Iterable, List, Optional, Sequence, Set, Tuple

import gendoc_gates as gates
import gendoc_review as review
from validate_labels import validate_record

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SPEC_PATH = os.path.join(REPO_ROOT, "docs", "ANNOTATION_SPEC.md")
DEFAULT_TAGGER = os.path.join(REPO_ROOT, "models", "tagger_norbert3_small_d2_2")
MOCK_TAGGER = "mock"
MAX_TAGGER_THREADS = 6

RECALL_OPEN = "<<<SETNING>>>"
RECALL_CLOSE = "<<<SLUTT PÅ SETNING>>>"
NOT_PII = "NOT_PII"

# A predicted string shorter than this, or not starting and ending on a word boundary, is the tagger
# splitting a word-piece (`ell Aas`, `år`), not a finding; it would cost a model call for nothing.
MIN_CANDIDATE_CHARS = 3
# Function words the tagger sometimes predicts alone (`for` as ECONOMIC_STATUS); never a finding.
_FUNCTION_WORDS = frozenset(
    "for og i på av til med om er har som en et ei ein eit den det de dei ikke ikkje fra frå ved etter før mot "
    "også òg eller men at da då når kor hvor hva kva hun han ho hen vi du jeg eg oss seg sin si sitt sine".split())
# The sentence-and-context window: one sentence before and one after.
CONTEXT_SENTENCES = 1
# Character caps on the excerpts of the rulebook put into one prompt.
SECTION_CAP = 1300
RULE_CAP = 1500


# ---------------------------------------------------------------------------------------------------
# The tagger
# ---------------------------------------------------------------------------------------------------

class RecallTagger:
    """The trained span tagger, loaded once per run and run on the CPU.

    Args:
        checkpoint: A directory with `tagger.pt`, `tagger.json` and the tokenizer (`experiments/tagger`).
        threads: The most torch threads the tagger may use; the box reports 96 CPUs and holds a quota of 6.
    """

    def __init__(self, checkpoint: str = DEFAULT_TAGGER, threads: int = MAX_TAGGER_THREADS):
        self.checkpoint = checkpoint
        self.threads = threads
        self._model = None
        self._tok = None
        self._meta: dict = {}
        self._tagger_module = None
        self.load_seconds = 0.0

    def _load(self) -> None:
        import sys

        import torch
        from transformers import AutoTokenizer
        started = time.time()
        sys.path.insert(0, os.path.join(REPO_ROOT, "experiments", "tagger"))
        import tagger as tagger_module  # noqa: E402
        self._tagger_module = tagger_module
        torch.set_num_threads(max(1, min(self.threads, tagger_module.cpu_budget())))
        self._meta = json.load(open(os.path.join(self.checkpoint, "tagger.json"), encoding="utf-8"))
        tagger_module.adopt_checkpoint_types(self._meta)
        self._tok = AutoTokenizer.from_pretrained(self.checkpoint, trust_remote_code=True)
        model = tagger_module.Tagger(self._meta["base"])
        model.load_state_dict(torch.load(os.path.join(self.checkpoint, "tagger.pt"), map_location="cpu", weights_only=True))
        self._model = model.to("cpu").eval()
        self.load_seconds = round(time.time() - started, 1)

    def predict(self, text: str) -> Dict[str, List[str]]:
        """Return `{TYPE: [predicted strings]}` for one document."""
        if self._model is None:
            self._load()
        return self._tagger_module.predict_doc(self._model, self._tok, text, self._meta["max_len"],
                                               self._meta["stride"], "cpu")


# The stand-in the harness uses: it predicts what a person would call a relative or an age that the
# regex sweeps do not know, so a document can be made to carry a candidate on purpose. It has no
# model; it is a pattern list, and the harness checks the pipeline around it, not the tagger.
_MOCK_PREDICTIONS: Dict[str, "re.Pattern"] = {
    "FAMILY_RELATION": re.compile(r"(?<![\wæøåÆØÅ])(?:onkelen|tanten|nevøen|niesen|svogeren|bestefaren|bestemora)(?![\wæøåÆØÅ])"),
    "HEALTH": re.compile(r"(?<![\wæøåÆØÅ])(?:magesår|migrene|astma)(?![\wæøåÆØÅ])"),
    "AGE": re.compile(r"(?<![\wæøåÆØÅ])\d{1,3} vintrar(?![\wæøåÆØÅ])"),
}


class MockTagger:
    """Deterministic stand-in for `RecallTagger`: predicts the strings of `_MOCK_PREDICTIONS`."""

    load_seconds = 0.0

    def predict(self, text: str) -> Dict[str, List[str]]:
        out: Dict[str, List[str]] = {}
        for etype, rx in _MOCK_PREDICTIONS.items():
            found = list(dict.fromkeys(m.group(0) for m in rx.finditer(text)))
            if found:
                out[etype] = found
        return out


def load_tagger(spec: Optional[str]):
    """Build the tagger a run uses: `mock`, a checkpoint directory, or None for the default checkpoint."""
    if spec == MOCK_TAGGER:
        return MockTagger()
    return RecallTagger(spec or DEFAULT_TAGGER)


# ---------------------------------------------------------------------------------------------------
# Candidates
# ---------------------------------------------------------------------------------------------------

def sentences(text: str) -> List[Tuple[int, int]]:
    """The `(start, end)` of every non-empty sentence or line of `text`."""
    return [(a, b) for a, b in gates.sentence_spans(text) if text[a:b].strip()]


def _word_aligned(text: str, a: int, b: int) -> bool:
    before = text[a - 1] if a > 0 else " "
    after = text[b] if b < len(text) else " "
    return not (before.isalnum() and text[a].isalnum()) and not (after.isalnum() and text[b - 1].isalnum())


def _label_intervals(text: str, output: Dict[str, List[str]]) -> List[Tuple[str, int, int]]:
    return [(etype, a, b) for etype, spans in output.items() for span in spans if span
            for a, b in review.occurrences(text, span)]


def covered(a: int, b: int, etype: str, labels: Sequence[Tuple[str, int, int]]) -> bool:
    """Whether a label of a compatible type already covers `text[a:b]` predicted as `etype`.

    Compatible means the same type touching the span, or any label that contains the span whole: the
    rulebook lets a name, a place, an organisation, a date and an identifier nest inside a clause, so a
    prediction lying inside a longer label is that label's business, not a missing one.
    """
    for t, c, d in labels:
        if t == etype and c < b and a < d:
            return True
        if c <= a and b <= d:
            return True
    return False


def find_candidates(text: str, output: Dict[str, List[str]], predictions: Dict[str, List[str]],
                    protected: Sequence[Tuple[int, int]] = ()) -> List[dict]:
    """Group the uncovered predictions by sentence.

    Args:
        text: The accepted document.
        output: Its labels so far.
        predictions: The tagger's `{TYPE: [strings]}`.
        protected: Intervals that must stay unlabelled (the planted near-miss sentences).

    Returns:
        One dict per candidate sentence, in text order: `{"start", "end", "sentence", "predicted":
        [{"type", "string"}]}`. The predicted strings are what made it a candidate; they are never labels.
    """
    labels = _label_intervals(text, output)
    spans = sentences(text)
    by_sentence: Dict[int, dict] = {}
    for etype, strings in predictions.items():
        for string in strings:
            if len(string.strip()) < MIN_CANDIDATE_CHARS or string.strip().lower() in _FUNCTION_WORDS:
                continue
            for a, b in review.occurrences(text, string):
                if not _word_aligned(text, a, b) or covered(a, b, etype, labels):
                    continue
                if any(lo < b and a < hi for lo, hi in protected):
                    continue
                idx = next((i for i, (s, e) in enumerate(spans) if s <= a < e), None)
                if idx is None:
                    continue
                entry = by_sentence.setdefault(idx, {"start": spans[idx][0], "end": spans[idx][1],
                                                     "sentence": text[spans[idx][0]:spans[idx][1]].strip(),
                                                     "predicted": [], "index": idx})
                if {"type": etype, "string": string} not in entry["predicted"]:
                    entry["predicted"].append({"type": etype, "string": string})
    return [by_sentence[i] for i in sorted(by_sentence)]


# ---------------------------------------------------------------------------------------------------
# The rulebook excerpt
# ---------------------------------------------------------------------------------------------------

_SPEC_CACHE: Dict[str, str] = {}


def _spec(path: str = SPEC_PATH) -> str:
    if path not in _SPEC_CACHE:
        _SPEC_CACHE[path] = open(path, encoding="utf-8").read()
    return _SPEC_CACHE[path]


def _between(text: str, start_re: str, end_re: str) -> str:
    m = re.search(start_re, text, re.MULTILINE)
    if not m:
        return ""
    rest = text[m.start():]
    e = re.search(end_re, rest[len(m.group(0)):], re.MULTILINE)
    return (rest[:len(m.group(0)) + e.start()] if e else rest).strip()


def boundary_rules(spec: Optional[str] = None) -> str:
    """B1, B2 and B18 from the rulebook, each cut to `RULE_CAP` characters."""
    spec = spec if spec is not None else _spec()
    parts = []
    for tag, nxt in (("B1", "B2"), ("B2", "B3"), ("B18", "B19")):
        body = _between(spec, rf"^\*\*{tag} — ", rf"^\*\*{nxt} — ")
        if body:
            parts.append(body[:RULE_CAP].rstrip())
    return "\n\n".join(parts)


def type_section(etype: str, spec: Optional[str] = None) -> str:
    """The Definition, Include, Exclude and Boundary-rule subsections of one type, cut to `SECTION_CAP` each."""
    spec = spec if spec is not None else _spec()
    heading = re.search(rf"^### [^\n]*\b{re.escape(etype)}\b[^\n]*$", spec, re.MULTILINE)
    if not heading:
        return ""
    rest = spec[heading.end():]
    stop = re.search(r"^### ", rest, re.MULTILINE)
    body = rest[:stop.start()] if stop else rest
    pieces = []
    for name in ("Definition", "Include", "Exclude", "Boundary rule"):
        part = _between(body, rf"^#### {name}[^\n]*$", r"^#### ")
        if part:
            lines = part.split("\n", 1)
            pieces.append(f"{lines[0].lstrip('# ').strip()}:" + (("\n" + lines[1].strip())[:SECTION_CAP] if len(lines) > 1 else ""))
    return f"{etype}\n" + "\n".join(pieces)


# ---------------------------------------------------------------------------------------------------
# The prompt and the reply
# ---------------------------------------------------------------------------------------------------

_TASK = """Du er annotatør i et datasett-prosjekt for personopplysninger i norske dokumenter. Under står én \
setning fra et dokument, med en setning før og en etter som bare er kontekst. En maskinell forskanner mener at \
setningen kan inneholde personopplysninger som ennå ikke er registrert.

Oppgave: Avgjør etter regelverket under om setningen inneholder personopplysninger som IKKE står i listen over \
registrerte opplysninger. Skriv hver slik opplysning som en JSON-linje

{"type": "<TYPE>", "span": "<ordrett utdrag av SETNINGEN>"}

der "span" er kopiert tegn for tegn fra setningen (ikke fra konteksten), avgrenset etter regelverket. Bruk bare \
typer fra listen. Forskannerens forslag kan være feil og er ikke et fasit: sitér aldri forslaget uten at \
regelverket gir samme grense. Hvis setningen ikke inneholder noe som mangler, svar med ordet NOT_PII alene på \
én linje. Svar enten med JSON-linjer eller med NOT_PII, aldri med begge, og ikke skriv forklaringer."""


def build_recall_prompt(candidate: dict, context_before: str, context_after: str,
                        labelled_here: Sequence[Tuple[str, str]], types: Sequence[str], doc_seed: int,
                        spec: Optional[str] = None) -> str:
    """Build the prompt for one candidate sentence.

    Args:
        candidate: A dict of `find_candidates`.
        context_before: The sentence before, or "".
        context_after: The sentence after, or "".
        labelled_here: `(type, string)` of the labels that lie in the sentence.
        types: Every type name of the taxonomy.
        doc_seed: Echoed into the mock manifest.
        spec: The rulebook text; read from `docs/ANNOTATION_SPEC.md` when None.

    Returns:
        The prompt, with a machine-readable manifest after `MANIFEST_SENTINEL` for the mock backend.
    """
    from gendoc_backends import MANIFEST_SENTINEL
    wanted = list(dict.fromkeys(p["type"] for p in candidate["predicted"]))
    sections = "\n\n".join(s for s in (type_section(t, spec) for t in wanted) if s)
    rules = boundary_rules(spec)
    registered = "\n".join(f"- {t}: «{s}»" for t, s in labelled_here) or "- (ingen)"
    proposed = "\n".join(f"- {p['type']}: «{p['string']}»" for p in candidate["predicted"])
    body = (
        f"{_TASK}\n\nTyper: {', '.join(types)}\n\nRegler for hvor et utdrag begynner og slutter:\n{rules}\n\n"
        f"Definisjon av de foreslåtte typene:\n{sections}\n\n"
        f"Kontekst før: {context_before or '(ingen)'}\n{RECALL_OPEN}\n{candidate['sentence']}\n{RECALL_CLOSE}\n"
        f"Kontekst etter: {context_after or '(ingen)'}\n\n"
        f"Allerede registrert i setningen:\n{registered}\n\nForskannerens forslag:\n{proposed}\n"
    )
    manifest = ([f"SEED|{doc_seed}", "RECALL|1"]
                + [f"CANDIDATE|{p['type']}|{p['string']}" for p in candidate["predicted"]]
                + [f"REGISTERED|{t}|{s}" for t, s in labelled_here])
    return body + "\n" + MANIFEST_SENTINEL + "\n" + "\n".join(manifest)


def parse_recall_reply(reply: str) -> dict:
    """Parse a reply into `{"items": [(type, span)], "not_pii": bool, "problems": [str]}`.

    Code fences and blank lines are ignored. A line that is neither a JSON object with `type` and
    `span` nor `NOT_PII` is a problem, and so are `NOT_PII` together with items, and an empty reply.
    """
    items: List[Tuple[str, str]] = []
    not_pii, problems = False, []
    lines = [ln.strip() for ln in reply.strip().splitlines() if ln.strip() and not ln.strip().startswith("```")]
    if not lines:
        return {"items": [], "not_pii": False, "problems": ["empty_reply"]}
    for line in lines:
        if line.rstrip(".").upper() == NOT_PII:
            not_pii = True
            continue
        try:
            obj = json.loads(line.rstrip(","))
        except ValueError:
            problems.append(f"not_json: {line[:60]}")
            continue
        if not isinstance(obj, dict) or not isinstance(obj.get("type"), str) or not isinstance(obj.get("span"), str) \
                or not obj["span"].strip():
            problems.append(f"bad_item: {line[:60]}")
            continue
        items.append((obj["type"].strip(), obj["span"]))
    if not_pii and items:
        problems.append("not_pii_with_items")
    return {"items": items, "not_pii": not_pii, "problems": problems}


# ---------------------------------------------------------------------------------------------------
# Deciding a document
# ---------------------------------------------------------------------------------------------------

def _embedded(text: str, span: str) -> bool:
    """Whether some occurrence of `span` lies inside a longer word (the label is by string, so it would mislabel it)."""
    for a, b in review.occurrences(text, span):
        if (a > 0 and text[a - 1].isalnum() and span[0].isalnum()) or (b < len(text) and text[b].isalnum() and span[-1].isalnum()):
            return True
    return False


def decide(text: str, output: Dict[str, List[str]], candidates: Sequence[dict], replies: Sequence[str],
           types: Sequence[str], types_config_types: Sequence[str],
           protected: Sequence[Tuple[int, int]] = ()) -> dict:
    """Turn the model's replies into additions, or into a rejection.

    Args:
        text: The accepted document.
        output: Its labels (not modified).
        candidates: The candidate sentences, in the order of `replies`.
        replies: The model's reply for each candidate.
        types: The taxonomy's type names.
        types_config_types: The type names `validate_labels` allows.
        protected: Intervals that must stay unlabelled.

    Returns:
        `{"ok", "output", "added": [{type, span, sentence}], "decisions": [...], "problems": [...]}`. When
        `ok` is False the document is rejected (`G19_recall`) and `problems` says why; `output` is then
        the labels as given.
    """
    out = {k: list(v) for k, v in output.items()}
    decisions: List[dict] = []
    problems: List[dict] = []
    added: List[dict] = []
    not_pii_sentences: List[str] = []
    for cand, reply in zip(candidates, replies):
        parsed = parse_recall_reply(reply)
        entry = {"sentence": cand["sentence"], "predicted": cand["predicted"], "reply": reply.strip()[:400],
                 "added": [], "outcome": None}
        decisions.append(entry)
        if parsed["problems"]:
            entry["outcome"] = "undecided"
            problems.append({"code": "undecided", "sentence": cand["sentence"][:120], "why": parsed["problems"]})
            continue
        if parsed["not_pii"]:
            entry["outcome"] = "not_pii"
            not_pii_sentences.append(cand["sentence"])
            continue
        entry["outcome"] = "covered"
        for etype, span in parsed["items"]:
            if etype not in types:
                problems.append({"code": "unknown_type", "sentence": cand["sentence"][:120], "type": etype})
                entry["outcome"] = "inconsistent"
                continue
            if span not in cand["sentence"]:
                problems.append({"code": "not_verbatim", "sentence": cand["sentence"][:120], "span": span, "type": etype})
                entry["outcome"] = "inconsistent"
                continue
            etype, normalised, rule = review.normalise_auditor_span(etype, span, cand["sentence"])
            if normalised is None:
                problems.append({"code": "auditor_span_refused", "sentence": cand["sentence"][:120], "span": span,
                                 "type": etype, "why": rule})
                entry["outcome"] = "inconsistent"
                continue
            span = normalised
            if span in out.get(etype, []):
                continue
            if any(lo < b and a < hi for lo, hi in protected for a, b in review.occurrences(text, span)):
                continue  # a planted near-miss sentence stays unlabelled; the span is not taken
            if _embedded(text, span):
                problems.append({"code": "span_inside_a_longer_word", "sentence": cand["sentence"][:120], "span": span})
                entry["outcome"] = "inconsistent"
                continue
            if review.occurrences(text, span) and all(
                    any(t == etype and c <= a and b <= d for t, c, d in _label_intervals(text, out))
                    for a, b in review.occurrences(text, span)):
                continue  # already inside a longer label of this type
            out.setdefault(etype, []).append(span)
            pruned = review.prune_redundant_nested(text, out)
            violations = validate_record({"text_input": text, "output": pruned}, list(types_config_types))
            if violations:
                out[etype].remove(span)
                problems.append({"code": "fails_validate_labels", "sentence": cand["sentence"][:120], "span": span,
                                 "violations": [v["code"] for v in violations][:3]})
                entry["outcome"] = "inconsistent"
                continue
            out = {k: list(v) for k, v in pruned.items()}
            entry["added"].append({"type": etype, "span": span})
            added.append({"type": etype, "span": span, "sentence": cand["sentence"]})
            entry["outcome"] = "added"
    # a string accepted in one sentence and called not-PII in another is decided both ways
    for item in added:
        for sentence in not_pii_sentences:
            if item["span"] in sentence:
                problems.append({"code": "decided_both_ways", "span": item["span"], "type": item["type"],
                                 "sentence": sentence[:120]})
    ok = not problems
    return {"ok": ok, "output": out if ok else output, "added": added if ok else [], "decisions": decisions,
            "problems": problems}


def context_of(text: str, spans: Sequence[Tuple[int, int]], idx: int) -> Tuple[str, str]:
    """The sentence before and the one after sentence `idx` (empty at the ends)."""
    before = text[spans[idx - 1][0]:spans[idx - 1][1]].strip() if idx > 0 and CONTEXT_SENTENCES else ""
    after = text[spans[idx + 1][0]:spans[idx + 1][1]].strip() if idx + 1 < len(spans) and CONTEXT_SENTENCES else ""
    return before, after


# ---------------------------------------------------------------------------------------------------
# The targeted restatement check
# ---------------------------------------------------------------------------------------------------

RESTATE_OPEN = "<<<DOKUMENT>>>"
RESTATE_CLOSE = "<<<SLUTT PÅ DOKUMENT>>>"
RESTATE_TOKENS_PER_CLAUSE = 70
RESTATE_TOKENS_BASE = 60

_RESTATE_TASK = """Du er annotatør i et datasett-prosjekt for personopplysninger i norske dokumenter. Under står et \
dokument og en nummerert liste over opplysninger som allerede er registrert som utdrag (klausuler) i dokumentet.

Oppgave: For hver klausul, avgjør om en ANNEN setning i dokumentet sier det samme faktumet (om samme person, med \
andre ord eller gjentatt). Regelverket (B6) gjør hver slik gjentakelse til et utdrag for seg. Hvis ja, skriv hvert \
slikt utdrag ordrett fra dokumentet, avgrenset etter reglene for hvor et utdrag begynner og slutter. Selve klausulen \
og setningen den står i regnes ikke. Et utdrag er aldri en hel setning, har ikke punktum til slutt og har ikke en \
leddsetning til.

Svar med én JSON-linje per klausul, i rekkefølge:

{"clause": <nummer>, "spans": ["<ordrett utdrag>", ...]}

Bruk en tom liste når ingen annen setning sier det samme. Bruk "spans": null bare hvis du ikke kan avgjøre det. \
Ikke skriv forklaringer."""


def restatement_clauses(output: Dict[str, List[str]], planned: Iterable[Tuple[str, str]]) -> List[Tuple[str, str]]:
    """The tier-C clauses of a document: the planned clause labels of the types B6 applies to, as labelled."""
    planned_by_type: Dict[str, List[str]] = {}
    for etype, value in planned:
        if value:
            planned_by_type.setdefault(etype, []).append(value)
    clauses = []
    for etype in sorted(review._RESTATEMENT_TYPES):
        for span in output.get(etype, []):
            if any(v == span or v in span or span in v for v in planned_by_type.get(etype, [])):
                clauses.append((etype, span))
    return clauses


def build_restatement_prompt(text: str, clauses: Sequence[Tuple[str, str]], types: Sequence[str], doc_seed: int,
                             spec: Optional[str] = None) -> str:
    """One prompt for all the clauses of a document (a single model call per document)."""
    from gendoc_backends import MANIFEST_SENTINEL
    wanted = list(dict.fromkeys(t for t, _c in clauses))
    sections = "\n\n".join(s for s in (type_section(t, spec) for t in wanted) if s)
    listing = "\n".join(f"{i}. {t}: «{c}»" for i, (t, c) in enumerate(clauses, 1))
    body = (f"{_RESTATE_TASK}\n\nTyper: {', '.join(types)}\n\nRegler for hvor et utdrag begynner og slutter:\n{boundary_rules(spec)}\n\n"
            f"Definisjon av typene:\n{sections}\n\n{RESTATE_OPEN}\n{text}\n{RESTATE_CLOSE}\n\nRegistrerte klausuler:\n{listing}\n")
    manifest = [f"SEED|{doc_seed}", "RESTATE|1"] + [f"CLAUSE|{i}|{t}|{c}" for i, (t, c) in enumerate(clauses, 1)]
    return body + "\n" + MANIFEST_SENTINEL + "\n" + "\n".join(manifest)


def parse_restatement_reply(reply: str, n: int) -> dict:
    """Parse a reply into `{"answers": {clause number: [spans] | None}, "problems": [str]}`.

    A clause with no line, a line that is not JSON of the format, and `spans: null` are problems
    (the check could not decide).
    """
    answers: Dict[int, Optional[List[str]]] = {}
    problems: List[str] = []
    body = "\n".join(ln for ln in reply.strip().splitlines() if not ln.strip().startswith("```")).strip()
    items: List[Tuple[str, object]] = []  # (raw line for messages, parsed object)
    if body.startswith("["):
        try:
            items = [(json.dumps(o, ensure_ascii=False), o) for o in json.loads(body)]
        except ValueError:
            problems.append(f"not_json: {body[:60]}")
    else:
        for line in (ln.strip() for ln in body.splitlines() if ln.strip()):
            try:
                items.append((line, json.loads(line.rstrip(","))))
            except ValueError:
                problems.append(f"not_json: {line[:60]}")
    for line, obj in items:
        if isinstance(obj, dict) and isinstance(obj.get("clause"), str) and obj["clause"].strip().isdigit():
            obj = {**obj, "clause": int(obj["clause"])}
        if isinstance(obj, dict) and "spans" not in obj and isinstance(obj.get("span"), str):
            obj = {**obj, "spans": [obj["span"]]}
        if not isinstance(obj, dict) or not isinstance(obj.get("clause"), int) or "spans" not in obj:
            problems.append(f"bad_item: {line[:60]}")
            continue
        spans = obj["spans"]
        if spans is None:
            answers[obj["clause"]] = None
            problems.append(f"undecided_clause_{obj['clause']}")
        elif isinstance(spans, list) and all(isinstance(x, str) for x in spans):
            answers[obj["clause"]] = [x for x in spans if x.strip()]
        else:
            problems.append(f"bad_spans: {line[:60]}")
    for i in range(1, n + 1):
        if i not in answers and not any(p.startswith(f"undecided_clause_{i}") for p in problems):
            problems.append(f"no_answer_for_clause_{i}")
    return {"answers": answers, "problems": problems}


def decide_restatement(text: str, output: Dict[str, List[str]], clauses: Sequence[Tuple[str, str]], reply: str,
                       types: Sequence[str], types_config_types: Sequence[str],
                       protected: Sequence[Tuple[int, int]] = ()) -> dict:
    """Turn the restatement reply into additions, or into a rejection (`G19_restatement`).

    Every span goes through the same normaliser and the same validation as a recall-auditor span. A
    reply that does not answer every clause, a span that is not in the document, or a span the normaliser
    refuses makes the check undecided, and an undecided check rejects the document.

    Returns:
        `{"ok", "output", "added": [{type, span, clause, sentence}], "answers", "problems"}`.
    """
    parsed = parse_restatement_reply(reply, len(clauses))
    problems = []
    for p in parsed["problems"]:
        tail = re.search(r"(\d+)$", p)
        k = int(tail.group(1)) if tail and p.startswith(("undecided_clause_", "no_answer_for_clause_")) else 0
        problems.append({"code": "undecided", "why": p, **({"clause": clauses[k - 1][1][:80]} if 0 < k <= len(clauses) else {})})
    out = {k: list(v) for k, v in output.items()}
    added: List[dict] = []
    for i, (ctype, clause) in enumerate(clauses, 1):
        for span in parsed["answers"].get(i) or []:
            if span not in text:
                problems.append({"code": "not_verbatim", "clause": clause[:80], "span": span})
                continue
            sentence = review._sentence_containing(text, span)
            etype, norm, rule = review.normalise_auditor_span(ctype, span, sentence)
            if norm is None:
                problems.append({"code": "restatement_span_refused", "clause": clause[:80], "span": span, "why": rule})
                continue
            span = norm
            if span in out.get(etype, []) or span == clause:
                continue
            spots = review.occurrences(text, span)
            if not spots:
                problems.append({"code": "not_verbatim", "clause": clause[:80], "span": span})
                continue
            if any(lo < b and a < hi for lo, hi in protected for a, b in spots):
                continue
            if _embedded(text, span):
                problems.append({"code": "span_inside_a_longer_word", "clause": clause[:80], "span": span})
                continue
            if all(any(t == etype and c <= a and b <= d for t, c, d in _label_intervals(text, out)) for a, b in spots):
                continue
            out.setdefault(etype, []).append(span)
            pruned = review.prune_redundant_nested(text, out)
            violations = validate_record({"text_input": text, "output": pruned}, list(types_config_types))
            if violations:
                out[etype].remove(span)
                problems.append({"code": "fails_validate_labels", "clause": clause[:80], "span": span,
                                 "violations": [v["code"] for v in violations][:3]})
                continue
            out = {k: list(v) for k, v in pruned.items()}
            added.append({"type": etype, "span": span, "clause": clause, "sentence": sentence})
    ok = not problems
    return {"ok": ok, "output": out if ok else output, "added": added if ok else [], "answers": parsed["answers"],
            "problems": problems}


# ---------------------------------------------------------------------------------------------------
# Provenance and the report
# ---------------------------------------------------------------------------------------------------

def provenance(output: Dict[str, List[str]], planned: Iterable[Tuple[str, str]],
               auditor: Iterable[Tuple[str, str]], restatement: Iterable[Tuple[str, str]] = ()) -> Dict[str, Dict[str, List[str]]]:
    """Where each label came from: `{"planned" | "sweep" | "auditor": {TYPE: [strings]}}`.

    A string the auditor added is `auditor`. A string that is a planned value, or contains one or lies
    inside one of the same type (a clause lengthened to its actor or its employer, a role word
    relabelled to the form the text has), is `planned`. Every other string, a name or a date or a kin
    clause the sweeps found, is `sweep`.
    """
    added = set(auditor)
    restated = set(restatement)
    planned_by_type: Dict[str, List[str]] = {}
    for etype, value in planned:
        planned_by_type.setdefault(etype, []).append(value)
    result: Dict[str, Dict[str, List[str]]] = {"planned": {}, "sweep": {}, "auditor": {}}
    if restated:
        result["restatement"] = {}
    for etype, spans in output.items():
        for span in spans:
            if (etype, span) in restated:
                source = "restatement"
            elif (etype, span) in added:
                source = "auditor"
            elif any(v == span or v in span or span in v for v in planned_by_type.get(etype, []) if v):
                source = "planned"
            else:
                source = "sweep"
            result[source].setdefault(etype, []).append(span)
    return result


def recall_report(metas: Sequence[dict]) -> dict:
    """The run's recall-auditor numbers, from the metadata lines of the accepted documents.

    Returns the share of labels by origin per type (the circularity of the benchmark: how much of it
    exists because the generator's own model said so), the candidate counts and the additions with
    quoted examples.
    """
    per_type: Dict[str, Dict[str, int]] = {}
    totals = {"planned": 0, "sweep": 0, "auditor": 0, "restatement": 0}
    candidates = predicted = added_n = docs_with_candidates = docs_with_additions = 0
    examples: List[dict] = []
    seconds_tagger = seconds_llm = 0.0
    for meta in metas:
        prov = meta.get("provenance") or {}
        for source in totals:
            for etype, spans in (prov.get(source) or {}).items():
                per_type.setdefault(etype, {"planned": 0, "sweep": 0, "auditor": 0, "restatement": 0})[source] += len(spans)
                totals[source] += len(spans)
        rec = meta.get("recall") or {}
        n_c = len(rec.get("candidates", []))
        candidates += n_c
        predicted += sum(len(c.get("predicted", [])) for c in rec.get("candidates", []))
        docs_with_candidates += bool(n_c)
        seconds_tagger += rec.get("tagger_seconds", 0.0)
        seconds_llm += rec.get("llm_seconds", 0.0)
        for c in rec.get("candidates", []):
            for a in c.get("added", []):
                added_n += 1
                if len(examples) < 5 or len(examples) < 50 and a["type"] not in {e["type"] for e in examples}:
                    examples.append({"id": meta.get("id"), "type": a["type"], "span": a["span"], "sentence": c["sentence"]})
        docs_with_additions += any(c.get("added") for c in rec.get("candidates", []))
    for counts in per_type.values():
        total = sum(counts.values())
        counts["auditor_share"] = round(counts["auditor"] / total, 3) if total else 0.0
    grand = sum(totals.values())
    return {
        "labels_by_origin": totals,
        "auditor_share": round(totals["auditor"] / grand, 4) if grand else 0.0,
        "auditor_share_by_type": {t: per_type[t] for t in sorted(per_type)},
        "documents": len(metas), "documents_with_candidates": docs_with_candidates,
        "documents_with_additions": docs_with_additions,
        "candidate_sentences": candidates, "tagger_predictions_behind_them": predicted,
        "spans_added": added_n, "examples": examples[:50],
        "tagger_seconds": round(seconds_tagger, 1), "llm_seconds": round(seconds_llm, 1),
    }
