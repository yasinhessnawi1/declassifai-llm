"""Gates on how a generated document reads, as opposed to what it contains.

The values of a document can all be present and labelled and the text can still read like a template:
a run of "Han har visumnummer E45686668. Han har kontonummer 48059876956.", a cast parenthetical
("vitne til hendelsen; kvinne, 17 år") written at every mention of the person, the same facts said again
in other words in section after section, a student number where a birth date belongs. Each check here
works on the text alone, so it runs on a generated document, on a section, and on a gold document alike;
`tools/check_generator_gates.py` shows that none of them fires on the 400 `gold_v2` documents.

* `template_prose` -- G21: three or more consecutive sentences of the shape `<subject> har <noun phrase>
  <value>.`, or a paragraph in which most sentences are that shape.
* `repeated_cast_parentheticals` / `strip_repeated_cast_parentheticals` -- the parenthetical with role,
  gender or age that follows a person's name is kept at its first occurrence and recurs nowhere.
* `restated_sentences` -- G22: sentences in one paragraph or section that say again, nearly word for word
  or in the same content words, what a sentence of an earlier paragraph or section says.
* `birth_value_defects` -- G18: a value after `født` or `fødd` that is not a date or a year.
"""
import re
from typing import Dict, List, Optional, Sequence, Set, Tuple

# -- sentences ------------------------------------------------------------------------------------------

_SENT_SPLIT = re.compile(r'(?<=[.!?])\s+(?=[A-ZÆØÅ"«(])|\n+')


def sentences(text: str) -> List[str]:
    """Split a text into sentences and lines; empty pieces are dropped."""
    return [s.strip() for s in _SENT_SPLIT.split(text) if s and s.strip()]


def paragraphs(text: str) -> List[str]:
    """Blocks of text separated by a blank line."""
    return [p for p in re.split(r"\n\s*\n", text) if p.strip()]


# -- template prose (G21) ---------------------------------------------------------------------------------

_VALUE = r"(?:\S*\d\S*|\S+@\S+|https?://\S+)"
_SUBJECT = (r"(?:Han|Hun|Ho|Hen|Søkeren|Søkjaren|Hovedpersonen|Hovudpersonen|"
            r"[A-ZÆØÅ][\wæøåÆØÅ\-]+(?: [A-ZÆØÅ][\wæøåÆØÅ\-]+){0,2})")
_TEMPLATE_RE = re.compile(
    rf"^{_SUBJECT} har (?:(?:et|en|ei|ein|eit|sitt|sin) )?[a-zæøåA-ZÆØÅ\-]{{3,25}}(?: [a-zæøåA-ZÆØÅ\-]{{3,20}}){{0,2}} "
    rf"(?:{_VALUE}|[A-ZÆØÅ][\wæøåÆØÅ\-]*(?: [A-ZÆØÅ0-9][\wæøåÆØÅ\-,]*){{0,4}})\.?$")


def is_template_sentence(sentence: str) -> bool:
    """`<subject> har <noun phrase> <value>.`: a value announced by the noun that names it, and nothing else."""
    return bool(_TEMPLATE_RE.match(sentence.strip()))


def template_prose(text: str, run: int = 3) -> List[dict]:
    """Runs and paragraphs of template sentences.

    Args:
        text: A document or a section.
        run: How many consecutive template sentences make a run.

    Returns:
        One entry per run (`kind="run"`) and per paragraph in which at least two sentences are of the shape and
        they are more than half of the paragraph's sentences (`kind="section"`); empty when the text is clean.
    """
    hits: List[dict] = []
    for par in paragraphs(text):
        flags = [(s, is_template_sentence(s)) for s in sentences(par)]
        shaped = [s for s, f in flags if f]
        best = cur = 0
        for _s, f in flags:
            cur = cur + 1 if f else 0
            best = max(best, cur)
        if best >= run:
            hits.append({"code": "template_prose", "kind": "run", "sentences": shaped[:4], "length": best})
        elif len(shaped) >= 2 and len(shaped) / len(flags) > 0.5:
            hits.append({"code": "template_prose", "kind": "section", "sentences": shaped[:4],
                         "length": len(shaped)})
    return hits


# -- the cast parenthetical ---------------------------------------------------------------------------------

_PAREN_RE = re.compile(r"[ \t]*\(([^()\n]{3,90})\)")
_PAREN_CUE_RE = re.compile(r"\b(?:kvinne|mann|gutt|jente|\d{1,3} år|\d{1,3}-åring)\b", re.IGNORECASE)


def repeated_cast_parentheticals(text: str) -> List[dict]:
    """A parenthetical that gives gender or age and stands more than once in the text: the cast list's, copied."""
    seen: Dict[str, int] = {}
    for m in _PAREN_RE.finditer(text):
        if _PAREN_CUE_RE.search(m.group(1)):
            seen[m.group(0).strip()] = seen.get(m.group(0).strip(), 0) + 1
    return [{"code": "repeated_cast_parenthetical", "match": p, "count": n} for p, n in seen.items() if n > 1]


def strip_repeated_cast_parentheticals(text: str, earlier: str = "") -> Tuple[str, List[str]]:
    """Take out every cast parenthetical that already stood earlier in `earlier` or in this text.

    The first occurrence stays, in the document, with its labels. The parenthetical is removed together with the
    space before it, so the name closes up with the next word.

    Returns:
        `(text, removed parentheticals)`.
    """
    seen = {m.group(0).strip() for m in _PAREN_RE.finditer(earlier) if _PAREN_CUE_RE.search(m.group(1))}
    removed: List[str] = []

    def _sub(m: "re.Match") -> str:
        if not _PAREN_CUE_RE.search(m.group(1)):
            return m.group(0)
        key = m.group(0).strip()
        if key in seen:
            removed.append(key)
            return ""
        seen.add(key)
        return m.group(0)

    return _PAREN_RE.sub(_sub, text), removed


# -- restatement in other words (G22) -------------------------------------------------------------------------

_STOP = set("""og i å er var ble blir har hadde hatt det den de som for med til av på fra om at en et ei ein eit
ikke ikkje han hun ho hans hennes seg sin sitt sine skal kan vil må også etter før under over mellom ved samt men
eller da nå når hvor hva hvem dette denne disse dei sak saken saka vedtak vedtaket""".split())

CONTAIN_THRESHOLD = 0.85   # share of the shorter sentence's content words found in the other
MIN_CONTENT_WORDS = 4      # fewer content words than this say too little to be a restatement
MIN_SENTENCE_WORDS = 5
DOCUMENT_LIMIT = 3         # restating sentences in a document, against earlier paragraphs
SECTION_LIMIT = 2          # restating sentences in one section, against the sections before it


def content_words(sentence: str) -> Set[str]:
    """Lower-cased 7-letter stems of the words that carry the content: no stop words, no names, no short words."""
    toks = re.findall(r"[A-Za-zÆØÅæøå0-9@.\-]+", sentence)
    out: Set[str] = set()
    for k, tok in enumerate(toks):
        low = tok.lower().strip(".-")
        if len(low) < 4 or low in _STOP:
            continue
        if tok[0].isupper() and k > 0:
            continue
        out.add(low[:7])
    return out


def _is_prose(sentence: str) -> bool:
    return len(sentence.split()) >= MIN_SENTENCE_WORDS and sentence.strip()[-1:] in ".!?"


def restated_sentences(text: str, earlier: str = "") -> List[dict]:
    """Sentences that repeat what a sentence in an earlier paragraph (or in `earlier`) says.

    Headings, field lines and short lines are not sentences here (a prose sentence has at least five words and
    ends in a full stop), so a repeated heading or a repeated `Label: value` line is not counted. Two sentences
    restate each other when the shorter one's content words are at least `CONTAIN_THRESHOLD` found in the other
    and each has at least `MIN_CONTENT_WORDS` of them.

    Args:
        text: The document, or the section being checked.
        earlier: The text before `text` (the earlier sections); its sentences count as being in earlier
            paragraphs. Empty when `text` is the whole document.

    Returns:
        One entry per later sentence: `{"sentence", "restates"}`.
    """
    before: List[Tuple[int, str, Set[str]]] = []
    index = 0
    for par in paragraphs(earlier):
        for s in sentences(par):
            if _is_prose(s):
                before.append((index, s, content_words(s)))
        index += 1
    first_own = index
    hits: List[dict] = []
    for par in paragraphs(text):
        mine = []
        for s in sentences(par):
            if not _is_prose(s):
                continue
            cw = content_words(s)
            if len(cw) >= MIN_CONTENT_WORDS:
                for _i, other, ocw in before:
                    if len(ocw) >= MIN_CONTENT_WORDS and \
                            len(cw & ocw) / min(len(cw), len(ocw)) >= CONTAIN_THRESHOLD:
                        hits.append({"code": "restated_sentence", "sentence": s[:140], "restates": other[:140]})
                        break
            mine.append((index, s, cw))
        before.extend(mine)
        index += 1
    del first_own
    return hits


def cross_section_restatement(text: str, earlier: str = "", limit: Optional[int] = None) -> List[dict]:
    """The restating sentences when there are at least `limit` of them (default: the document limit), else none."""
    limit = DOCUMENT_LIMIT if limit is None else limit
    hits = restated_sentences(text, earlier)
    return hits if len(hits) >= limit else []


# -- a value after "født" ----------------------------------------------------------------------------------------

_MONTH = (r"(?:januar|februar|mars|april|mai|juni|juli|august|september|oktober|november|desember|"
          r"jan|feb|mar|apr|jun|jul|aug|sep|sept|okt|nov|des)")
_BIRTH_CUE_RE = re.compile(r"\b(?:[Ff]ødt|[Ff]ødd|[Ff]ødde|[Ff]ødselsdato:?|[Ff]ødselsdag:?)[ \t]+(?:den[ \t]+|i[ \t]+|på[ \t]+)?"
                           r"(?=\d)(?P<rest>[^\n]{0,40})")
_DATE_START_RE = re.compile(
    rf"(?:\d{{1,2}}\.[ \t]?\d{{1,2}}\.[ \t]?(?:\d{{4}}|\d{{2}})(?!\d)"
    rf"|\d{{1,2}}\.?[ \t]?{_MONTH}\.?(?:[ \t]+\d{{4}})?"
    rf"|{_MONTH}\.?[ \t]+\d{{4}}"
    r"|(?:1[5-9]|20)\d{2}(?![\d])(?:[-/]\d{1,2}(?:[-/]\d{1,2})?)?"
    r"|\d{2}[01]\d[0-9]{2}(?!\d)(?:[ \t]*(?:og|,)\b)?"
    r"|\d{1,2}\.\d{1,2}(?!\d))", re.IGNORECASE)


def birth_value_defects(text: str) -> List[dict]:
    """A value after `født` or `fødd` that is not a date or a year (`født 5426100`, `født 13090389143`)."""
    out = []
    for m in _BIRTH_CUE_RE.finditer(text):
        rest = m.group("rest")
        dm = _DATE_START_RE.match(rest)
        digits = re.match(r"\d+", rest)
        # a six-digit run is a date as ddmmyy only when day and month are possible
        if dm and digits and len(digits.group(0)) == 6:
            dd, mm = int(digits.group(0)[0:2]), int(digits.group(0)[2:4])
            if not (1 <= dd <= 31 and 1 <= mm <= 12):
                dm = None
        if not dm:
            out.append({"code": "birth_value_not_a_date", "match": (m.group(0) + "")[:60].strip()})
    return out


# -- a national number after "født" is rewritten, not rejected -------------------------------------------------------

_FNR_AFTER_BIRTH_RE = re.compile(r"(?P<pre>\b(?:[Ee]r|[Vv]ar)[ \t]+|,[ \t]*|\([ \t]*)(?P<word>født|fødd)[ \t]+(?P<fnr>\d{11})(?!\d)")


def rewrite_birth_cue(text: str, national_ids: Sequence[str] = ()) -> Tuple[str, List[dict]]:
    """Write `født 13090389143` as the national identity number it is.

    * `er født 13090389143` becomes `har fødselsnummer 13090389143` (`var` becomes `hadde`);
    * `, født 13090389143` and `(født 13090389143` become `, fødselsnummer 13090389143` and
      `(fødselsnummer 13090389143`;
    * the same for Nynorsk `fødd`.

    Only an eleven-digit run is rewritten, and when `national_ids` is given only one of them: the value is
    kept character for character, so a label on it stays where it was. A six-digit `ddmmyy`, a date and
    any other number after `født` are left alone (`birth_value_defects` rejects the numbers that are not
    dates).

    Returns:
        `(text, changes)` with one `{"from", "to"}` per rewrite.
    """
    changes: List[dict] = []
    wanted = set(national_ids)

    def _sub(m: "re.Match") -> str:
        fnr = m.group("fnr")
        if wanted and fnr not in wanted:
            return m.group(0)
        pre = m.group("pre")
        if pre.strip().lower() in ("er", "var"):
            new = ("har" if pre.strip().lower() == "er" else "hadde") + f" fødselsnummer {fnr}"
        else:
            new = f"{pre}fødselsnummer {fnr}"
        changes.append({"from": m.group(0), "to": new})
        return new

    return _FNR_AFTER_BIRTH_RE.sub(_sub, text), changes


# -- the same statement again: a labelled clause, a short sentence, "<Name> har handsama saka" (G22) --------------------

CLAUSE_PARAGRAPH_LIMIT = 2   # a labelled clause may stand in at most one paragraph of a document of three or more
CLAUSE_SENTENCE_LIMIT = 4    # ... and in at most three sentences (gold_v2: at most 3)
SENTENCE_REPEAT_LIMIT = 2    # a short sentence (4-12 words, word for word) may not stand twice
BOILERPLATE_LIMIT = 2        # "<Name> har handsama saka" may stand once
_HANDLED_RE = re.compile(
    r"\b(?:har|hadde)\s+(?:handsama|handsamet|behandla|behandlet|vurdert|vurdera|undersøkt|gjennomgått)\s+"
    r"(?:saka|saken|søknaden|søknad|sakene)\b", re.IGNORECASE)


def _sentence_key(sentence: str) -> str:
    """The sentence in lower case with one space between words and no final stop."""
    return re.sub(r"\s+", " ", sentence).strip(" .!?").lower()


def repeated_statements(text: str, earlier: str = "", clauses: Sequence[str] = ()) -> List[dict]:
    """The same statement made again: a labelled clause, a short sentence, a case-handling boilerplate.

    * `repeated_clause`: a clause string in `clauses` (a labelled tier B/C span: the planted clauses of the
      record, or the labelled clause spans of a gold document) that stands in two paragraphs of a document of
      three or more paragraphs (against `earlier` too), or in `CLAUSE_SENTENCE_LIMIT` sentences. A fact is said
      once; the other sections get new content.
    * `repeated_sentence`: a sentence of 4 to 12 words that stands twice, word for word.
    * `repeated_boilerplate`: `<Name> har handsama/behandlet saka` `BOILERPLATE_LIMIT` times.

    Headings and field lines (which end in no full stop, or hold a colon label) are not sentences here.

    Args:
        text: The document, or the section being checked.
        earlier: The text before `text` (the earlier sections); empty when `text` is the whole document.
        clauses: The labelled clause strings to count.

    Returns:
        One entry per finding with a `code` and a `match`.
    """
    full = (earlier + "\n\n" + text) if earlier.strip() else text
    pars = paragraphs(full)
    own = paragraphs(text)
    hits: List[dict] = []
    sents = [s for s in sentences(full) if _is_prose(s)]
    for clause in dict.fromkeys(c for c in clauses if c and len(c.split()) >= 2):
        in_pars = [i for i, p in enumerate(pars) if clause in p]
        in_sents = sum(1 for s in sentences(full) if clause in s)
        where = ""
        if len(pars) >= 3 and len(in_pars) >= CLAUSE_PARAGRAPH_LIMIT:
            where = "paragraphs"
        elif in_sents >= CLAUSE_SENTENCE_LIMIT:
            where = "sentences"
        if where and (not earlier.strip() or any(clause in p for p in own)):
            hits.append({"code": "repeated_clause", "match": clause[:140], "in": where,
                         "count": len(in_pars) if where == "paragraphs" else in_sents})
    counts: Dict[str, int] = {}
    for s in sents:
        if 4 <= len(s.split()) <= 12:
            sk = _sentence_key(s)
            counts[sk] = counts.get(sk, 0) + 1
    own_sents = {_sentence_key(s) for p in own for s in sentences(p) if _is_prose(s)}
    for sk, n in counts.items():
        if n >= SENTENCE_REPEAT_LIMIT and (not earlier.strip() or sk in own_sents):
            hits.append({"code": "repeated_sentence", "match": sk[:140], "count": n})
    handled = _HANDLED_RE.findall(full)
    if len(handled) >= BOILERPLATE_LIMIT and (not earlier.strip() or _HANDLED_RE.search(text)):
        hits.append({"code": "repeated_boilerplate", "match": handled[0], "count": len(handled)})
    return hits


# -- the cast: no two people who read as one --------------------------------------------------------------------------

def _fold(name: str) -> str:
    return name.casefold().replace("aa", "å")


def surname_stem(surname: str) -> str:
    """The first four letters of a surname, `aa` written as `å`: Hansen, Hanssen and Hans share `hans`."""
    return _fold(surname.split()[-1] if surname.strip() else "")[:4]


def cast_name_clashes(full_names: Sequence[str]) -> List[dict]:
    """Pairs of people who share a first name or a surname stem (Hanna Aaberg and Hanna Aas; Hansen and Hanssen).

    A reader (and a labeller) takes two such people for one: the later mention is read as the earlier person.
    """
    out = []
    parsed = [(n, n.split()) for n in full_names if n and len(n.split()) >= 2]
    for i, (a, pa) in enumerate(parsed):
        for b, pb in parsed[i + 1:]:
            if a == b:
                out.append({"code": "cast_same_name", "names": [a, b]})
            elif _fold(pa[0]) == _fold(pb[0]):
                out.append({"code": "cast_same_first_name", "names": [a, b]})
            elif surname_stem(a) == surname_stem(b) and len(surname_stem(a)) >= 3:
                out.append({"code": "cast_same_surname_stem", "names": [a, b]})
    return out


# -- the subject is not a party noun ------------------------------------------------------------------------------------

PARTY_NOUN_RE = re.compile(
    r"\b(?:motpart(?:en)?|motparten|saksøker(?:en)?|saksøkte|tiltalte|siktede|fornærmede|innklaga|innklagede|"
    r"ankende|ankemotpart(?:en)?)\b", re.IGNORECASE)
OPPOSING_PARTY_GENRES = {
    "police_report", "prosecution_decision", "restraining_order", "court_judgment", "digital_forensics_report",
    "tenancy_dispute", "hr_grievance", "dismissal_letter", "whistleblowing_report", "inkasso_notice",
}


def party_noun_misuse(text: str, genre: str, allowed: Sequence[str] = ()) -> List[dict]:
    """A party noun (`Motparten`, `Saksøkte`, `Siktede` ...) in a genre that has no opposing party.

    A case file about one person's application, care plan or inspection has no counterparty; the model reaches
    for `Motparten` when it needs a word for the subject. `allowed` holds words the plan itself planted.
    """
    if genre in OPPOSING_PARTY_GENRES:
        return []
    ok = {a.casefold() for a in allowed}
    return [{"code": "party_noun", "match": m.group(0), "start": m.start()}
            for m in PARTY_NOUN_RE.finditer(text) if m.group(0).casefold() not in ok]
