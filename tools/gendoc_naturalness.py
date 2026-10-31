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
