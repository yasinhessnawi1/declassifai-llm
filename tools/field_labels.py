"""Find the FIELD_LABEL spans of a document: the label that announces a value.

`Fødselsnummer: 120378-12345` has a NATIONAL_ID value and the field label `Fødselsnummer`.
The label is a non-PII type (docs/ANNOTATION_SPEC.md, B45): the value span never
includes it, and the label is marked on its own so a model learns to tell the two apart.

Any word or phrase that announces a value is a label. Three forms are found:

(a) A label before a colon or a line break.
    * From the closed list of field words below (`LABELS`): the value is a labelled span
      (`Telefon: 97512483`, `Telefon:\\n97512483`), or, for an identifier or contact label (group
      `ident`), masked, empty or malformed (`Fødselsnummer: [sladdet]`, `Deres ref: -`).
    * From an open set: a short label (at most `OPEN_MAX_WORDS` words, starting with a capital
      letter) that stands at the start of a field, directly before a colon or line break and a
      labelled value that ends the field (`Kundenummer hos banken: Per Hansen`).
(b) A message-header label from the closed list `HEADERS` (`Fra`, `Til`, `Kopi`, `Cc`, `Sendt`,
    `Emne`, `Sendt per e-post til`, ...). With a colon any non-empty value follows; without one
    the value is a labelled span that ends the field (`Fra Lars Olsen Til Kari Nilsen`).
(c) A cue in running text directly before a value, from the closed list `_CUE_TYPES`, when the cue names
    the value's kind (`organisasjonsnummer 898358356`, `registrert med 967037354 MVA`,
    `telefon 912 34 567`). Only spaces or `nr.` / `no.` stand between the cue and the value, and
    the value is a labelled span of a type the cue accepts. The span includes the `nr.`.

Value spans are unchanged: the value only, never its label.

Labels are returned as character offsets. `add_field_labels` turns them into the distinct
strings the dataset format stores (`output["FIELD_LABEL"]`); the string-to-token projection
used by the taggers marks a FIELD_LABEL string only where a colon or line break follows it, or,
for a header or cue string, where a value start follows after a space; see `label_occurrences`,
which is the same test run on a string.

Usage:
    python tools/field_labels.py data/gold_v2/batch_a_gold.jsonl --stats
    python tools/field_labels.py in.jsonl --out out.jsonl            # records with FIELD_LABEL added
    python tools/field_labels.py in.jsonl --tsv additions.tsv        # id<TAB>FIELD_LABEL<TAB>string
    python tools/field_labels.py data/gold2_v2/batch_g2a_gold.jsonl --in-place --log post_edits.jsonl
    python tools/field_labels.py in.jsonl --new-only --tsv add.tsv   # only strings not yet in the record
    python tools/field_labels.py in.jsonl --any-value ...            # teacher mode, see below

Teacher mode (`--any-value`): the teacher labels only some types, so a value that is
unlabelled there may still be a real value. In that mode a closed-list label followed by
any non-empty value is marked, and a cue followed by a number-like token or an e-mail address
counts as announcing a value. Gold and the slices are annotated for every type and use the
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

# -- the widened forms (B45 b, c and the open set of a) ---------------------------------
OPEN_MAX_WORDS = 4
# Message-header labels (form b). Matched case-sensitively with a capital letter.
HEADERS = ["Sendt per e-post til", "Sent by e-mail to", "Fra", "Frå", "From", "Til", "To", "Kopi",
           "Cc", "CC", "Sendt", "Sent", "Emne", "Subject", "Dato", "Date"]
# Cue words (form c): phrase -> the value types it may announce. The cue is matched without regard
# to case, directly before the value, with only spaces or `nr.` / `no.` between.
_ORG = {"ORG_NUMBER", "TAX_ID"}
_NID = {"NATIONAL_ID"}
_PHONE = {"PHONE"}
_CUE_TYPES: Dict[str, Set[str]] = {}
for _words, _types in [
    (["organisasjonsnummer", "org.nr.", "org.nr", "orgnr", "org nr", "org. no.", "org. nr.", "org no"], _ORG),
    (["fødselsnummer", "fødselsnr", "fødselsnr.", "f.nr.", "f.nr", "personnummer", "fnr", "d-nummer",
      "d-nr", "dnummer", "id-nummer"], _NID),
    (["telefon", "telefonnummer", "tlf", "tlf.", "mobil", "mobilnummer", "mobiltelefon", "phone"], _PHONE),
    (["faks", "fax", "telefaks", "telefax"], {"FAX_NUMBER"}),
    (["kontonummer", "kontonr", "kontonr.", "bankkonto"], {"BANK_ACCOUNT"}),
    (["iban"], {"IBAN"}),
    (["e-post", "epost", "e-postadresse", "email", "e-mail"], {"EMAIL"}),
    (["saksnummer", "saknummer", "saksnr", "saksnr.", "sak nr.", "sak nr", "case number", "sak"], {"CASE_NUMBER"}),
    (["adresse", "postadresse", "address"], {"ADDRESS"}),
    (["postnummer"], {"POSTAL_CODE"}),
    (["fødselsdato", "d.o.b"], {"DATE_OF_BIRTH"}),
    (["førerkortnummer", "førerkortnr"], {"DRIVER_LICENSE"}),
    (["passnummer", "passnr", "pass nr."], {"PASSPORT"}),
    (["registreringsnummer", "reg.nr.", "reg.nr", "kjennemerke", "skiltnummer"], {"LICENSE_PLATE"}),
    (["forsikringsnummer", "polisenummer", "skadenummer"], {"INSURANCE_NUMBER"}),
    (["skattenummer", "skatte-id", "ligningsnummer"], {"TAX_ID"}),
    (["hpr-nummer", "autorisasjonsnummer"], {"MEDICAL_LICENSE"}),
    (["tjenestenummer"], {"MILITARY_ID"}),
    (["visumnummer"], {"VISA_NUMBER"}),
    (["id-kortnummer", "id-kort"], {"IDENTITY_CARD"}),
    (["imei"], {"DEVICE_ID"}),
    (["kortnummer", "kredittkort", "kredittkortnummer"], {"CREDIT_CARD"}),
    (["ip-adresse"], {"IP_ADDRESS"}),
    (["registrert med"], {"TAX_ID"}),
    (["våpenkortnummer"], {"FIREARMS_LICENSE"}),
    (["studentnummer"], {"STUDENT_ID"}),
    (["brukernavn"], {"USERNAME"}),
    (["passord"], {"PASSWORD"}),
]:
    for _w in _words:
        _CUE_TYPES[_w] = _types
_CUE_RE = re.compile(
    r"(?<![\w@.-])(" + "|".join(re.escape(c) for c in sorted(_CUE_TYPES, key=len, reverse=True)) +
    r")(?:[ \t]+(?:nr\.|no\.))?(?=[ \t]+\S)", re.IGNORECASE)
_HEADER_RE = re.compile(r"(?<![\w@.-])(" + "|".join(re.escape(h) for h in sorted(HEADERS, key=len, reverse=True)) +
                        r")(?=[ \t:])")
_HEADER_NEXT = re.compile(r"(?:" + "|".join(re.escape(h) for h in HEADERS) + r")\b")
_LABEL_COLON = re.compile(r"[A-ZÆØÅ][^\n:]{0,40}:")
# Words that introduce a statement or a list, never a field (B45 "Not marked").
_OPEN_DISCOURSE = {"oppsummering", "konklusjon", "sammendrag", "bakgrunn", "vurdering", "observert",
                   "summary", "conclusion", "background", "inspeksjonen omfattet", "inspeksjon omfattet",
                   "the inspection covered", "tiltak", "anbefaling", "anbefalinger", "merknad"}
# Words that make a short phrase before a colon a clause, not a label.
_OPEN_STOP = {"han", "hun", "de", "vi", "jeg", "du", "det", "den", "er", "var", "har", "hadde", "ble",
              "blir", "sa", "sier", "skrev", "uttalte", "forklarte", "opplyste", "bekreftet", "ifølge",
              "at", "som", "og", "men", "eller", "hvis", "i", "he", "she", "they", "we", "is", "was",
              "has", "said", "wrote"}
_OPEN_CHARS = re.compile(r"^[\w.\-/&' ]+$")
_BOUNDARY_CHARS = ".!?;:)]»\"”'"
_EMAIL_START = re.compile(r"[\w.+-]+@")
_VALUE_START = re.compile(r"(?:\d|\+\d|\[|[A-ZÆØÅ]|[\w.+-]+@)")
_CUE_VALUE_START = re.compile(r"(?:\d|\+\d|\[|[\w.+-]+@|[A-ZÆØÅ][\w/\-]*\d|[A-ZÆØÅ]{1,5} \d)")

_LEAD = "(*•-–—\"'«[“"        # characters that may sit in front of a label word
_VALUE_GAP = " \t"
_PLACEHOLDER = re.compile(
    r"""^(?:\[[^\]\n]{0,40}\]|\([^)\n]{0,40}\)|[xX*#_•\-–—]{1,}[\dxX*#_ -]*|…|\.{3}
        |(?:ikke\s+oppgitt|ikke\s+tilgjengelig|ukjent|mangler|sladdet|fjernet|redacted|
            none|n/?a|not\s+provided|unknown|blank|tom)\b)""",
    re.IGNORECASE | re.VERBOSE)
_DIGITISH = re.compile(r"^[\dA-Za-z][\dA-Za-z.\-/*]*$")


def _word_starts(text: str, end: int, limit: int = MAX_WORDS) -> List[int]:
    """Start offsets of up to `limit` whitespace-separated words ending at `end`, nearest first."""
    starts, i = [], end
    while len(starts) < limit and i > 0:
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


def _span_index(text: str, output: Dict[str, List[str]]):
    """Where the labelled value spans stand: `{start: [(end, type)]}` and the set of end offsets."""
    by_start: Dict[int, List[Tuple[int, str]]] = collections.defaultdict(list)
    ends: Set[int] = set()
    for etype, spans in output.items():
        if etype == LABEL_TYPE:
            continue
        for sp in spans:
            if not sp:
                continue
            i = text.find(sp)
            while i >= 0:
                by_start[i].append((i + len(sp), etype))
                ends.add(i + len(sp))
                i = text.find(sp, i + 1)
    return by_start, ends


def _value_complete(text: str, end: int) -> bool:
    """True when a value ends the field: end of text, a line break, a closing punctuation mark,
    or the start of the next label or header. `Oppsummering: Astrid Bjørklund har ...` is not."""
    r = text[end:end + 80].lstrip(" \t")
    if not r or r[0] in "\n)]":
        return True
    if r[0] in ",;" and re.match(r"[,;][ \t]*[a-zæøå][\wæøå.-]{0,20}[ \t]*:", r):
        return True                       # `Kari Nordmann, tlf: 555 55 555`
    if r[0] == "." and (len(r) == 1 or r[1] in " \n"):
        return True
    return bool(_LABEL_COLON.match(r) or _HEADER_NEXT.match(r))


def _attached_value(text: str, v: Optional[int], by_start, complete: bool) -> bool:
    """A labelled span starts at `v` (and, with `complete`, one of them ends the field)."""
    if v is None or v not in by_start:
        return False
    return not complete or any(_value_complete(text, e) for e, _ in by_start[v])


def _at_field_start(text: str, s: int, ends: Set[int]) -> bool:
    """A label begins a field: start of text, a line, a sentence or bracket, or right after a value."""
    k = s
    while k > 0 and text[k - 1] in " \t":
        k -= 1
    if k == 0 or text[k - 1] == "\n" or text[k - 1] in _BOUNDARY_CHARS + "([«\"“-–—•*":
        return True
    return k < s and k in ends


def _open_label_before(text: str, colon: int, ends: Set[int], by_start=None) -> Optional[Tuple[int, int, str]]:
    """The longest short label of the open set that ends right before the colon at `colon`."""
    end = colon
    while end > 0 and text[end - 1] in " \t":
        end -= 1
    if end == 0 or not (text[end - 1].isalnum() or text[end - 1] == "."):
        return None
    for start in reversed(_word_starts(text, end, OPEN_MAX_WORDS)):
        s = start
        while s < end and (text[s] in _LEAD or text[s].isspace()):
            s += 1
        if s >= end or not text[s].isupper():
            continue
        phrase = text[s:end]
        low = phrase.lower()
        if any(w.endswith(".") and w not in ("nr.", "no.") for w in low.split()[:-1]):
            continue                      # a sentence ends inside the phrase
        if (not _OPEN_CHARS.match(phrase) or any(w in _OPEN_STOP for w in low.split())
                or low in _OPEN_DISCOURSE or sum(c.isalpha() for c in phrase) < 2):
            continue
        if by_start is not None and any(t == "PERSON" for p in range(s, end)
                                        for e2, t in by_start.get(p, []) if e2 <= end):
            continue                      # a name before a colon is not a label
        if _at_field_start(text, s, ends):
            return s, end, low
    return None


def _line_label_before(text: str, nl: int) -> Optional[Tuple[int, int, str]]:
    """The label that is a whole line ending at the line break `nl`: at most OPEN_MAX_WORDS words,
    starting with a capital or a closed-list word, no sentence punctuation."""
    ls = text.rfind("\n", 0, nl) + 1
    s, e = ls, nl
    while s < e and (text[s] in " \t" or text[s] in _LEAD):
        s += 1
    while e > s and text[e - 1] in " \t":
        e -= 1
    phrase = text[s:e]
    if not phrase or len(phrase.split()) > OPEN_MAX_WORDS:
        return None
    low = " ".join(phrase.split()).lower()
    if low in LABELS:
        return s, e, low
    if (text[s].isupper() and _OPEN_CHARS.match(phrase) and phrase[-1] not in ".!?,;"
            and not any(w in _OPEN_STOP for w in low.split())):
        return s, e, low
    return None


_CLOSING_RE = re.compile(r"(?i)(?:med\s+)?(?:vennleg|venleg|vennlig|venlig|beste)?\s*(?:hilsen|helsing|helsning)|mvh|vh|best regards|kind regards|regards|sincerely|yours sincerely|thanks|takk|cheers")


def find_labels(text: str, output: Dict[str, List[str]], any_value: bool = False
                ) -> List[Tuple[int, int, str]]:
    """Return `(start, end, kind)` for each FIELD_LABEL in the document.

    Args:
        text: The document.
        output: Its value spans, `{type: [strings]}`; FIELD_LABEL entries are ignored.
        any_value: Teacher mode. A closed-list label followed by any non-empty value counts,
            not only one followed by a labelled span.

    Returns:
        Sorted offsets; `kind` is `attached`, `any`, `empty`, `masked` or `malformed` (form a,
        closed list), `open` (form a, open set), `header` (form b) or `cue` (form c).
    """
    by_start, ends = _span_index(text, output)
    found: List[Tuple[int, int, str]] = []
    for m in re.finditer(r":", text):
        v = _value_start(text, m.start())
        lab = _label_before(text, m.start())
        if lab is not None:
            s, e, phrase = lab
            kind = None
            if v is not None and v in by_start:
                kind = "attached"
            elif LABELS[phrase] == "ident":
                kind = _masked_empty_or_malformed(text, m.start())
            if kind is None and any_value and v is not None:
                kind = "any"
            if kind:
                found.append((s, e, kind))
            continue
        if _attached_value(text, v, by_start, complete=True):
            lab = _open_label_before(text, m.start(), ends, by_start)
            if lab is not None:
                found.append((lab[0], lab[1], "open"))
    for m in re.finditer(r"\n", text):             # a label that is a whole line, the value below
        v = m.end()
        while v < len(text) and text[v] in _VALUE_GAP:
            v += 1
        if v >= len(text) or text[v] == "\n":
            continue
        lab = _line_label_before(text, m.start())
        if lab is None:
            continue
        if _attached_value(text, v, by_start, complete=True) or (
                any_value and lab[2] in LABELS):
            found.append((lab[0], lab[1], "open" if lab[2] not in LABELS else "attached"))
    for m in _HEADER_RE.finditer(text):             # form (b)
        s, e = m.span(1)
        k = e
        while k < len(text) and text[k] in _VALUE_GAP:
            k += 1
        if k < len(text) and text[k] == ":":
            v = _value_start(text, k)
            if v is not None and (m.group(1) not in ("To",) or v in by_start):
                found.append((s, e, "header"))
            continue
        if k >= len(text) or text[k] == "\n" or not _at_field_start(text, s, ends):
            continue
        if _attached_value(text, k, by_start, complete=True) or (
                (s == 0 or text[s - 1] == "\n") and _VALUE_START.match(text[k:k + 80])
                and _value_complete(text, k + len(text[k:k + 80].split()[0]))):
            found.append((s, e, "header"))
    for m in _CUE_RE.finditer(text):                # form (c)
        s, e = m.span()
        v = e
        while v < len(text) and text[v] in _VALUE_GAP:
            v += 1
        cue = m.group(1).lower()
        types = _CUE_TYPES[cue]
        ok = any(t in types for _, t in by_start.get(v, []))
        if not ok and any_value and cue != "registrert med":
            ok = bool(_EMAIL_START.match(text[v:v + 80])) or (
                text[v:v + 40].split() and sum(c.isdigit() for c in text[v:v + 40].split()[0]) >= 6)
        if ok:
            found.append((s, e, "cue"))
    # a person's name is never a label (a speaker tag `Ida Iversen: ...` in a chat or transcript)
    # nor is a labelled value itself (a title line above a name), nor a letter's closing formula
    names = {n for t, vs in (output or {}).items() if t != "FIELD_LABEL" for n in vs if isinstance(n, str)}
    found = [f for f in found if text[f[0]:f[1]] not in names and not _CLOSING_RE.fullmatch(text[f[0]:f[1]].strip())]
    # one entry per span (the first form that found it); a span inside a longer label is dropped
    # (`ref` in `Deres ref`, `Til` in `Sendt per e-post til`)
    by_span: Dict[Tuple[int, int], str] = {}
    for fs, fe, kind in found:
        by_span.setdefault((fs, fe), kind)
    return sorted((fs, fe, kind) for (fs, fe), kind in by_span.items()
                  if not any(o != (fs, fe) and o[0] <= fs and fe <= o[1] for o in by_span))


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


_HEADER_SET = {h.lower() for h in HEADERS}


def _cue_string(label: str) -> bool:
    """True for a label string that can stand without a colon: a header word or a cue (with `nr.`)."""
    low = " ".join(label.lower().split())
    if low in _HEADER_SET and label[:1].isupper():
        return True
    base = re.sub(r"\s+(nr\.|no\.)$", "", low)
    return base in _CUE_TYPES


def label_occurrences(text: str, label: str) -> List[Tuple[int, int]]:
    """Where a FIELD_LABEL string is marked.

    An occurrence is marked when a colon or a line break follows it, or, for a string that can
    stand without a colon (a message-header word such as `Fra` or `Sendt per e-post til`, or a cue
    word such as `telefon` or `organisasjonsnummer`), when a value start follows after spaces: a
    digit, `+`, `[`, an e-mail address, a code such as `TOSLO-2010-12345` or `DK 45778`, and for a header or an address cue also a capital letter.

    The generic string-to-offset projection marks every occurrence of a string, which would also
    tag `Adresse` in `hans adresse er ukjent`. A label is not marked inside a longer word
    (`Org.nr.` in `Forg.nr.:`).
    """
    out = []
    colonless = _cue_string(label)
    header = label[:1].isupper() and " ".join(label.lower().split()) in _HEADER_SET
    for m in re.finditer(re.escape(label), text):
        a, b = m.span()
        if a > 0 and text[a - 1].isalnum():
            continue
        if re.match(r"[ \t]*(:|\n)", text[b:b + 12]):
            out.append((a, b))
        elif colonless and b < len(text) and text[b] in " \t":
            k = b
            while k < len(text) and text[k] in " \t":
                k += 1
            rest = text[k:k + 80]
            if _CUE_VALUE_START.match(rest) or (
                    (header or " ".join(label.lower().split()) in ("adresse", "postadresse", "address"))
                    and _VALUE_START.match(rest)):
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


def _reason(kinds: List[str]) -> str:
    """The log reason for a label string, from the forms that found it."""
    ks = set(kinds)
    parts = []
    if ks & {"attached", "any"}:
        parts.append("value is a labelled span" if "any" not in ks else "a value follows")
    if ks & {"empty", "masked", "malformed"}:
        parts.append("value is " + "/".join(sorted(ks & {"empty", "masked", "malformed"})))
    if "open" in ks:
        parts.append("open label before a colon or line break, value is a labelled span")
    if "header" in ks:
        parts.append("message-header label")
    if "cue" in ks:
        parts.append("cue in running text before a labelled value")
    return " / ".join(parts)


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
    ap.add_argument("--new-only", action="store_true",
                    help="keep the record's existing FIELD_LABEL strings (in their order) and add, log "
                         "and write to --tsv only the strings that are not there yet")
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
        existing = list(parse_output(rec.get("output")).get(LABEL_TYPE, []))
        if args.new_only:
            fresh = [x for x in by_string if x not in existing]
            labels = existing + fresh
        else:
            fresh, labels = list(by_string), list(by_string)
        new = dict(rec)
        new["output"] = {**base, **({LABEL_TYPE: labels} if labels else {})}
        if out_fh:
            out_fh.write(json.dumps(new, ensure_ascii=False) + "\n")
        if args.in_place:
            rewritten[path].append(new)
        for string in fresh:
            ks = by_string[string]
            if tsv_fh:
                tsv_fh.write(f"{rec['id']}\t{LABEL_TYPE}\t{string}\n")
            if log_fh:
                reason = _reason(ks)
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
