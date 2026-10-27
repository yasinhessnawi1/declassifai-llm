"""Label conventions and record defects found by reading generated documents.

An independent reading of 60 benchmark documents found two kinds of problem that the earlier
gates did not look at. This module holds the code for both, so that the generator and the
relabel pass over a finished run (`tools/relabel_benchmark.py`) apply the same rules:

* **Label conventions** (docs/ANNOTATION_SPEC.md), applied to a span or to the set of spans of a document:
  a clause starts at the fact (B1, B2), so a leading `har`, `er` or a bare pronoun subject is cut;
  NATIONALITY is the nationality alone; ETHNICITY drops its reporting frame; an unlawful strike is union
  activity; an employment span runs over a directly attached employer (B12); a role of an unnamed
  actor is not EMPLOYMENT; a clause wrapped in "ikke opplyst om at ..." states an absence (B15); a
  FAX_NUMBER needs a fax label (B20); a URL is only personal data when it belongs to a named person;
  a kin or civil-status clause that names a person is FAMILY_RELATION or MARITAL_STATUS, with the
  person nested.
* **Record defects** that make a document untrustworthy as a whole and so reject it (`document_defects`):
  a truncated or placeholder field value, a repeated paragraph, a person born on or after the document
  date, two different fødselsnummer for one person, a kin clause whose object is its own subject.

The output format is a set of strings per type, so every function that changes a label reasons
about *all* occurrences of the string, the way `gendoc_gates.extend_seeded_clause_spans` does.
"""

from __future__ import annotations

import datetime
import re
import unicodedata
from typing import Dict, Iterable, List, Optional, Sequence, Set, Tuple

import gendoc_data as data
import gendoc_gates as gates

# The types whose value is a clause: B1 and B2 decide where the span starts. MARITAL_STATUS is
# included because `er gift` is as much a linking verb plus the fact as `er syk`.
CLAUSE_TYPES = {
    "CRIMINAL", "POLITICAL", "RELIGIOUS_BELIEF", "TRADE_UNION", "FAMILY_RELATION", "BEHAVIORAL_PATTERN",
    "HEALTH", "MEDICATION", "DISABILITY", "ECONOMIC_STATUS", "FINANCIAL", "EMPLOYMENT",
    "SEXUAL_ORIENTATION", "ETHNICITY", "IMMIGRATION_STATUS", "AGE_INFO", "ACADEMIC_RECORD",
    "BIOMETRIC_DATA", "GENETIC_DATA", "MARITAL_STATUS",
}


def occurrences(text: str, span: str) -> List[Tuple[int, int]]:
    """Every (start, end) at which `span` occurs in `text`."""
    spots, i = [], text.find(span)
    while i >= 0:
        spots.append((i, i + len(span)))
        i = text.find(span, i + 1)
    return spots


# -- B1 / B2: where a clause starts ------------------------------------------------------------

_PRONOUN_SUBJECT_RE = re.compile(r"^(?:han|hun|ho|hen)[ \t]+(?=(?:har|er|var|hadde|blir|ble|vart|blei)\b)", re.IGNORECASE)
_LINKING_RE = re.compile(r"^(?:har hatt|har|hadde|er|var|blir|ble|vart|blei)[ \t]+", re.IGNORECASE)
_PERFECT_RE = re.compile(r"^har[ \t]+(?:blitt|vore|vært|vore)\b", re.IGNORECASE)
_DETERMINER_RE = re.compile(r"^(?:en|ein|et|eit|ei|den|det|de|dei)[ \t]+", re.IGNORECASE)
_NEGATION_RE = re.compile(r"^(?:ikke|ikkje|aldri|ingen|ingenting)\b", re.IGNORECASE)


def strip_clause_lead(span: str) -> str:
    """Cut a leading pronoun subject and linking verb (B1) and then a determiner (B2) from a clause.

    `har ein medfødd hjerneskade` is `medfødd hjerneskade`; `han har vanskar med ...` is `vanskar
    med ...`. A verb that carries the fact is kept (`dømt for`, `diagnostisert med`), a perfect
    (`har blitt dømt`) and a negation after the verb (`har ikke råd`) are left as written because
    cutting them changes what the clause says, and a cut that leaves under two words of text is not made.
    """
    out = span
    pronoun = _PRONOUN_SUBJECT_RE.match(out)
    rest = out[pronoun.end():] if pronoun else out
    if _PERFECT_RE.match(rest):
        return span
    linking = _LINKING_RE.match(rest)
    if linking:
        rest = rest[linking.end():]
    elif pronoun:
        return span
    if not linking and not pronoun:
        return span
    if _NEGATION_RE.match(rest):
        return span
    determiner = _DETERMINER_RE.match(rest)
    if determiner and len(rest[determiner.end():].split()) >= 1:
        rest = rest[determiner.end():]
    rest = rest.lstrip()
    if len(rest) < 3 or not rest[0].isalnum():
        return span
    return rest


_ETHNICITY_FRAME_RE = re.compile(
    r"^(?:opplyser å|opplyser at han er|oppgir å|oppgir at han er|identifiserer seg som|identifiserer seg med|"
    r"erklærer seg som|hevder å være|hevder å ha|hevder at han har|ha|være|vere)[ \t]+", re.IGNORECASE)
_ETHNICITY_TRAIL_RE = re.compile(
    r"[ \t]+(?:ifølge egne opplysninger|ifølgje eigne opplysningar|etter eget utsagn|etter eige utsegn)$", re.IGNORECASE)
_NATIONALITY_RE = re.compile(
    r"^(?:(?:med|har|er)[ \t]+)?(\w+)[ \t]+(?:statsborger(?:skap(?:et)?)?|statsborgar(?:skap(?:et)?)?)$", re.IGNORECASE)
_ILLEGAL_STRIKE_RE = re.compile(r"\b(?:ulovlig|ulovleg)\w*[ \t]+streik|streik\w*[ \t]+(?:var|er)[ \t]+(?:ulovlig|ulovleg)",
                                re.IGNORECASE)


def normalise_clause(etype: str, span: str) -> Tuple[str, str, Optional[str]]:
    """Apply the label conventions that depend on one span and its type alone.

    Args:
        etype: The span's type.
        span: The span text.

    Returns:
        `(type, span, rule)`: the possibly changed type and text, and a short name for the rule that
        changed them, or None when the span is left as it is. The text is always a substring of `span`.
    """
    if etype == "NATIONALITY":
        m = _NATIONALITY_RE.match(span.strip())
        if m:
            return etype, m.group(1), "nationality_is_the_nationality"
        return etype, span, None
    if etype == "CRIMINAL" and _ILLEGAL_STRIKE_RE.search(span):
        return "TRADE_UNION", span, "unlawful_strike_is_union_activity"
    if etype not in CLAUSE_TYPES:
        return etype, span, None
    out, rule = span, None
    if etype == "ETHNICITY":
        stripped = _ETHNICITY_TRAIL_RE.sub("", out)
        changed = stripped != out
        out = stripped
        frame = _ETHNICITY_FRAME_RE.match(out)
        while frame and len(out[frame.end():].split()) >= 2:
            out, changed = out[frame.end():], True
            frame = _ETHNICITY_FRAME_RE.match(out)
        if changed:
            rule = "reporting_frame_is_cut"
    cut = strip_clause_lead(out)
    if cut != out:
        out = cut
        rule = rule or "clause_starts_at_the_fact"
    return etype, out, rule


# -- B12: an employment span runs over its directly attached employer ----------------------------

_EMPLOYER_PREP_RE = re.compile(r"[ \t]+(?:hos|ved|i|på|av)[ \t]+")
_CAP_TOKEN_RE = re.compile(r"[A-ZÆØÅ][\wæøåÆØÅ\-&.]*")
_WORD_CHAR_RE = re.compile(r"[\wæøåÆØÅ]")


# A union, a party, a church, an authority or a court is another type (TRADE_UNION, POLITICAL,
# RELIGIOUS_BELIEF) or no organisation of the document; only a place of work is ORGANIZATION here.
_NOT_A_WORKPLACE = ("forbund", "forbundet", "forening", "foreningen", "foreining", "foreininga", "parti", "partiet",
                    "kirke", "kirken", "kyrkje", "kyrkja", "menighet", "menigheten", "kyrkjelyd", "nemnd", "nemnda",
                    "tingrett", "lagmannsrett", "politidistrikt", "tilsynet", "tilsyn", "etaten", "etat",
                    "direktorat", "direktoratet", "departement", "departementet", "fengsel", "registeret")


def _is_workplace(tokens: List[str]) -> bool:
    return not any(t.lower().endswith(_NOT_A_WORKPLACE) for t in tokens)


def _institution_after(text: str, pos: int) -> Optional[str]:
    """A capitalised run at `pos` that reads as an organisation or institution name (not already labelled)."""
    tokens, end = [], pos
    while len(tokens) < 5:
        m = _CAP_TOKEN_RE.match(text, end)
        if not m:
            break
        token = m.group(0).rstrip(".")
        tokens.append(token)
        end = m.start() + len(token)
        nxt = re.compile(r"[ \t]+(?=[A-ZÆØÅ])").match(text, end)
        if not nxt:
            break
        end = nxt.end()
    while tokens and not (gates._is_org_run(tokens) and _is_workplace(tokens)):
        tokens.pop()
    if not tokens:
        return None
    return " ".join(tokens) if text[pos:pos + len(" ".join(tokens))] == " ".join(tokens) else None


def extend_employment_spans(text: str, spans: Sequence[str], orgs: Sequence[str]) -> Tuple[Dict[str, List[str]], List[str]]:
    """The long forms of employment spans that are directly followed by `hos/ved/i/på/av <organisation>`.

    An organisation is a labelled ORGANIZATION string or, failing that, a capitalised run that reads
    as an institution (`Haukeland Universitetssjukehus`). A span is replaced only where an occurrence
    is followed by one; the caller drops the short span when no bare occurrence is left.

    Args:
        text: The document.
        spans: The EMPLOYMENT strings.
        orgs: The labelled ORGANIZATION strings.

    Returns:
        `(span -> the distinct long forms, new organisation strings found beside a span)`; spans with
        no attached organisation are not in the mapping.
    """
    ordered = sorted((o for o in orgs if o), key=len, reverse=True)
    longer: Dict[str, List[str]] = {}
    found_orgs: List[str] = []
    for span in spans:
        forms = []
        for start, end in occurrences(text, span):
            prep = _EMPLOYER_PREP_RE.match(text, end)
            if not prep:
                continue
            org_end, org = None, None
            for candidate in ordered:
                stop = prep.end() + len(candidate)
                if text.startswith(candidate, prep.end()) and not (stop < len(text) and _WORD_CHAR_RE.match(text, stop)):
                    org_end, org = stop, candidate
                    break
            if org is None:
                name = _institution_after(text, prep.end())
                if name:
                    org_end, org = prep.end() + len(name), name
            if org is None:
                continue
            forms.append(text[start:org_end])
            if org not in ordered and org not in found_orgs:
                found_orgs.append(org)
        if forms:
            longer[span] = list(dict.fromkeys(forms))
    return longer, found_orgs


_INDEFINITE_RE = re.compile(r"(?:(\w+)[ \t]+)?\b(?:en|ein|ei|et|eit)[ \t]+$", re.IGNORECASE)
_PREDICATIVE = {"er", "var", "ble", "blei", "vart", "vert", "blir", "vore", "vært", "som", "bli", "være", "vere"}


def unnamed_role_only(text: str, span: str) -> bool:
    """Whether every occurrence of an employment span is the role of an unnamed actor (B12).

    `av en sykepleier på Haukeland` names nobody; `Han er en sykepleier ...` and `arbeider som en
    ...` predicate the role of the person the sentence is about, so one of those keeps the label.
    """
    spots = occurrences(text, span)
    if not spots:
        return False
    for start, _end in spots:
        m = _INDEFINITE_RE.search(text[max(0, start - 30):start])
        if not m or (m.group(1) or "").lower() in _PREDICATIVE:
            return False
    return True


_ABSENCE_WRAPPER_RE = re.compile(
    r"\b(?:ikke|ikkje)[ \t]+(?:heilt[ \t]+)?(?:opplyst|oppgitt|fastslått|fastslege|dokumentert|påvist|bekreftet|"
    r"bekrefta|kjent|funnet|funne|nevnt|nemnt|omtalt|rapportert|registrert)[ \t]+(?:om[ \t]+)?(?:at[ \t]+)?"
    r"(?:\S+[ \t]+){0,3}$", re.IGNORECASE)


def absence_wrapped_only(text: str, span: str) -> bool:
    """Whether every occurrence of a clause sits inside `Det er ikke opplyst om at ...` (B15: a reassuring absence)."""
    spots = occurrences(text, span)
    if not spots:
        return False
    for start, _end in spots:
        before = text[max(0, start - 90):start]
        sentence = re.split(r"[.!?\n]", before)[-1]
        if not _ABSENCE_WRAPPER_RE.search(sentence):
            return False
    return True


# -- B20 / FAX_NUMBER ------------------------------------------------------------------------------

_FAX_CUE_RE = re.compile(r"\b(?:fax|faks|telefaks|telefax)\b", re.IGNORECASE)
_CASE_CUE_RE = re.compile(r"(?:saksnummer|saknummer|saksnr|saknr|sak(?:s)?[ \t]+nr|referanse(?:nummer)?|vår ref|deres ref|journalnummer)\b[\w. ]{0,12}$",
                          re.IGNORECASE)


_OTHER_LABEL_RE = re.compile(
    r"\b(?:telefon\w*|tlf\.?|mobil\w*|saksnummer|saknummer|saksnr\.?|saknr\.?|e-?post\w*|kontonummer\w*|"
    r"fødselsnummer\w*|referanse\w*)", re.IGNORECASE)


def fax_cue_before(text: str, start: int) -> bool:
    """Whether the nearest label before the value (same line, within 40 characters) is a fax label."""
    window = text[max(0, start - 40):start].split("\n")[-1]
    fax = [m.end() for m in _FAX_CUE_RE.finditer(window)]
    if not fax:
        return False
    other = [m.end() for m in _OTHER_LABEL_RE.finditer(window)]
    return not other or max(fax) > max(other)


def fax_retype(text: str, value: str) -> Optional[str]:
    """The type a FAX_NUMBER string should have when some occurrence has no fax label before it.

    Returns None when every occurrence has a fax cue (the label is right) and `mixed` when only
    some do (one string cannot carry two types); otherwise the type the label before it names:
    CASE_NUMBER after a case-number label, PHONE for anything else.
    """
    spots = occurrences(text, value)
    cues = [fax_cue_before(text, start) for start, _ in spots]
    if all(cues):
        return None
    if any(cues):
        return "mixed"
    if all(_CASE_CUE_RE.search(text[max(0, start - 40):start].split("\n")[-1]) for start, _ in spots):
        return "CASE_NUMBER"
    return "PHONE"


# -- D: a URL is only personal data when it belongs to a named person ---------------------------------

def _slug(name: str) -> str:
    out = name.lower()
    for a, b in (("æ", "ae"), ("ø", "o"), ("å", "a"), ("ł", "l")):
        out = out.replace(a, b)
    out = unicodedata.normalize("NFKD", out).encode("ascii", "ignore").decode("ascii")
    return re.sub(r"[^a-z0-9]", "", out)


def url_tied_to_person(url: str, persons: Iterable[str]) -> bool:
    """Whether a URL carries the name of a person of the document (a personal page or a profile).

    The name has to be a word of the address, not letters inside a longer word: `ester` is in
    `tjenester` and means nothing there. A word counts when it is the surname, the full name
    run together or a first initial plus the surname.
    """
    tokens = [t for t in re.split(r"[^a-z0-9]+", url.lower()) if t]
    for person in persons:
        parts = person.split()
        if len(parts) < 2:
            continue
        first, last = _slug(parts[0]), _slug(parts[-1])
        full = first + last
        for token in tokens:
            if token == full or (len(last) >= 4 and token == last) or (
                    len(last) >= 4 and token.endswith(last) and len(token) <= len(last) + 1):
                return True
    return False


# -- G1: kin and civil-status clauses that name a person ------------------------------------------------

_KIN_STEMS = (
    r"ektefelle|ektemann|ektemake|kone|hustru|ekskone|eksmann|kjæreste|forlovede|sønn|son|datter|dotter|barn|"
    r"mor|far|bror|søster|syster|svigermor|svigerfar|svigersønn|svigerdatter|svoger|svigerinne|onkel|tante|"
    r"niese|nevø|fetter|kusine|bestemor|bestefar|farmor|mormor|farfar|morfar|stefar|stemor|stesønn|steddatter"
)
_KIN_NOUN = rf"(?i:(?:{_KIN_STEMS})(?:en|n|a|et|ene)?)"
_KIN_LEAD = (r"(?i:(?:(?:hans|hennes|hennar|deira|deres|sin|si|sitt|sine|[a-zæøå]{4,}ens)[ \t]+)?"
             r"(?:(?:tidligere|tidlegare|felles)[ \t]+)?)")
_STATUS_WORD = r"(?i:gift|samboer|sambuar|forlovet|separert|skild|skilt|enke|enkemann)"


def _names_alternation(names: Iterable[str]) -> str:
    ordered = sorted({n for n in names if len(n.split()) >= 2}, key=len, reverse=True)
    return "|".join(re.escape(n) for n in ordered)


def sweep_kin(text: str, covered: List[Tuple[int, int]], persons: Iterable[str]) -> List[dict]:
    """Find kin and civil-status clauses that name a person of the document and are not yet labelled.

    `ektefellen Astrid Knudsen`, `hennes ektemann, Lars Bergquist`, `dottera til Ronny Hoel`,
    `ektefellen til Agnes Ottesen, Daniel Hoel` are FAMILY_RELATION through the name (the relationship
    noun plus the named individual, possessive kept as the text prints it); `gift med X`, `skilt frå X`,
    `samboer med X` are MARITAL_STATUS. The person is PERSON already; the clause nests it.
    `samboeren X` without `med` is not labelled: whether it is a status word or a partner noun is not settled.

    Args:
        text: The document.
        covered: Intervals of spans already labelled.
        persons: The document's PERSON strings (full names only are used).

    Returns:
        Findings with `action == "label"` and a `label_type`.
    """
    names = _names_alternation(persons)
    if not names:
        return []
    name = rf"(?:{names})(?![\wæøåÆØÅ])"
    kin_re = re.compile(
        rf"\b{_KIN_LEAD}{_KIN_NOUN}(?![\wæøåÆØÅ])(?:[ \t]+(?i:til)[ \t]+(?P<obj>{name}))?(?:,?[ \t]+(?P<who>{name}))?")
    status_re = re.compile(rf"\b{_STATUS_WORD}[ \t]+(?:med|frå|fra|etter)[ \t]+(?P<who>{name})")
    candidates = []
    for m in kin_re.finditer(text):
        if not (m.group("obj") or m.group("who")):
            continue
        noun = re.search(rf"{_KIN_NOUN}", m.group(0))
        if noun and noun.group(0).lower().startswith(("samboer", "sambuar")):
            continue
        end = m.end()
        candidates.append((m.start(), end, "FAMILY_RELATION", "kin_clause"))
    for m in status_re.finditer(text):
        candidates.append((m.start(), m.end(), "MARITAL_STATUS", "civil_status_clause"))
    findings, taken = [], []
    for start, end, etype, pattern in sorted(candidates, key=lambda c: (c[0], -(c[1] - c[0]))):
        if gates._is_covered(start, end, covered) or gates._overlaps(start, end, taken):
            continue
        taken.append((start, end))
        findings.append({"pattern": pattern, "match": text[start:end], "start": start, "end": end,
                         "action": "label", "label_type": etype})
    return findings


def kin_self_references(text: str, persons: Iterable[str]) -> List[str]:
    """Kin clauses whose object is their own subject: `Helge Husby, som er onkel til Helge Husby`."""
    names = _names_alternation(persons)
    if not names:
        return []
    rx = re.compile(rf"(?P<subj>{names}),?[ \t]+(?:som[ \t]+)?(?:er|var|vart|blei|ble)[ \t]+{_KIN_LEAD}{_KIN_NOUN}"
                    rf"[ \t]+til[ \t]+(?P<obj>{names})(?![\wæøåÆØÅ])")
    out = [m.group(0) for m in rx.finditer(text) if m.group("subj") == m.group("obj")]
    direct = re.compile(rf"(?:{_KIN_NOUN})[ \t]+til[ \t]+(?P<obj>{names}),?[ \t]+(?P<who>{names})(?![\wæøåÆØÅ])")
    out += [m.group(0) for m in direct.finditer(text) if m.group("obj") == m.group("who")]
    return out


# -- G3: record defects -----------------------------------------------------------------------------------

_ID_LABEL_RE = re.compile(
    r"(?:fødselsnummer|fødselsnr\.?|personnummer|fnr\.?|d-nummer)[ \t]*(?:[:|=][ \t*|]*|[ \t]+)\**[ \t]*"
    r"(?P<value>[\d][\d .\-/]{0,17})", re.IGNORECASE)
_PLACEHOLDER_VALUE_RES = [
    ("fnr_with_filler_individual_number", re.compile(r"(?<!\d)\d{6}[ \-]12345(?!\d)")),
    ("postal_filler", re.compile(r"(?<![\d.])12345[ \t]+[A-ZÆØÅ][a-zæøå]+")),
    ("zero_run", re.compile(r"(?<![\d])(?:\d{0,4}[\-/])?0{4,}(?!\d)")),
    ("value_given_by_someone", re.compile(r"\((?:Adresse|Telefon|E-post|Fødselsnummer)[^)\n]{0,20} oppgitt av [^)\n]{2,40}\)")),
    ("dashes_as_value", re.compile(r"(?m)^[ \t*\-•]*[A-ZÆØÅ][\wæøå ./]{1,30}:\**[ \t]*[\-—–_.]{2,}[ \t]*$")),
]


def field_value_defects(text: str) -> List[dict]:
    """Truncated and filler values in labelled fields: `Fødselsnummer: 14`, `150575-12345`, `Saksnummer: 2024-0000`."""
    defects = []
    for m in _ID_LABEL_RE.finditer(text):
        raw = m.group("value").rstrip(" .-/")
        digits = re.sub(r"\D", "", raw)
        if len(digits) != 11:
            defects.append({"code": "truncated_id_value", "match": m.group(0).strip()})
    for code, rx in _PLACEHOLDER_VALUE_RES:
        for m in rx.finditer(text):
            defects.append({"code": "placeholder_value", "kind": code, "match": m.group(0).strip()})
    return defects


def _norm_paragraph(par: str) -> List[str]:
    return re.sub(r"[^\wæøå ]", " ", par.lower()).split()


def repeated_paragraphs(text: str, threshold: float = 0.5, min_words: int = 12) -> List[dict]:
    """Pairs of paragraphs that say the same thing: word 4-gram overlap (Jaccard) of at least `threshold`."""
    pars = [p for p in re.split(r"\n\s*\n", text) if len(p.split()) >= min_words]
    grams = []
    for par in pars:
        words = _norm_paragraph(par)
        grams.append({tuple(words[i:i + 4]) for i in range(max(0, len(words) - 3))})
    out = []
    for i in range(len(pars)):
        for j in range(i + 1, len(pars)):
            union = grams[i] | grams[j]
            share = len(grams[i] & grams[j]) / len(union) if union else 0.0
            if share >= threshold:
                out.append({"code": "repeated_paragraph", "match": pars[j][:60], "overlap": round(share, 2)})
    return out


_MONTH_NUMBER = {m: i + 1 for i, m in enumerate(gates._MONTHS.split("|"))}
_BIRTH_BEFORE_RE = re.compile(r"(?:født|fødd|fødselsdato|fødselsdag|f\.)[ \t]*(?:den[ \t]*|på[ \t]*|:[ \t]*)?$", re.IGNORECASE)
_BIRTH_CUE_DATE_RE = re.compile(
    r"(?:(?:[Ff]ødt|[Ff]ødd|[Ff]ødselsdato:?|[Ff]ødselsdag:?|f\.)[ \t]+(?:den[ \t]+|i[ \t]+|på[ \t]+)?)"
    rf"(?P<date>\d{{1,2}}\.[ \t]?\d{{1,2}}\.[ \t]?\d{{4}}|\d{{1,2}}\.[ \t]?(?:{gates._MONTHS})[ \t]+\d{{4}}|(?:19|20)\d{{2}})(?![\d/])",
    re.IGNORECASE)


def parse_date(text: str) -> Optional[Tuple[datetime.date, bool]]:
    """Parse `dd.mm.yyyy`, `d. måned yyyy` or a bare year to `(date, is_only_a_year)`."""
    text = text.strip()
    m = re.fullmatch(r"(\d{1,2})\.\s?(\d{1,2})\.\s?(\d{4})", text)
    try:
        if m:
            return datetime.date(int(m.group(3)), int(m.group(2)), int(m.group(1))), False
        m = re.fullmatch(rf"(\d{{1,2}})\.\s?({gates._MONTHS})\s+(\d{{4}})", text, re.IGNORECASE)
        if m:
            return datetime.date(int(m.group(3)), _MONTH_NUMBER[m.group(2).lower()], int(m.group(1))), False
        if re.fullmatch(r"(?:19|20)\d{2}", text):
            return datetime.date(int(text), 1, 1), True
    except ValueError:
        return None
    return None


def fnr_birth_date(fnr: str) -> Optional[datetime.date]:
    """The birth date a fødselsnummer encodes (D-number day offset removed), or None."""
    digits = re.sub(r"\D", "", fnr)
    if len(digits) != 11:
        return None
    dd, mm, yy, indiv = int(digits[0:2]), int(digits[2:4]), int(digits[4:6]), int(digits[6:9])
    if dd > 40:
        dd -= 40
    year = (1900 if indiv < 500 else 2000) + yy
    try:
        return datetime.date(year, mm, dd)
    except ValueError:
        return None


def impossible_birth_dates(text: str, document_date: Optional[datetime.date],
                           national_ids: Iterable[str] = ()) -> List[dict]:
    """Birth dates (after a birth cue, or inside a fødselsnummer) on or after the document date."""
    if document_date is None:
        return []
    out = []
    for m in _BIRTH_CUE_DATE_RE.finditer(text):
        parsed = parse_date(m.group("date"))
        if not parsed:
            continue
        born, year_only = parsed
        if (born.year > document_date.year) if year_only else (born >= document_date):
            out.append({"code": "birth_date_not_before_document", "match": m.group(0), "document_date": str(document_date)})
    for fnr in national_ids:
        born = fnr_birth_date(fnr)
        if born is not None and born >= document_date:
            out.append({"code": "birth_date_not_before_document", "match": fnr, "document_date": str(document_date)})
    return out


_FIELD_LINE_RE = re.compile(r"^[ \t*\-•]*\**[A-ZÆØÅ][^:\n]{0,30}:")
_NAME_LABEL_RE = re.compile(r"^[ \t*\-•]*\**(?:Navn|Namn|Name)\**[ \t]*:\**[ \t]*(?P<value>.+?)\**[ \t]*$", re.IGNORECASE)


def two_national_ids_for_one_person(text: str, persons: Iterable[str], national_ids: Iterable[str]) -> List[dict]:
    """A person next to whom two different fødselsnummer are printed.

    Two attachments count. In prose the number belongs to the last person named in the same sentence
    (and not one named as somebody's relative: `ektefellen til X, som har fødselsnummer ...`). In an
    identification block of field lines it belongs to the name on the block's single `Navn:` line; a
    block with two name lines, or a number with no name beside it, is not attributed to anyone.
    """
    names = sorted({p for p in persons if len(p.split()) >= 2}, key=len, reverse=True)
    if not names:
        return []
    mentions = sorted((s, e, name) for name in names for s, e in occurrences(text, name))
    line_starts = [0] + [m.end() for m in re.finditer(r"\n", text)]
    lines = text.split("\n")
    owner_ids: Dict[str, Set[str]] = {}
    for fnr in {f for f in national_ids if f}:
        digits = re.sub(r"\D", "", fnr)
        for start, _ in occurrences(text, fnr):
            li = max(i for i, ls in enumerate(line_starts) if ls <= start)
            owner = None
            if _FIELD_LINE_RE.match(lines[li]) and lines[li].lstrip(" \t*-•").lower().startswith(
                    ("fødselsnummer", "personnummer", "fnr")):
                lo = li
                while lo > 0 and _FIELD_LINE_RE.match(lines[lo - 1]):
                    lo -= 1
                hi = li
                while hi + 1 < len(lines) and _FIELD_LINE_RE.match(lines[hi + 1]):
                    hi += 1
                labelled = [m.group("value") for m in (_NAME_LABEL_RE.match(l) for l in lines[lo:hi + 1]) if m]
                id_lines = [l for l in lines[lo:hi + 1] if l.lstrip(" \t*-•").lower().startswith(
                    ("fødselsnummer", "personnummer", "fnr"))]
                if len(labelled) == 1 and len(id_lines) == 1 and labelled[0] in names:
                    owner = labelled[0]
            else:
                prior = [(s, e, n) for s, e, n in mentions if e <= start and start - e <= 100]
                if prior:
                    s, e, n = prior[-1]
                    between = text[e:start]
                    if not re.search(r"[.!?]\s|\n", between) and not re.search(
                            r"\btil[ \t]+$", text[max(0, s - 6):s], re.IGNORECASE):
                        owner = n
            if owner:
                owner_ids.setdefault(owner, set()).add(digits)
    return [{"code": "two_national_ids_one_person", "match": n, "ids": sorted(ids)}
            for n, ids in owner_ids.items() if len(ids) > 1]


def document_defects(text: str, *, persons: Iterable[str] = (), national_ids: Iterable[str] = (),
                     document_date: Optional[datetime.date] = None) -> List[dict]:
    """Every record defect that makes a document untrustworthy as a whole (empty list: none).

    Args:
        text: The document.
        persons: Its PERSON strings.
        national_ids: Its NATIONAL_ID strings.
        document_date: The day it is dated, when known.
    """
    persons = list(persons)
    defects = field_value_defects(text)
    defects += repeated_paragraphs(text)
    defects += impossible_birth_dates(text, document_date, national_ids)
    defects += two_national_ids_for_one_person(text, persons, list(national_ids))
    defects += [{"code": "kin_clause_object_is_subject", "match": m} for m in kin_self_references(text, persons)]
    return defects


# -- restatements (B6) --------------------------------------------------------------------------------------

_RESTATEMENT_STOP = set("under over etter flere fleire siste årene tidligere tidlegare mellom gjennom andre ikke ikkje".split())
_RESTATEMENT_TYPES = CLAUSE_TYPES - {"EMPLOYMENT"}
RESTATEMENT_MIN_SHARED = 3
RESTATEMENT_MIN_SHARE = 0.7


def _stems(sentence: str) -> Set[str]:
    return {w[:6] for w in re.findall(r"[a-zæøå]+", sentence.lower()) if len(w) >= 6 and w not in _RESTATEMENT_STOP}


def restated_clauses(text: str, clauses: Iterable[Tuple[str, str]]) -> List[dict]:
    """Clauses that a later sentence says again in other words.

    B6 makes a restatement a span of its own, and a restatement in free wording cannot be found again by
    exact search, so a document that holds one has a miss the labels cannot repair. The check is on word
    stems: a sentence that does not hold the clause verbatim but shares at least three stems of six letters
    with it, and at least 70 % of the clause's stems, is a restatement. Short clauses (under two distinctive
    stems) and employment roles are not tested.

    Args:
        text: The document.
        clauses: `(type, clause text)` pairs, as planned or marked.

    Returns:
        One dict per restated clause with the sentence that restates it.
    """
    out = []
    sentences = [text[a:b] for a, b in gates.sentence_spans(text)]
    for etype, clause in clauses:
        if etype not in _RESTATEMENT_TYPES or not clause:
            continue
        clause = normalise_clause(etype, clause)[1]
        mine = _stems(clause)
        if len(mine) < 2:
            continue
        for sentence in sentences:
            if clause.lower() in sentence.lower():
                continue
            shared = mine & _stems(sentence)
            if len(shared) >= RESTATEMENT_MIN_SHARED and len(shared) >= RESTATEMENT_MIN_SHARE * len(mine):
                out.append({"type": etype, "clause": clause, "sentence": sentence.strip()[:160]})
                break
    return out


# -- applying the conventions to the labels of a document ---------------------------------------------------------

Output = Dict[str, List[str]]
_BIRTH_BEFORE = re.compile(
    r"(?:født|fødd|fødselsdato|fødselsdag|f\.|born|DOB)[ \t]*(?:den[ \t]*|på[ \t]*|i[ \t]*)?[:*]*[ \t]*$", re.IGNORECASE)
_IDENTIFIER_TYPES = ("CASE_NUMBER", "NATIONAL_ID", "ORG_NUMBER", "INSURANCE_NUMBER", "BANK_ACCOUNT", "PHONE")
_ORG_NAME_RE = re.compile(r"(?:[A-ZÆØÅ][\wæøåÆØÅ&\-]+[ \t]+)+(?:AS|ASA|SA|DA|ANS|HF|KF|IKS)\b")


def prune_redundant_nested(text: str, output: Output, log: Optional[List[dict]] = None) -> Output:
    """Drop a span every occurrence of which sits inside a longer span of the same type."""
    pruned: Output = {}
    for etype, spans in output.items():
        keep = []
        for short in spans:
            wide = [iv for s in spans if s != short and short in s for iv in occurrences(text, s)]
            if wide and all(any(lo <= a and b <= hi for lo, hi in wide) for a, b in occurrences(text, short)):
                if log is not None:
                    log.append({"type": etype, "old": short, "new": None, "rule": "covered_by_longer_span"})
                continue
            keep.append(short)
        pruned[etype] = keep
    return {k: v for k, v in pruned.items() if v}


def _all_inside(text: str, span: str, wide: List[Tuple[int, int]]) -> bool:
    spots = occurrences(text, span)
    return bool(spots) and all(any(lo <= a and b <= hi for lo, hi in wide) for a, b in spots)


def _add(output: Output, etype: str, span: str) -> None:
    if span not in output.setdefault(etype, []):
        output[etype].append(span)


def _remove(output: Output, etype: str, span: str) -> None:
    output[etype] = [s for s in output.get(etype, []) if s != span]


def apply_conventions(text: str, output: Output, *, birth_forms: Optional[Set[str]] = None
                      ) -> Tuple[Output, List[dict], List[dict]]:
    """Apply every label convention of this module to a document's labels.

    The conventions are the ones that need only the text and its labels (not the plan): clause start,
    NATIONALITY, ETHNICITY frame, unlawful strike, FAX_NUMBER cue, birth-cue dates, dates inside
    identifiers, unnamed roles, absent findings, AGE through `gammel`, the attached employer, URL.

    Args:
        text: The document.
        output: `{TYPE: [spans]}`.
        birth_forms: When given, the date strings that are some party's birth date: a date after a birth
            cue that is not one of them is reported as a problem instead of being retyped.

    Returns:
        `(new output, changes, problems)`. A change is `{type, old, new, rule}` (`new` is None for a
        removed span, `old` None for an added one; a retyped span also carries `new_type`). A problem
        is a document-level finding the labels cannot repair (a string that carries two types).
    """
    out: Output = {k: list(v) for k, v in output.items()}
    changes: List[dict] = []
    problems: List[dict] = []

    def change(etype, old, new, rule, new_type=None):
        entry = {"type": etype, "old": old, "new": new, "rule": rule}
        if new_type:
            entry["new_type"] = new_type
        changes.append(entry)

    # 1. clause start, NATIONALITY, ETHNICITY frame, unlawful strike
    rebuilt: Output = {}
    for etype, spans in out.items():
        for span in spans:
            new_type, new_span, rule = normalise_clause(etype, span)
            if rule:
                change(etype, span, new_span, rule, new_type if new_type != etype else None)
            rebuilt.setdefault(new_type, [])
            if new_span not in rebuilt[new_type]:
                rebuilt[new_type].append(new_span)
    out = rebuilt

    # 2. a FAX_NUMBER needs a fax label
    for value in list(out.get("FAX_NUMBER", [])):
        verdict = fax_retype(text, value)
        if verdict == "mixed":
            problems.append({"code": "fax_label_on_some_occurrences", "match": value})
        elif verdict:
            _remove(out, "FAX_NUMBER", value)
            _add(out, verdict, value)
            change("FAX_NUMBER", value, value, "fax_needs_a_fax_label", verdict)

    # 3. a date after a birth cue is DATE_OF_BIRTH
    for date in list(out.get("DATE_TIME", [])):
        spots = occurrences(text, date)
        cued = [bool(_BIRTH_BEFORE.search(text[max(0, a - 25):a])) for a, _b in spots]
        if not any(cued):
            continue
        if not all(cued):
            problems.append({"code": "birth_cue_on_some_occurrences", "match": date})
            continue
        if birth_forms is not None and date not in birth_forms:
            problems.append({"code": "birth_date_not_the_persons", "match": date})
            continue
        _remove(out, "DATE_TIME", date)
        _add(out, "DATE_OF_BIRTH", date)
        change("DATE_TIME", date, date, "date_after_birth_cue_is_date_of_birth", "DATE_OF_BIRTH")

    # 4. no date inside an identifier
    wide_ids = [iv for t in _IDENTIFIER_TYPES for iv in gates._covered_intervals(text, out.get(t, []))]
    for etype in ("DATE_TIME", "DATE_OF_BIRTH"):
        for span in list(out.get(etype, [])):
            if _all_inside(text, span, wide_ids):
                _remove(out, etype, span)
                change(etype, span, None, "no_date_inside_an_identifier")

    # 4b. no place name inside an organisation's name (the string goes only when every occurrence is inside one)
    wide_orgs = (gates._covered_intervals(text, out.get("ORGANIZATION", []))
                 + [(m.start(), m.end()) for m in _ORG_NAME_RE.finditer(text)])
    for span in list(out.get("LOCATION", [])):
        if _all_inside(text, span, wide_orgs):
            _remove(out, "LOCATION", span)
            change("LOCATION", span, None, "no_place_name_inside_an_organisation_name")

    # 5. roles of unnamed actors and absent findings are not labelled
    for span in list(out.get("EMPLOYMENT", [])):
        if unnamed_role_only(text, span):
            _remove(out, "EMPLOYMENT", span)
            change("EMPLOYMENT", span, None, "role_of_an_unnamed_actor")
    for etype in sorted(_RESTATEMENT_TYPES):
        for span in list(out.get(etype, [])):
            if absence_wrapped_only(text, span):
                _remove(out, etype, span)
                change(etype, span, None, "absence_is_not_a_finding")

    # 6. AGE runs through gammel/gamle/gammal
    for span in list(out.get("AGE", [])):
        if not re.fullmatch(r"\d{1,3} år", span):
            continue
        forms = []
        for _a, b in occurrences(text, span):
            m = re.compile(r"[ \t]+gam(?:mel|le|mal|al)\b").match(text, b)
            if m:
                forms.append(span + m.group(0))
        for form in dict.fromkeys(forms):
            _add(out, "AGE", form)
            change("AGE", span, form, "age_runs_through_gammel")

    # 7. EMPLOYMENT runs over the directly attached employer, which is ORGANIZATION
    longer, new_orgs = extend_employment_spans(text, out.get("EMPLOYMENT", []), out.get("ORGANIZATION", []))
    for span, forms in longer.items():
        for form in forms:
            _add(out, "EMPLOYMENT", form)
            change("EMPLOYMENT", span, form, "employer_is_part_of_the_employment_span")
    for org in new_orgs:
        _add(out, "ORGANIZATION", org)
        change("ORGANIZATION", None, org, "workplace_of_a_named_person")

    # 8. a URL is only labelled when it belongs to a named person
    for url in list(out.get("URL", [])):
        if not url_tied_to_person(url, out.get("PERSON", [])):
            _remove(out, "URL", url)
            change("URL", url, None, "generic_url_is_not_personal_data")

    out = prune_redundant_nested(text, {k: v for k, v in out.items() if v}, changes)
    return out, changes, problems


def sweep_text(text: str, output: Output) -> List[dict]:
    """Findings of the sweeps that need only the text and its labels: ages, years, birth years, kin clauses."""
    covered = gates._covered_intervals(text, [s for spans in output.values() for s in spans])
    found = gates.sweep_ages(text, covered) + gates.sweep_birth_years(text, covered) + gates.sweep_years(text, covered)
    found = gates._without_overlaps(found, [])
    kin = sweep_kin(text, covered, output.get("PERSON", []))
    return found + gates._without_overlaps(kin, found)
