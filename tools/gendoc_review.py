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
import gendoc_naturalness as natural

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


# -- B18: a BEHAVIORAL_PATTERN keeps the named or noun actor ------------------------------------------------

# The clause bank writes a pattern without its actor (`ved flere anledninger oppsøkt fornærmedes bolig`), and
# the model puts one in front: `Åse Brekke har ved flere anledninger oppsøkt ...`. The rulebook starts the span
# at that actor and cuts only `har` and a bare pronoun, so the span is lengthened to the left over a name or a
# noun actor and the verb that links it (`har`, `opptrer`, `er`). A pronoun is never an actor.
_ACTOR_NOUN = (r"(?i:hundeeieren|dyreeieren|dyreholderen|eieren|eigaren|eier|eigar|bonden|holderen|innehaveren)")
_ACTOR_LINK = (r"(?:(?i:har[ \t]+hatt|har|hadde|opptrer|opptrådte|oppfører[ \t]+seg|oppførte[ \t]+seg|"
               r"er|var|virker|virket)[ \t]+)?")


def extend_behavioral_actor(text: str, spans: Sequence[str], persons: Iterable[str]) -> Dict[str, List[str]]:
    """Lengthen each BEHAVIORAL_PATTERN span to the named or noun actor written just before it (B18).

    Args:
        text: The document.
        spans: The BEHAVIORAL_PATTERN strings.
        persons: The PERSON strings; a name among them is a named actor.

    Returns:
        `{span: [longer forms]}` for the spans that have an actor before some occurrence. The caller
        adds the longer forms; a short form whose every occurrence lies inside one is then pruned.
    """
    names = "|".join(re.escape(n) for n in sorted({p for p in persons if p}, key=len, reverse=True))
    actor = rf"(?:(?<![\wæøåÆØÅ])(?:{names})|(?<![\wæøåÆØÅ]){_ACTOR_NOUN})" if names else rf"(?<![\wæøåÆØÅ]){_ACTOR_NOUN}"
    rx = re.compile(rf"(?P<lead>{actor}[ \t]+{_ACTOR_LINK})$")
    longer: Dict[str, List[str]] = {}
    for span in spans:
        for a, _b in occurrences(text, span):
            m = rx.search(text[max(0, a - 120):a])
            if m:
                form = text[a - len(m.group("lead")):a] + span
                if form not in longer.setdefault(span, []):
                    longer[span].append(form)
    return {k: v for k, v in longer.items() if v}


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


def nested_employer_orgs(spans: Sequence[str], orgs: Sequence[str]) -> List[str]:
    """The employers written inside EMPLOYMENT spans that no ORGANIZATION label holds (B12, nested).

    An employer is the capitalised run that reads as an institution or company right after
    `hos/ved/i/på/av/for` and that runs to the end of the span (directly attached, no clause break).
    The name is taken in the form the span has it.
    """
    found: List[str] = []
    labelled = [o for o in orgs if o]
    for span in spans:
        for prep in re.finditer(r"[ \t]+(?:hos|ved|i|på|av|for)[ \t]+", span):
            rest = span[prep.end():]
            if not rest[:1].isupper():
                continue
            name = _institution_after(span, prep.end())
            if not name or rest.rstrip(" ,;") != name:
                continue
            if any(name == o or name in o for o in labelled) or name in found:
                continue
            found.append(name)
    return found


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


_ABSENCE_PARTICIPLES = (
    r"opplyst|oppgitt|oppgjeve|fastslått|dokumentert|påvist|bekreftet|bekrefta|kjent|funnet|funne|nevnt|nemnt|"
    r"omtalt|rapportert|registrert|hevdet|hevda|påstått|antydet|antyda|belagt|sannsynliggjort|sannsynleggjort")
_ABSENCE_WRAPPER_RE = re.compile(
    r"\b(?:(?:ikke|ikkje)[ \t]+(?:(?:er|vore|vert|blitt|blir|blei|vart)[ \t]+)?(?:heilt[ \t]+)?"
    rf"(?:{_ABSENCE_PARTICIPLES})[ \t]+(?:om[ \t]+)?(?:at[ \t]+)?"
    r"|(?:ikke|ikkje)[ \t]+(?:grunnlag|grunn)[ \t]+(?:for|til)[ \t]+(?:å[ \t]+(?:hevde|hevda|anta|tru|tro)[ \t]+)?at[ \t]+"
    r"|ingenting[ \t]+tyder[ \t]+på[ \t]+at[ \t]+"
    r"|ingen[ \t]+(?:indikasjon|indikasjonar|indikasjoner)[ \t]+(?:på|om)[ \t]+at[ \t]+)"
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

_FAX_CUE_RE = re.compile(r"\b(?:fax|faks|telefaks|telefax)(?:nummer\w*)?\b", re.IGNORECASE)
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
    r"niese|nevø|fetter|kusine|bestemor|bestefar|farmor|mormor|farfar|morfar|stefar|stemor|stesønn|steddatter|"
    r"forelder|foresatt"
)
_KIN_NOUN = rf"(?i:(?:{_KIN_STEMS})(?:en|n|a|et|ene)?)"
_KIN_LEAD = (r"(?i:(?:(?:hans|hennes|hennar|deira|deres|sin|si|sitt|sine|din|di|ditt|dine|min|mi|mitt|mine|"
             r"[a-zæøå]{4,}(?:ens|ets|ars))[ \t]+)?"
             r"(?:(?:tidligere|tidlegare|felles)[ \t]+)?)")
_STATUS_WORD = r"(?i:gift|samboer|sambuar|samboar|samboende|sambuande|forlovet|separert|skild|skilt|enke|enkemann)"


def _names_alternation(names: Iterable[str]) -> str:
    ordered = sorted({n for n in names if len(n.split()) >= 2}, key=len, reverse=True)
    return "|".join(re.escape(n) for n in ordered)


_GENERIC_REFERENT = (r"(?:hovedpersonen|hovudpersonen|søkeren|søkjaren|søkjar|søker|pasienten|klienten|eleven|"
                     r"vedkommende|den\s+mistenkte|den\s+siktede|mistenkte|siktede|saken|saka)")
# `søkers mor`, `barnets far`: the generic person of the document in the genitive, then a kin noun.
_GENERIC_OWNER = (r"(?:hovedpersonens|hovudpersonens|søkers|søkjars|søkerens|søkjarens|pasientens|klientens|"
                  r"barnets|elevens|vedkommendes)")
_POSSESSIVE_AFTER = r"(?:[ \t]+(?i:din|di|ditt|dine|hans|hennes|hennar|deira|deres|vår|vårt))?"


def sweep_kin(text: str, covered: List[Tuple[int, int]], persons: Iterable[str]) -> List[dict]:
    """Find kin and civil-status ties to a person that are not yet labelled.

    FAMILY_RELATION: `ektefellen Astrid Knudsen`, `hennes ektemann, Lars Bergquist`, `dottera til Ronny Hoel`,
    `datter av X`, `ektefellen til Agnes Ottesen, Daniel Hoel`, `moren til hovedpersonen, Oda Rognes`,
    `ektefellen din, Eldbjørg Vik`, `Espen Jacobsens far`, `barnets mor`, `sønnen til hovedpersonen`: the
    relationship noun with the possessive the text prints, through the person it ties. MARITAL_STATUS: `gift
    med X`, `skilt frå X`, `samboer med X`, `samboende med X`, and a partner noun with the person (`hans
    samboer X`, `Din samboer, X`), since `samboer` is a status word. The person is PERSON already; the clause
    nests it.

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
    owner = rf"(?:{names})s"
    joiner = r"[ \t]+(?i:til|av)[ \t]+"
    kin_re = re.compile(
        rf"\b{_KIN_LEAD}{_KIN_NOUN}(?![\wæøåÆØÅ]){_POSSESSIVE_AFTER}"
        rf"(?:{joiner}(?P<obj>{name}|(?i:{_GENERIC_REFERENT})(?![\wæøåÆØÅ])))?"
        rf"(?:,?[ \t]+(?P<who>{name}))?")
    owned_re = re.compile(rf"\b(?:{owner}|(?i:{_GENERIC_OWNER}))[ \t]+{_KIN_NOUN}(?![\wæøåÆØÅ])")
    partner_re = re.compile(
        rf"\b{_KIN_LEAD}(?i:samboer|sambuar|samboar)(?i:en)?(?![\wæøåÆØÅ]){_POSSESSIVE_AFTER}[ \t]*,?[ \t]*(?P<who>{name})")
    status_re = re.compile(
        rf"\b{_STATUS_WORD}[ \t]+(?:med|frå|fra|etter)[ \t]+(?P<who>{name})")
    candidates = []
    for m in kin_re.finditer(text):
        owned = re.match(r"(?i:hans|hennes|hennar|deira|deres|sin|si|sitt|sine)[ \t]", m.group(0))
        if not (m.group("obj") or m.group("who") or owned):
            continue
        noun = re.search(rf"{_KIN_NOUN}", m.group(0))
        if noun and noun.group(0).lower().startswith(("samboer", "sambuar")):
            continue
        candidates.append((m.start(), m.end(), "FAMILY_RELATION", "kin_clause"))
    for m in owned_re.finditer(text):
        candidates.append((m.start(), m.end(), "FAMILY_RELATION", "kin_clause"))
    for m in partner_re.finditer(text):
        candidates.append((m.start(), m.end(), "MARITAL_STATUS", "civil_status_clause"))
    for m in status_re.finditer(text):
        candidates.append((m.start(), m.end(), "MARITAL_STATUS", "civil_status_clause"))
    findings, taken = [], []
    for start, end, etype, pattern in sorted(candidates, key=lambda c: (c[0], -(c[1] - c[0]))):
        if gates._is_covered(start, end, covered) or gates._overlaps(start, end, taken):
            continue
        if animal_is_subject_at(text, start):
            continue
        taken.append((start, end))
        findings.append({"pattern": pattern, "match": text[start:end], "start": start, "end": end,
                         "action": "label", "label_type": etype})
    return findings


# -- every mention of a role and its employer ----------------------------------------------------------------

_EMPLOYMENT_NOUN = (r"(?i:(?:(?:fast|midlertidig|nyleg|nylig)[ \t]+)?(?:ansatt|tilsett|tilsatt|arbeidstaker|arbeidstakar)"
                    r"|daglig[ \t]+leder|dagleg[ \t]+leiar|eier|eigar|innehaver|innehavar|styreleder|styreleiar)")
_EMPLOYMENT_VERB = r"(?i:arbeider|arbeidar|arbeidet|arbeidde|jobber|jobbar|jobbet|jobba)"
_EMPLOYER_GENERIC = r"(?:(?i:virksomheten|firmaet|selskapet|bedrifta|bedriften|verksemda)[ \t]+)?"


def sweep_employment(text: str, covered: List[Tuple[int, int]], orgs: Iterable[str]) -> List[dict]:
    """Every mention of a role or an employment verb with its attached employer, not only the first (B12).

    `ansatt hos X`, `tilsett i X`, `arbeidstakar hos X`, `daglig leder i X`, `arbeider for X`, `jobbet hos X`
    are EMPLOYMENT through the organisation (`ansatt hos virksomheten «X»` keeps the quotes), with the
    organisation nested. The organisation has to be one the document labels; a role of an unnamed actor
    (`en ansatt hos X`) is not labelled. The lead `er`/`var` is not part of the span (B1).
    """
    ordered = sorted({o for o in orgs if o}, key=len, reverse=True)
    if not ordered:
        return []
    org = "|".join(re.escape(o) for o in ordered)
    employer = rf"{_EMPLOYER_GENERIC}(?:«(?:{org})»|\"(?:{org})\"|(?:{org}))(?![\wæøåÆØÅ])"
    rx_noun = re.compile(rf"(?<![\wæøåÆØÅ]){_EMPLOYMENT_NOUN}[ \t]+(?i:hos|i|ved|for|på|av)[ \t]+{employer}")
    rx_verb = re.compile(rf"(?<![\wæøåÆØÅ]){_EMPLOYMENT_VERB}[ \t]+(?i:hos|for|i|ved)[ \t]+{employer}")
    findings, taken = [], []
    for pattern, rx in (("employment_with_employer", rx_noun), ("employment_verb_with_employer", rx_verb)):
        for m in rx.finditer(text):
            before = text[max(0, m.start() - 30):m.start()]
            article = _INDEFINITE_RE.search(before)
            if article and (article.group(1) or "").lower() not in _PREDICATIVE:
                continue
            if gates._is_covered(m.start(), m.end(), covered) or gates._overlaps(m.start(), m.end(), taken):
                continue
            taken.append((m.start(), m.end()))
            findings.append({"pattern": pattern, "match": m.group(0), "start": m.start(), "end": m.end(),
                             "action": "label", "label_type": "EMPLOYMENT"})
    return findings


# `han arbeider som rådgjevar`, `jobber som lærer`: the verb and the role are EMPLOYMENT (B12), as the gold sets
# have them; the attached employer, if any, is added by `extend_employment_spans`.
_WORK_AS_RE = re.compile(
    rf"(?<![\wæøåÆØÅ]){_EMPLOYMENT_VERB}[ \t]+som[ \t]+(?:(?i:en|ein|ei|et|eit)[ \t]+)?(?P<role>[\wæøåÆØÅ]+)(?![\wæøåÆØÅ])")
_SUBJECT_BEFORE_RE = re.compile(r"(?:(?i:han|hun|ho|hen)|{names})[ \t]+(?:(?i:også|nå|no|fortsatt|framleis)[ \t]+)?$")


def sweep_work_as(text: str, covered: List[Tuple[int, int]], persons: Iterable[str],
                  lexicon: Optional[Sequence[str]] = None) -> List[dict]:
    """`arbeider som X` where X is a professional role and the subject is a named person or a pronoun."""
    import gendoc_genres as genres_mod
    roles = {w.lower() for w in (lexicon if lexicon is not None else genres_mod.professional_lexicon())}
    names = "|".join(re.escape(n) for n in sorted({p for p in persons if p}, key=len, reverse=True)) or r"(?!)"
    subject = re.compile(_SUBJECT_BEFORE_RE.pattern.replace("{names}", names))
    findings = []
    for m in _WORK_AS_RE.finditer(text):
        role = m.group("role").lower()
        if role not in roles and not role.endswith(gates._TITLE_ENDINGS):
            continue
        if not subject.search(text[max(0, m.start() - 80):m.start()]):
            continue
        if gates._is_covered(m.start(), m.end(), covered):
            continue
        findings.append({"pattern": "works_as_role", "match": m.group(0), "start": m.start(), "end": m.end(),
                         "action": "label", "label_type": "EMPLOYMENT"})
    return findings


# -- a bare kin noun is FAMILY_RELATION ---------------------------------------------------------------------------

_BARE_KIN = (r"ektefellen|ektemannen|konen|kona|moren|mora|faren|fara|sønnen|sonen|datteren|dottera|dotteren|"
             r"søsteren|systera|broren|barnet|ektefellene|foreldrene|foreldra|besteforeldrene|forelderen")
# These can mean something other than a relative (`faren for gjentakelse`, `foreldra saksopplysningar`), so they are
# labelled only before punctuation or a word from `_BARE_KIN_AFTER`; the others are kin whatever follows them.
_BARE_KIN_SET = set(_BARE_KIN.split("|"))
_BARE_KIN_AMBIGUOUS = {"faren", "fara", "foreldrene", "foreldra", "besteforeldrene"}
# `har en datter`, `som forelder`: the indefinite noun after the verb or `som` that introduces a relative.
_KIN_INDEFINITE = (r"(?:(?i:(?:har|hadde|fikk|fekk|har fått)[ \t]+(?:en|ein|ei|et|eit)[ \t]+)|(?i:som[ \t]+))"
                   r"(?P<noun>(?i:datter|dotter|sønn|son|forelder|mor|far|søster|syster|bror|ektefelle|ektemann|kone|"
                   r"svoger|svigerinne|niese|nevø|tante|onkel))(?![\wæøåÆØÅ])")
_BARE_KIN_AFTER = {
    "er", "var", "har", "hadde", "bor", "bur", "ble", "vart", "blei", "skal", "kan", "vil", "må", "og", "eller", "men",
    "som", "til", "av", "i", "på", "med", "hans", "hennes", "hennar", "deira", "deres", "sin", "si", "sitt", "ikke",
    "ikkje", "også", "òg", "fikk", "fekk", "ønsker", "ynskjer", "oppgir", "opplyser", "blir", "blei", "får", "får",
    "fra", "frå", "mellom", "etter", "før", "nevnes", "samtykker", "arbeider", "jobber", "arbeidar", "jobbar",
    "bekrefter", "bekrefta", "mottar", "får", "står", "står", "står", "d", "din", "di", "ditt", "dine", "mens", "medan",
    "hvor", "kor", "når", "da", "då", "samt", "at",
}
_ANIMAL_RE = re.compile(
    r"\b(?:hund(?:en|er|ene)?|katt(?:en|er|ene)?|dyr(?:et|a|ene)?|hest(?:en|er|ene)?|ku(?:a|er)?|kyr|sau(?:en|er|ene)?|"
    r"valp(?:en)?|kjæledyr(?:et)?|fugl(?:en)?|høn(?:a|er|ene)?|høne(?:ne)?|gris(?:en|er)?)\b", re.IGNORECASE)


def sweep_bare_kin(text: str, covered: List[Tuple[int, int]], protected: Sequence[Tuple[int, int]] = ()) -> List[dict]:
    """A bare kin noun in the definite form (`ektefellen`, `barnet`, `faren`, `foreldra`) is FAMILY_RELATION.

    Only genuine kin references are labelled: the noun must be followed by punctuation, the end, or a
    word that continues a clause about the person (`faren for gjentakelse` is a danger, `foreldra
    saksopplysningar` is no kin), the sentence must not be about an animal, and a planted near-miss
    sentence (`protected` intervals) is never touched. `far og mor` as a pair is one span.
    """
    findings, taken = [], []

    def emit(start: int, end: int, pattern: str) -> None:
        if gates._is_covered(start, end, covered) or gates._overlaps(start, end, taken) or gates._overlaps(start, end, list(protected)):
            return
        sentence = text[max(0, start - 120):end + 60]
        if _ANIMAL_RE.search(re.split(r"[.!?\n]", text[max(0, start - 120):start])[-1] + text[start:end]):
            return
        taken.append((start, end))
        findings.append({"pattern": pattern, "match": text[start:end], "start": start, "end": end,
                         "action": "label", "label_type": "FAMILY_RELATION"})
        del sentence

    for m in re.finditer(rf"(?<![\wæøåÆØÅ\-])(?i:{_BARE_KIN})(?i:s)?(?![\wæøåÆØÅ\-])", text):
        after = re.match(r"[ \t]*([\wæøåÆØÅ]+)?", text[m.end():m.end() + 30])
        nxt = (after.group(1) or "").lower() if after else ""
        glued = text[m.end():m.end() + 1] in ".,;:!?)»\"'" or text[m.end():m.end() + 1] in ("", "\n") or text[m.end():m.end() + 1].isspace() and not nxt
        low = m.group(0).lower()
        word = low[:-1] if low not in _BARE_KIN_SET and low[:-1] in _BARE_KIN_SET else low
        if word in _BARE_KIN_AMBIGUOUS and not (glued or nxt in _BARE_KIN_AFTER):
            continue
        emit(m.start(), m.end(), "bare_kin_noun")
    for m in re.finditer(_KIN_INDEFINITE, text):
        emit(m.start("noun"), m.end("noun"), "bare_kin_noun")
    for m in re.finditer(r"(?<![\wæøåÆØÅ])(?i:far[ \t]+og[ \t]+mor|mor[ \t]+og[ \t]+far)(?![\wæøåÆØÅ])", text):
        emit(m.start(), m.end(), "bare_kin_noun")
    # `hos sin mann`, `sin kone`: a possessive makes `mann` a spouse (B39); a bare `mann` is a man and is left alone
    for m in re.finditer(r"(?<![\wæøåÆØÅ])(?i:(?:sin|si|sitt|hans|hennes|hennar|deira|deres)[ \t]+(?:mann|kone|make))(?![\wæøåÆØÅ])", text):
        emit(m.start(), m.end(), "bare_kin_noun")
    for m in re.finditer(r"(?<![\wæøåÆØÅ])(?i:(?:hans|hennes|hennar|deira|deres|sine|sin)[ \t]+(?:(?:eneste|felles)[ \t]+)?"
                         r"(?:\d+|ett|ei|to|tre|fire|fem|seks)?[ \t]*barn)(?![\wæøåÆØÅ])", text):
        emit(m.start(), m.end(), "bare_kin_noun")
    return findings


_ANIMAL_SUBJECT_BEFORE_RE = re.compile(
    rf"(?:{_ANIMAL_RE.pattern})(?:[ \t]+[\wæøåÆØÅ]+){{0,3}}[ \t]*$", re.IGNORECASE)
_PERSON_TYPE_CLAUSES = ("BEHAVIORAL_PATTERN", "FAMILY_RELATION")


def animal_is_subject_at(text: str, start: int) -> bool:
    """Whether the words just before `start` (same sentence) are an animal and at most three more words."""
    prefix = re.split(r"[.!?;,:\n]", text[max(0, start - 80):start])[-1]
    return bool(_ANIMAL_SUBJECT_BEFORE_RE.search(prefix))


def animal_subject_only(text: str, span: str) -> bool:
    """Whether every occurrence of a person-type clause has an animal for its subject (`hunden er onkel til X`)."""
    spots = occurrences(text, span)
    return bool(spots) and all(animal_is_subject_at(text, a) for a, _b in spots)


# -- a vague psychological finding about a named person is HEALTH ---------------------------------------------------

_VAGUE_PSYCH_RE = re.compile(
    r"(?i:(?:hatt|opplever|opplevd|(?:vist|viser)[ \t]+tegn[ \t]+til|sliter[ \t]+med)[ \t]+"
    r"(?:vansker|vanskar|utfordringer|utfordringar)[ \t]+(?:med|knyttet[ \t]+til|knytt[ \t]+til|som[ \t]+krever|som[ \t]+krev)"
    r"[ \t]+[^.,;:\n]{3,90}?)(?=[.,;:\n]|$|[ \t]+og[ \t]+(?:at|det|han|hun|ho)\b)")
_PSYCHOSOCIAL = re.compile(r"(?i)sosial|emosjon|psykisk|psykiske|mental|skoleprestasjon|skuleprestasjon|trivsel|"
                           r"profesjonell[ \t]+hjelp|konsentrasjon|følelses|stress")


def sweep_vague_psychological(text: str, covered: List[Tuple[int, int]], persons: Iterable[str]) -> List[dict]:
    """`hatt vansker med skoleprestasjonene og sosial interaksjon` about a named person is HEALTH.

    The sentence has to name a person of the document before the finding, and the finding has to name
    a psychosocial matter; anything vaguer than that is left alone.
    """
    people = [p for p in persons if " " in p]
    findings = []
    for m in _VAGUE_PSYCH_RE.finditer(text):
        if not _PSYCHOSOCIAL.search(m.group(0)) or gates._is_covered(m.start(), m.end(), covered):
            continue
        sentence_start = max(text.rfind(".", 0, m.start()), text.rfind("\n", 0, m.start())) + 1
        if not any(p in text[sentence_start:m.start()] or p.split()[-1] in text[sentence_start:m.start()] for p in people):
            continue
        findings.append({"pattern": "vague_psychological_finding", "match": m.group(0), "start": m.start(),
                         "end": m.end(), "action": "label", "label_type": "HEALTH"})
    return findings


def sweep_mentions(text: str, output: Dict[str, List[str]], protected: Sequence[Tuple[int, int]] = ()) -> List[dict]:
    """Findings of the sweeps that label further mentions of facts the document already states."""
    covered = gates._covered_intervals(text, [s for spans in output.values() for s in spans])
    persons = output.get("PERSON", [])
    found = sweep_kin(text, covered, persons)
    found += gates._without_overlaps(sweep_employment(text, covered, output.get("ORGANIZATION", [])), found)
    found += gates._without_overlaps(sweep_work_as(text, covered, persons), found)
    found += gates._without_overlaps(sweep_bare_kin(text, covered, protected), found)
    found += gates._without_overlaps(sweep_vague_psychological(text, covered, persons), found)
    found += gates._without_overlaps(sweep_case_numbers(text, covered, protected), found)
    return found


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
    ("no_value_stated", re.compile(
        r"(?m)^[ \t*\-•]*[A-ZÆØÅ][\wæøå ./]{1,30}:\**[ \t]*\(?(?:ingen|inga|ikke|ikkje|mangler|manglar)\b[^\n]{0,80}"
        r"\b(?:oppgitt|oppgjeve|registrert|angitt|liste\w*)\b[^\n]{0,30}$")),
    ("deferred_date_value", re.compile(r"(?m)^[ \t*\-•]*\**Dato\**[ \t]*:\**[ \t]*(?:innen|innan|snarest|iht|i henhold)\b[^\n]*$",
                                      re.IGNORECASE)),
    ("list_name_as_value", re.compile(r"(?m)^[ \t*\-•]*\**(?:Vedlagt|Vedlegg)\**[ \t]*:\**[ \t]*Vedleggsliste[ \t]*$")),
    ("dashes_as_value", re.compile(r"(?m)^[ \t*\-•]*[A-ZÆØÅ][\wæøå ./]{1,30}:\**[ \t]*[\-—–_.]{2,}[ \t]*$")),
]


_ID_LABEL_CAPTURE_RE = re.compile(
    r"(?P<label>fødselsnummer|fødselsnr\.?|personnummer|fnr\.?|d-nummer)(?P<sep>[ \t]*(?:[:|=][ \t*|]*|[ \t]+)\**[ \t]*)"
    r"(?P<value>[\d][\d .\-/]{0,17})", re.IGNORECASE)


def relabel_misplaced_id_labels(text: str, values: Sequence[Tuple[str, str]], label_for) -> Tuple[str, List[dict]]:
    """Give a planned number that stands under the label `Fødselsnummer` the label of what it is.

    The model sometimes writes `Fødselsnummer: 4114 5323` with a planned telephone number (or an organisation or
    account number) after the label, which reads as a truncated fødselsnummer. When the digits after the label are
    exactly those of a planned value of another type, the label word is replaced by that type's own label; the
    value is not touched, so nothing planned is lost. A number that matches no planned value is left for the
    record-defect gate.

    Args:
        text: A section or document.
        values: `(type, planned string)` pairs that may stand there.
        label_for: Callable from a type name to its field label.

    Returns:
        `(text, [{old, new, value}])`.
    """
    digits_of = {}
    for etype, value in values:
        digits = re.sub(r"\D", "", value or "")
        if etype != "NATIONAL_ID" and len(digits) >= 6 and digits not in digits_of:
            digits_of[digits] = etype
            if etype in ("PHONE", "FAX_NUMBER") and digits.startswith("47") and len(digits) == 10:
                digits_of.setdefault(digits[2:], etype)
    edits = []

    def replace(m: "re.Match") -> str:
        digits = re.sub(r"\D", "", m.group("value").rstrip(" .-/"))
        etype = digits_of.get(digits)
        if len(digits) == 11 or etype is None:
            return m.group(0)
        new = label_for(etype)
        new = new[:1].upper() + new[1:] if m.group("label")[:1].isupper() else new[:1].lower() + new[1:]
        edits.append({"old": m.group("label"), "new": new, "value": m.group("value").strip()})
        return new + m.group("sep") + m.group("value")

    return _ID_LABEL_CAPTURE_RE.sub(replace, text), edits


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
    # a number, a name or a count where a birth date belongs: `født 5426100`
    defects += natural.birth_value_defects(text)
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


_DATE_SLOT_ID_RE = re.compile(
    r"(?<![\wæøåÆØÅ])(?:i|sidan|siden|frå|fra|før|etter|innen|innan|hausten|høsten|våren|sommeren|sommaren|vinteren|datert)"
    r"[ \t:]+\**(?P<id>\d{9,})(?!\d)", re.IGNORECASE)
_FIELD_LINE_ANY = re.compile(r"^[ \t*\-•#]*\**[A-ZÆØÅ][^:\n]{0,30}\**\s*:")
_DATE_HEADER_RE = re.compile(r"^[ \t*\-•]*\**Dato\**\s*:", re.IGNORECASE)


def identifier_in_date_slot(text: str) -> List[dict]:
    """A long digit run where a year or a date belongs: `hausten 27069706725`, `i 2024361649 ble ...`."""
    return [{"code": "identifier_in_a_date_slot", "match": text[max(0, m.start() - 10):m.end()]}
            for m in _DATE_SLOT_ID_RE.finditer(text)]


def stray_date_headers(text: str) -> List[dict]:
    """A `Dato:` field line after the document has started running prose (only the opening block has one)."""
    out, prose = [], False
    for line in text.split("\n"):
        stripped = line.strip()
        if not stripped:
            continue
        if _DATE_HEADER_RE.match(line) and prose:
            out.append({"code": "stray_date_header", "match": stripped[:60]})
        if not _FIELD_LINE_ANY.match(line) and len(stripped) >= 40:
            prose = True
    return out


_DOCUMENT_DATE_PHRASE_RE = re.compile(r"[ \t]+(?:på|per|ved)[ \t]+dokumentets[ \t]+dato\b", re.IGNORECASE)
_DOCUMENT_DATE_WORDS_RE = re.compile(r"\bdokumentets[ \t]+dato\b|\bdato[ \t]+for[ \t]+dette[ \t]+dokumentet\b", re.IGNORECASE)


def strip_document_date_phrase(text: str, output: Dict[str, List[str]]) -> Tuple[str, List[dict], List[dict]]:
    """Cut ` på dokumentets dato` out of a finished text, where no label runs through it.

    The phrase is the prompt's wording leaking into the document. Removing it is a text edit that leaves
    every label a substring (checked): if a label occurrence overlaps the phrase, or the words stay
    in another form, the text is returned unchanged with a blocker so the caller can drop the document.

    Returns:
        `(new text, edits as {old, new}, blockers)`.
    """
    spans = [iv for spans_ in output.values() for s in spans_ for iv in occurrences(text, s)]
    cuts, blockers = [], []
    for m in _DOCUMENT_DATE_PHRASE_RE.finditer(text):
        if gates._overlaps(m.start(), m.end(), spans):
            blockers.append({"code": "document_date_phrase_inside_a_label", "match": m.group(0).strip()})
        else:
            cuts.append((m.start(), m.end()))
    if blockers:
        return text, [], blockers
    new, last = [], 0
    for a, b in cuts:
        new.append(text[last:a])
        last = b
    new.append(text[last:])
    result = "".join(new)
    rest = _DOCUMENT_DATE_WORDS_RE.search(result)
    if rest:
        return text, [], [{"code": "document_date_phrase", "match": rest.group(0)}]
    edits = [{"old": text[max(0, a - 25):b + 3].replace("\n", " "), "new": text[max(0, a - 25):a].replace("\n", " ") + text[b:b + 3].replace("\n", " ")}
             for a, b in cuts]
    if any(s not in result for spans_ in output.values() for s in spans_):
        return text, [], [{"code": "document_date_phrase_inside_a_label", "match": "label lost"}]
    return result, edits, []


def drop_defective_lines(text: str, protected: Sequence[str], *, allow_date_header: bool = True) -> Tuple[str, List[dict]]:
    """Delete the field lines that make a text defective and hold nothing the labels need.

    The cheapest repair for a record defect is to take the line out: a header `Fødselsnummer: 18-395814`
    with a cut or invented number, `Adresse: [Adresse]`, `Saksnummer: ---`, `Adresse: 12345 Oslo`, or a
    `Dato:` line once prose has started (or anywhere, when `allow_date_header` is false). A line that
    holds a planted string is never deleted, so no label is lost; the caller's gates then run on what
    is left, and a defect that sits in running prose is still found and still rejects.

    Args:
        text: A document or section.
        protected: Every planted string the text must keep.
        allow_date_header: Whether a `Dato:` line before the first prose line is fine.

    Returns:
        `(text without the lines, [{line, reason}])`.
    """
    lines = text.split("\n")
    keep, removed, prose = [], [], False
    for line in lines:
        stripped = line.strip()
        reason = None
        if stripped and _FIELD_LINE_ANY.match(line) and not any(p and p in line for p in protected):
            for m in _ID_LABEL_RE.finditer(line):
                if len(re.sub(r"\D", "", m.group("value").rstrip(" .-/"))) != 11:
                    reason = "truncated_id_value"
            if reason is None and not gates.gate_placeholders(line)[0]:
                reason = "placeholder"
            if reason is None and any(rx.search(line) for _k, rx in _PLACEHOLDER_VALUE_RES):
                reason = "placeholder_value"
            if reason is None and _DATE_HEADER_RE.match(line) and (prose or not allow_date_header):
                reason = "stray_date_header"
        if reason:
            removed.append({"line": stripped[:80], "reason": reason})
            continue
        if stripped and not _FIELD_LINE_ANY.match(line) and len(stripped) >= 40:
            prose = True
        keep.append(line)
    if not removed:
        return text, []
    return re.sub(r"\n{3,}", "\n\n", "\n".join(keep)), removed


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
    defects += identifier_in_date_slot(text)
    defects += stray_date_headers(text)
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

    # 1b. B18: a BEHAVIORAL_PATTERN keeps the named or noun actor written before it
    for span, forms in extend_behavioral_actor(text, out.get("BEHAVIORAL_PATTERN", []), out.get("PERSON", [])).items():
        for form in forms:
            _add(out, "BEHAVIORAL_PATTERN", form)
            change("BEHAVIORAL_PATTERN", span, form, "behavioral_pattern_keeps_its_actor")

    # 1c. B12: a named employer written inside an EMPLOYMENT span (`sykepleier på Haukeland Universitetssjukehus`)
    # is ORGANIZATION as well, whatever shape its name has
    for org in nested_employer_orgs(out.get("EMPLOYMENT", []), out.get("ORGANIZATION", [])):
        _add(out, "ORGANIZATION", org)
        change("ORGANIZATION", None, org, "employer_inside_an_employment_span")

    # 2. a FAX_NUMBER needs a fax label
    for value in list(out.get("FAX_NUMBER", [])):
        verdict = fax_retype(text, value)
        if verdict == "mixed":
            problems.append({"code": "fax_label_on_some_occurrences", "match": value})
        elif verdict:
            _remove(out, "FAX_NUMBER", value)
            _add(out, verdict, value)
            change("FAX_NUMBER", value, value, "fax_needs_a_fax_label", verdict)

    # 2b. under a fax label a number is FAX_NUMBER, whatever type it was planned as
    for value in list(out.get("PHONE", [])):
        spots = occurrences(text, value)
        cues = [fax_cue_before(text, a) for a, _b in spots]
        if spots and all(cues):
            _remove(out, "PHONE", value)
            _add(out, "FAX_NUMBER", value)
            change("PHONE", value, value, "fax_label_wins_over_phone", "FAX_NUMBER")
        elif any(cues):
            problems.append({"code": "fax_label_on_some_occurrences", "match": value})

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

    # 4c. a planned street address is labelled wherever it is repeated without its postal code and place
    for address in list(out.get("ADDRESS", [])):
        m = re.match(r"(?P<street>[^,\n]*?[A-Za-zæøåÆØÅ]\s\d+[A-Za-z]?)\s*,\s*\d{4}\b", address)
        if not m:
            continue
        street = m.group("street")
        if street in out.get("ADDRESS", []):
            continue
        whole = occurrences(text, address)
        bare = [a for a, b in occurrences(text, street) if not any(lo <= a and b <= hi for lo, hi in whole)]
        if bare:
            _add(out, "ADDRESS", street)
            change("ADDRESS", None, street, "street_address_mention")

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

    # 5b. an animal is no subject of a person-type clause
    for etype in _PERSON_TYPE_CLAUSES:
        for span in list(out.get(etype, [])):
            if animal_subject_only(text, span):
                _remove(out, etype, span)
                change(etype, span, None, "animal_is_not_the_subject_of_a_person_clause")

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


def sweep_text(text: str, output: Output, protected: Sequence[Tuple[int, int]] = ()) -> List[dict]:
    """Findings of the sweeps that need only the text and its labels: ages, years, birth years, kin clauses."""
    covered = gates._covered_intervals(text, [s for spans in output.values() for s in spans])
    found = gates.sweep_ages(text, covered) + gates.sweep_birth_years(text, covered) + gates.sweep_years(text, covered)
    found = gates._without_overlaps(found, [])
    return found + gates._without_overlaps(sweep_mentions(text, output, protected), found)


# -- B41: the value under a case-number label ----------------------------------------------------------------------

_CASE_LABEL_VALUE_RE = re.compile(
    r"(?<![\wæøåÆØÅ])(?i:saksnummer|saknummer|saksnr\.?|saknr\.?|sak(?:s)?[ \t]+nr\.?)[ \t]*(?:[:=|][ \t*|]*\n?[ \t]*)"
    r"(?P<v>[^\s|,;()*]+)")


def sweep_case_numbers(text: str, covered: List[Tuple[int, int]], protected: Sequence[Tuple[int, int]] = ()) -> List[dict]:
    """The value after a `Saksnummer:` label is CASE_NUMBER, a placeholder or not (B41, field-label authority).

    An absence marker (`-`, `N/A`, `(blank)`, `ingen`) names no number and is left alone; so is a value with no digit.
    """
    findings, seen = [], set()
    for m in _CASE_LABEL_VALUE_RE.finditer(text):
        value = m.group("v").rstrip(".:")
        a, b = m.start("v"), m.start("v") + len(value)
        if (len(value) < 3 or not any(c.isdigit() for c in value) or value.lower() in seen
                or gates._is_covered(a, b, covered) or gates._overlaps(a, b, list(protected))):
            continue
        seen.add(value.lower())
        findings.append({"pattern": "case_number_under_its_label", "match": value, "start": a, "end": b,
                         "action": "label", "label_type": "CASE_NUMBER"})
    return findings


# -- auditor spans go through the clause-start normaliser, and the shapes it cannot repair are refused -----------------

_AUDITOR_FRAME_RE = re.compile(
    r"^(?:(?:det[ \t]+er[ \t]+)?(?:funne|funnet|påvist|konstatert|oppgitt|opplyst|opplyser|hevda|hevdet|nemnt|nevnt|meldt|"
    r"notert|registrert|anført|framhevd|fremhevet)[ \t]+)?(?:om[ \t]+)?at[ \t]+", re.IGNORECASE)
_EXPLETIVE_RE = re.compile(
    r"^det[ \t]+(?:ligg|ligger|foreligg|foreligger|finnes|finst|er|var)[ \t]+(?:(?:grunn|grunnlag)[ \t]+(?:til|for)[ \t]+)?",
    re.IGNORECASE)
_NAMED_SUBJECT_RE = re.compile(
    r"^(?:[A-ZÆØÅ][\wæøåÆØÅ'\-]+[ \t]+){1,3}(?=(?:har[ \t]+hatt|har|hadde|er|var|blir|ble|vart|blei)\b)")
# a finite verb that gives the span a subject of its own: `Beløpet på 40 000 kr er utestående ...`
_FINITE_RE = re.compile(r"\b(er|var|har|hadde|blir|ble|vart|blei|foreligger|foreligg|finnes)\b", re.IGNORECASE)
_FINITE_NOT_AFTER = {"som", "at", "og", "men", "å", "ikke", "ikkje", "kan", "skal", "vil", "må", "bør", "burde", "ville",
                     "kunne", "skulle", "måtte", "har", "hadde", "til"}
_SUBJECT_WORD = r"(?:det|han|hun|ho|hen|de|dei|den|vi|jeg|eg|[A-ZÆØÅ][\wæøåÆØÅ]+)"
_FINITE_WORD = r"(?:er|var|har|hadde|ble|blei|vart|foreligger|foreligg|finnes|kan|skal|vil|må)"
_SECOND_CLAUSE_RE = re.compile(
    rf"[,;][ \t]+(?:og|men|mens|medan|fordi|siden|sidan|slik[ \t]+at)[ \t]+{_SUBJECT_WORD}[ \t]+(?:\w+[ \t]+){{0,1}}{_FINITE_WORD}\b"
    r"|[,;][ \t]+(?:har|er|var|hadde|ble|blei|vart)\b"
    rf"|\b(?:og|men|mens|medan)[ \t]+(?:det|han|hun|ho|hen|de|dei|den|vi|jeg|eg)[ \t]+(?:\w+[ \t]+){{0,2}}{_FINITE_WORD}\b"
    r"|(?<!\bnr)(?<!\bDr)(?<!\bMr)(?<!\bMrs)(?<!\bkl)(?<!\bca)(?<!\bf)(?<!\bst)[.!?][ \t]+[A-ZÆØÅ]")
_SUBJECT_PRONOUNS = {"han", "hun", "ho", "hen", "de", "dei", "den", "det", "vi", "jeg", "eg"}
_FORM_ROLE_RE = re.compile(r"^(?:kontaktperson|kontaktpersonen|referanseperson|saksansvarleg|saksansvarlig)\b", re.IGNORECASE)


def _sentence_containing(text: str, span: str) -> Optional[str]:
    for a, _b in occurrences(text, span):
        for s0, e0 in gates.sentence_spans(text):
            if s0 <= a < e0:
                return text[s0:e0].strip()
    return None


def has_own_subject(span: str) -> bool:
    """Whether a span reads as a full clause: words, then a finite verb that is not a relative or auxiliary use."""
    words = span.split()
    for i, w in enumerate(words):
        if i == 0 or i > 6:
            continue
        if _FINITE_RE.fullmatch(w.strip(",;")) and words[i - 1].lower().strip(",;") not in _FINITE_NOT_AFTER:
            return True
    return False


def normalise_auditor_span(etype: str, span: str, sentence: Optional[str] = None) -> Tuple[str, Optional[str], Optional[str]]:
    """The clause-start normaliser for a span the recall auditor wrote, and the refusals it cannot repair.

    Planned spans are cut at the fact by `normalise_clause`. A span the model wrote on its own is cut the
    same way and then more: a reporting frame (`at`, `funne at`), an expletive subject (`det ligg grunn til`),
    a named subject with its linking verb (`Hanna Rørvik har`; a BEHAVIORAL_PATTERN keeps its actor, B18),
    and a leading determiner (B2). What is left is refused when it is a whole sentence, holds a second clause
    or a final period, or still starts with a determiner or `at`.

    Args:
        etype: The span's type.
        span: The span text as the model wrote it.
        sentence: The sentence it was taken from, when known (used to refuse a whole sentence).

    Returns:
        `(type, span, rule)` with the cut span and the rule that changed it (None when unchanged), or
        `(type, None, reason)` when the span is refused.
    """
    etype, out, rule = normalise_clause(etype, span.strip())
    if etype not in CLAUSE_TYPES:
        return etype, out, rule
    original = out
    for _ in range(4):
        before = out
        m = _AUDITOR_FRAME_RE.match(out)
        if m:
            out = out[m.end():]
        m = _EXPLETIVE_RE.match(out)
        if m and len(out[m.end():].split()) >= 2:
            out = out[m.end():]
        m = re.match(r"^(?:jeg|eg|vi|de|dei)[ \t]+har[ \t]+(?=\S+[ \t]+\S)", out, re.IGNORECASE)
        if m:
            out = out[m.end():]
        if etype != "BEHAVIORAL_PATTERN":
            m = _NAMED_SUBJECT_RE.match(out)
            if m:
                rest = _LINKING_RE.sub("", out[m.end():], count=1)
                if len(rest.split()) >= 2 and not _NEGATION_RE.match(rest):
                    out = rest
            out = strip_clause_lead(out)
        m = _DETERMINER_RE.match(out)
        if m and len(out[m.end():].split()) >= 2:
            out = out[m.end():]
        if out == before:
            break
    out = out.strip()
    if out != original:
        rule = "auditor_span_cut_at_the_fact"
    if not out:
        return etype, None, "empty"
    if _AUDITOR_FRAME_RE.match(out) or re.match(r"^at[ \t]", out, re.IGNORECASE):
        return etype, None, "starts_with_at"
    if _DETERMINER_RE.match(out):
        return etype, None, "starts_with_a_determiner"
    if out[-1] in ".!?":
        return etype, None, "final_period"
    second = _SECOND_CLAUSE_RE.search(out)
    if second and not (etype == "BEHAVIORAL_PATTERN" and len(out[:second.start()].split()) <= 3
                       and re.match(r"[,;][ \t]+(?:har|er|var|hadde|ble|blei|vart)\b", second.group(0))):
        return etype, None, "second_clause"
    if sentence is not None:
        whole = sentence.strip().rstrip(".!?")
        if out.rstrip(".!?") == whole and (len(out.split()) >= 10 or (out[:1].isupper() and has_own_subject(out))):
            return etype, None, "whole_sentence"
    first = out.split()[0].lower()
    if (has_own_subject(out) and etype != "BEHAVIORAL_PATTERN" and not _NAMED_SUBJECT_RE.match(out)
            and not re.match(r"^(?:uten|utan)[ \t]+at\b", out, re.IGNORECASE)
            and (out[:1].isupper() or first.endswith(("et", "en", "a", "ene", "ane")) or first in _SUBJECT_PRONOUNS)):
        # B1: a short noun subject goes with its linking verb (`hunden er underernært` -> `underernært`); a long one is refused
        m = re.match(r"^(?:\S+[ \t]+){1,2}?(?:er|var|har|hadde|blir|ble|vart|blei)[ \t]+(?=\S)", out)
        if m and len(out[m.end():].split()) >= 1 and not _NEGATION_RE.match(out[m.end():]):
            return etype, out[m.end():].strip(), "auditor_span_cut_at_the_fact"
        return etype, None, "own_subject_and_verb"
    if etype == "EMPLOYMENT" and _FORM_ROLE_RE.match(out):
        return etype, None, "form_label_role"
    return etype, out, rule


# -- gates on the finished labels ------------------------------------------------------------------------------------

_INSURANCE_CUE_RE = re.compile(r"forsikr|polise|skadenr|skadenummer|skademeld|forsikring|insurance|kasko|ansvarsforsikring",
                               re.IGNORECASE)
_CASE_CUE_NEAR_RE = re.compile(r"referanse|vedtak|saks?nr|saksnummer|saknummer|sak\b|klagenummer|vår ref|deres ref", re.IGNORECASE)


def _window(text: str, a: int, b: int, before: int = 70, after: int = 25) -> str:
    lo = max(text.rfind("\n", 0, a), a - before, 0)
    hi_nl = text.find("\n", b)
    hi = min(b + after, hi_nl if hi_nl >= 0 else len(text))
    return text[lo:hi]


def insurance_number_without_cue(text: str, output: Dict[str, List[str]]) -> List[dict]:
    """INSURANCE_NUMBER labels with an occurrence that no insurance word stands near (B20: the type needs a private insurer).

    `retype` is CASE_NUMBER when a case or decision word stands there instead, else None.
    """
    found = []
    for value in output.get("INSURANCE_NUMBER", []):
        for a, b in occurrences(text, value):
            window = _window(text, a, b)
            if _INSURANCE_CUE_RE.search(window):
                continue
            found.append({"code": "insurance_number_without_cue", "match": value,
                          "retype": "CASE_NUMBER" if _CASE_CUE_NEAR_RE.search(window) else None})
            break
    return found


def merged_person_names(text: str, output: Dict[str, List[str]]) -> List[dict]:
    """A PERSON label that is two names run together (`Hanna Halvorsrud Åse Vaage`).

    Four or more capitalised words that split into two parts each of two or more words, where both parts
    are PERSON labels or stand in the text on their own.
    """
    persons = set(output.get("PERSON", []))
    found = []
    for name in persons:
        tokens = name.split()
        if len(tokens) < 4:
            continue
        for k in range(2, len(tokens) - 1):
            left, right = " ".join(tokens[:k]), " ".join(tokens[k:])
            if len(right.split()) < 2:
                continue
            alone = [part for part in (left, right) if part in persons or any(
                not (a >= c and b <= d) for a, b in occurrences(text, part) for c, d in occurrences(text, name)[:1])]
            if len(alone) == 2:
                found.append({"code": "merged_person_names", "match": name, "parts": [left, right]})
                break
    return found


def label_in_deny_context(text: str, output: Dict[str, List[str]]) -> List[dict]:
    """A clause label with an occurrence inside `ikkje er hevdet at ...`, `ikke opplyst om at ...` (B15)."""
    found = []
    for etype in sorted(_RESTATEMENT_TYPES):
        for span in output.get(etype, []):
            for a, _b in occurrences(text, span):
                sentence = re.split(r"[.!?\n]", text[max(0, a - 90):a])[-1]
                if _ABSENCE_WRAPPER_RE.search(sentence):
                    found.append({"code": "label_in_deny_context", "type": etype, "match": span})
                    break
    return found


def label_gate_defects(text: str, output: Dict[str, List[str]]) -> List[dict]:
    """Gates on a finished document's labels: deny context (B15), INSURANCE_NUMBER cue, merged PERSON names."""
    return (label_in_deny_context(text, output) + insurance_number_without_cue(text, output)
            + merged_person_names(text, output))
