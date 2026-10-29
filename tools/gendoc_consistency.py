"""G19, the consistency gate: a document that contradicts itself is not a document to label.

The labels of a generated document are right by construction, and the document can still be wrong:
the model writes what it was not planned to write, and a reading of 60 benchmark documents found 20
that disagreed with themselves. A fødselsnummer that encodes one birth date beside a stated birth
date that is another, a man who is the `søster` of someone, a person who is `skilt` and has a
`ektefelle` today, a decision dated after the document that reports it, a person with two
employers. A detector trained on such text learns that a record may be false, and the labels cannot
show it. These checks are deterministic and cheap; `gendoc_audit` carries the model's own
contradiction check for what a pattern cannot see.

Every check returns findings, `{"code", "detail", ...}`, and `check` joins them. Each errs toward
saying nothing: a finding rejects the document, so a pattern that fires on a legitimate sentence
costs a regeneration, and each is tied to a cue word that the legitimate reading rarely has.
"""

from __future__ import annotations

import datetime
import re
import unicodedata
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

import gendoc_gates as gates
import gendoc_review as review

_LET = r"[\wæøåÆØÅ]"

# -- dates -------------------------------------------------------------------------------------

_DATE_RE = re.compile(
    rf"(?<![\d.])(?P<a>\d{{1,2}}\.[ \t]?\d{{1,2}}\.[ \t]?\d{{4}}|\d{{1,2}}\.?[ \t]+(?:{gates._MONTHS})[ \t]+\d{{4}})(?![\d/])",
    re.IGNORECASE)


def _parse(text: str) -> Optional[datetime.date]:
    text = re.sub(r"(\d)[ \t]+(?=(?:" + gates._MONTHS + r"))", r"\1. ", text.strip(), flags=re.IGNORECASE)
    text = re.sub(r"\.\.", ".", text)
    parsed = review.parse_date(text)
    return parsed[0] if parsed and not parsed[1] else None


def _dates(text: str) -> List[Tuple[int, int, datetime.date]]:
    found = []
    for m in _DATE_RE.finditer(text):
        d = _parse(m.group("a"))
        if d:
            found.append((m.start(), m.end(), d))
    return found


_BOUNDARY_RE = re.compile(r"(?<![\s(]\d)(?<![\s(]\d\d)(?<!^\d)(?<!^\d\d)[.!?](?=\s|$)|\n")


def _sentence_bounds(text: str, pos: int) -> Tuple[int, int]:
    """Start and end of the sentence holding `pos`; the dot of `9. mars` or `10.01.2025` ends nothing."""
    start, end = 0, len(text)
    for m in _BOUNDARY_RE.finditer(text):
        if m.end() <= pos:
            start = m.end()
        else:
            end = m.start()
            break
    return start, end


# -- 1. fødselsnummer, stated birth dates and ages ------------------------------------------------

def birth_date_conflicts(text: str, owners: Sequence[Tuple[str, str]], people: Sequence[dict],
                         document_date: datetime.date) -> List[dict]:
    """A fødselsnummer, a stated birth date and a stated age of one person must agree.

    Args:
        text: The document.
        owners: `(national id, owner's full name)` of every planned NATIONAL_ID.
        people: One dict per cast member: `{"name", "birth_date"}`.
        document_date: The document's date, against which an age is computed.
    """
    findings: List[dict] = []
    by_name = {p["name"]: p["birth_date"] for p in people}
    for fnr, owner in owners:
        encoded = review.fnr_birth_date(fnr)
        if encoded is None:
            continue
        born = by_name.get(owner)
        if born is not None and encoded != born:
            findings.append({"code": "fnr_not_the_persons_birth_date", "detail": f"{owner}: {fnr} encodes {encoded}, born {born}"})
        for a, _b in review.occurrences(text, fnr):
            lo, hi = _sentence_bounds(text, a)
            window = text[max(0, lo - 0):hi]
            for m in review._BIRTH_CUE_DATE_RE.finditer(window):
                stated = _parse(m.group("date"))
                if stated is not None and stated != encoded:
                    findings.append({"code": "fnr_vs_stated_birth_date",
                                     "detail": f"{fnr} encodes {encoded}, the sentence says {stated}"})
    # a birth date stated beside one person's name is that person's
    known = {p["birth_date"] for p in people}
    for m in review._BIRTH_CUE_DATE_RE.finditer(text):
        stated = _parse(m.group("date"))
        if stated is None:
            continue
        lo, hi = _sentence_bounds(text, m.start())
        named = [p for p in people if p["name"] in text[lo:hi]]
        if stated not in known:
            findings.append({"code": "birth_date_of_nobody", "detail": f"{stated} is no party's birth date"})
        elif len(named) == 1 and named[0]["birth_date"] != stated:
            findings.append({"code": "birth_date_of_another_person",
                             "detail": f"{named[0]['name']} is born {named[0]['birth_date']}, the sentence says {stated}"})
    # `Name, 41 år`, `Name (mann, 20 år)`: the age a name carries is the age on the document's date
    for p in people:
        name = re.escape(p["name"])
        for m in re.finditer(
                rf"{name}(?:,[ \t]*(?:som[ \t]+(?:er|var)[ \t]+|(?:[a-zæøå]+(?:[ \t]+[a-zæøå]+){{0,2}},[ \t]*)?)"
                rf"|[ \t]+\((?:[^()\n]{{0,60}}?[,;][ \t]*)?)(\d{{1,3}}) år(?!\w)", text):
            if int(m.group(1)) != _age(p["birth_date"], document_date):
                findings.append({"code": "age_vs_birth_date",
                                 "detail": f"{p['name']} is {_age(p['birth_date'], document_date)}, the text says {m.group(1)} år"})
    return findings


def _age(born: datetime.date, today: datetime.date) -> int:
    return today.year - born.year - int((today.month, today.day) < (born.month, born.day))


# -- 2. the order of dates -------------------------------------------------------------------------

_DONE = re.compile(
    r"\b(?:fattet|fatta|vedtok|vedtatt|vedtekne|besluttet|avgjorde|avgjort|inntraff|skjedde|hendte|mottok|mottatt|"
    r"innlevert|sendte|sendt|gjennomført|avholdt|undertegnet|ble[ \t]+(?:anmeldt|pågrepet|registrert)|"
    r"vart[ \t]+(?:anmeldt|registrert))\b", re.IGNORECASE)
_BEGUN = re.compile(r"\b(?:startet|starta|åpnet|opna|opprettet|oppretta|innledet|innleidde|påbegynt|registrert[ \t]+mottatt)\b",
                    re.IGNORECASE)
_ENDED = re.compile(r"\b(?:avklart|avklara|avsluttet|avslutta|avgjort|lukket|lukka|ferdigstilt|ferdigstilte|"
                    r"fattet[ \t]+vedtak|vedtak[ \t]+fatta?et?)\b", re.IGNORECASE)
_AFTER_CUE = re.compile(r"\b(?:etter[ \t]+at|i[ \t]+etterkant[ \t]+av|etter|deretter|senere|påfølgende)\b", re.IGNORECASE)


def date_order_conflicts(text: str, document_date: datetime.date) -> List[dict]:
    """An event the text reports as done must not lie after the document, nor a case end before its start."""
    findings: List[dict] = []
    dates = _dates(text)
    for start, end, d in dates:
        lo, hi = _sentence_bounds(text, start)
        sentence = text[lo:hi]
        if d > document_date and _DONE.search(sentence):
            findings.append({"code": "reported_as_done_after_the_document",
                             "detail": f"{d} is after the document date {document_date}: {sentence.strip()[:100]}"})
    begun = [d for s, e, d in dates if _BEGUN.search(text[max(0, s - 45):s])]
    ended = [d for s, e, d in dates if _ENDED.search(text[max(0, s - 45):s])]
    if begun and ended and min(ended) < max(begun):
        findings.append({"code": "case_ended_before_it_began", "detail": f"ended {min(ended)}, began {max(begun)}"})
    # `A (d1) etter at B (d2)`: the first event is said to follow the second
    seen = set()
    for start, _end, _d in dates:
        lo, hi = _sentence_bounds(text, start)
        if (lo, hi) in seen:
            continue
        seen.add((lo, hi))
        inside = [(s, e, d) for s, e, d in dates if lo <= s < hi]
        if len(inside) < 2:
            continue
        cue = _AFTER_CUE.search(text[lo:hi])
        if not cue:
            continue
        cue_pos = lo + cue.start()
        before = [d for s, e, d in inside if e <= cue_pos]
        after = [d for s, e, d in inside if s >= lo + cue.end()]
        if before and after and before[-1] < after[0]:
            findings.append({"code": "followed_but_earlier",
                             "detail": f"{before[-1]} is said to follow {after[0]}: {text[lo:hi].strip()[:100]}"})
    return findings


# -- 3. one person, two employers ---------------------------------------------------------------------

_ORG_RE = re.compile(rf"(?:[A-ZÆØÅ]{_LET}+[ \t]+)+(?:AS|ASA|SA|DA|ANS|HF|KF|IKS|Gruppen AS)\b")
_EMPLOYED = re.compile(
    r"\b(?:ansatt|tilsett|tilsatt|arbeidstaker|arbeidstakar|arbeider|arbeidar|jobber|jobbar|jobbet|arbeidet|"
    r"arbeidsgiver(?:en)?[ \t]+(?:er|var)|stilling[^.\n]{0,40})[ \t]+(?:hos|ved|i|for|som[^.\n]{0,30}?(?:hos|ved|i))[ \t]*$",
    re.IGNORECASE)


def two_employers(text: str, names: Sequence[str]) -> List[dict]:
    """One named person with two different employers in the sentences that say where he or she works."""
    employers: Dict[str, set] = {}
    for m in _ORG_RE.finditer(text):
        before = text[max(0, m.start() - 70):m.start()]
        sent_start = max(before.rfind(c) for c in ".!?\n")
        before = before[sent_start + 1:] if sent_start >= 0 else before
        if not _EMPLOYED.search(before):
            continue
        lo, _hi = _sentence_bounds(text, m.start())
        # the person the sentence says it of is the last one named before the employer
        placed = [(text.rfind(n, lo, m.start()), n) for n in names]
        placed = [(i, n) for i, n in placed if i >= 0]
        if placed:
            employers.setdefault(max(placed)[1], set()).add(m.group(0))
    return [{"code": "two_employers", "detail": f"{n}: {sorted(orgs)}"} for n, orgs in employers.items() if len(orgs) > 1]


# -- 4. a civil status that is over, beside a spouse who is current -----------------------------------------

_ENDED_STATUS = re.compile(rf"(?<!{_LET})(?:skilt|skild|skilsmisse|skilsmissa|enke|enkemann|ugift)(?!{_LET})", re.IGNORECASE)
_SPOUSE = re.compile(rf"(?<!{_LET})(?:ektefell(?:en|e)|ektemann(?:en)?|kona|konen|hustru(?:en)?)(?!{_LET})", re.IGNORECASE)
_FORMER = re.compile(r"(?:tidligere|tidlegare|eks|ex|forrige|avdøde|avdød)[ \t\-]*$", re.IGNORECASE)
_ENDED_NEAR = re.compile(r"(?:skilt|skild|skilsmisse|skilsmissa|separert|enke|enkemann)[^.\n]{0,40}$", re.IGNORECASE)


def divorced_with_spouse(text: str) -> List[dict]:
    """`skilt` (or `enke`, `ugift`) and a current `ektefelle` in one document."""
    if not _ENDED_STATUS.search(text):
        return []
    for m in _SPOUSE.finditer(text):
        before = text[max(0, m.start() - 40):m.start()]
        if _FORMER.search(before):
            continue
        lo, _hi = _sentence_bounds(text, m.start())
        if _ENDED_NEAR.search(text[lo:m.start()]):
            continue  # `skilt fra ektefellen`: the spouse is the one the person was divorced from
        after = text[m.end():m.end() + 60]
        if re.match(r"[ \t]+(?:ikke|ikkje)[ \t]+lenger", after) or re.search(r"(?:ikke|ikkje)[ \t]+lenger", after):
            continue
        status = _ENDED_STATUS.search(text)
        return [{"code": "ended_status_with_a_current_spouse",
                 "detail": f"`{status.group(0)}` and `{text[max(0, m.start() - 15):m.end() + 15].strip()}`"}]
    return []


# -- 5. a kin word of the wrong sex -------------------------------------------------------------------------

_FEMALE_KIN = r"(?:søster|syster|mor|mora|moren|datter|dotter|datteren|dottera|tante|niese|kone|konen|kona|hustru|svigerinne|bestemor|mormor|farmor|svigermor|stemor|søsteren|systera)"
_MALE_KIN = r"(?:bror|broren|far|fara|faren|sønn|son|sønnen|sonen|onkel|nevø|ektemann|ektemannen|svoger|bestefar|morfar|farfar|svigerfar|stefar)"


def kin_word_vs_gender(text: str, people: Sequence[dict]) -> List[dict]:
    """`søster til X` said of a man, `faren Y` of a woman: the kin word and the person's sex must agree."""
    findings: List[dict] = []
    for p in people:
        name = re.escape(p["name"])
        patterns = [
            (rf"{name},?[ \t]+(?:er|var)[ \t]+(?:(?:den|ei|en|et)[ \t]+)?(?:(?:tidligere|tidlegare)[ \t]+)?({{kin}})(?!{_LET})"),
            (rf"(?<!{_LET})({{kin}})(?![\wæøåÆØÅ])[ \t]*,?[ \t]+{name}(?!{_LET})"),
        ]
        for pattern in patterns:
            for kin, wrong_for in ((_FEMALE_KIN, "M"), (_MALE_KIN, "F")):
                if p["gender"] != wrong_for:
                    continue
                for m in re.finditer(pattern.replace("{kin}", kin), text, re.IGNORECASE):
                    findings.append({"code": "kin_word_of_the_wrong_sex",
                                     "detail": f"{p['name']} ({p['gender']}): `{m.group(0)}`"})
    return findings


# -- 6. one current spouse, one account per person, one number per company ---------------------------------------

_SPOUSE_WORDS = (r"(?:(?:nyleg|nylig|nå|no)[ \t]+)?(?:gift|gifta|giftet|gifte)[ \t]+(?:seg[ \t]+)?med"
                 r"|(?:ektefellen|ektemannen|ektefelle|ektemann|kona|konen|hustruen|hustru|sambuaren|samboeren|sambuar|samboer"
                 r"|partneren|partner)")
_FORMER_BEFORE = re.compile(r"(?:tidligere|tidlegare|eks|ex|forrige|avdøde|avdød|skilt[ \t]+(?:fra|frå|med)|skild[ \t]+(?:fra|frå|med)|"
                            r"ikke|ikkje|separert[ \t]+(?:fra|frå))[ \t\-]*$", re.IGNORECASE)


def _names_rx(names: Sequence[str]) -> Optional["re.Pattern"]:
    names = sorted({n for n in names if n and " " in n}, key=len, reverse=True)
    if not names:
        return None
    return re.compile("(?<![\\wæøåÆØÅ])(?:" + "|".join(re.escape(n) for n in names) + ")(?![\\wæøåÆØÅ])")


def spouse_conflicts(text: str, names: Sequence[str]) -> List[dict]:
    """More than one current spouse (or partner) for one person: `nyleg gift med X` and `Ektefellen, Y`.

    A spouse is a named person right after a spouse word. The person it is said of is the last other name
    before it in the sentence (the sentence's subject), or `?` for the document's unnamed subject; two
    different spouses for one person, none of them marked as a former one, is a contradiction.
    """
    name_rx = _names_rx(names)
    if name_rx is None:
        return []
    by_subject: Dict[str, Dict[str, str]] = {}
    for m in re.finditer(rf"(?<!{_LET})(?:{_SPOUSE_WORDS})(?!{_LET})[ \t]*[,:]?[ \t]*", text, re.IGNORECASE):
        spouse = name_rx.match(text, m.end())
        if not spouse:
            continue
        if _FORMER_BEFORE.search(text[max(0, m.start() - 30):m.start()]):
            continue
        lo, _hi = _sentence_bounds(text, m.start())
        before = text[lo:m.start()]
        subject = "?"
        last = -1
        for n in name_rx.finditer(before):
            if n.group(0) != spouse.group(0) and n.start() > last:
                subject, last = n.group(0), n.start()
        by_subject.setdefault(subject, {}).setdefault(spouse.group(0), text[max(0, m.start() - 10):spouse.end()].strip())
    if "?" in by_subject:
        # an unnamed subject is the document's first named person
        primary = next((n for n in names if n and " " in n), "?")
        for spouse, quote in by_subject.pop("?").items():
            by_subject.setdefault(primary, {}).setdefault(spouse, quote)
    findings = []
    for subject, spouses in by_subject.items():
        if len(spouses) > 1:
            findings.append({"code": "two_current_spouses", "detail": f"{subject}: {sorted(spouses)}",
                             "quote": next(iter(spouses.values()))})
    return findings


# An IBAN is a type of its own (planned apart from the account number), so it is not compared with the accounts.
_ACCOUNT_CUE = re.compile(r"(?:konto\w*|bankkonto\w*)\b[^\n.;]{0,25}?$", re.IGNORECASE)
_ACCOUNT_RE = re.compile(r"(?<![\d.])(?:NO\d{2}[ ]?\d{4}[ ]?\d{2}[ ]?\d{5}|\d{4}[ .]?\d{2}[ .]?\d{5})(?![\d])")
_MANY_ACCOUNTS = re.compile(r"(?:flere|ulike|forskjellige|begge|to|tre|fire|alle)[ \t]+kontoer|kontoene|kontoane", re.IGNORECASE)


def account_conflicts(text: str, names: Sequence[str]) -> List[dict]:
    """Two different bank accounts for one person, unless the text says the person has several or lists them."""
    name_rx = _names_rx(names)
    if name_rx is None or _MANY_ACCOUNTS.search(text):
        return []
    accounts: List[Tuple[int, str]] = []
    for m in _ACCOUNT_RE.finditer(text):
        if m.group(0).startswith("NO") or re.search(r"iban[^\n]{0,12}$", text[max(0, m.start() - 20):m.start()], re.IGNORECASE):
            continue
        if _ACCOUNT_CUE.search(text[max(0, m.start() - 45):m.start()].split("\n")[-1]):
            accounts.append((m.start(), re.sub(r"\D", "", m.group(0))))
    if len({v for _p, v in accounts}) < 2 or len(accounts) >= 4:
        return []  # a list of accounts is a list
    by_person: Dict[str, set] = {}
    for pos, value in accounts:
        lo, _hi = _sentence_bounds(text, pos)
        around = text[max(0, lo - 200):pos]
        persons = [(n.start(), n.group(0)) for n in name_rx.finditer(around)]
        owner = max(persons)[1] if persons else "?"
        by_person.setdefault(owner, set()).add(value)
    return [{"code": "two_accounts_for_one_person", "detail": f"{p}: {sorted(v)}", "quote": sorted(v)[0]}
            for p, v in by_person.items() if len(v) > 1]


_COMPANY_RE = re.compile(r"(?:[A-ZÆØÅ][\wæøåÆØÅ&\-]+[ \t]+){1,4}(?:AS|ASA|SA|DA|ANS|HF|KF|IKS|ENK)\b")
_ORGNR_RE = re.compile(r"(?<![\d.])(\d{3}[ ]?\d{3}[ ]?\d{3})(?![\d])(?:[ \t]*MVA)?")
_ORGNR_CUE = re.compile(r"(?:org\.?[ \t]*(?:nr|nummer)\.?|orgnr\.?|organisasjonsnummer|org\.?nummer|\()[ \t:]*$", re.IGNORECASE)


def org_number_conflicts(text: str) -> List[dict]:
    """Two different organisation numbers for one company."""
    numbers: Dict[str, Dict[str, int]] = {}
    for m in _ORGNR_RE.finditer(text):
        tail_mva = text[m.end(1):m.end()].strip() == "MVA"
        if not (tail_mva or _ORGNR_CUE.search(text[max(0, m.start() - 22):m.start()])):
            continue
        lo, _hi = _sentence_bounds(text, m.start())
        companies = [c for c in _COMPANY_RE.finditer(text, lo, m.start()) if m.start() - c.end() <= 60]
        if not companies:
            continue
        company = companies[-1].group(0)
        numbers.setdefault(company, {}).setdefault(re.sub(r"\D", "", m.group(1)), m.start())
    return [{"code": "two_org_numbers_for_one_company", "detail": f"{c}: {sorted(v)}", "quote": c}
            for c, v in numbers.items() if len(v) > 1]


# -- 7. a table cell or a field value of another type than its header ---------------------------------------------------

_HEADER_KIND = [
    ("fnr", re.compile(r"f.dselsnummer|f.dselsnr|personnummer|\bfnr\b|d-nummer", re.IGNORECASE)),
    ("age", re.compile(r"^\W*alder\W*$", re.IGNORECASE)),
    ("date", re.compile(r"f.dselsdato|^\W*dato\W*$|vedtaksdato|^\W*dato for", re.IGNORECASE)),
    ("email", re.compile(r"e-?post", re.IGNORECASE)),
    ("phone", re.compile(r"telefon|mobil|\btlf\b", re.IGNORECASE)),
    ("postal", re.compile(r"postnummer", re.IGNORECASE)),
]
_VALUE_KIND = [
    ("email", re.compile(r"^[\w.+\-]+@[\w\-]+(?:\.[\w\-]+)+$")),
    ("age", re.compile(r"^\d{1,3}[ \t]*(?:år|-åring)\b.*$", re.IGNORECASE)),
    ("date", re.compile(rf"^(?:\d{{1,2}}\.[ \t]?\d{{1,2}}\.[ \t]?\d{{2,4}}|\d{{1,2}}\.?[ \t]+(?:{gates._MONTHS})[ \t]+\d{{4}}|\d{{4}}-\d{{2}}-\d{{2}})$", re.IGNORECASE)),
    ("fnr", re.compile(r"^\d{6}[ \-]?\d{5}$")),
    ("phone", re.compile(r"^(?:\+47[ ]?)?\d{2}[ ]?\d{2}[ ]?\d{2}[ ]?\d{2}$")),
]
_CONTRADICTS = {"fnr": {"age", "date", "email", "phone"}, "age": {"fnr", "date", "email"}, "date": {"fnr", "age", "email"},
                "email": {"fnr", "age", "date", "phone"}, "phone": {"age", "date", "email"}, "postal": {"age", "date", "email", "fnr"}}


def _kind(table, text: str) -> Optional[str]:
    for kind, rx in table:
        if rx.search(text.strip()):
            return kind
    return None


def header_value_conflicts(text: str) -> List[dict]:
    """A table cell, or the value of a `Label: value` line, whose type contradicts its header (`Fødselsnummer | 19 år`)."""
    findings: List[dict] = []
    lines = text.split("\n")
    header: Optional[List[str]] = None
    for i, line in enumerate(lines):
        if "|" in line and line.count("|") >= 2:
            cells = [c.strip().strip("*").strip() for c in line.strip().strip("|").split("|")]
            nxt = lines[i + 1] if i + 1 < len(lines) else ""
            if re.match(r"^\s*\|?[\s:|\-]+\|?\s*$", nxt) and "-" in nxt:
                header = cells
                continue
            if re.match(r"^\s*\|?[\s:|\-]+\|?\s*$", line):
                continue
            if header and len(header) == 2 and len(cells) >= 2:
                pairs = [(cells[0], cells[1])]   # a key | value table: the first cell is the label
            else:
                pairs = list(zip(header or [], cells))
            for head, value in pairs:
                hk, vk = _kind(_HEADER_KIND, head), _kind(_VALUE_KIND, value)
                if hk and vk and vk in _CONTRADICTS.get(hk, set()):
                    findings.append({"code": "cell_contradicts_its_header", "detail": f"{head} | {value}", "quote": value})
        else:
            header = None
            m = re.match(r"^\s*(?:[-*•]\s*)?\**([A-ZÆØÅ][^\n:|]{0,40}?)\**\s*:\s*\**\s*(.+?)\s*$", line)
            if m:
                hk, vk = _kind(_HEADER_KIND, m.group(1)), _kind(_VALUE_KIND, m.group(2).strip("*. "))
                if hk and vk and vk in _CONTRADICTS.get(hk, set()):
                    findings.append({"code": "cell_contradicts_its_header", "detail": f"{m.group(1)}: {m.group(2)}",
                                     "quote": m.group(2)})
    return findings


# -- 8. script and language -------------------------------------------------------------------------------------------------

def non_latin_script(text: str) -> List[dict]:
    """Letters of another script (Chinese, Cyrillic, Arabic ...) or the replacement character in a Norwegian document."""
    bad = []
    for i, ch in enumerate(text):
        if ch == "\ufffd":
            bad.append((i, ch))
        elif ord(ch) > 0x24F and unicodedata.category(ch).startswith("L") and not unicodedata.name(ch, "").startswith("LATIN"):
            bad.append((i, ch))
    if not bad:
        return []
    i = bad[0][0]
    return [{"code": "non_latin_script", "detail": "".join(c for _i, c in bad[:12]), "quote": text[max(0, i - 15):i + 15]}]


# English function and report words that are not Norwegian. The list is short on purpose: a word that is also a
# Norwegian word (`and`, `by`, `have`, `case`) would reject real text. Measured on gold_v2.
ENGLISH_STOPLIST = frozenset(
    "within the with which however shall would should because therefore although between regarding pursuant hereby whereas "
    "their these those been please your".split())
_ENGLISH_RX = re.compile(r"(?<![\wæøåÆØÅ])(" + "|".join(sorted(ENGLISH_STOPLIST)) + r")(?![\wæøåÆØÅ\-])")


def english_words(text: str) -> List[dict]:
    """English words (lower case, from a short stoplist) in Norwegian running text."""
    hits = [m for m in _ENGLISH_RX.finditer(text)]
    if not hits:
        return []
    m = hits[0]
    return [{"code": "english_words", "detail": sorted({h.group(1) for h in hits}),
             "quote": text[max(0, m.start() - 20):m.end() + 20]}]


def text_checks(text: str, names: Sequence[str]) -> List[dict]:
    """The text-only consistency checks added after the second reading of the benchmark (spouse, account, company number, header, script, language)."""
    return (spouse_conflicts(text, names) + account_conflicts(text, names) + org_number_conflicts(text)
            + header_value_conflicts(text) + non_latin_script(text) + english_words(text))


# -- all of them ----------------------------------------------------------------------------------------------

def check(text: str, *, people: Sequence[dict], owners: Sequence[Tuple[str, str]],
          document_date: datetime.date) -> List[dict]:
    """Run every deterministic consistency check on a document.

    Args:
        text: The document.
        people: One dict per party: `{"name", "gender" ("M"/"F"), "birth_date"}`.
        owners: `(national id, owner's full name)` per planned NATIONAL_ID.
        document_date: The document's date.

    Returns:
        Findings (`code`, `detail`); an empty list when the document is consistent.
    """
    names = [p["name"] for p in people]
    return (birth_date_conflicts(text, owners, people, document_date)
            + date_order_conflicts(text, document_date)
            + two_employers(text, names)
            + divorced_with_spouse(text)
            + kin_word_vs_gender(text, people))
