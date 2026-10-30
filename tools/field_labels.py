"""Find the FIELD_LABEL spans of a document: the label that announces a value.

`Fødselsnummer: 120378-12345` has a NATIONAL_ID value and the field label `Fødselsnummer`.
The label is a non-PII type (docs/ANNOTATION_SPEC.md, B45): the value span never
includes it, and the label is marked on its own so a model learns to tell the two apart.

A label is marked when it is one of the closed list of field words below (`LABELS`) and

* it stands before a colon and a labelled value starts right after the colon, on the same
  line or on the line below (`Telefon: 97512483`, `Telefon:\\n97512483`); or
* it is an identifier or contact label (group `ident`) and its value is masked, empty or
  malformed (`Fødselsnummer: [sladdet]`, `Fødselsnummer: 4114 5323`, `Deres ref: -`).

Labels are returned as character offsets. `add_field_labels` turns them into the distinct
strings the dataset format stores (`output["FIELD_LABEL"]`); the string-to-token projection
used by the taggers marks a FIELD_LABEL string only where a colon (or a line break) follows
it, see `label_occurrences`, which is the same test run on a string.

Usage:
    python tools/field_labels.py data/gold_v2/batch_a_gold.jsonl --stats
    python tools/field_labels.py in.jsonl --out out.jsonl            # records with FIELD_LABEL added
    python tools/field_labels.py in.jsonl --tsv additions.tsv        # id<TAB>FIELD_LABEL<TAB>string
    python tools/field_labels.py data/gold2_v2/batch_g2a_gold.jsonl --in-place --log post_edits.jsonl
    python tools/field_labels.py in.jsonl --any-value ...            # teacher mode, see below

Teacher mode (`--any-value`): the teacher labels only some types, so a value that is
unlabelled there may still be a real value. In that mode a closed-list label followed by
any non-empty value is marked. Gold and the slices are annotated for every type and use the
default (the value must carry a label).

Works on every jsonl format of the repo: `{text_input, output}` with `output` a dict of
type to spans (a JSON string of that dict is accepted too).
"""

from __future__ import annotations

import argparse
import ast
import collections
import json
import re
import sys
from typing import Dict, Iterable, List, Optional, Set, Tuple

LABEL_TYPE = "FIELD_LABEL"

# -- the closed list ------------------------------------------------------------------
# Built from the identifier label table in docs/ANNOTATION_SPEC.md and from the label
# words that precede a labelled value in gold, the slices and the teacher corpus (see the
# audit in the change log). `ident` labels also count when the value is masked, empty or
# malformed; `field` labels count only in front of a labelled value (a category label such as
# `Helse` or `Økonomi` is followed by prose, and prose that is not a labelled span is not a
# value). Discourse words that merely precede a colon (`observert`, `Oppsummering`,
# `Inspeksjonen omfattet`, `Konklusjon`) are not field labels and are not listed.
IDENT = [
    # national and organisation identifiers
    "fødselsnummer", "fødselsnr", "fødselsnr.", "f.nr", "f.nr.", "d-nummer", "d.nr", "d.nr.",
    "personnummer", "personnr", "personalnummer", "pers.nr.", "identifikasjonsnummer", "fnr", "id-nummer", "nasjonal id-nummer",
    "id-kort", "id-kortnummer", "org.nr.", "org.nr", "orgnr", "organisasjonsnummer", "fødselsdato", "d.o.b",
    # case and reference numbers
    "saksnummer", "saknummer", "sak nr", "sak nr.", "sak id", "sak-id", "case id", "case number",
    "ref", "ref.", "vår ref", "vår ref.", "deres ref", "deres ref.",
    # other public and private identifiers
    "førerkortnummer", "førerkortnr", "førerkort", "passnr", "passnummer", "pass nr.", "passport", "visumnummer",
    "oppholdstillatelse nr.", "militært id-nummer", "tjenestenummer", "hpr-nummer",
    "autorisasjonsnummer", "skatte-id", "skattenummer", "ligningsnummer",
    "registreringsnummer", "reg.nr.", "reg.nr", "kjennemerke", "skiltnummer",
    "kontonummer", "kontonr", "kontonr.", "lånenummer", "lånenr", "iban", "forsikringsnummer",
    "polisenummer", "skadenummer", "studentnummer", "imei", "faks", "fax", "brukernavn",
    "passord", "pin", "våpenkortnummer", "lisensnummer",
    # contact details and postal address
    "telefon", "telefonnummer", "tlf", "tlf.", "mobil", "mobilnummer", "phone", "e-post",
    "epost", "email", "e-mail", "e-postadresse", "adresse", "postadresse", "address", "postnummer", "kontaktopplysninger",
    "postal code",
]
FIELD = [
    # people, places, organisations, dates
    "navn", "name", "navn på varsler", "navn på dyreeier eller virksomhet", "dato", "date",
    "mottatt", "poststed", "fylke", "kommune", "tilsynsobjekt", "virksomhet", "bedrift",
    "foretak", "kontaktperson", "kontaktinformasjon", "inspektør", "eier", "daglig leder",
    # categories of sensitive information, when the value is a labelled span
    "diagnose", "diagnoser", "health conditions", "helsesituasjon", "helseopplysninger",
    "helsetilstand", "helse", "politisk tilhørighet", "politisk tilknytning",
    "political affiliations", "religiøs tilhørighet", "religiøs tilknytning", "religion",
    "religiøs tro", "religiøs overbevisning", "seksuell legning", "seksuell orientering",
    "kriminell historie", "kriminell historikk", "kriminell bakgrunn", "kriminalhistorie",
    "criminal history", "straffeattest", "våpen", "økonomi", "økonomisk situasjon",
    "økonomiske forhold", "økonomisk informasjon", "gjeldsbelastning", "familie",
    "familieforhold", "familierelasjoner", "familiemedlemmer", "familiestatus",
    "familiære forhold", "andre opplysninger", "ytterligere informasjon",
]
LABELS: Dict[str, str] = {**{p: "field" for p in FIELD}, **{p: "ident" for p in IDENT}}
MAX_WORDS = max(len(p.split()) for p in LABELS)

_LEAD = "(*•-–—\"'«[“"        # characters that may sit in front of a label word
_VALUE_GAP = " \t"
_PLACEHOLDER = re.compile(
    r"""^(?:\[[^\]\n]{0,40}\]|\([^)\n]{0,40}\)|[xX*#_•\-–—]{1,}[\dxX*#_ -]*|…|\.{3}
        |(?:ikke\s+oppgitt|ikke\s+tilgjengelig|ukjent|mangler|sladdet|fjernet|redacted|
            none|n/?a|not\s+provided|unknown|blank|tom)\b)""",
    re.IGNORECASE | re.VERBOSE)
_DIGITISH = re.compile(r"^[\dA-Za-z][\dA-Za-z.\-/*]*$")


def _word_starts(text: str, end: int) -> List[int]:
    """Start offsets of up to MAX_WORDS whitespace-separated words ending at `end`, nearest first."""
    starts, i = [], end
    while len(starts) < MAX_WORDS and i > 0:
        j = i
        while j > 0 and not text[j - 1].isspace():
            j -= 1
        starts.append(j)
        k = j
        while k > 0 and text[k - 1] in " \t":
            k -= 1
        if k == j:          # no whitespace before the word: start of text or a line break
            break
        i = k
    return starts


def _label_before(text: str, colon: int) -> Optional[Tuple[int, int, str]]:
    """The longest closed-list label that ends right before the colon at `colon`."""
    end = colon
    while end > 0 and text[end - 1] in " \t":
        end -= 1
    if end == 0 or not (text[end - 1].isalnum() or text[end - 1] in ".)"):
        return None
    if text[end - 1] == ")":
        return None
    for start in reversed(_word_starts(text, end)):
        s = start
        while s < end and (text[s] in _LEAD or text[s].isspace()):
            s += 1
        if s >= end:
            continue
        phrase = " ".join(text[s:end].split()).lower()
        if phrase in LABELS:
            if s > 0 and text[s - 1].isalnum():
                continue
            return s, end, phrase
    return None


def _value_start(text: str, colon: int) -> Optional[int]:
    """Offset of the first value character after the colon: same line, or the line below."""
    k = colon + 1
    while k < len(text) and text[k] in _VALUE_GAP:
        k += 1
    if k < len(text) and text[k] == "\n":
        k += 1
        while k < len(text) and text[k] in _VALUE_GAP:
            k += 1
    return k if k < len(text) and text[k] != "\n" else None


def _starts_other_label(text: str, k: int) -> bool:
    """True when the text at k begins another `label:` of the closed list (so the value is empty)."""
    chunk = text[k:k + 62]
    m = re.match(r"[^\n:]{1,60}:", chunk)
    if not m:
        return False
    lab = _label_before(chunk, m.end() - 1)
    return lab is not None and lab[0] <= 2


def _masked_empty_or_malformed(text: str, colon: int) -> Optional[str]:
    """Classify the value after the colon as `empty`, `masked` or `malformed`, else None."""
    k = colon + 1
    while k < len(text) and text[k] in _VALUE_GAP:
        k += 1
    if k >= len(text) or text[k] == "\n":
        return "empty"
    if _starts_other_label(text, k):
        return "empty"
    if _PLACEHOLDER.match(text[k:k + 60]):
        return "masked"
    token = text[k:k + 40].split()[0].rstrip(",;.)") if text[k:k + 40].split() else ""
    if token and _DIGITISH.match(token) and any(c.isdigit() for c in token):
        return "malformed"
    return None


def find_labels(text: str, output: Dict[str, List[str]], any_value: bool = False
                ) -> List[Tuple[int, int, str]]:
    """Return `(start, end, kind)` for each FIELD_LABEL in the document.

    Args:
        text: The document.
        output: Its value spans, `{type: [strings]}`; FIELD_LABEL entries are ignored.
        any_value: Teacher mode. A closed-list label followed by any non-empty value counts,
            not only one followed by a labelled span.

    Returns:
        Sorted offsets; `kind` is `attached`, `any`, `empty`, `masked` or `malformed`.
    """
    starts: Set[int] = set()
    for etype, spans in output.items():
        if etype == LABEL_TYPE:
            continue
        for s in spans:
            if not s:
                continue
            i = text.find(s)
            while i >= 0:
                starts.add(i)
                i = text.find(s, i + 1)
    found: List[Tuple[int, int, str]] = []
    for m in re.finditer(r":", text):
        lab = _label_before(text, m.start())
        if lab is None:
            continue
        s, e, phrase = lab
        v = _value_start(text, m.start())
        kind = None
        if v is not None and v in starts:
            kind = "attached"
        elif LABELS[phrase] == "ident":
            kind = _masked_empty_or_malformed(text, m.start())
        if kind is None and any_value and v is not None:
            kind = "any"
        if kind:
            found.append((s, e, kind))
    return sorted(set(found))


def value_starts(text: str) -> Set[int]:
    """Offsets where a value starts right after a closed-list `Label:` (any value, labelled or not)."""
    out = set()
    for m in re.finditer(r":", text):
        if _label_before(text, m.start()) is not None:
            v = _value_start(text, m.start())
            if v is not None:
                out.add(v)
    return out


def add_field_labels(text: str, output: Dict[str, List[str]], any_value: bool = False
                     ) -> List[str]:
    """The distinct FIELD_LABEL strings of a document, in order of first appearance."""
    return list(dict.fromkeys(text[s:e] for s, e, _ in find_labels(text, output, any_value)))


def label_occurrences(text: str, label: str) -> List[Tuple[int, int]]:
    """Where a FIELD_LABEL string is marked: its occurrences followed by a colon or a line break.

    The generic string-to-offset projection marks every occurrence of a string, which would also
    tag `Adresse` in `hans adresse er ukjent`. A label is not marked inside a longer word
    (`Org.nr.` in `Forg.nr.:`).
    """
    out = []
    for m in re.finditer(re.escape(label), text):
        a, b = m.span()
        if a > 0 and text[a - 1].isalnum():
            continue
        if re.match(r"[ \t]*(:|\n)", text[b:b + 12]):
            out.append((a, b))
    return out


def project_labels(text: str, labels: Iterable[str]) -> List[Tuple[int, int]]:
    """Offsets of a document's FIELD_LABEL strings, as the taggers project them.

    Every string is marked where `label_occurrences` allows, and an occurrence inside a longer
    one is dropped (`ref` inside `Deres ref`), so the result equals `find_labels` offsets except
    where the same string stands before a colon with a value that is not a labelled span.
    """
    spans = sorted({sp for lab in labels if lab for sp in label_occurrences(text, lab)})
    return [sp for sp in spans
            if not any(o != sp and o[0] <= sp[0] and sp[1] <= o[1] for o in spans)]


# -- file helpers ---------------------------------------------------------------------

def parse_output(raw) -> Dict[str, List[str]]:
    """`output` as a dict, whether stored as a dict or as a JSON / Python-literal string."""
    if isinstance(raw, dict):
        return raw
    if isinstance(raw, str):
        try:
            return json.loads(raw)
        except json.JSONDecodeError:
            return ast.literal_eval(raw)
    return {}


def label_record(rec: dict, any_value: bool = False) -> dict:
    """Return the record with `output["FIELD_LABEL"]` set (replacing any earlier value)."""
    out = dict(parse_output(rec.get("output")))
    out.pop(LABEL_TYPE, None)
    labels = add_field_labels(rec["text_input"], out, any_value)
    new = dict(rec)
    new["output"] = {**out, **({LABEL_TYPE: labels} if labels else {})}
    return new


def iter_jsonl(paths: Iterable[str]):
    for p in paths:
        with open(p, encoding="utf-8") as fh:
            for line in fh:
                if line.strip():
                    yield p, json.loads(line)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("paths", nargs="+")
    ap.add_argument("--out", help="write the records with FIELD_LABEL added (one input file only)")
    ap.add_argument("--tsv", help="write `id<TAB>FIELD_LABEL<TAB>string` addition rows")
    ap.add_argument("--in-place", action="store_true",
                    help="rewrite each input file with FIELD_LABEL added (a logged post-edit, see --log); "
                         "an existing FIELD_LABEL entry is replaced, so the run can be repeated")
    ap.add_argument("--log", help="with --in-place or --tsv: append one row per added label "
                                  "(file, id, type, op, old, new, rule, reason)")
    ap.add_argument("--any-value", action="store_true", help="teacher mode")
    ap.add_argument("--stats", action="store_true")
    args = ap.parse_args()
    kinds: collections.Counter = collections.Counter()
    words: collections.Counter = collections.Counter()
    docs = labelled = 0
    out_fh = open(args.out, "w", encoding="utf-8") if args.out else None
    tsv_fh = open(args.tsv, "w", encoding="utf-8") if args.tsv else None
    log_fh = open(args.log, "a", encoding="utf-8") if args.log else None
    rewritten: Dict[str, List[dict]] = collections.defaultdict(list)
    for path, rec in iter_jsonl(args.paths):
        docs += 1
        base = {k: v for k, v in parse_output(rec.get("output")).items() if k != LABEL_TYPE}
        text = rec["text_input"]
        found = find_labels(text, base, args.any_value)
        by_string: Dict[str, List[str]] = collections.defaultdict(list)
        for s, e, kind in found:
            kinds[kind] += 1
            words[text[s:e]] += 1
            by_string[text[s:e]].append(kind)
        labelled += bool(by_string)
        new = dict(rec)
        new["output"] = {**base, **({LABEL_TYPE: list(by_string)} if by_string else {})}
        if out_fh:
            out_fh.write(json.dumps(new, ensure_ascii=False) + "\n")
        if args.in_place:
            rewritten[path].append(new)
        for string, ks in by_string.items():
            if tsv_fh:
                tsv_fh.write(f"{rec['id']}\t{LABEL_TYPE}\t{string}\n")
            if log_fh:
                reason = ("value is a labelled span" if set(ks) == {"attached"} else
                          "value is " + "/".join(sorted(set(ks) - {"attached"})) +
                          (" (and labelled elsewhere)" if "attached" in ks else ""))
                log_fh.write(json.dumps({"file": path, "id": rec["id"], "type": LABEL_TYPE, "op": "add",
                                         "old": None, "new": string, "rule": "B45",
                                         "reason": f"{reason}; {len(ks)} occurrence(s)"},
                                        ensure_ascii=False) + "\n")
    for path, recs in rewritten.items():
        with open(path, "w", encoding="utf-8") as fh:
            for r in recs:
                fh.write(json.dumps(r, ensure_ascii=False) + "\n")
    print(f"{docs} documents, {labelled} with labels, occurrences by kind: {dict(kinds)}", file=sys.stderr)
    if args.stats:
        for w, c in words.most_common(60):
            print(f"{c:8} {w!r}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
