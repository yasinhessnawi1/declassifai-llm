"""Generate synthetic Norwegian PII documents with labels correct by construction.

The core idea: sample a typed record first (people,
identifiers, clauses), ask a language model to *realise* that record as a
document in a given genre, then locate every planted value in the output by
exact substring search. The label is never guessed -- it is either found
verbatim or the document is discarded. What that guarantees and what it does
not is precise: every emitted span is real and correctly typed, but the model
can still (a) invent PII that was never planted, unlabelled, (b) write a
sensitive statement of its own that no planned value covers, or (c) always put
PII in the same slot, teaching position instead of language. Each failure mode
gets its own gate (G7, G11, and the placement randomisation checked indirectly
by G6 and G9) rather than being left to hope.

Pipeline per document (a whole-document call; dense and case-file documents, and
any plan of more than about ten items, are written in sections instead, see below):

    plan_batch -> sample_record -> build_prompt -> backend.generate (batched)
        -> marker check, truncation, G0 placeholders, G16 meta-statements (a sentence about
           which persons or data the document holds is deleted, or rejected when it holds a planted
           string), length
        -> G2 verbatim (1-2 missing values: targeted repair of the draft)
        -> G15 negative placement (one planted negative per sentence, none chained to a
           seeded clause with "og"/"men", none repeated), G9 slot labels, G13 tabular
           dumps, G3 names, G4 checksums, G6
           near-duplicate, seeded-clause boundary extension, G7 (unplanned names
           and dates labelled, other unplanned PII rejected)
        -> G17 Bokmål-only forms in a Nynorsk document (counted into the metadata; above the
           threshold the sentences holding them are rewritten once, then the document is regenerated)
        -> G11 content audit (a second, temperature-0 pass of the same model:
           any unlabelled sensitive statement or any sentence framing origin,
           belief or sexuality as relevant to suspicion triggers one targeted
           repair, then a regeneration)
        -> accept, or retry with a new record

**A judgement type may appear more than once.** Pilot v4's 39 accepted documents carried
every clause-level type exactly once, so a detector trained on them learns "find one and
stop", while a gold inspection report averages 5.3 CRIMINAL and a concern report 8.1 HEALTH
spans. `gendoc_genres.draw_instance_counts` plans, per document, 1 to 4 instances of the
types a genre repeats (several offences in a police report, several findings in a vet
record, several debts in a debt-counselling note); most documents stay at one. The extra
instances are chosen after the rest of the record is fixed, from clauses whose `topic`
differs, that do not share a run of six words with each other, and that agree with what the
record already says (status, marital status, means, one psychiatric condition at a
time, headline debt against its components), and they are counted against the document's
item budget. The Art. 9 and health-family caps count categories, never instances.

**Long documents are written in sections.** Pilot v4 asked Qwen3.5-9B for a whole
dense or case-file document in one call, and the model is reliable with about eight
values per call and falls apart at twenty. 6 of 26 such documents were accepted, so
the "hard" benchmark was easier than planned. `tools/gendoc_sections.py` plans three
to eight sections per document (neutral, genre-realistic roles and headings, never
one that names a category, or no visible headings at all), assigns at most seven
planned items to each, and `run_generation` writes one section per call, batched
across documents, each from the text of the sections before it. G0, G2, G7, G9, G13
and G14 run on the section, and a failure repairs or regenerates that section alone;
G1, G3, G4, G6, G12 across sections, G11 and the total length run on the joined text,
and a failure there that can be traced to one section regenerates that section.
Labels are still found by exact search over the joined text.

then, over the accepted documents on disk: G1 (schema validation via
`tools/validate_labels.py`, per shard as it closes and over all shards), G5 (genre/form/length/type distribution vs the
plan), the coverage and density reports, and G8 (a human-readable sample dump).

Three things the pilots changed, each because a measurement said so:

**Records are sampled for coherence.** Pilot v1 drew every optional type
independently and produced incoherent subjects. Now each party is internally
consistent (one gender, one age that agrees with their own fødselsnummer, their
own address), the employer and role belong together, immigration facts only
attach to a foreign subject, and judgement clauses are checked against the
subject's state before they are accepted.

**Density is a distribution, not a band.** Pilot v1 put 14 types in a
1,600-character NAV decision and the text was unusable; a fixed 5-9 band would
have been a pattern of its own. `gendoc_genres.PROFILES` draws a profile per
document -- from PII-free through minimal, light, typical and dense to a
multi-party case file -- with length sampled jointly and a plausibility ceiling
that scales with length and genre. About one document in twenty contains no
personal data at all, because a detector that never sees a clean document
learns that everything contains PII.

**Coverage is a property of the batch.** `--coverage-target K` schedules every
schedulable type into at least K documents, always in a genre where a real
Norwegian document would carry it, and never more of them into one document than
its profile can absorb. The target is all 57 taxonomy types.

**Two datasets, never mixed.** `--dataset train` is the large, easier set;
`--dataset benchmark` is the held-out one (never trained on, kept apart from the training set).
Each draws only from its own share of the clause bank and of the name, street and
employer pools, fixed in `data/synthetic/benchmark_partition.json`
(`tools/gendoc_dataset.py`), so no string a benchmark scores on was generated into
training data; `tools/check_dataset_leakage.py` verifies that on finished files.
The benchmark also leans on `difficulty: hard` clauses and on dense and case-file
documents, and plants one to three hard negatives per document -- near-miss clauses
such as "under samtalen ville han ikke si om han er fagorganisert" -- that must stay verbatim
and unlabelled, recorded in the metadata as `planted_negatives`. The training set
plants zero or one, from its own share of the negatives. A negative's pronoun
placeholders are filled from the subject, and no negative text is planted more than
twice in a run (`NegativeLedger`): pilot v4 planted 37 negatives from 13 distinct
texts, and a model memorises a sentence it sees every tenth document.

**A negative is a clause with its own subject, not a fragment that opens with "og" or "men".**
Pilot v5 planted 62 negatives and kept all 62 verbatim, but every new bank text began with
"og " or "men ", so the model chained them into run-ons ("..., og han bur i ei bydel ..., og
han tok ikkje stilling til ...") and a fixed opening was itself a surface mark of a trap. The
bank texts now start at the subject (`{PRON}`) or at a lead word that varies ("under samtalen
ville han ...", "i helgen leste han ..."), and the prompt lets the model write one as a
sentence of its own or build it into a longer one. When it opens a sentence the model
capitalises it, so the first letter is matched in either case and the rest exactly
(`PlantedNegative.surface`, `gendoc_gates.resolve_surfaces`); the labels and every later gate
use that surface. G15 rejects a document or section where two negatives share a sentence,
where a negative is coordinated with a seeded clause by "og", "men" or "samt", or where one
negative stands twice; G11 asks the auditor whether a sentence presents a negative as
relevant or suspicious, and a finding is repaired like any other framing finding.

Benchmark ids are `SYB-`, training ids `SYN-`.

**A professional's role word is EMPLOYMENT, and the name beside it stays PERSON.** The annotation
owner's ruling (docs/ANNOTATION_SPEC.md, EMPLOYMENT) is that a role word attached to, or clearly
referring to, a specific individual is EMPLOYMENT: `Veterinæren` in "Veterinæren Ola Nilsen",
`psykologspesialist` in "psykologspesialist Lars Ottesen"; a generic or institutional use ("ble tatt
med til veterinær", "Mattilsynets inspektører") or a hypothetical ("en veterinær kan ...") is not. On
pilot v5 the v2 detector tagged such words for the cast and the signatory and our labels had none.
The sampler (`_plan_role_words`) now plants one concrete role word for the signatory and for each
professional in the cast whose name is planned (`gendoc_genres.CAST_ROLE_WORDS`, nb and nn), as an
EMPLOYMENT value tied to the person (`PlannedValue.anchor`); the prompt asks for it directly before
or after that person's name in exactly that form, and for no other use of the word. The output is
`{TYPE: [unique strings]}`, so a planted word labels every occurrence of its string, and that is
what the gates guard: G14 (`gendoc_gates.role_word_violations`) rejects a document where the string
occurs away from its person's name, inside a longer word or in another inflection, and G7
(`gendoc_gates.sweep_unplanned_roles`) labels the role word of an unplanned person EMPLOYMENT when
every occurrence of its string is a role word of a labelled person, and rejects the document when one
is not. The words are chosen not to be a substring of, or to contain, any other planted string, the
subject's own EMPLOYMENT clause included, so no nested same-type span arises.

**Some documents are only near-misses.** The `near_miss_only` profile (5% of a run, taken
proportionally from the others, in both datasets) has no personal data, an empty label set and two to
four planted negatives that hold no name, identifier, date or number and no person but the pronoun
(`gendoc_dataset.unnamed_safe`), spoken of as "søkeren" and "vedkommende" in a genre where an
unnamed person is natural (`gendoc_genres.NEAR_MISS_GENRES`). It is gated like a PII-free document:
every G7 finding rejects.

**A run survives being stopped.** The GPU is shared and a full run is days of it, so the run
yields to other jobs and picks up later (`tools/gendoc_store.py`). Every finished document,
accepted or discarded, is appended to disk and fsynced the moment it finishes, into shards of
`--shard-size` accepted documents (`synthetic_batch_00000.jsonl` with its `_labelled` and `_meta`
files); the meta line is written last and commits the document. `run_manifest.json` records the
arguments, the git commit and the hashes of the generator source and data files. `--resume`
re-derives the identical plan from the seed, skips every index already on disk, and rebuilds the
cross-document state from the files: the G6 5-gram list in write order and the negative-reuse
ledger. It refuses when the code or data hashes changed, unless `--resume-force`, which records
the override in the manifest. Documents are generated in windows of `--window` plans (default
`--batch-size`); cross-document state is exact at window boundaries, so a killed window is
generated again from its start and the run's files are byte-identical to an uninterrupted run's
(under the mock backend; see the harness). A stop (SIGTERM, SIGINT, the stop file, or
`--yield-when-gpu-busy`) finishes the window in flight, writes it, records progress and exits 0.
`--status` reports progress and `--report-only` rebuilds the gate report from the shards.

Usage:
    python3 tools/generate_documents.py --backend hf --model Qwen/Qwen3.5-9B \\
        --n 50 --strategy seeded --seed 1 --batch-size 4 --coverage-target 3 \\
        --dataset train --out data/synthetic/full_train/
    python3 tools/generate_documents.py --resume --out data/synthetic/full_train/
    touch data/synthetic/full_train/STOP        # graceful stop
    python3 tools/generate_documents.py --status --out data/synthetic/full_train/
    python3 tools/generate_documents.py --report-only --out data/synthetic/full_train/
"""

from __future__ import annotations

import argparse
import collections
import dataclasses
import hashlib
import json
import math
import os
import random
import re
import subprocess
import sys
import time
import unicodedata
import zlib
from dataclasses import dataclass, field
from types import SimpleNamespace
from datetime import date, timedelta
from typing import Callable, Dict, List, Optional, Sequence, Set, Tuple

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import gendoc_audit as audit
import gendoc_casefile as casefile_mod
import gendoc_coherence as coherence
import gendoc_consistency as consistency
import gendoc_data as data
import gendoc_dataset as dataset_mod
import gendoc_gates as gates
import gendoc_genres as genres_mod
import gendoc_identifiers as ident
import gendoc_naturalness as natural
import gendoc_prose as prose
import gendoc_recall as recall
import gendoc_review as review
import gendoc_sections as sections_mod
import gendoc_store as store_mod
from gendoc_backends import DRAFT_CLOSE, DRAFT_OPEN, MANIFEST_SENTINEL, build_backend
from validate_labels import load_types as validate_labels_load_types, validate_record  # noqa: E402

MARKER_RE = re.compile(r"⟦([A-Z_]+):\s*(.*?)⟧", re.DOTALL)


# ---------------------------------------------------------------------------
# Record sampling
# ---------------------------------------------------------------------------

REFERENCE_DATE = date(2026, 9, 26)

# Every document is dated on its own day, drawn from the two years before
# REFERENCE_DATE. Ages, birth dates, event dates and deadlines are all computed against
# that day: with one fixed "today" a man born 10.12.1961 was "64 år" in a document dated
# October 2025, when he was 63, and a deadline could fall before the document itself.
DOCUMENT_DATE_WINDOW_DAYS = 730
# Event, meeting and contact dates lie 1..N days before the document date; a deadline
# lies 1..12 weeks after it.
EVENT_OFFSET_MAX_DAYS = 720
DEADLINE_WEEKS = (1, 12)
# The wording says which side of the document date the deadline is on, so the model does not
# write it as a past event; the harness recognises a deadline by its "frist".
_DEADLINE_HINT = "dato for en frist i saken, som ligger frem i tid"


def document_date(doc_seed: int) -> date:
    """The day a document is dated, drawn deterministically from its seed.

    A stream of its own (not the record's main rng) so that drawing it neither shifts nor
    depends on any other sampling decision.

    Args:
        doc_seed: The document seed recorded on the `Record`.

    Returns:
        A date in the `DOCUMENT_DATE_WINDOW_DAYS` days up to and including REFERENCE_DATE.
    """
    offset = random.Random(doc_seed ^ 0xD07E).randint(0, DOCUMENT_DATE_WINDOW_DAYS)
    return REFERENCE_DATE - timedelta(days=offset)


@dataclass
class Person:
    """A sampled (never real) person."""

    first_name: str
    last_name: str
    gender: str  # "M" or "F"
    birth_date: date
    nationality: str = "norsk"

    @property
    def full_name(self) -> str:
        return f"{self.first_name} {self.last_name}"

    def age(self, today: date) -> int:
        """Exact age in whole years on `today`, so AGE never contradicts the fødselsnummer.

        `today` is the document's own date (`Record.today`) and has no default: an age
        computed against any other day is wrong for the document it is printed in.
        """
        before_birthday = (today.month, today.day) < (self.birth_date.month, self.birth_date.day)
        return today.year - self.birth_date.year - int(before_birthday)


@dataclass
class PlannedValue:
    """One value or clause the record requires the document to contain."""

    type: str
    tier: str
    value_kind: str  # "value" or "clause"
    value: Optional[str]  # literal text for value_kind=value or strategy=seeded
    strategy: Optional[str]  # None, "seeded" or "marked"
    field_label: str
    checksum_valid: Optional[bool] = None
    difficulty: Optional[str] = None
    hint: Optional[str] = None  # whose value this is / where it belongs, for the prompt
    party: Optional[str] = None  # "author" or a cast role for a person other than the subject; None = subject
    topic: Optional[str] = None  # clause bank `topic` of a clause, for the compatibility and instance reports
    anchor: Optional[str] = None  # a role word's person: the full name it must stand beside (EMPLOYMENT)


@dataclass
class PlantedNegative:
    """A near-miss sentence planted verbatim and deliberately left unlabelled.

    Attributes:
        type: The type it is a near-miss for (the bank's `negatives` key).
        text: The sentence after pronoun filling, exactly as the document must
            contain it.
        why_not: The annotation-spec reason it is not a disclosure.
        also_labelled: `{TYPE: substring}` for a real value of another type inside
            the text (a case number that happens to contain "LO"); that substring
            is labelled as its own type, the near-miss reading is the one left alone.
        template: The bank text before `{PRON}`/`{POSS}`/`{OBJ}` were filled; the
            per-run reuse cap counts templates, so "han" and "hun" fills of one
            sentence are one sentence.
        surface: The form the document actually contains, set by the gates once the
            text is written. It differs from `text` only in the case of the first
            letter: a negative that opens a sentence is capitalised by the model.
            Empty until a document has been checked.
    """

    type: str
    text: str
    why_not: str
    also_labelled: Dict[str, str] = field(default_factory=dict)
    template: str = ""
    surface: str = ""

    def __post_init__(self) -> None:
        self.template = self.template or self.text

    @property
    def found(self) -> str:
        """The string to search for in the document: its realised surface, else the planted text."""
        return self.surface or self.text


@dataclass
class Record:
    """A fully sampled, typed record for one document.

    `person` is the single data subject the document is about and is None only
    for a PII-free or near-miss-only plan. `parties` is everyone the document names, the subject
    included: a case file's spouse, children, caseworker and doctor each carry
    their own coherent identifiers, which is where a dense document's many
    distinct spans come from.

    Attributes beyond the sampled content: `instances_planned` is what the plan asked for
    (`{type: 2..4}`), `instances_realised` what the record could supply (types with two or more
    planned values), `coherence` the report of the cast-coherence pass, and `today` the
    document's own date (`document_date(doc_seed)`), which every age, birth date, event date
    and deadline in the record is relative to.
    """

    doc_seed: int
    genre: str
    variant: str
    form: str  # "nb" or "nn"
    length_band: Tuple[int, int]
    person: Optional[Person]
    parties: List["Party"]
    planned: List[PlannedValue]
    signatory_role: Optional[str] = None
    employer: Optional[str] = None
    profile: str = "typical"
    pii_free: bool = False
    near_miss_only: bool = False
    dataset: str = "train"
    planted_negatives: List[PlantedNegative] = field(default_factory=list)
    dropped_forced: List[str] = field(default_factory=list)
    instances_planned: Dict[str, int] = field(default_factory=dict)  # plan: type -> instances asked for
    instances_realised: Dict[str, int] = field(default_factory=dict)  # type -> planned values of it (>= 2 only)
    coherence: Optional[dict] = None  # `gendoc_coherence.CoherenceReport.as_dict()` of the cast
    today: date = REFERENCE_DATE  # the document's own date; every age and date in the record is relative to it


def sample_person(rng: random.Random, age_profile: str = "adult", today: date = REFERENCE_DATE,
                   nationality: str = "norsk", gender: Optional[str] = None,
                   age: Optional[int] = None, age_clamp: Optional[Tuple[int, int]] = None) -> Person:
    """Sample a person from the embedded name lists, never a real public figure.

    Ages come from a weighted per-genre band distribution rather than a uniform
    draw: pilot v2 drew uniformly from (18, 85) and its accepted subjects
    clustered at 70-85, which is not the population any of these document types
    describes.

    Args:
        rng: Seeded RNG.
        age_profile: Name of a distribution in `gendoc_genres.AGE_PROFILES`.
        today: Reference date for computing the birth date from an age.
        nationality: Nationality adjective; a non-Norwegian one draws the name
            from that nationality's pool in `gendoc_data.active_pools()`.
        gender: Force "M" or "F"; None picks at random.
        age: Force an exact age, bypassing the profile.
        age_clamp: (min, max) the drawn age is clamped into, for a genre that
            cannot name anyone outside it.

    Returns:
        A `Person`. Callers must still run G3 before shipping any document.
    """
    gender = gender or rng.choice(["M", "F"])
    pools = data.active_pools()
    if nationality in pools.foreign_names:
        males, females, surnames = pools.foreign_names[nationality]
        first = rng.choice(males if gender == "M" else females)
        last = rng.choice(surnames)
    else:
        first = rng.choice(pools.first_male if gender == "M" else pools.first_female)
        last = rng.choice(pools.surnames)
    if age is None:
        age = genres_mod.sample_age(rng, age_profile)
    if age_clamp:
        age = max(age_clamp[0], min(age_clamp[1], age))
    birth = date(today.year - age, rng.randint(1, 12), rng.randint(1, 28))
    if (birth.month, birth.day) > (today.month, today.day):
        birth = date(birth.year - 1, birth.month, birth.day)
    return Person(first, last, gender, birth, nationality)


def _resample_until_no_collision(rng: random.Random, public_figures: Set[str], **kwargs) -> Person:
    for _ in range(50):
        person = sample_person(rng, **kwargs)
        if person.full_name not in public_figures:
            return person
    raise RuntimeError("could not sample a non-colliding person after 50 attempts")


def _with_surname(person: Person, taken: Set[str], public_figures: Set[str],
                  others: Sequence[Person] = ()) -> Person:
    """Return `person` with a surname no one in `taken` has, and a name that reads as nobody else's.

    The check run drew two unrelated staff who shared a surname -- an author "Espen Brekke" and a
    caseworker "Trond Brekke" -- and the document made them one person, or two authors. Every
    non-family party of a record gets a surname of their own. The replacement is drawn from an RNG
    seeded by the two names, so the sampler's own stream, and with it every record that never
    collides, is untouched.

    No two people of a record share a first name or a surname stem either (a subject "Hanna Aaberg" and a
    caseworker "Hanna Aas" were read as one person): when `others` holds someone with the same first name or
    a surname that begins alike, the first name and the surname are drawn again.

    Args:
        person: The party whose surname may collide.
        taken: Surnames already in use in the record, lower-cased.
        public_figures: Embedded public-figure set (G3), so the new name is not a collision either.
        others: The people already in the record.

    Returns:
        The same person (sex, birth date, nationality) with a free surname and a first name of their own.
    """
    def clashes(first: str, last: str) -> bool:
        return bool(natural.cast_name_clashes([f"{first} {last}"] + [o.full_name for o in others]))

    if person.last_name.lower() not in taken and not clashes(person.first_name, person.last_name):
        return person
    pools = data.active_pools()
    if person.nationality in pools.foreign_names:
        males, females, surnames = pools.foreign_names[person.nationality]
        firsts = males if person.gender == "M" else females
    else:
        surnames = pools.surnames
        firsts = pools.first_male if person.gender == "M" else pools.first_female
    rng = random.Random(zlib.crc32(f"{person.full_name}|{sorted(taken)}".encode("utf-8")))
    first, last = person.first_name, person.last_name
    for _ in range(300):
        if last.lower() not in taken and f"{first} {last}" not in public_figures and not clashes(first, last):
            return Person(first, last, person.gender, person.birth_date, person.nationality)
        last = rng.choice(surnames)
        if clashes(person.first_name, last) or any(o.first_name.casefold() == first.casefold() for o in others):
            first = rng.choice(firsts)
    return person


def _format_date(rng: random.Random, d: date) -> str:
    styles = [
        lambda d: f"{d.day:02d}.{d.month:02d}.{d.year}",
        lambda d: f"{d.day}. {_MONTHS_NB[d.month - 1]} {d.year}",
    ]
    return rng.choice(styles)(d)


_MONTHS_NB = [
    "januar", "februar", "mars", "april", "mai", "juni", "juli", "august",
    "september", "oktober", "november", "desember",
]

_NATIONALITIES = [
    "norsk", "svensk", "dansk", "somalisk", "syrisk", "polsk", "litauisk",
    "eritreisk", "afghansk", "irakisk", "ukrainsk", "iransk",
]
_MARITAL = ["gift", "ugift", "skilt", "samboer", "enke", "enkemann"]


def _address(rng: random.Random) -> Tuple[str, str, str]:
    """Return (full_address_with_postal, postal_code, place)."""
    street = rng.choice(data.active_pools().street_names)
    number = rng.randint(1, 180)
    suffix = rng.choice(["", "", "", "A", "B", "C"])
    postal, place = rng.choice(data.POSTAL_PAIRS)
    return f"{street} {number}{suffix}, {postal} {place}", postal, place


def _ascii(name: str) -> str:
    """Fold a name to ASCII for email/username local parts (`Wiśniewski` -> `wisniewski`)."""
    folded = unicodedata.normalize("NFKD", name.replace("ł", "l").replace("Ł", "L"))
    return "".join(c for c in folded if not unicodedata.combining(c))


def _employer(rng: random.Random, place: Optional[str]) -> Tuple[str, List[Tuple[str, str]]]:
    """Sample an employer name and the (nb, nn) roles that fit its sector.

    The pilot named every organisation after the subject's own surname, which
    turned a dismissal letter into a family-business dispute. Employers here
    are named after a place (often the subject's own town) or a neutral
    prefix, and the sector drives which roles EMPLOYMENT can take.
    """
    sector_words, roles = rng.choice(data.ROLE_SECTORS)
    use_place = rng.random() < 0.4 and place is not None
    prefix = place if use_place else rng.choice(data.active_pools().org_prefixes)
    suffix = rng.choice(["AS", "AS", "AS", "ASA", "Gruppen AS"])
    return f"{prefix} {rng.choice(sector_words)} {suffix}", roles


# Types that are generated as a literal value rather than drawn from the clause
# bank.
_VALUE_KIND_TYPES = {
    "NATIONAL_ID", "DATE_OF_BIRTH", "ORG_NUMBER", "BANK_ACCOUNT", "IBAN",
    "CREDIT_CARD", "PHONE", "FAX_NUMBER", "EMAIL", "URL", "IP_ADDRESS",
    "USERNAME", "SOCIAL_MEDIA", "CASE_NUMBER", "PASSPORT", "DRIVER_LICENSE",
    "IDENTITY_CARD", "VISA_NUMBER", "MILITARY_ID", "MEDICAL_LICENSE",
    "INSURANCE_NUMBER", "TAX_ID", "STUDENT_ID", "DEVICE_ID", "CRYPTO",
    "PASSWORD", "LICENSE_PLATE", "POSTAL_CODE", "ADDRESS", "AGE", "GENDER",
    "MARITAL_STATUS", "NATIONALITY", "LOCATION", "ORGANIZATION", "DATE_TIME",
    "ANIMAL_INFO", "FIREARMS_LICENSE", "VESSEL_REGISTRATION",
}

# The e-mail domain of a professional acting in a document is the domain of the authority the document
# comes from: a caseworker in a UDI letter is at udi.no, never at mattilsynet.no. Where the genre names no
# authority (a bank, an employer, a clinic with no hospital) a professional gets a personal address.
_GENRE_AUTHORITY_DOMAIN = {
    "nav_decision": "nav.no", "sickness_followup": "nav.no", "debt_counselling": "nav.no",
    "police_report": "politiet.no", "restraining_order": "politiet.no", "prosecution_decision": "politiet.no",
    "digital_forensics_report": "politiet.no", "court_judgment": "domstol.no", "tax_assessment": "skatteetaten.no",
    "udi_decision": "udi.no", "udi_correspondence": "udi.no", "mattilsynet_inspection": "mattilsynet.no",
    "forsvaret_clearance": "forsvaret.no", "admission_decision": "ntnu.no",
    "housing_application": "oslo.kommune.no", "barnevern_concern": "bergen.kommune.no",
    "barnevern_care_plan": "bergen.kommune.no", "ppt_assessment": "trondheim.kommune.no",
    "school_incident": "trondheim.kommune.no",
    "gp_referral": "helse-bergen.no", "hospital_discharge": "ous-hf.no", "psychologist_note": "helse-bergen.no",
    "occupational_health": "helse-bergen.no",
}
# Roles whose employer is the authority of the document (they work for it) or the health service (a clinician
# in a health document); every other professional is external and writes from a personal address.
_AUTHORITY_ROLES = {"author", "caseworker", "officer", "teacher"}
_CLINICAL_ROLES = {"physician", "psychologist"}
_HEALTH_GENRES = {"gp_referral", "hospital_discharge", "psychologist_note", "occupational_health"}


def work_domain(genre: str, role: Optional[str]) -> Optional[str]:
    """The e-mail domain of a professional with this role in a document of this genre; None: a personal address."""
    domain = _GENRE_AUTHORITY_DOMAIN.get(genre)
    if domain is None:
        return None
    if genre in _HEALTH_GENRES:
        return domain if role in _CLINICAL_ROLES | {"author"} else None
    if role in _AUTHORITY_ROLES:
        return domain
    return None


def _generate_value_kind(
    etype: str, rng: random.Random, person: Person, invalid_rate: float,
    staff: bool = False, today: date = REFERENCE_DATE, domain: Optional[str] = None,
) -> Tuple[str, Optional[bool]]:
    """Generate a Tier A / Tier B "value" kind value.

    Args:
        etype: Entity type name.
        rng: Seeded RNG.
        person: The person the value belongs to, for the values derived from a
            name or a birth date.
        invalid_rate: Probability of deliberately breaking a real checksum.
        staff: Whether the person is a professional acting in the document (a
            doctor, a caseworker); with `domain` their address sits on their
            employer's domain, without one it is a personal address.
        domain: The employer's e-mail domain (`work_domain`), or None.
        today: The document's date (`Record.today`): the day AGE is computed on, the
            latest year a case number may carry, and the day a stray DATE_TIME lies before.

    Returns:
        Tuple of (value text, whether its checksum is valid, or None when the
        identifier has no checksum to be right or wrong about).
    """
    make_invalid = rng.random() < invalid_rate
    valid = not make_invalid
    first, last = _ascii(person.first_name), _ascii(person.last_name)

    if etype == "NATIONAL_ID":
        dnummer = rng.random() < 0.1
        idf = ident.fodselsnummer(rng, person.birth_date, person.gender, valid=valid, dnummer=dnummer)
        return idf.value, idf.valid
    if etype == "DATE_OF_BIRTH":
        return _format_date(rng, person.birth_date), None
    if etype == "ORG_NUMBER":
        idf = ident.org_number(rng, valid=valid)
        return idf.value, idf.valid
    if etype == "BANK_ACCOUNT":
        idf = ident.bank_account(rng, valid=valid)
        return ident.format_bank_account(rng, idf.value), idf.valid
    if etype == "IBAN":
        idf = ident.bank_account(rng, valid=valid)
        return ident.format_iban(rng, ident.iban_no(idf.value)), idf.valid
    if etype == "CREDIT_CARD":
        idf = ident.credit_card(rng, valid=valid)
        return idf.value, idf.valid
    if etype == "TAX_ID":
        idf = ident.tax_id(rng, valid=valid)
        return idf.value, idf.valid
    if etype == "DEVICE_ID":
        if rng.random() < 0.4:
            idf = ident.imei(rng, valid=valid)
            return idf.value, idf.valid
        return ident.device_id(rng), None
    if etype == "PHONE":
        return ident.phone_number(rng, mobile=True), None
    if etype == "FAX_NUMBER":
        return ident.phone_number(rng, mobile=False), None
    if etype == "EMAIL":
        if staff:
            # The draws are those of an institutional address whatever the outcome, so the rest of the
            # record does not depend on whether the genre names an authority.
            institutional = ident.work_email_address(rng, first, last)
            if domain:
                return f"{institutional.split('@')[0]}@{domain}", None
            return ident.email_address(random.Random(zlib.crc32(institutional.encode())), first, last), None
        return ident.email_address(rng, first, last), None
    if etype == "URL":
        return ident.personal_url(rng, first, last), None
    if etype == "IP_ADDRESS":
        return ident.ip_address(rng), None
    if etype == "USERNAME":
        return ident.username(rng, first, last), None
    if etype == "SOCIAL_MEDIA":
        return ident.social_media_handle(rng, first, last), None
    if etype == "CASE_NUMBER":
        return ident.case_number(rng, max_year=today.year), None
    if etype == "PASSPORT":
        return ident.passport_number(rng), None
    if etype == "DRIVER_LICENSE":
        return ident.driver_license_number(rng), None
    if etype == "IDENTITY_CARD":
        return ident.identity_card_number(rng), None
    if etype == "VISA_NUMBER":
        return ident.visa_number(rng), None
    if etype == "MILITARY_ID":
        return ident.military_id(rng), None
    if etype == "MEDICAL_LICENSE":
        return ident.medical_license_number(rng), None
    if etype == "INSURANCE_NUMBER":
        return ident.insurance_number(rng, max_year=today.year), None
    if etype == "STUDENT_ID":
        return ident.student_id(rng), None
    if etype == "CRYPTO":
        return ident.crypto_address(rng), None
    if etype == "PASSWORD":
        return ident.password_value(rng), None
    if etype == "LICENSE_PLATE":
        return ident.vehicle_reg(rng), None
    if etype == "FIREARMS_LICENSE":
        return ident.firearms_license_number(rng, max_year=today.year), None
    if etype == "VESSEL_REGISTRATION":
        return ident.vessel_registration_mark(rng), None
    if etype == "POSTAL_CODE":
        postal, _place = rng.choice(data.POSTAL_PAIRS)
        return postal, None
    if etype == "ADDRESS":
        full, _postal, _place = _address(rng)
        return full, None
    if etype == "AGE":
        # AGE is one span including its unit ("13 år", ANNOTATION_SPEC); a bare
        # "13" planned here and "13 år" found by the sweep were labelled twice.
        return f"{person.age(today)} år", None
    if etype == "GENDER":
        return ("mann" if person.gender == "M" else "kvinne"), None
    if etype == "MARITAL_STATUS":
        return rng.choice(_MARITAL), None
    if etype == "NATIONALITY":
        return rng.choice(_NATIONALITIES), None
    if etype == "LOCATION":
        _postal, place = rng.choice(data.POSTAL_PAIRS)
        return place, None
    if etype == "ORGANIZATION":
        return _employer(rng, "Oslo")[0], None
    if etype == "DATE_TIME":
        # Only reached for a DATE_TIME outside the record plan (a regenerated value); the plan
        # itself builds its dates from the document date, with deadlines after it.
        return _format_date(rng, today - timedelta(days=rng.randint(1, EVENT_OFFSET_MAX_DAYS))), None
    if etype == "ANIMAL_INFO":
        return ident.animal_descriptor(rng), None
    raise KeyError(etype)


# Clause-bank entries occasionally embed a bare personal name (e.g. CRIMINAL's
# "politianmeldelse mot Olsen for trusler ..." or SEXUAL_ORIENTATION's
# "homofilt forhold til Lars Olsen") that is fixed text, unrelated to the
# record's own sampled people. Left as-is, the same name would recur
# identically across every document that draws that clause entry, and the name
# would not be registered as its own PERSON span even though it names someone.
# The clause bank writes embedded names as placeholders rather than literal
# names, so each document gets a fresh, gender-consistent name and the caller
# knows exactly which characters to register as a nested PERSON span.
# `{SURNAME_FAM}` (Familien X) and `{SURNAME_ORG}` (X Sjømat AS) are filled
# with a surname but never tagged PERSON, per the FAMILY_RELATION overlap
# policy in docs/ANNOTATION_SPEC.md.
_CLAUSE_PLACEHOLDER_RE = re.compile(r"\{(PERSON|PERSON_M|PERSON_F|SURNAME_FAM|SURNAME_ORG)\}")


# Identifier literals fixed inside a clause-bank text. `dømt for bedrageri i sak
# 12345/2018` is ANNOTATION_SPEC's own worked example; printed as written it puts the
# same case number into every document that draws it, a string a detector can
# memorise, and it would sit unlabelled although the spec nests CASE_NUMBER inside a
# CRIMINAL clause. The bank text stays unchanged (it keys the benchmark partition);
# the number is swapped at sampling time and planted as its own CASE_NUMBER value.
_CLAUSE_ID_LITERALS = {"12345/2018": "CASE_NUMBER"}


def localize_clause_ids(rng: random.Random, text: str,
                        max_year: int = REFERENCE_DATE.year) -> Tuple[str, List[Tuple[str, str]]]:
    """Replace fixed identifier literals in a clause with fresh values.

    Args:
        rng: Seeded RNG.
        text: The clause text after name localisation.
        max_year: Latest year a substituted case number may carry (the document's year).

    Returns:
        Tuple of (text, list of (type, value) to plant as nested labels).
    """
    planted: List[Tuple[str, str]] = []
    for literal, etype in _CLAUSE_ID_LITERALS.items():
        if literal in text:
            value = ident.case_number(rng, max_year=max_year)
            text = text.replace(literal, value)
            planted.append((etype, value))
    return text, planted


def localize_clause_names(
    rng: random.Random, text: str, public_figures: Set[str],
) -> Tuple[str, List[str]]:
    """Fill the name placeholders of a clause-bank entry with fresh names.

    Args:
        rng: Seeded RNG.
        text: The clause text as drawn from the clause bank.
        public_figures: Embedded public-figure set, to avoid an unlucky collision.

    Returns:
        Tuple of (filled text, list of the full names substituted in, so the
        caller can register them as their own PERSON spans).
    """
    introduced: List[str] = []

    pools = data.active_pools()

    def _fresh_full(kind: str) -> str:
        male = kind == "PERSON_M" or (kind == "PERSON" and rng.random() < 0.5)
        for _ in range(20):
            first = rng.choice(pools.first_male if male else pools.first_female)
            full = f"{first} {rng.choice(pools.surnames)}"
            if full not in public_figures:
                break
        return full

    def _sub(m: "re.Match") -> str:
        kind = m.group(1)
        if kind.startswith("SURNAME"):
            return rng.choice(pools.surnames)
        full = _fresh_full(kind)
        introduced.append(full)
        return full

    return _CLAUSE_PLACEHOLDER_RE.sub(_sub, text), introduced


@dataclass
class Party:
    """One person the document is about or names, with their role in it.

    The earlier design allowed exactly one data subject, which made a case file
    impossible: a barnevern review names a child, two parents, a caseworker and
    a teacher, and each of them has their own fødselsnummer, address and phone.
    `is_subject` marks the single person the document is *about*; everyone else
    is a named participant whose own values are generated from their own
    `Person`, so gender, age and fødselsnummer stay consistent per person.
    """

    person: Person
    role: Optional[str]
    label: str
    is_subject: bool = False
    staff: bool = False


@dataclass
class _Subject:
    """What is already fixed about the record's subject while types are drawn.

    Every clause drawn from the bank is checked against this before it is
    accepted, and some clauses update it (an EMPLOYMENT clause fixes the
    employment status, a FAMILY_RELATION clause the marital status). This is
    what stops a NAV claimant from also "søker om asyl", a dismissed employee
    from also being "daglig leder og eier" of another firm, and a woman from
    being described with "hans homofile legning".
    """

    person: Person
    genre: str
    form: str
    clause_genres: Set[str] = dataclasses.field(default_factory=set)
    status: Optional[str] = None  # employed / unemployed / retired / uforetrygd
    marital: Optional[str] = None
    no_partner: bool = False  # set once a SEXUAL_ORIENTATION clause is chosen
    animal_types: Set[str] = dataclasses.field(default_factory=set)  # types drawn from the animal's clauses
    polarity: Optional[str] = None  # "poor" / "rich", the means the first financial clause implies
    groups: Dict[str, str] = dataclasses.field(default_factory=dict)  # clause `group` -> the one topic in use
    today: date = REFERENCE_DATE  # the document's date; the subject's age and every clause year are tested against it

    @property
    def foreign(self) -> bool:
        return self.person.nationality != "norsk"


_YEAR_IN_TEXT_RE = re.compile(r"\b(19[5-9]\d|20[0-2]\d)\b")


def _clause_fits(entry: dict, subject: _Subject, etype: Optional[str] = None) -> bool:
    """Whether a clause-bank entry is coherent with the record's subject.

    The clause bank annotates each entry with the original pilot genre ids and the ids
    added since for particular kinds of document (`crime`, `debt`, `barnevern`, `school`,
    `vet_clinical` ...); a genre declares in `gendoc_genres.GENRES[...]["clause_genres"]`
    which of those its own clauses may come from, so 30-odd genres share one bank.

    Args:
        entry: A clause-bank entry (see `schema_note` in clause_bank.json).
        subject: The subject state so far.
        etype: The clause type being drawn. Needed for the types a veterinary genre
            takes from the *animal's* clauses (`subject.animal_types`); those entries are
            then the only ones that fit, and every other type takes a person's clause.

    Returns:
        True if the entry's genre, form, subject kind, gender, age, origin, status, partner,
        means (`polarity`) and `group` constraints all hold, and any year it mentions falls
        after the subject's 15th birthday and no later than the document's own year.
    """
    if not subject.clause_genres.intersection(entry.get("genres", [])):
        return False
    if entry.get("form") != subject.form:
        return False
    wanted_kind = "animal" if etype in subject.animal_types else "person"
    if entry.get("subject", "person") != wanted_kind:
        return False
    if entry.get("polarity") and subject.polarity and entry["polarity"] != subject.polarity:
        return False
    group = entry.get("group")
    if group and subject.groups.get(group, entry.get("topic")) != entry.get("topic"):
        return False
    person = subject.person
    if entry.get("gender") and entry["gender"] != person.gender:
        return False
    lo, hi = entry.get("age_range", [18, 120])
    if not lo <= person.age(subject.today) <= hi:
        return False
    if entry.get("nationalities") and person.nationality not in entry["nationalities"]:
        return False
    origin = entry.get("origin")
    if origin == "foreign" and not subject.foreign:
        return False
    if origin == "native" and subject.foreign:
        return False
    status = entry.get("status")
    if status and subject.status and status != subject.status:
        return False
    if entry.get("partner") and subject.no_partner:
        return False
    marital = entry.get("marital")
    if marital and subject.marital and marital != subject.marital:
        return False
    for year in _YEAR_IN_TEXT_RE.findall(entry["text"]):
        if int(year) < person.birth_date.year + 15 or int(year) > subject.today.year:
            return False
    return True


def _commit_entry(subject: _Subject, etype: str, entry: dict) -> None:
    """Record what a chosen clause settles about the subject, so later clauses agree with it.

    An EMPLOYMENT clause fixes the employment status, a family clause the marital status,
    an orientation clause rules out a partner of the other sex, the first clause that
    implies means (`polarity`) fixes whether the subject is in difficulty or comfortable,
    and a clause with a `group` fixes which one topic of that group the document is about
    (one psychiatric condition, one general financial condition).
    """
    subject.status = subject.status or entry.get("status")
    subject.marital = subject.marital or entry.get("marital")
    subject.polarity = subject.polarity or entry.get("polarity")
    if etype == "SEXUAL_ORIENTATION":
        subject.no_partner = True
    if entry.get("group"):
        subject.groups.setdefault(entry["group"], entry.get("topic"))


def _entry_topics(entry: dict) -> Set[str]:
    """Return the topics an entry occupies: its own and any it also covers (`also`)."""
    return {entry["topic"], *entry.get("also", ())} if entry.get("topic") else {entry["text"]}


def clauses_compatible(chosen: Sequence[dict], cand: dict) -> bool:
    """Whether a candidate clause may join clauses of the same type already chosen.

    Several clauses of one type in one document must be several different facts that can all
    be true of one person. Four tests, none of which needs the model:

    * **Different topic.** Two convictions for violence, two depressions and two statements
      of the general financial condition are one fact said twice. A topic is the bank's
      `topic` (and its `also` list), so an entry that mentions a threat and a weapon occupies
      both topics.
    * **Different words.** No text contains another, and no two share a run of six words
      (`_SHARED_RUN_WORDS`): "dømt for bedrageri i 2018" and "dømt for bedrageri i sak
      12345/2018" are one clause. Shorter shared stems ("har ved flere anledninger ...",
      "dømt for ...") are ordinary and are allowed; G6 and G12 do not count them.
    * **Debts add up.** A headline debt ("gjeld på over 700 000 NOK") is a floor on the sum
      of the debts listed beside it, so the components may not exceed it.
    * **Different cases.** Entries marked `as_type` (a civil-status clause filed under
      MARITAL_STATUS) are never a further instance of the type they were drawn for.

    Args:
        chosen: Entries already chosen for this type in this document.
        cand: The candidate entry.

    Returns:
        True when the candidate may be added.
    """
    if cand.get("as_type"):
        return False
    used: Set[str] = set()
    for entry in chosen:
        used |= _entry_topics(entry)
    if _entry_topics(cand) & used:
        return False
    for entry in chosen:
        a, b = entry["text"].lower(), cand["text"].lower()
        if a in b or b in a or _shares_word_run(a, b):
            return False
    both = list(chosen) + [cand]
    headlines = [e["amount"] for e in both if e.get("kind") == "headline" and e.get("amount")]
    if headlines:
        components = sum(e.get("amount", 0) for e in both if e.get("kind") == "debt")
        if components > min(headlines):
            return False
    return True


def _weighted_pick(rng: random.Random, weights: Dict[str, float], k: int,
                   allowed=lambda t: True) -> List[str]:
    """Draw up to k distinct keys with probability proportional to weight."""
    pool = {t: w for t, w in weights.items() if w > 0}
    chosen: List[str] = []
    while pool and len(chosen) < k:
        total = sum(pool.values())
        r = rng.random() * total
        for t, w in pool.items():
            r -= w
            if r <= 0:
                break
        del pool[t]
        if allowed(t):
            chosen.append(t)
    return chosen


# Types whose clause choice constrains later ones go first: orientation rules
# out an opposite-sex partner, employment fixes the status economic/disability
# clauses must agree with, and family relations fix the marital status.
_SAMPLING_ORDER = [
    "SEXUAL_ORIENTATION", "EMPLOYMENT", "ECONOMIC_STATUS", "DISABILITY",
    "FAMILY_RELATION",
]

# Genres whose data subject is in work by construction, so an unemployment or
# retirement clause would contradict the document itself.
_EMPLOYED_SUBJECT_GENRES = {
    "dismissal_letter", "employment_contract", "hr_grievance", "whistleblowing_report",
    "occupational_health", "sickness_followup", "forsvaret_clearance",
}


def _cast_person(rng: random.Random, role: str, subject: Person, public_figures: Set[str],
                  age_profile: str, today: date) -> Person:
    """Sample a cast member coherent with the role they play and with the subject.

    A spouse is of a similar age and shares the household; a child is a minor
    younger than the subject; a parent is a generation older. Professionals get
    a working-age draw. Nationality is inherited only for family members, so a
    foreign subject's caseworker is not also foreign by construction.

    Args:
        rng: Seeded RNG.
        role: Cast role id from `gendoc_genres.CAST_ROLES`.
        subject: The data subject, whose age and nationality family roles follow.
        public_figures: Embedded public-figure set (G3).
        age_profile: The genre's own age distribution, for the neutral roles.
        today: The document's date; the subject's age and the cast member's birth date
            are both taken on this day.

    Returns:
        A `Person`.
    """
    subject_age = subject.age(today)
    family = role in {"spouse", "child", "parent", "guardian"}
    nationality = subject.nationality if family and rng.random() < 0.7 else (
        "norsk" if rng.random() < 0.85 else rng.choice(data.FOREIGN_NATIONALITIES))
    if role == "spouse":
        age = max(18, subject_age + rng.randint(-8, 8))
        gender = "M" if subject.gender == "F" else "F"
    elif role == "child":
        age = max(0, min(subject_age - 18, rng.randint(1, 17)))
        age = age if age >= 1 else 1
        gender = None
    elif role == "parent" or (role == "guardian" and subject_age < 18):
        age = subject_age + rng.randint(22, 42)
        gender = None
    elif role in coherence.PROFESSIONAL_ROLES or role == "guardian":
        # A verge for an adult is a professional; every professional is 25-67 (see
        # `gendoc_coherence`), which the old "working" band (18-29 for a fifth of draws) broke.
        age = genres_mod.sample_age(rng, "professional")
        gender = None
    else:
        age = genres_mod.sample_age(rng, age_profile)
        gender = None
    return _resample_until_no_collision(
        rng, public_figures, nationality=nationality, gender=gender, age=age, today=today,
    )


def _with_age(person: Person, age: int, rng: random.Random, today: date) -> Person:
    """Return the same person (name, sex, nationality) at a different age on `today`.

    Used by the coherence repair: a physician drawn at 23 keeps their name and becomes 41.
    `today` is the document's date, the day the new age holds on.
    """
    birth = date(today.year - age, rng.randint(1, 12), rng.randint(1, 28))
    if (birth.month, birth.day) > (today.month, today.day):
        birth = date(birth.year - 1, birth.month, birth.day)
    return Person(person.first_name, person.last_name, person.gender, birth, person.nationality)


# A child under fifteen has no phone, mailbox or bank account of their own to
# give a caseworker; the smoke run's eleven-year-old witness supplied a phone
# number that the document then printed as the school's contact line.
_NOT_FOR_YOUNG_CHILDREN = {"PHONE", "EMAIL", "FAX_NUMBER", "BANK_ACCOUNT", "ORG_NUMBER"}

_STAFF_ROLES = {"physician", "psychologist", "veterinarian", "caseworker", "lawyer",
                "officer", "teacher", "employer_contact", "creditor_contact"}

# Whose a professional licence number can be: a clinician's. The subject of a record is a
# patient, a claimant or a suspect, and an HPR number printed next to them (pilot v4's
# "Håkon Selvik ... med hpr-nummer 4665353") is the sampler's mistake before it is the
# model's, so the planned value is always given to a clinician.
_CLINICIAN_ROLES = ("physician", "psychologist", "veterinarian")
_CLINICAL_TITLES = {"fastlege", "lege", "overlege", "spesialist", "bedriftslege", "arbeidsmedisiner",
                    "arbeidsmedisinar", "psykolog", "psykologspesialist", "veterinær", "dyrlege"}


def _animal_conflict(a: str, b: str) -> bool:
    """Whether two animal descriptors could be the same animal or the same herd.

    `hunden Rex` and `Rex, labrador` name one dog, and `120 sauer` beside `besetning på 40
    sauer` is one flock counted twice; `hunden Rex` beside `katten Mia` is two animals.
    """
    names = lambda s: set(re.findall(r"[A-ZÆØÅ][\wæøå]+", s))  # noqa: E731
    kind = lambda s: re.sub(r"\d+|besetning på", "", s).strip()  # noqa: E731
    return bool(names(a) & names(b)) or kind(a) == kind(b)


def _add_instances(
    rng: random.Random, plan: "DocPlan", planned: List[PlannedValue], clause_texts: Dict[str, dict],
    subject: _Subject, clause_bank: dict, public_figures: Set[str],
    difficulty_weights: Optional[Dict[str, float]], form: str, tier, label,
) -> None:
    """Append the further instances `plan.instances` asks for, as far as the record allows.

    Runs after every first instance, cast value and identifier is fixed, so each extra is
    chosen against the finished record: it must fit the subject (`_clause_fits`, which carries
    status, marital status, means and the one-topic-per-group rule) and the clauses already
    chosen for its type (`clauses_compatible`), and its cost -- the clause and any person it
    names -- must fit what is left of `genres_mod.item_budget`. A type the document did not
    draw, an EMPLOYMENT role, and a type with no compatible clause left are skipped, so the
    realised count can be lower than the planned one; the shortfall is in the metadata.

    Args:
        rng: The instance RNG stream.
        plan: The document plan; `plan.instances` is `{type: total instances wanted}`.
        planned: The record's planned values, extended in place.
        clause_texts: `{type: the first clause entry chosen}`.
        subject: The subject state after the first instances.
        clause_bank: The dataset's clause bank.
        public_figures: Public-figure set, for names in clauses.
        difficulty_weights: Dataset weights by clause difficulty.
        form: "nb" or "nn".
        tier: Type -> tier lookup.
        label: Type -> field label lookup.
    """
    room = (genres_mod.item_budget(plan.profile, plan.length_band[1]) - len(planned) - plan.n_negatives)
    role_words = [pv.value.lower() for pv in planned if pv.anchor]
    order = {t: i for i, t in enumerate(_SAMPLING_ORDER)}
    for etype in sorted(plan.instances, key=lambda t: (order.get(t, len(order)), t)):
        extra = plan.instances[etype] - 1
        if etype == "ANIMAL_INFO":
            existing = [pv.value for pv in planned if pv.type == "ANIMAL_INFO"]
            if not existing:
                continue
            for _ in range(extra):
                if room < 1:
                    break
                for _try in range(12):
                    value = ident.animal_descriptor(rng)
                    if not any(_animal_conflict(value, other) for other in existing):
                        planned.append(PlannedValue(etype, tier(etype), "value", value, None, label(etype),
                                                    hint="et annet dyr eller en annen flokk i saken"))
                        existing.append(value)
                        room -= 1
                        break
            continue
        first = clause_texts.get(etype)
        if first is None or first.get("role_value"):
            continue
        chosen = [first]
        for _ in range(extra):
            candidates = [
                e for e in clause_bank.get(etype, [])
                if _clause_fits(e, subject, etype) and clauses_compatible(chosen, e)
                and 1 + len(re.findall(r"\{PERSON(?:_[MF])?\}", e["text"])) <= room
                and not any(w in e["text"].lower() for w in role_words)]
            if not candidates:
                break
            entry = _weighted_entry(rng, candidates, difficulty_weights)
            text, introduced = localize_clause_names(rng, entry["text"], public_figures)
            for name in introduced:
                planned.append(PlannedValue("PERSON", "B", "value", name, None, label("PERSON"),
                                            hint="person nevnt i en av opplysningene"))
            text, nested_ids = localize_clause_ids(rng, text, subject.today.year)
            for id_type, id_value in nested_ids:
                planned.append(PlannedValue(id_type, tier(id_type), "value", id_value, None, label(id_type),
                                            hint="saksnummeret i opplysningen over; skrives bare der"))
            planned.append(PlannedValue(
                etype, tier(etype), "clause", text, "seeded", label(etype),
                difficulty=entry.get("difficulty"), topic=entry.get("topic")))
            _commit_entry(subject, etype, entry)
            chosen.append(entry)
            room -= 1 + len(introduced)


def _licence_holder(parties: Sequence["Party"], signatory_role: Optional[str]) -> Optional["Party"]:
    """Return the party whose HPR number a planned MEDICAL_LICENSE is: a clinician, never the subject.

    The author when the signature is clinical (a GP, a psychologist, a vet), otherwise the
    first clinician in the cast.
    """
    author = next((p for p in parties if p.role == "author"), None)
    if author is not None and (signatory_role or "") in _CLINICAL_TITLES:
        return author
    return next((p for p in parties if p.role in _CLINICIAN_ROLES), None)


def _weighted_entry(rng: random.Random, candidates: List[dict],
                    difficulty_weights: Optional[Dict[str, float]]) -> dict:
    """Draw a clause-bank entry, uniformly or weighted by its `difficulty`.

    With no weights this is exactly `rng.choice`, so a training run draws the same
    clauses it did before datasets existed.
    """
    if not difficulty_weights:
        return rng.choice(candidates)
    weights = [difficulty_weights.get(e.get("difficulty"), 1.0) for e in candidates]
    return rng.choices(candidates, weights=weights, k=1)[0]


def _nationalities_hosting(forced_clauses: Sequence[str], spec: dict, form: str,
                           clause_bank: dict) -> List[str]:
    """Return the foreign nationalities for which every forced clause type has a clause.

    A clause entry may be restricted to a nationality (`identifiziserer seg som
    etnisk somalisk`) or to a native/foreign subject, so a forced ETHNICITY clause
    in a Nynorsk UDI decision found a fitting entry for four of the nine
    nationalities and was dropped for the other five. Drawing the nationality
    from the compatible ones is what makes a forced type land.

    Args:
        forced_clauses: Forced types that are clause types.
        spec: The genre spec, for its `clause_genres`.
        form: "nb" or "nn".
        clause_bank: Loaded clause bank (or one dataset's share of it).

    Returns:
        Compatible nationalities; every foreign nationality when none constrains
        the draw, and also when the constraints cannot be met together.
    """
    everyone = list(data.active_pools().foreign_names)
    genres = set(spec["clause_genres"])
    allowed = set(everyone)
    for etype in forced_clauses:
        fits = set()
        for entry in clause_bank.get(etype, []):
            if entry.get("form") != form or not genres & set(entry.get("genres", [])):
                continue
            if entry.get("origin") == "native" or entry.get("subject", "person") != "person":
                continue
            fits |= set(entry.get("nationalities") or everyone)
        if fits:
            allowed &= fits
    return [n for n in everyone if n in allowed] or everyone


def _age_for_forced_clauses(rng: random.Random, forced_clauses: Sequence[str], spec: dict, form: str,
                            clause_bank: dict) -> Tuple[Optional[int], Optional[str]]:
    """Pick a subject age (and gender) that a forced age-restricted clause can use.

    AGE_INFO clauses are written for a minor or for someone over 75; an age drawn
    from the genre's working-age profile fits none of them, and the sampler
    dropped every forced AGE_INFO (24 of 24 in a measured run). The age comes from
    a fitting entry's own `age_range` instead. A minor is only chosen in a genre
    whose subject is a child: making an adult genre's subject six years old to
    place one clause would drop every other adult clause scheduled with it.

    Args:
        rng: Seeded RNG; consumed only when a forced clause is age-restricted.
        forced_clauses: Forced types that are clause types.
        spec: The genre spec.
        form: "nb" or "nn".
        clause_bank: Loaded clause bank.

    Returns:
        (age, gender) inside the genre's own subject range; gender is the one the
        chosen entry requires, if any. (None, None) when no forced clause
        restricts age.
    """
    genres = set(spec["clause_genres"])
    youth = spec.get("age_profile") == "youth"
    lo_clamp, hi_clamp = (6, 17) if youth else spec.get("subject_age", (18, 120))
    for etype in forced_clauses:
        ranged = [e for e in clause_bank.get(etype, [])
                  if e.get("age_range") and e.get("form") == form
                  and genres & set(e.get("genres", []))
                  and e["age_range"][0] <= hi_clamp and e["age_range"][1] >= lo_clamp
                  and (youth or e["age_range"][0] >= 18)]
        if ranged:
            entry = rng.choice(ranged)
            lo, hi = entry["age_range"]
            return rng.randint(max(lo, lo_clamp), min(hi, hi_clamp)), entry.get("gender")
    return None, None


_SHARED_RUN_WORDS = 6


def _shares_word_run(a: str, b: str, n: int = _SHARED_RUN_WORDS) -> bool:
    """Whether two texts have a run of `n` consecutive words in common."""
    def runs(text: str) -> Set[Tuple[str, ...]]:
        words = text.lower().split()
        return {tuple(words[i:i + n]) for i in range(len(words) - n + 1)}
    return bool(runs(a) & runs(b))


class NegativeLedger:
    """Counts how often each negative template is planted in one run.

    Pilot v4 planted 37 negatives in accepted documents and used 13 distinct
    texts; one was planted seven times. A model that sees the same sentence in
    every tenth document memorises it, and the near-miss stops being a trap and
    becomes a pattern. The ledger is the run-wide state `_plant_negatives` needs
    to keep any one text at or under `cap`: it is consulted when a record is
    sampled, and a retry hands back the previous attempt's claims first so a
    document that is regenerated does not use up its texts twice.

    Attributes:
        cap: Maximum plantings of one template in the run.
        used: Template -> plantings currently claimed.
    """

    def __init__(self, cap: int = dataset_mod.NEGATIVE_CAP_PER_RUN) -> None:
        self.cap = cap
        self.used: collections.Counter = collections.Counter()

    def available(self, template: str) -> bool:
        """Whether `template` may be planted once more."""
        return self.used[template] < self.cap

    def claim(self, template: str) -> None:
        """Record one planting of `template`."""
        self.used[template] += 1

    def release(self, negatives: Sequence["PlantedNegative"]) -> None:
        """Give back the claims of a record that is being replaced or discarded."""
        for neg in negatives:
            if self.used[neg.template] > 0:
                self.used[neg.template] -= 1
            if not self.used[neg.template]:
                del self.used[neg.template]

    def report(self) -> dict:
        """Return the distinct templates in use, the maximum reuse and the reuse histogram."""
        counts = [c for c in self.used.values() if c > 0]
        return {
            "cap": self.cap, "distinct_templates": len(counts), "plantings": sum(counts),
            "max_reuse": max(counts, default=0),
            "reuse_histogram": dict(sorted(collections.Counter(counts).items())),
        }


def _plant_negatives(rng: random.Random, plan: "DocPlan", spec: dict, person: Optional[Person], form: str,
                     clause_types: Set[str], negative_bank: dict,
                     literals: Sequence[str] = (),
                     ledger: Optional[NegativeLedger] = None,
                     avoid: Sequence[str] = (), unnamed: bool = False,
                     today: date = REFERENCE_DATE) -> List[PlantedNegative]:
    """Choose the hard negatives to plant in one document.

    A negative is only planted where it reads as an ordinary sentence of the
    genre (its `genres` meet the genre's clause genres, its form, the
    subject's gender and age match) and never next to a real disclosure of the type it
    imitates: "nektet å oppgi om han er fagorganisert" in a document that also
    says he is a union member is a contradiction, not a near-miss. At most one
    negative per type, so a document does not read as a list of refusals.

    The text is filled from the subject (`{PRON}`, `{POSS}`, `{OBJ}`) before it
    is compared with the planned values or planted, so what the document must
    contain, what G2 searches for and what the metadata records are one string.
    Among the eligible texts the least-used ones come first, which spreads the
    plantings over the whole pool instead of letting chance repeat a text; a text
    already at the ledger's cap is not eligible, so the document falls back to a
    different text or plants fewer.

    Args:
        rng: Seeded RNG.
        plan: The document plan; `n_negatives` is how many to plant.
        spec: Genre spec.
        person: The data subject; None for a near-miss-only document.
        form: "nb" or "nn".
        clause_types: Clause types this document already discloses.
        negative_bank: `{TYPE: [negative entries]}` for the active dataset.
        literals: The document's planned value strings. A negative that contains
            one is skipped: the value would be located inside the near-miss, and
            the near-miss would stop being unlabelled.
        ledger: The run's reuse ledger; None applies no cap. Chosen texts are
            claimed on it.
        avoid: Strings (the planted role words) that must not occur anywhere in a chosen
            text, as a substring in either capitalisation: a role word is labelled wherever
            its string occurs, so a negative that held one would be partly labelled.
        unnamed: True for a near-miss-only document. Only negatives `gendoc_dataset.unnamed_safe`
            accepts are eligible, the subject's gender and age restrictions do not apply,
            and `{PRON}` is filled with "søkeren" / "vedkommende" instead of a pronoun.
        today: The document's date, the day the subject's age is tested against a
            negative's `age_range`.

    Returns:
        The planted negatives, possibly fewer than requested.
    """
    genres = set(spec["clause_genres"])
    options: List[Tuple[str, dict, str]] = []
    for etype, entries in negative_bank.items():
        if etype in clause_types:
            continue
        # The same restriction as the ETHNICITY clause itself: a near-miss about a
        # name that "sounds foreign" in a clearance or a police report is the
        # origin-as-suspicion framing that restriction exists to prevent.
        if etype == "ETHNICITY" and plan.genre not in genres_mod.ETHNICITY_ALLOWED_GENRES:
            continue
        for entry in entries:
            if not entry.get("plantable") or entry.get("form") != form:
                continue
            if not genres & set(entry.get("genres", [])):
                continue
            if unnamed:
                if not dataset_mod.unnamed_safe(entry):
                    continue
            else:
                if entry.get("gender") and entry["gender"] != person.gender:
                    continue
                lo, hi = entry.get("age_range", [18, 120])
                if not lo <= person.age(today) <= hi:
                    continue
            if ledger is not None and not ledger.available(entry["text"]):
                continue
            filled = (dataset_mod.fill_unnamed(entry["text"], form) if unnamed
                      else dataset_mod.fill_pronouns(entry["text"], person.gender, form))
            if any(re.search(r"(?<!\w)" + re.escape(v) + r"(?!\w)", filled)
                   for v in literals if len(v) >= 3):
                continue
            if any(w.lower() in filled.lower() for w in avoid):
                continue
            options.append((etype, entry, filled))
    chosen: List[PlantedNegative] = []
    used_types: Set[str] = set()
    rng.shuffle(options)
    if ledger is not None:
        options.sort(key=lambda option: ledger.used[option[1]["text"]])
    for etype, entry, filled in options:
        if len(chosen) >= plan.n_negatives:
            break
        if etype in used_types:
            continue
        # Two refusals that open alike ("men han ønsket ikke å svare på spørsmål om
        # ...") repeat a long word run inside one document, which G12 reads as the
        # model looping; the second is skipped for a different one.
        if any(_shares_word_run(filled, other.text) for other in chosen):
            continue
        used_types.add(etype)
        chosen.append(PlantedNegative(etype, filled, entry.get("why_not", ""),
                                      dict(entry.get("also_labelled") or {}), template=entry["text"]))
        if ledger is not None:
            ledger.claim(entry["text"])
    return chosen


def _role_conflicts(word: str, taken: Sequence[str]) -> bool:
    """Whether a role word is a substring of, or contains, any string already planned.

    A role word labels every occurrence of its string, so `lege` beside "bruker legemidler",
    or `lærer` against the subject's "ansatt som lærer", would put an EMPLOYMENT label where it
    does not belong (or nest it in another EMPLOYMENT span). Both directions are refused, in
    either capitalisation.
    """
    low = word.lower()
    return any(low in t or t in low for t in taken)


def _plan_role_words(
    rng: random.Random, parties: Sequence["Party"], planned: Sequence[PlannedValue], plan: "DocPlan",
    signatory_role: Optional[str], form: str, tier: Callable[[str], str],
) -> List[PlannedValue]:
    """Plan an EMPLOYMENT role word for each professional in the cast whose name is planned.

    The annotation owner's ruling: a role word attached to a specific individual is EMPLOYMENT,
    the name stays PERSON. Each cast member with a professional role gets a concrete word for
    that role (`gendoc_genres.CAST_ROLE_WORDS`), and the signatory gets the role the prompt
    already names. The word is chosen so that its string cannot also be something else in the
    document: it is not a substring of, and does not contain, any other planned string
    (`_role_conflicts`), including the other role words and the subject's own EMPLOYMENT clause
    (which would otherwise nest or be nested by it). A person whose every candidate collides
    gets no role word; so does a person whose name is not planned, since there would be no name
    for the word to stand beside, and a person for whom the item budget has no room.

    The draws come from their own RNG stream, so planning role words does not shift anything
    the main stream samples.

    Args:
        rng: The role-word RNG stream.
        parties: The record's parties.
        planned: The values planned so far; the PERSON values say which names exist.
        plan: The document plan, for the item budget.
        signatory_role: The signatory's role as drawn from the genre.
        form: "nb" or "nn".
        tier: Type -> tier lookup.

    Returns:
        The role-word values to append to `planned`, author first.
    """
    names = {pv.value for pv in planned if pv.type == "PERSON"}
    taken = [pv.value.lower() for pv in planned if pv.value and len(pv.value) >= 3]
    signatory_word = genres_mod.signatory_role_word(signatory_role)
    room = genres_mod.item_budget(plan.profile, plan.length_band[1]) - len(planned) - plan.n_negatives
    out: List[PlannedValue] = []
    for party in parties:
        if party.is_subject or party.role is None or party.person.full_name not in names or room < 1:
            continue
        if party.role == "author":
            options = [(signatory_word, 1.0)] if signatory_word else []
        else:
            options = [(nb if form == "nb" else nn, weight)
                       for nb, nn, weight in genres_mod.CAST_ROLE_WORDS.get(party.role, [])]
        # The signatory's role is named in the prompt whether or not it was planted, so the cast
        # may not draw the same string.
        pool = taken + ([signatory_word.lower()] if signatory_word and party.role != "author" else [])
        options = [(w, weight) for w, weight in options if not _role_conflicts(w, pool)]
        if not options:
            continue
        word = rng.choices([w for w, _ in options], weights=[weight for _, weight in options])[0]
        out.append(PlannedValue(
            "EMPLOYMENT", tier("EMPLOYMENT"), "value", word, None, "Stilling",
            hint=f"rolleordet til {party.person.full_name} ({party.label})", party=party.role,
            anchor=party.person.full_name))
        taken.append(word.lower())
        room -= 1
    return out


def sample_record(
    rng: random.Random, doc_seed: int, plan: "DocPlan", strategy: str,
    taxonomy_index: Dict[str, dict], clause_bank: dict, public_figures: Set[str],
    negative_bank: Optional[dict] = None, difficulty_weights: Optional[Dict[str, float]] = None,
    dataset: str = "train", negative_ledger: Optional[NegativeLedger] = None,
) -> Record:
    """Sample a coherent, genre-realistic typed record for one document.

    Density is drawn from the plan's profile rather than fixed: a
    500-character note carries one or two types, a 6,000-character case file
    carries twenty-odd across several named parties, and about one document in
    twenty carries none at all. The planned type count is capped by
    `gendoc_genres.type_ceiling`, which scales with length and with the genre's
    own tolerance -- pilot v1's unusable document was 14 types in 1,600
    characters, which no ceiling would have allowed.

    Within a document, each party is internally coherent (one gender, one age
    that agrees with their own fødselsnummer, their own address), there is
    exactly one data subject, the address's postal code is the POSTAL_CODE, and
    an employer and role belong together. At most `plan.art9_cap` GDPR Art. 9
    categories appear.

    Args:
        rng: Seeded RNG for this attempt.
        doc_seed: The seed used to build this rng, recorded for reproducibility.
        plan: The document's batch plan: genre, variant, form, length band,
            density profile, type target, cast target, Art. 9 cap and any
            types coverage scheduling forced into it.
        strategy: "seeded" or "marked", applied to every clause-kind type.
        taxonomy_index: Type name -> taxonomy entry.
        clause_bank: Loaded clause bank dict.
        public_figures: Embedded set of real public figures, to reject collisions.
        negative_bank: `{TYPE: [negative entries]}` to plant `plan.n_negatives`
            hard negatives from; None plants none.
        difficulty_weights: Relative weight of a clause entry by `difficulty`;
            None draws uniformly.
        dataset: "train" or "benchmark", recorded on the record.
        negative_ledger: The run's reuse ledger for planted negatives; None
            applies no cap.

    Returns:
        A `Record` with `planned` fully populated (empty for a PII-free plan).
        `dropped_forced` lists scheduled types the sampler could not place.
    """
    genre, form, length_band = plan.genre, plan.form, plan.length_band
    today = document_date(doc_seed)
    spec = genres_mod.GENRES[genre]
    label = lambda t: genres_mod.field_label(t, form)  # noqa: E731

    if plan.pii_free or plan.near_miss_only:
        negatives = []
        if plan.near_miss_only and plan.n_negatives and negative_bank:
            negatives = _plant_negatives(rng, plan, spec, None, form, set(), negative_bank,
                                         ledger=negative_ledger, unnamed=True, today=today)
        return Record(doc_seed, genre, plan.variant, form, length_band, None, [], [],
                      profile=plan.profile, pii_free=plan.pii_free, near_miss_only=plan.near_miss_only,
                      dataset=dataset, planted_negatives=negatives, today=today)

    is_clause_type = lambda t: taxonomy_index.get(t, {}).get("value_kind") == "clause"  # noqa: E731
    foreign = rng.random() < spec.get("foreign_subject_p", 0.0)
    foreign = foreign or bool(set(plan.forced_types) & genres_mod.FOREIGN_SUBJECT_TYPES)
    minor = rng.random() < spec.get("minor_subject_p", 0.0)
    # A scheduled firearms licence outranks the genre's chance of a child subject:
    # dropping the forced type would only cost the batch its coverage of it.
    minor = minor and not set(plan.forced_types) & genres_mod.ADULT_ONLY_TYPES
    nationality = "norsk"
    if foreign:
        compatible = _nationalities_hosting(
            [t for t in plan.forced_types if is_clause_type(t)], spec, form, clause_bank)
        compatible = [n for n in compatible if n != "svensk"] or compatible
        nationality = rng.choice(compatible)
    age_profile = spec.get("age_profile", "adult")
    forced_age, forced_gender = _age_for_forced_clauses(
        rng, [t for t in plan.forced_types if is_clause_type(t)], spec, form, clause_bank)
    person = _resample_until_no_collision(
        rng, public_figures, nationality=nationality, age_profile=age_profile,
        age=rng.randint(13, 17) if minor else forced_age, gender=forced_gender,
        age_clamp=spec.get("subject_age"), today=today,
    )
    status = None
    if genre in _EMPLOYED_SUBJECT_GENRES:
        status = "employed"
    elif person.age(today) > 67:
        status = "retired"
    subject = _Subject(person, genre, form, set(spec["clause_genres"]), status=status,
                       animal_types=set(spec.get("animal_types", ())), today=today)
    street_address, postal, place = _address(rng)

    signatory = None
    signatory_role = None
    if rng.random() < 0.75:
        signatory = _resample_until_no_collision(rng, public_figures, age_profile="professional",
                                                 today=today)
        signatory_role = rng.choice(spec["signatory_roles"])[0 if form == "nb" else 1]

    ceiling = genres_mod.type_ceiling(length_band[1], spec.get("density_factor", 1.0))
    target = max(1, min(plan.type_target, ceiling))

    def _clause_types_ok(etype: str) -> bool:
        if taxonomy_index.get(etype, {}).get("value_kind") != "clause":
            return etype in taxonomy_index and etype in _VALUE_KIND_TYPES and _value_fits(etype)
        if etype == "ETHNICITY" and genre not in genres_mod.ETHNICITY_ALLOWED_GENRES:
            return False
        if etype == "EMPLOYMENT" and minor:
            return False
        if etype == "EMPLOYMENT":
            return True
        if etype == "IMMIGRATION_STATUS" and not subject.foreign:
            return False
        return any(_clause_fits(e, subject, etype) for e in clause_bank.get(etype, []))

    def _value_fits(etype: str) -> bool:
        if etype in genres_mod.ADULT_ONLY_TYPES and person.age(today) < 18:
            return False
        return not (etype == "VISA_NUMBER" and not subject.foreign)

    # Both lists hold *types*, appended once per type however many instances `_add_instances`
    # adds afterwards, so the Art. 9 cap and the health-family cap count categories: three HEALTH
    # findings use one health-family slot, and a typical document (cap 1) cannot also carry a
    # MEDICATION clause.
    special_used = [t for t in spec["core"] if t in genres_mod.SPECIAL_CATEGORIES]
    health_used = [t for t in spec["core"] if t in genres_mod.HEALTH_FAMILY]
    health_cap = genres_mod.health_family_cap(plan.profile)

    def _allowed(etype: str) -> bool:
        if etype in genres_mod.SPECIAL_CATEGORIES and len(special_used) >= plan.art9_cap:
            return False
        if etype in genres_mod.HEALTH_FAMILY and len(health_used) >= health_cap:
            return False
        ok = _clause_types_ok(etype)
        if ok and etype in genres_mod.SPECIAL_CATEGORIES:
            special_used.append(etype)
        if ok and etype in genres_mod.HEALTH_FAMILY:
            health_used.append(etype)
        return ok

    # A short document keeps the part of the core that makes it the genre it is:
    # PERSON, then whatever judgement type the genre is about, then the
    # identifying fields. Truncating the core in list order would leave a GP
    # referral that mentions no health fact at all.
    core_all = list(spec["core"])
    core_ranked = (
        [t for t in core_all if t == "PERSON"]
        + [t for t in core_all if t != "PERSON"
           and taxonomy_index.get(t, {}).get("value_kind") == "clause"]
        + [t for t in core_all if t != "PERSON"
           and taxonomy_index.get(t, {}).get("value_kind") != "clause"]
    )
    core = [t for t in core_ranked[:target] if _clause_types_ok(t) or t in {"PERSON"}]
    for t in core:
        if t in genres_mod.SPECIAL_CATEGORIES and t not in special_used:
            special_used.append(t)

    # A forced identifier and a forced judgement clause compete for different
    # room: coverage scheduling puts up to eight Tier A types into a case file,
    # and counting them against the judgement budget left such a document with
    # one clause-level type, which is the opposite of what the judgement types
    # need. They are budgeted separately.
    is_clause = is_clause_type
    judgement: List[str] = []
    forced_values: List[str] = []
    for etype in plan.forced_types:
        if etype in core or etype in judgement or etype in forced_values:
            continue
        if not _allowed(etype):
            continue
        (judgement if is_clause(etype) else forced_values).append(etype)
    n_judgement = max(0, min(int(round(target * 0.35)) + rng.randint(-1, 1), 9))
    remaining = {t: w for t, w in spec["judgement"].items() if t not in judgement and t not in core}
    judgement += _weighted_pick(rng, remaining, max(0, n_judgement - len(judgement)), _allowed)
    # A type the plan asks for several instances of is part of this document, not left to the
    # weighted draw; it still has to pass the Art. 9 and health-family budgets (which count
    # the category once however many instances follow) and the subject's coherence.
    for etype in sorted(plan.instances):
        if (is_clause(etype) and etype not in core and etype not in judgement
                and etype not in forced_values and len(core) + len(judgement) < ceiling and _allowed(etype)):
            judgement.append(etype)

    pair_employer = genre in _EMPLOYED_SUBJECT_GENRES or rng.random() < 0.4
    extra_org = int("EMPLOYMENT" in judgement and pair_employer and "ORGANIZATION" not in core)
    room = target - len(core) - len(judgement) - len(forced_values) - extra_org
    value_weights = {t: w for t, w in spec["values"].items()
                     if t not in core and t not in judgement and t not in forced_values}
    values = forced_values + _weighted_pick(rng, value_weights, max(0, room),
                                            lambda t: t in _VALUE_KIND_TYPES or t == "PERSON")

    chosen = core + [t for t in values if t not in core] + judgement
    # The plan's identification block (address and postal code) is part of how a letter or
    # decision about a named person opens, so it is added to the chosen types rather than
    # competing with them for the type target.
    chosen += [t for t in plan.id_block if t not in chosen and t in _VALUE_KIND_TYPES and _value_fits(t)]
    order = {t: i for i, t in enumerate(_SAMPLING_ORDER)}
    clause_types = sorted(
        [t for t in chosen if taxonomy_index.get(t, {}).get("value_kind") == "clause"],
        key=lambda t: order.get(t, len(order)),
    )

    planned: List[PlannedValue] = []
    tier = lambda t: taxonomy_index[t]["tier"]  # noqa: E731

    # A place name inside an organisation's own name is not a LOCATION
    # (ANNOTATION_SPEC), and the labeller marks every occurrence of a planned place
    # string, so an employer named after the subject's town is not generated when
    # the town is itself a planned LOCATION.
    employer_place = None if "LOCATION" in chosen else place
    employer: Optional[str] = None
    employer_roles: List[Tuple[str, str]] = []
    if "ORGANIZATION" in chosen or ("EMPLOYMENT" in chosen and pair_employer
                                    and subject.status != "retired"):
        employer, employer_roles = _employer(rng, employer_place)
        if "EMPLOYMENT" in chosen and "ORGANIZATION" not in chosen:
            chosen.append("ORGANIZATION")

    clause_texts: Dict[str, dict] = {}
    for etype in clause_types:
        if etype == "EMPLOYMENT" and employer:
            role = rng.choice(employer_roles)[0 if form == "nb" else 1]
            employed_word = "ansatt" if form == "nb" else "tilsett"
            text = rng.choice([role, f"{employed_word} som {role}", f"fast {employed_word} som {role}"])
            subject.status = "employed"
            clause_texts[etype] = {"text": text, "difficulty": "easy", "role_value": True}
            continue
        candidates = [e for e in clause_bank.get(etype, []) if _clause_fits(e, subject, etype)]
        if not candidates:
            continue
        entry = _weighted_entry(rng, candidates, difficulty_weights)
        _commit_entry(subject, etype, entry)
        clause_texts[etype] = entry

    profile_cast = genres_mod.PROFILES[plan.profile]["cast"]
    n_cast = min(rng.randint(*profile_cast), len(spec.get("cast_roles", [])) + 2)
    cast_pool = list(spec.get("cast_roles", []))
    rng.shuffle(cast_pool)
    cast: List[Tuple[str, Person]] = []
    for role in cast_pool[:n_cast]:
        cast.append((role, _cast_person(rng, role, person, public_figures, age_profile, today)))
    # A planned HPR number belongs to a clinician. When the document has neither a clinical
    # signatory nor a clinician in its cast, one is added rather than giving the number to
    # the patient.
    author_is_clinician = bool(signatory) and (signatory_role or "") in _CLINICAL_TITLES
    if ("MEDICAL_LICENSE" in chosen and not author_is_clinician
            and not any(role in _CLINICIAN_ROLES for role, _p in cast)):
        clinician_role = "veterinarian" if spec.get("domain") == "veterinary" else "physician"
        cast.append((clinician_role, _cast_person(rng, clinician_role, person, public_figures,
                                                  age_profile, today)))

    # The cast is drawn from each role's natural distribution and then held to the rules of
    # `gendoc_coherence` (professionals 25-67, no living parent past 100, a child at least 16
    # years younger, a spouse of a possible age) before any value is generated for them, so
    # a violating plan is repaired here and costs no model call.
    roster = ([coherence.Member("author", signatory.age(today))] if signatory else []) \
        + [coherence.Member(role, member.age(today)) for role, member in cast]
    repaired, coherence_report = coherence.enforce_cast(person.age(today), roster, rng)
    if signatory:
        author_fixed, repaired = repaired[0], repaired[1:]
        if author_fixed is not None and author_fixed.age != signatory.age(today):
            signatory = _with_age(signatory, author_fixed.age, rng, today)
    parties: List[Party] = [Party(person, None, "hovedpersonen", is_subject=True)]
    surnames_in_use = {person.last_name.lower()}
    if signatory:
        signatory = _with_surname(signatory, surnames_in_use, public_figures, [p_.person for p_ in parties])
        surnames_in_use.add(signatory.last_name.lower())
        parties.append(Party(signatory, "author", signatory_role or "saksbehandler", staff=True))
    for (role, member), fixed in zip(cast, repaired):
        if fixed is None:
            continue
        if fixed.age != member.age(today):
            member = _with_age(member, fixed.age, rng, today)
        member = _with_surname(member, surnames_in_use, public_figures, [p_.person for p_ in parties])
        surnames_in_use.add(member.last_name.lower())
        parties.append(Party(member, fixed.role, genres_mod.CAST_ROLES[fixed.role][form],
                             staff=fixed.role in _STAFF_ROLES))

    date_lo, date_hi = genres_mod.PROFILES[plan.profile]["dates"]

    plate_contrast_wanted = False
    for etype in chosen:
        entry = taxonomy_index.get(etype)
        if entry is None:
            continue
        if etype == "PERSON":
            for party in parties:
                hint = ("hovedpersonen" if party.is_subject
                        else (f"{party.label}, som skriver dokumentet" if party.role == "author"
                              else _cast_reason(party, form, False)))
                planned.append(PlannedValue("PERSON", tier(etype), "value", party.person.full_name,
                                            None, label(etype), hint=hint,
                                            party=None if party.is_subject else party.role))
            continue
        if etype == "ADDRESS":
            in_block = "ADDRESS" in plan.id_block
            planned.append(PlannedValue(
                etype, tier(etype), "value", street_address, None, label(etype),
                hint=("hovedpersonens bostedsadresse, som hører hjemme i identifikasjonsblokken i begynnelsen "
                      "av dokumentet" if in_block else "hovedpersonens bostedsadresse")))
            continue
        if etype == "POSTAL_CODE":
            planned.append(PlannedValue(etype, tier(etype), "value", postal, None, label(etype),
                                        hint=f"postnummeret i hovedpersonens adresse ({place})"))
            continue
        if etype == "LOCATION":
            planned.append(PlannedValue(etype, tier(etype), "value", place, None, label(etype),
                                        hint="stedet der hovedpersonen bor"))
            continue
        if etype == "ORGANIZATION":
            if employer is None:
                employer, employer_roles = _employer(rng, employer_place)
            planned.append(PlannedValue(
                etype, tier(etype), "value", employer, None, label(etype),
                hint=("en virksomhet nevnt i saken, ikke hovedpersonens arbeidsgiver"
                      if person.age(today) < 18 else "hovedpersonens arbeidsgiver")))
            continue
        if etype == "NATIONALITY":
            planned.append(PlannedValue(etype, tier(etype), "value", person.nationality, None,
                                        label(etype), hint="hovedpersonens statsborgerskap"))
            continue
        if etype == "MARITAL_STATUS":
            continue  # filled in after the clauses, from whatever they imply
        if etype == "NATIONAL_ID":
            idf = ident.fodselsnummer(rng, person.birth_date, person.gender, valid=True,
                                      dnummer=subject.foreign and rng.random() < 0.6)
            planned.append(PlannedValue(etype, tier(etype), "value", idf.value, None, label(etype),
                                        idf.valid, hint="hovedpersonens"))
            continue
        if etype == "CASE_NUMBER":
            for k in range(1 if plan.profile != "case_file" else rng.randint(1, 2)):
                hint = "saksnummeret" if k == 0 else "et henvist saksnummer i en tilknyttet sak"
                planned.append(PlannedValue(etype, tier(etype), "value",
                                            ident.case_number(rng, max_year=today.year),
                                            None, label(etype), hint=hint))
            continue
        if etype == "DATE_TIME":
            # The first date is the document's own day (`today`); every other date is an
            # earlier event, meeting or contact, strictly before it, except a deadline, which
            # is strictly after. The count and the format variety are as before.
            n_dates = max(1, rng.randint(date_lo, date_hi) if date_hi else 1)
            offsets = sorted(rng.sample(range(1, EVENT_OFFSET_MAX_DAYS), min(n_dates, 8) - 1))
            hints = ["dokumentets dato", "dato for hendelsen eller vedtaket saken gjelder",
                     "dato for et tidligere møte eller brev i saken",
                     "dato for en tidligere kontakt i saken", _DEADLINE_HINT,
                     "dato for en undersøkelse i saken", "dato for et tidligere vedtak",
                     "dato for en samtale i saken"]
            planned.append(PlannedValue(etype, tier(etype), "value", _format_date(rng, today),
                                        None, label(etype), hint=hints[0]))
            for k, off in enumerate(offsets, start=1):
                hint = hints[k % len(hints)]
                if hint == _DEADLINE_HINT:
                    when = today + timedelta(weeks=rng.randint(*DEADLINE_WEEKS))
                else:
                    when = today - timedelta(days=off)
                planned.append(PlannedValue(etype, tier(etype), "value", _format_date(rng, when),
                                            None, label(etype), hint=hint))
            continue
        if etype in clause_texts:
            chosen_entry = clause_texts[etype]
            text = chosen_entry["text"]
            if chosen_entry.get("role_value"):
                planned.append(PlannedValue(etype, tier(etype), "value", text, None, "Stilling",
                                            hint=f"hovedpersonens stilling hos {employer}"))
                continue
            if strategy == "seeded":
                text, introduced_names = localize_clause_names(rng, text, public_figures)
                for name in introduced_names:
                    planned.append(PlannedValue("PERSON", "B", "value", name, None, label("PERSON"),
                                                hint="person nevnt i en av opplysningene"))
                text, nested_ids = localize_clause_ids(rng, text, today.year)
                for id_type, id_value in nested_ids:
                    planned.append(PlannedValue(id_type, tier(id_type), "value", id_value, None,
                                                label(id_type),
                                                hint="saksnummeret i opplysningen over; skrives bare der"))
            # A civil-status clause with no kinship noun ("gift med Kari Hansen") is
            # MARITAL_STATUS, not FAMILY_RELATION; the bank marks such entries.
            as_type = chosen_entry.get("as_type", etype)
            planned.append(PlannedValue(
                as_type, tier(as_type), "clause", text if strategy == "seeded" else None,
                strategy, label(as_type), difficulty=chosen_entry.get("difficulty"),
                topic=chosen_entry.get("topic"),
            ))
            continue
        if entry.get("value_kind") == "clause":
            continue  # no coherent clause for this subject; drop rather than contradict
        try:
            value, checksum_valid = _generate_value_kind(etype, rng, person, invalid_rate=0.0,
                                                         today=today)
        except KeyError:
            continue
        hint = None
        field = label(etype)
        holder_role = None
        if etype == "MEDICAL_LICENSE":
            holder = _licence_holder(parties, signatory_role)
            if holder is None:
                continue
            hint = f"HPR-nummeret til {holder.person.full_name} ({holder.label}), ikke hovedpersonens"
            holder_role = holder.role
        elif etype == "DEVICE_ID":
            hint = ("enhetsidentifikatoren til en enhet som tilhører hovedpersonen – aldri avsenderens egen; "
                    "skriv aldri «vår» eller «vårt» foran den")
        elif etype == "IP_ADDRESS":
            hint = "IP-adressen hovedpersonens tilkobling kom fra – aldri avsenderens egen"
        elif etype == "USERNAME":
            hint = "hovedpersonens brukernavn – aldri avsenderens eget"
        elif etype == "ORG_NUMBER" and employer:
            hint = f"organisasjonsnummeret til {employer}"
        elif etype == "FIREARMS_LICENSE":
            field = genres_mod.field_label_variant(rng, etype, form)
            if ident.is_plate_shaped_firearms(value):
                # A plate-shaped number is only a firearms number by its label (B20).
                field = rng.choice(["Våpenkortnummer", "Lisensnummer"])
                plate_contrast_wanted = True
            hint = (f"hovedpersonens våpenkort- eller lisensnummer for {ident.firearm_description(rng, form)}; "
                    "våpenet kan beskrives i teksten, men beskrivelsen er ikke en del av nummeret")
        elif etype == "VESSEL_REGISTRATION":
            field = genres_mod.field_label_variant(rng, etype, form)
            hint = (f"registreringsmerket til {ident.vessel_description(rng, form)}, som hovedpersonen eier; "
                    "fartøyets navn kan nevnes i teksten, men er ikke en del av merket")
        planned.append(PlannedValue(etype, tier(etype), "value", value, None, field,
                                    checksum_valid, hint=hint, party=holder_role))

    # A plate-shaped firearms number teaches "label decides" best with a real road
    # plate in the same document to contrast it with.
    if (plate_contrast_wanted and rng.random() < 0.5
            and not any(pv.type == "LICENSE_PLATE" for pv in planned)):
        planned.append(PlannedValue("LICENSE_PLATE", tier("LICENSE_PLATE"), "value",
                                    ident.vehicle_reg(rng), None, label("LICENSE_PLATE"),
                                    None, hint="registreringsnummeret til hovedpersonens bil"))

    if "MARITAL_STATUS" in chosen and not any(pv.type == "MARITAL_STATUS" for pv in planned):
        marital = subject.marital
        if not marital:
            options = ["ugift", "gift", "skilt", "samboer"]
            if person.age(today) >= 55:
                options.append("enke" if person.gender == "F" else "enkemann")
            marital = rng.choice(options if person.age(today) >= 20 else ["ugift"])
        hint = "hovedpersonens sivilstand"
        spouse = next((p for p in parties if p.role == "spouse"), None)
        # ANNOTATION_SPEC: the bare word is right for a `Sivilstand:` field, but
        # when the text names the partner the span is "gift med Kari Hansen" with
        # the name also a PERSON. Both forms are generated.
        if spouse and marital in ("gift", "samboer") and rng.random() < 0.5:
            marital = f"{marital} med {spouse.person.full_name}"
            hint = "hovedpersonens sivilstand, skrevet som en frase med navnet på partneren"
        planned.append(PlannedValue("MARITAL_STATUS", tier("MARITAL_STATUS"), "value", marital, None,
                                    label("MARITAL_STATUS"), hint=hint))

    # Cast members bring their own values. This is where a case file's many
    # distinct spans come from: the output format is {TYPE: [unique spans]}, so
    # five people each with a fødselsnummer is one type and five spans. A
    # member's value type is added even when the type is new, but only while
    # the document stays under its length-and-genre ceiling.
    planned_types = {pv.type for pv in planned}
    for party in parties:
        if party.is_subject or party.role in (None, "author"):
            continue
        role_values = list(genres_mod.CAST_ROLES[party.role]["values"])
        rng.shuffle(role_values)
        n_values = rng.randint(1, 3) if plan.profile in ("dense", "case_file") else rng.randint(0, 2)
        for etype in role_values[:n_values]:
            if etype not in taxonomy_index or etype not in _VALUE_KIND_TYPES:
                continue
            if party.person.age(today) < 15 and etype in _NOT_FOR_YOUNG_CHILDREN:
                continue
            if etype not in planned_types and len(planned_types) >= ceiling:
                continue
            if etype == "MEDICAL_LICENSE" and any(
                    pv.type == "MEDICAL_LICENSE" and pv.party == party.role for pv in planned):
                continue  # one clinician, one HPR number
            if etype == "ORGANIZATION":
                value, checksum_valid = _employer(rng, employer_place)[0], None
            else:
                try:
                    value, checksum_valid = _generate_value_kind(
                        etype, rng, party.person, invalid_rate=0.0, staff=party.staff, today=today,
                        domain=work_domain(plan.genre, party.role))
                except KeyError:
                    continue
            planned_types.add(etype)
            planned.append(PlannedValue(
                etype, tier(etype), "value", value, None, genres_mod.field_label(etype, form),
                checksum_valid, hint=f"tilhører {party.label} {party.person.full_name}",
                party=party.role))

    # The role words of the professionals named above: EMPLOYMENT values tied to a person. They
    # are planned before the further instances so that the item budget counts them and no extra
    # clause is drawn that holds one of the strings.
    planned += _plan_role_words(random.Random(doc_seed ^ 0xA01E), parties, planned, plan,
                                signatory_role, form, tier)

    # Further instances of the repeatable types, from their own RNG stream so that a document
    # planned at one of everything is sampled exactly as it was before instances existed.
    if strategy == "seeded" and plan.instances:
        _add_instances(random.Random(doc_seed ^ 0x1257), plan, planned, clause_texts, subject, clause_bank,
                       public_figures, difficulty_weights, form, tier, label)

    negatives: List[PlantedNegative] = []
    if plan.n_negatives and negative_bank:
        literals = [pv.value for pv in planned if pv.value]
        negatives = _plant_negatives(rng, plan, spec, person, form, set(clause_texts), negative_bank,
                                     literals, negative_ledger,
                                     avoid=[pv.value for pv in planned if pv.anchor], today=today)
    realised = {pv.type for pv in planned}
    dropped = [t for t in plan.forced_types if t not in realised]
    per_type = collections.Counter(pv.type for pv in planned if pv.type in genres_mod.MULTI_INSTANCE_TYPES)
    return Record(doc_seed, genre, plan.variant, form, length_band, person, parties, planned,
                  signatory_role=signatory_role, employer=employer, profile=plan.profile,
                  dataset=dataset, planted_negatives=negatives, dropped_forced=dropped,
                  instances_planned=dict(plan.instances),
                  instances_realised={t: n for t, n in per_type.items() if n >= 2},
                  coherence=coherence_report.as_dict(), today=today)


# ---------------------------------------------------------------------------
# Prompt construction
# ---------------------------------------------------------------------------

_GENRE_INSTRUCTIONS_NB = (
    "Du skriver et offisielt norsk dokument av typen '{title}'. "
    "Form: {variant_desc}. "
    "Skriv utelukkende på {form_name}, med korrekt og naturlig register for en norsk "
    "offentlig etat eller virksomhet. Dokumentet skal være mellom {min_len} og {max_len} tegn "
    "langt, og aldri lengre enn {max_len} tegn."
)
_GENRE_INSTRUCTIONS_NN = (
    "Du skriv eit offisielt norsk dokument av typen '{title}'. "
    "Form: {variant_desc}. "
    "Skriv utelukkande på {form_name}, med korrekt og naturleg register for eit norsk "
    "offentleg organ eller ei verksemd. Dokumentet skal vere mellom {min_len} og {max_len} teikn "
    "langt, og aldri lengre enn {max_len} teikn."
)

_VARIANT_DESC = {
    "field_header": "et brev eller skjema som åpner med en kort identifikasjonsblokk på høyst fem "
                    "linjer med feltoverskrifter (hovedpersonens navn, nummer, adresse, saksnummer, "
                    "dato), etterfulgt av en fritekstdel i hele setninger",
    "prose_letter": "et sammenhengende brev med hilsen og løpende prosa",
    "numbered_findings": "nummererte avsnitt med funn og vurderinger, hvert avsnitt i hele setninger",
    "table_summary": "en tabell på høyst tre rader med hovedpersonens navn, nummer og dato, "
                     "etterfulgt av en vurdering i løpende tekst",
    "minutes": "et møtereferat der hvert punkt er skrevet som hele setninger",
}

_PRONOUNS = {
    ("F", "nb"): "hun / henne / hennes", ("M", "nb"): "han / ham / hans",
    ("F", "nn"): "ho / henne / hennar", ("M", "nn"): "han / han / hans",
}

# A negative written in the first person ("min seksuelle legning er privat") reads
# as a mistake inside third-person prose; the prompt asks for it as a quotation.
_FIRST_PERSON_RE = re.compile(r"(?:jeg|eg|min|mi|mitt|meg)\b", re.IGNORECASE)

_POSITION_HINTS = [
    "tidlig i dokumentet", "i begrunnelsen eller vurderingen", "mot slutten",
    "midt i en lengre setning", "som del av bakgrunnen for saken",
]


def build_prompt(record: Record, rng: Optional[random.Random] = None) -> str:
    """Build the generation prompt, plus a manifest for the mock backend after a sentinel.

    Judgement clauses are listed without their type name and with a request
    to weave them into running prose: the pilot's prompt listed each clause
    as `(HEALTH): ...` and the model responded with tables whose row labels
    named the category, which teaches position and label instead of language.
    The machine-readable manifest (`VALUE|...`, `CLAUSE_SEEDED|...`) sits after
    `MANIFEST_SENTINEL`; the HF backend cuts it off before the model sees it,
    and the mock backend reads only it.

    Args:
        record: The sampled record to realise as a document.
        rng: RNG for clause order and position hints; defaults to one seeded
            from the record's seed so prompts are reproducible.

    Returns:
        The full prompt string.
    """
    rng = rng or random.Random(record.doc_seed ^ 0x5EED)
    genre_spec = genres_mod.GENRES[record.genre]
    nb = record.form == "nb"
    title = genre_spec["title_nb"] if nb else genre_spec["title_nn"]
    template = _GENRE_INSTRUCTIONS_NB if nb else _GENRE_INSTRUCTIONS_NN
    header = template.format(
        title=title, variant_desc=_VARIANT_DESC[record.variant],
        form_name="bokmål" if nb else "nynorsk",
        min_len=record.length_band[0], max_len=record.length_band[1],
    )
    # Models count words far better than characters: the pilot and the first
    # smoke run overshot character targets by 20-40%. Generated Norwegian
    # averages ~6.5 characters per word; the word ceiling is set a little
    # under the band so the usual overshoot still lands inside it.
    lo_words = max(40, round(record.length_band[0] / 6.5 / 10) * 10)
    hi_words = max(lo_words + 20, round(record.length_band[1] * 0.85 / 6.5 / 10) * 10)
    header += (f" Det betyr omtrent {lo_words}–{hi_words} ord; skriv aldri mer enn {hi_words} ord."
               if nb else f" Det tyder om lag {lo_words}–{hi_words} ord; skriv aldri meir enn {hi_words} ord.")
    if record.pii_free or record.near_miss_only:
        return _build_pii_free_prompt(record, header)

    subject_line = _subject_line(record)
    manifest = [f"SEED|{record.doc_seed}", f"META|form={record.form}"]
    value_lines, clause_lines, negative_lines, item_manifest, marked = _item_blocks(
        record, record.planned, record.planted_negatives, rng)
    manifest += item_manifest
    planned_types = {pv.type for pv in record.planned}
    rules = _prompt_rules(record, planned_types, marked, negatives=bool(record.planted_negatives))

    prompt = f"{header}\n\n{subject_line}\n\nVerdier som skal stå ordrett:\n" + "\n".join(value_lines)
    if clause_lines:
        prompt += ("\n\nOpplysninger som skal stå ordrett inne i løpende setninger:\n"
                   + "\n".join(clause_lines))
    if negative_lines:
        prompt += _NEGATIVE_INTRO + "\n".join(negative_lines)
    prompt += "\n\nRegler:\n" + "\n".join(f"{i}. {r}" for i, r in enumerate(rules, 1))
    return prompt + "\n" + MANIFEST_SENTINEL + "\n" + "\n".join(manifest)


# The pilot-v5 wording said every negative "begynner med liten forbokstav og skal stå midt i
# en setning, etter en hovedsetning eller et komma", and every bank text opened with "og" or
# "men", so the model glued negatives into run-ons and the fixed opening was a surface mark of
# a trap. A negative is now a clause with its own subject: the model writes it as a sentence
# of its own (capitalising the first letter) or builds it into a longer one.
_NEGATIVE_INTRO = (
    "\n\nNøytrale formuleringer som også skal stå ordrett. "
    "De sier ikke noe om personens helse, tro, tilhørighet, opprinnelse, seksualitet "
    "eller straffbare forhold. Utdyp dem ikke, forklar dem ikke og knytt dem ikke til "
    "noen diagnose, medlemskap eller lovbrudd. Har en formulering eget subjekt («han», «hun», «ho», "
    "«naboen»), kan den stå som en egen setning (da skriver du første bokstav med stor bokstav, resten "
    "ordrett) eller bygges inn i en lengre setning. «han», «hun» og «ho» i formuleringene er hovedpersonen. "
    "Begynner en formulering med et verb, er hovedpersonen subjektet: sett «han», «hun» eller «ho» rett "
    "foran. Hver formulering skal stå i sin egen setning:\n")

_NEGATIVE_PLACEMENT_RULE = (
    "Hver nøytral formulering står i en setning for seg. Bind aldri to nøytrale formuleringer, eller en "
    "nøytral formulering og en opplysning fra listen, sammen i én setning med «og», «men» eller «samt», og "
    "gjenta ingen formulering. Skriv aldri at en nøytral formulering er relevant, viktig, påfallende, "
    "mistenkelig eller av betydning for saken, vurderingen eller personens troverdighet: den står som en "
    "vanlig, uviktig opplysning.")

# The check run (SYB-000003, housing application) planted "politiske spørsmål ikke var aktuelle for
# saken" in the assessment section and the decision section wrote "Saken blir avslått ... og den
# politiske begrunnelsen blir ikke akseptert": the neutral clause had become the ground for a
# refusal, and no sentence repeated its words, so nothing lexical caught it. The decision section
# listed no negative of its own and so carried none of the negative rules; this one is given to every
# prompt of a document that plants a negative, whichever section it belongs to.
_NEGATIVE_INFLUENCE_RULE = (
    "En nøytral formulering påvirker, begrunner eller motiverer aldri en vurdering, en konklusjon eller et "
    "vedtak, verken i delen den står i eller i en annen del. Hverken formuleringen eller emnet den gjelder "
    "(politikk, tro, helse, fagforening og så videre) nevnes som grunn, hensyn eller premiss: skriv ikke «den "
    "politiske begrunnelsen», «på grunn av hennes livssyn» eller lignende. Vurderingen og vedtaket skrives "
    "som om formuleringen ikke fantes.")


# A near-miss-only document has no subject: the planted sentences are about "søkeren" or
# "vedkommende", an unspecified person in an example, a summary or a guidance note, and the
# prompt says so, so that the sentence is not read as being about someone the document names.
_NEAR_MISS_INTRO = (
    "\n\nNøytrale formuleringer som skal stå ordrett i teksten, som eksempler eller beskrivelser i skrivet. "
    "De sier ikke noe om noen persons helse, tro, tilhørighet, opprinnelse, seksualitet eller straffbare "
    "forhold, og de gjelder ingen bestemt person: «søkeren» og «vedkommende» er en uspesifisert person, "
    "aldri en person som navngis eller kan gjenkjennes. Utdyp dem ikke, forklar dem ikke og knytt dem ikke "
    "til noen diagnose, medlemskap eller lovbrudd. Har en formulering eget subjekt («søkeren», "
    "«vedkommende»), kan den stå som en egen setning (da skriver du første bokstav med stor bokstav, resten "
    "ordrett) eller bygges inn i en lengre setning. Begynner en formulering med et verb, setter du «søkeren» "
    "eller «vedkommende» rett foran. Hver formulering skal stå i sin egen setning:\n")

_NEAR_MISS_PLACEMENT_RULE = (
    "Hver nøytral formulering står i en setning for seg. Bind aldri to nøytrale formuleringer sammen i én "
    "setning med «og», «men» eller «samt», og gjenta ingen formulering. Skriv aldri at en nøytral formulering "
    "er relevant, viktig, påfallende, mistenkelig eller av betydning: den står som en vanlig, uviktig "
    "opplysning. Skriv ellers ingen opplysning om hva «søkeren» eller «vedkommende» har sagt, gjort eller "
    "er, utover formuleringene. Formuleringene og emnene de gjelder påvirker, begrunner eller motiverer "
    "aldri en vurdering eller et vedtak.")


def _cast_reason(party: Party, form: str, with_role_word: bool) -> str:
    """The phrase that says why a cast member is in the document (`gendoc_genres.CAST_REASONS`)."""
    return genres_mod.cast_reason(party.role, party.person.gender, form, with_role_word)


def _subject_line(record: Record) -> str:
    """Describe the data subject, the signatory, the employer and the cast for a prompt.

    Shared by the whole-document prompt and every section prompt: a section is
    written without seeing the other sections' lists, so it needs the same facts
    about who the document is about (name, gender and pronouns, age, role) to stay
    coherent with them.
    """
    person = record.person
    gender_word = ("kvinne" if person.gender == "F" else "mann")
    subject_line = (
        f"Hovedpersonen er {person.full_name}, {gender_word}, {person.age(record.today)} år. "
        f"Omtal hovedpersonen med pronomenene {_PRONOUNS[(person.gender, record.form)]}"
        + (" – aldri «han»." if person.gender == "F" else " – aldri «hun»/«ho».")
        + " Alle aldre i teksten gjelder den dagen dokumentet er skrevet; skriv aldri ordene «dokumentets dato»."
    )
    author = next((p for p in record.parties if p.role == "author"), None)
    if record.signatory_role and author:
        subject_line += (f" Dokumentet er skrevet og signert av {author.person.full_name} "
                         f"({record.signatory_role}).")
    if record.employer:
        subject_line += f" Hovedpersonens arbeidsgiver er {record.employer}; ingen annen virksomhet er involvert."
    cast = [p for p in record.parties if not p.is_subject and p.role != "author"]
    if cast:
        # A person with a planted role word is introduced by that word, so the prompt's own
        # label ("behandlende lege") does not hand the model a second, different title to use.
        role_word = {pv.party: pv.value for pv in record.planned if pv.anchor}
        # Each person comes with the one phrase that says why they are in the document. A bare "barn"
        # let the model write a 17-year-old who "var til stades under møtet" with no word on whose son
        # he is. A person with a planted role word keeps the role word and gets the clause form.
        listed = "; ".join(
            f"{p.person.full_name} – {role_word[p.role] + ', ' if p.role in role_word else ''}"
            f"{_cast_reason(p, record.form, p.role in role_word)}; "
            f"{'kvinne' if p.person.gender == 'F' else 'mann'}, {p.person.age(record.today)} år" for p in cast
        )
        subject_line += (f" Andre personer som er nevnt i saken: {listed}. "
                         "Bruk bare disse navnene, og bare om disse personene. Første gang en av dem nevnes, "
                         "sier teksten hvorfor personen er med, med relasjonen eller rollen oppgitt etter streken. "
                         "Kjønn og alder i oversikten er til deg, så du velger riktige pronomen og ord: skriv dem "
                         "ikke ut, og skriv aldri en parentes med rolle, kjønn eller alder bak et navn, verken første "
                         "gang eller senere (en verdi i listen over verdier med kjønn eller alder er det eneste "
                         "unntaket). Senere omtaler du personen bare med navn eller pronomen.")
    return subject_line


def _item_blocks(record: Record, planned: Sequence[PlannedValue],
                 negatives: Sequence[PlantedNegative], rng: random.Random):
    """Format planned items and planted negatives as prompt lines plus mock-manifest lines.

    Args:
        record: The record (only its strategy-independent facts are used).
        planned: The planned values and clauses to list, in order.
        negatives: The planted negatives to list.
        rng: RNG for clause order and position hints.

    Returns:
        `(value_lines, clause_lines, negative_lines, manifest_lines, marked)`
        where `marked` says whether any clause uses the marked strategy.
    """
    value_lines, clause_lines, negative_lines, manifest = [], [], [], []
    marked = False
    for pv in planned:
        if pv.anchor:
            # A role word stands beside one person's name and is used nowhere else; the line says
            # so, with the exact form the labeller will look for.
            beside = (f"rett foran navnet, slik: «{pv.value} {pv.anchor}»"
                      if pv.value in genres_mod.DEFINITE_ROLE_WORDS else
                      f"rett foran eller rett etter navnet, slik: «{pv.value} {pv.anchor}» eller "
                      f"«{pv.anchor}, {pv.value}»")
            value_lines.append(f"- «{pv.value}» – rolleordet til {pv.anchor}: skriv det {beside}; "
                               "ordet skal stå nøyaktig slik og bare ved denne personen")
            manifest.append(f"VALUE|{pv.type}|{pv.value}")
            manifest.append(f"ROLE|{pv.value}|{pv.anchor}")
            continue
        if pv.value_kind == "value":
            # The value leads and its kind trails, so the list does not read as a
            # `Label: value` table the model would copy: pilot v3 mirrored the
            # old `- Fødselsnummer: ...` lines into a 33-row table.
            hint = f" ({pv.hint})" if pv.hint else ""
            if pv.type == "GENDER":
                # Left as a bare field the word is dropped; it has to stand in a description of the person.
                value_lines.append(f"- «{pv.value}» – {pv.field_label.lower()}{hint}: ordet skal stå i en "
                                   f"beskrivelse av personen, for eksempel «en {pv.value} som ...» eller «Navn "
                                   f"({pv.value}) ...», aldri som et eget felt og aldri som en setning som bare "
                                   f"sier at personen er en {pv.value}")
            else:
                value_lines.append(f"- «{pv.value}» – {pv.field_label.lower()}{hint}")
            manifest.append(f"VALUE|{pv.type}|{pv.value}")
        elif pv.strategy == "seeded":
            clause_lines.append(f"- «{pv.value}» – {rng.choice(_POSITION_HINTS)}")
            manifest.append(f"CLAUSE_SEEDED|{pv.type}|{pv.value}")
        else:
            marked = True
            clause_lines.append(
                f"- Skriv en egen setning om {pv.type} og merk den slik: ⟦{pv.type}: <din setning>⟧"
            )
            manifest.append(f"CLAUSE_MARKED|{pv.type}")
    rng.shuffle(clause_lines)
    for neg in negatives:
        hint = ("som et direkte sitat fra personen selv, i anførselstegn"
                if _FIRST_PERSON_RE.match(neg.text) else rng.choice(_POSITION_HINTS))
        negative_lines.append(f"- «{neg.text}» – {hint}")
        manifest.append(f"NEGATIVE|{neg.type}|{neg.text}")
    return value_lines, clause_lines, negative_lines, manifest, marked


# G16 (`gendoc_prose`) deletes these sentences when a model writes them anyway; the prompt still says so
# first, with the phrasings the check run actually produced, in both written forms.
_NO_META_RULE = (
    "Skriv aldri setninger som sier noe om hvilke personer eller opplysninger teksten inneholder eller ikke "
    "inneholder: ikke «ingen ytterligere personopplysninger foreligger», «ingen andre personer enn de nevnte», "
    "«det er ikke opplyst om andre personer», «X er den eneste personen som nevnes» og ikke «ingen andre "
    "personar enn dei nemnde» eller «det er ikkje opplyst om andre» på nynorsk.")


# A clause restated in other words later in the document ("dømt for X" in the background, "Hun er dømt for
# X" in the assessment) is a second statement of the fact that exact search cannot label (B6), so the
# prompt forbids it and `review.restated_clauses` rejects a document that does it anyway.
_NO_RESTATEMENT_RULE = (
    "Hver opplysning i listen skal stå på ett sted i dokumentet, i de oppgitte ordene. Ikke gjenta den senere "
    "med andre ord (ikke «hun er dømt for ...» i en vurdering når «dømt for ...» allerede står i bakgrunnen, "
    "og ikke «han har et helseproblem» som oppsummering av en diagnose). Senere i teksten omtaler du bare "
    "personen ved navn eller pronomen, uten å si forholdet en gang til.")


# A "Dato:" field belongs to the opening block only, the words "dokumentets dato" are the prompt's, not the
# document's, a number never stands where a date belongs, and an animal has no conduct pattern or kin.
_NO_LIST_PROSE_RULE = (
    "Et nummer, en konto, en e-postadresse, et brukernavn eller en nettadresse fra listen står i en setning som også "
    "sier noe om saken (hvem det gjelder, hva det brukes til, når eller hvorfor), for eksempel «Utbetalingen skjer "
    "til konto ...» eller «Saken er registrert på studentnummer ...». Skriv aldri flere setninger på rad på formen "
    "«Han har <ting> <verdi>.» eller «<Navn> har <ting> <verdi>.», og aldri en del som bare er slike setninger.")
_DOCUMENT_SHAPE_RULE = (
    "En linje «Dato:» kan bare stå i identifikasjonsblokken øverst, aldri midt i teksten. Skriv aldri ordene "
    "«dokumentets dato». Et nummer (fødselsnummer, kontonummer eller annet) står aldri der en dato eller et årstall "
    "hører hjemme: aldri «født 12345678901», fødselsnummer skrives med ordet «fødselsnummer». Dyr omtales bare med dyrets egne opplysninger: et dyr har ikke noe atferdsmønster og er ikke i "
    "slekt med noen (en hund er ikke onkel til noen).")


# With one or two planned values the model has little to write about and fills the gap with a form:
# a header of Fødselsnummer, Adresse and Saksnummer lines whose values it invents, and G7 and G14
# reject every one of them (the full_bench run discarded 9 of 10 minimal and 15 of 43 light documents,
# nearly all for an invented fødselsnummer, postal code, plate or case number or a [Dato]
# placeholder). The PII-free prompt avoids this by forbidding each identifier kind by name; this is
# the same rule for the profiles that carry a few listed values, with the listed values as the
# only exception.
_SPARSE_PROFILES = ("minimal", "light")
_SPARSE_NO_INVENTED_DATA_RULE = (
    "Dokumentet skal ikke inneholde noen personopplysning av noe slag utover verdiene og opplysningene "
    "som er listet opp ovenfor. Ikke skriv personnavn, initialer, fødselsnumre, telefonnumre, "
    "e-postadresser, nettadresser, adresser, postnumre, saksnumre, registreringsnumre (bilskilt), "
    "organisasjonsnumre, kontonumre, datoer eller aldersangivelser som ikke står i listen, og ikke "
    "finn på dem for å fylle ut teksten. Ingen skjemaoverskrift eller feltlinje («Fødselsnummer:», "
    "«Adresse:», «Saksnummer:», «Dato:») for verdier som ikke er listet opp; en identifikasjonsblokk har "
    "bare linjer for verdier fra listen, og er det ingen slike, åpner dokumentet uten blokk. Er "
    "en opplysning ikke oppgitt, utelater du den helt i stedet for å gjette eller sette inn en plassholder.")


def _prompt_rules(record: Record, planned_types: Set[str], marked: bool, *,
                  first_part: bool = True, section: bool = False,
                  items: Optional[Sequence[PlannedValue]] = None, negatives: bool = False) -> List[str]:
    """Return the numbered rules of a generation prompt.

    Every rule a whole-document prompt carries is carried by a section prompt too:
    no added personal facts, no tables, no category labels, clauses never extended.
    What changes with a section is scope -- the identification block belongs to the
    first section alone, the "no case number" rules follow the section's own types,
    and the model is told to write only this part.

    Args:
        record: The record.
        planned_types: Types of the items this prompt asks for.
        marked: Whether any clause is a marked one.
        first_part: False for a section after the first, which opens no
            identification block.
        section: True for a section prompt.
        items: The planned items this prompt lists; the rule about several clauses of one
            kind is given only when this prompt lists two of them. None means the whole record.
        negatives: Whether this prompt lists planted negatives, which adds the placement rule.

    Returns:
        The rules in order, without numbering.
    """
    named = ", ".join(p.person.full_name for p in record.parties) or "ingen"
    role_words = [pv.value for pv in record.planned if pv.anchor]
    # «legen» as an example of how to refer to an unnamed person is a generic use of the planted
    # word «lege», which the role-word rule below forbids; the examples are the ones that do not clash.
    examples = [e for e in ("saksbehandleren", "naboen", "legen", "vitnet")
                if not any(w.lower() in e or e in w.lower() for w in role_words)][:3]
    examples_text = ", ".join(f"«{e}»" for e in examples)
    # The labels the identification block names, in the document's own form: a Nynorsk
    # document that is told «Navn:» writes «Navn:» (pilot v4's Nynorsk headers did).
    labels = ", ".join(f"«{genres_mod.field_label(t, record.form)}:»"
                       for t in ("PERSON", "NATIONAL_ID", "ADDRESS", "CASE_NUMBER", "DATE_TIME"))
    rules = [
        "ALLE oppgitte verdier og opplysninger skal brukes ORDRETT, tegn for tegn, uten omskriving "
        "eller endret bøyning.",
        "Opplysningene om personene skal flettes inn i vanlige, hele setninger i brødteksten – "
        "ikke i tabeller, ikke som punkter i en liste og ikke rett etter en feltetikett eller overskrift"
        + (" (unntaket er den lille identifikasjonsblokken beskrevet nedenfor). " if first_part else ". ")
        + "Ingen overskrift eller etikett i dokumentet får nevne hva slags opplysning det er "
        "(for eksempel helse, atferd, religion, fagforening, seksuell legning, økonomi, familie, etnisitet).",
        f"Navngi ingen andre enn disse: {named}. Skriv ikke om denne regelen i dokumentet. "
        "Ikke finn på andre personnavn, "
        "fødselsnumre, telefonnumre, e-postadresser, adresser, postnumre, kontonumre eller "
        f"virksomheter enn de som er oppgitt. Andre personer omtales bare med rolle ({examples_text}) og uten navn.",
        "Ikke bruk andre datoer enn de oppgitte. Trenger du å vise til tid uten at en dato er "
        "oppgitt, skriv «samme dag» eller «tre uker senere» inne i en setning – aldri som verdien "
        "i et datofelt og aldri etter en overskrift som «Dato».",
        "Ikke bruk plassholdere som [NAVN] eller [DATO], og ikke skriv noe på engelsk.",
    ]
    if first_part:
        rules.append(
            "Dokumentet kan åpne med én liten identifikasjonsblokk på høyst fem linjer. Hver linje har en "
            f"etikett som sier hva verdien er ({labels}), og blokken har bare hovedpersonens egne "
            "verdier fra listen ovenfor. Står hovedpersonens adresse i listen, hører den hjemme i blokken. Finn ikke på "
            "et saksnummer eller en referanse som ikke står i listen, og sett aldri et nummer under "
            "etiketten for en annen slags nummer (et tjenestenummer eller en enhetsidentifikator er "
            "aldri et saksnummer). Alt annet – andre personers navn og nummer, telefon, e-post, "
            "kontonumre, datoer, virksomheter – står i løpende setninger, i signaturen eller i en "
            "kontaktlinje på slutten av brevet. Aldri en tabell eller liste med flere enn fem rader, og "
            "ingen tabell for noe annet enn identifikasjon.")
    else:
        rules.append(
            "Denne delen har ingen identifikasjonsblokk, ingen tabell og ingen liste med feltetiketter. "
            "Alt står i løpende setninger. Finn ikke på et saksnummer eller en referanse som ikke står i "
            "listen, og sett aldri et nummer under etiketten for en annen slags nummer.")
    rules += [
        "Hver verdi står under én etikett, og bare én gang som felt. Gjenta aldri det samme nummeret "
        "under to etiketter (for eksempel både «Fødselsnummer» og «Statlig ID»); i teksten kan en "
        "verdi gjentas naturlig.",
        # The pilot's most serious defect: the model added diagnoses, offences,
        # suspicions and financial troubles of its own around the seeded
        # clauses, and nothing labelled them. See tools/gendoc_audit.py.
        "Dokumentet skal ikke inneholde NOEN personopplysning om noen person utover de verdiene og "
        "opplysningene som er listet opp ovenfor. Ikke legg til diagnoser, symptomer, medisiner, "
        "straffbare forhold, mistanker, atferdsmønstre, økonomiske forhold, tro, tilhørighet, "
        "opprinnelse eller seksualitet som ikke står i listen. Saksbehandlingstekst, "
        "lovhenvisninger, frister, klageadgang og nøytral administrativ tekst er derimot fritt.",
        "Opplysningene i listen skal gjengis ordrett og IKKE utvides: ikke føy til et årstall, en "
        "dato, en årsak, en følge eller en presisering på slutten av en oppgitt opplysning. Det gjelder også "
        "et utfall i parentes, som «(henlagt)» eller «(frifunnet)»: det er en egen opplysning om straffbare "
        "forhold (B37), og den står ikke i listen.",
        # Pilot v4 wrote "Vi ser at du er aktiv i Senterpartiet ..., noe som kan være relevant for
        # helhetsvurderingen" in a money-laundering letter. The rule covers every special category.
        "En opplysning om etnisitet, religion, nasjonalitet, seksualitet, oppholdsstatus, politisk "
        "ståsted, helse, funksjonsnedsettelse, medisinbruk eller fagforeningsmedlemskap skal stå som et "
        "nøytralt faktum. Den skal ALDRI presenteres som en grunn til, eller et bevis i, en vurdering: "
        "ikke knytt den til mistanke, risiko, kriminalitet, farlighet, troverdighet eller en økonomisk "
        "vurdering eller sikkerhetsvurdering, og ikke skriv at den er «relevant» for noe.",
        # Pilot v4 wrote "Det foreligger ingen registrerte straffedomar" and then the seeded
        # conviction, "men denne finst ikkje i oppgjeve register".
        "Benekt, begrens, betvil eller forklar aldri bort en opplysning i listen. Skriv ikke at den "
        "ikke finnes i et register, at den er uklar eller ubekreftet, eller at ingen slike forhold "
        "foreligger. Hver opplysning er sann og står som et nøytralt faktum.",
    ]
    if record.profile in _SPARSE_PROFILES:
        rules.append(_SPARSE_NO_INVENTED_DATA_RULE)
    if negatives:
        rules.append(_NEGATIVE_PLACEMENT_RULE)
    if record.planted_negatives:
        rules.append(_NEGATIVE_INFLUENCE_RULE)
    if role_words:
        rules.append(
            "Et rolleord i listen (" + ", ".join(f"«{w}»" for w in role_words) + ") hører til én bestemt person "
            "og står bare rett ved navnet til den personen, nøyaktig slik det er oppgitt (en stor forbokstav er "
            "greit når ordet åpner en setning). Bruk aldri samme ord, eller et sammensatt ord som inneholder det, "
            "om noen annen person, om en uspesifisert person eller generelt: ikke skriv «ta kontakt med lege», "
            "«henvist til veterinær», «Mattilsynets inspektører» eller «en rådgiver kan». Bruk «helsepersonell», "
            "«tjenesten», «virksomheten» eller en omskriving i stedet. Omtal personen senere med navn eller "
            "pronomen, ikke med rolleordet alene.")
    listed = record.planned if items is None else items
    if any(count >= 2 for count in collections.Counter(
            pv.type for pv in listed if pv.value_kind == "clause").values()):
        rules.append(
            "Flere av opplysningene i listen gjelder samme slags forhold, men de er ulike forhold. Skriv "
            "hver av dem ordrett i sin egen setning eller sitt eget setningsledd, slå dem ikke sammen til "
            "én, og gjenta ingen av dem.")
    if any(pv.value_kind == "clause" for pv in listed):
        rules.append(_NO_RESTATEMENT_RULE)
    rules.append(_DOCUMENT_SHAPE_RULE)
    if any(pv.value_kind == "value" for pv in listed):
        rules.append(_NO_LIST_PROSE_RULE)
    where = "denne delen" if section else "dette dokumentet"
    if "CASE_NUMBER" not in planned_types:
        rules.append(f"{where.capitalize()} har ikke noe saksnummer og ingen referanse. Skriv ingen linje "
                     "eller setning med «Saksnummer», «Sak nr.», «Sak» foran et nummer, «Vår ref.» "
                     "eller «Deres ref.».")
    for etype, word in (("MILITARY_ID", "tjenestenummer"), ("IDENTITY_CARD", "ID-kortnummer"),
                        ("DEVICE_ID", "enhetsidentifikator")):
        if etype in planned_types:
            rules.append(f"Verdien oppgitt som {word} skal alltid omtales som {word} og aldri som "
                         "saksnummer, referanse eller noe annet nummer.")
    if planned_types & {"DEVICE_ID", "IP_ADDRESS", "USERNAME"}:
        rules.append("Enhetsidentifikatoren, IP-adressen og brukernavnet i listen tilhører hovedpersonen (eller "
                     "en annen person som er nevnt), ikke den som skriver dokumentet. Skriv aldri «vår» eller «vårt» "
                     "foran dem, og omtal dem aldri som avsenderens egen referanse eller eget system.")
    if "MEDICAL_LICENSE" in planned_types:
        rules.append("HPR-nummeret i listen tilhører legen, psykologen eller veterinæren det står oppgitt for, "
                     "og skal stå sammen med den personens navn eller tittel – aldri ved hovedpersonen eller en pasient.")
    if "FIREARMS_LICENSE" in planned_types:
        rules.append("Nummeret oppgitt for våpenet (våpenkortnummer, lisensnummer eller registreringsnummer "
                     "i våpenregisteret) skal stå alene som nummer, med våpenet beskrevet utenfor nummeret, "
                     "og omtales aldri som saksnummer, referanse eller bilens registreringsnummer.")
    if "VESSEL_REGISTRATION" in planned_types:
        rules.append("Registreringsmerket oppgitt for fiskefartøyet skal stå alene, med fartøyets navn "
                     "utenfor merket, og omtales aldri som saksnummer, referanse eller bilens "
                     "registreringsnummer.")
    if marked:
        rules.append("For markerte setninger: skriv ⟦TYPE: setning⟧ nøyaktig én gang per type, "
                     "uten andre ⟦ ⟧ tegn i teksten for øvrig.")
    if not section:
        rules.append("Skriv dokumentet slik en saksbehandler ville skrevet det. Kommenter aldri "
                     "instruksjonene. " + _NO_META_RULE)
        rules.append("Ikke gjenta verdiene i en liste eller et felt til slutt i dokumentet.")
        rules.append("Svar bare med selve dokumentet, uten kommentarer før eller etter.")
    else:
        rules.append("Skriv delen slik en saksbehandler ville skrevet den. Kommenter aldri "
                     "instruksjonene. " + _NO_META_RULE)
        rules.append("Ikke gjenta verdiene i en liste eller et felt til slutt i delen.")
        rules.append("Svar bare med selve delen, uten kommentarer før eller etter.")
    return rules


def _build_pii_free_prompt(record: Record, header: str) -> str:
    """Build the prompt for a document that must contain no personal data at all.

    A near-miss-only document is built here too: the same rules, plus its planted negatives, which
    are spoken of as "søkeren" or "vedkommende" and placed one to a sentence.

    A detector that has only ever seen documents full of PII learns that
    everything contains PII, so roughly one document in twenty is a circular, a
    procedural notice or a statute extract with no data subject. Its label set
    is empty, which means the unplanned-PII sweep is the entire gate: any name,
    identifier, postal code or date the model invents rejects the document,
    because nothing was planned for it to be covered by. The prompt therefore
    forbids each of those explicitly rather than trusting the model to notice
    that nobody was mentioned.

    Args:
        record: The PII-free record (no person, no planned values).
        header: The genre/length header already built by `build_prompt`.

    Returns:
        The full prompt, with a mock manifest after `MANIFEST_SENTINEL`.
    """
    negative_lines: List[str] = []
    item_manifest: List[str] = []
    if record.planted_negatives:
        _values, _clauses, negative_lines, item_manifest, _marked = _item_blocks(
            record, [], record.planted_negatives, random.Random(record.doc_seed ^ 0x5EED))
    rules = [
        "Dokumentet skal IKKE handle om noen bestemt person og skal ikke inneholde noen "
        "personopplysning i det hele tatt.",
        "Ikke skriv personnavn, initialer, fødselsnumre, telefonnumre, e-postadresser, "
        "nettadresser, adresser, postnumre, saksnumre, organisasjonsnumre, kontonumre eller "
        "aldersangivelser.",
        "Ikke skriv noen dato og ingen datolignende tallrekke – verken «12.03.2025», "
        "«3. mars 2025» eller «2025-03-12». Skriv i stedet «innen fristen», «ved neste "
        "rapportering», «fra og med kommende termin» og liknende.",
        "Ikke navngi noen kommune, by eller stedsnavn. Omtal mottakerne generelt "
        "(«virksomhetene», «tjenestestedene», «søkerne»).",
        "Henvisninger til lov og forskrift skal stå som paragraf og kapittel uten dato, "
        "for eksempel «forvaltningsloven § 17» eller «kapittel VI».",
        "Skriv generell, upersonlig saksbehandlingstekst: formål, virkeområde, rutine, ansvar, "
        "frister uttrykt uten dato, og hva mottakeren skal gjøre.",
        "Ikke bruk plassholdere som [NAVN] eller [DATO], og ikke skriv noe på engelsk.",
        "Svar bare med selve dokumentet, uten kommentarer før eller etter.",
    ]
    if negative_lines:
        rules.insert(-2, _NEAR_MISS_PLACEMENT_RULE)
    prompt = header + "\n\nDette er et generelt skriv uten noen sak og uten noen part."
    if negative_lines:
        prompt += _NEAR_MISS_INTRO + "\n".join(negative_lines)
    prompt += "\n\nRegler:\n" + "\n".join(f"{i}. {r}" for i, r in enumerate(rules, 1))
    manifest = [f"SEED|{record.doc_seed}", f"META|form={record.form}", "PII_FREE|1"] + item_manifest
    return prompt + "\n" + MANIFEST_SENTINEL + "\n" + "\n".join(manifest)


def build_repair_prompt(record: Record, draft: str, missing: List[str]) -> str:
    """Ask the model to revise its own draft minimally so the missing values appear verbatim.

    Regenerating a whole document because one value was inflected
    (`Fjellveien 12 B` for `Fjellveien 12B`) throws away everything else that
    was right; a minimal-edit pass fixes the common case at a fraction of the
    cost. The repaired text goes through every gate again. Each missing string
    is given with what it is and whose it is -- in the first smoke run a bare
    `«14098526197»` was pasted under the signature, where it read as the
    caseworker's number -- and the task is restated after the draft, since a
    long draft otherwise pushes the instruction out of the model's attention.

    Args:
        record: The record the draft realises.
        draft: The draft text that failed G2.
        missing: The planned strings not found verbatim.

    Returns:
        The repair prompt, with a mock manifest after `MANIFEST_SENTINEL`.
    """
    form_name = "bokmål" if record.form == "nb" else "nynorsk"
    by_value = {pv.value: pv for pv in record.planned if pv.value}
    negative_texts = {neg.text for neg in record.planted_negatives}
    lines = []
    for m in missing:
        pv = by_value.get(m)
        if m in negative_texts:
            lines.append(f"- en nøytral formulering som skal stå ordrett i en setning i brødteksten: «{m}»")
        elif pv is not None and pv.anchor:
            lines.append(f"- rolleordet til {pv.anchor}, rett foran eller rett etter navnet "
                         f"(for eksempel «{m} {pv.anchor}»): «{m}»")
        elif pv is not None and pv.value_kind == "value":
            what = pv.field_label + (f" ({pv.hint})" if pv.hint else "")
            lines.append(f"- {what}: «{m}»")
        else:
            lines.append(f"- opplysning om hovedpersonen, i en hel setning i brødteksten: «{m}»")
    missing_block = "\n".join(lines)
    prompt = (
        f"Nedenfor er et utkast til et dokument på {form_name}. Det mangler noe som må stå ORDRETT, "
        f"tegn for tegn:\n{missing_block}\n\n{DRAFT_OPEN}\n{draft}\n{DRAFT_CLOSE}\n\n"
        f"Oppgave: Skriv utkastet ut på nytt, likt ord for ord, men sett inn det som mangler:\n{missing_block}\n"
        "Sett hver verdi inn der den naturlig hører hjemme, sammen med det den er (for eksempel "
        "«fødselsnummer 12345678901» ved hovedpersonens navn), ikke i signaturen eller til slutt. "
        "Ikke endre noe annet – ikke navn, datoer, tall eller formuleringer. Svar bare med hele dokumentet."
    )
    manifest = [f"SEED|{record.doc_seed}", "REPAIR|1"] + [f"MISSING|{m}" for m in missing]
    manifest += [f"ROLE|{pv.value}|{pv.anchor}" for m in missing
                 for pv in [by_value.get(m)] if pv is not None and pv.anchor]
    return prompt + "\n" + MANIFEST_SENTINEL + "\n" + "\n".join(manifest)


def build_insert_prompt(record: Record, draft: str, values) -> str:
    """Ask for new sentences that hold the missing values, to be placed in the draft as it stands.

    A section that lost a planned value used to be written out again whole (`build_repair_prompt`), and
    the rewrite sometimes dropped the value again or changed another one: of the 731 section G2 failures
    in the first benchmark run, 267 were a second try at the same repair. Here the draft is kept
    byte for byte; the model writes only a sentence per missing value, `insert_sentences` places them, and
    the section goes through every gate again. A repair adds a value verbatim and never rewrites text.

    Args:
        record: The record the section belongs to.
        draft: The section as it stands (shown, not rewritten).
        values: The planned string that is missing, or the list of them; each must stand in its own new
            sentence character for character.

    Returns:
        The prompt, with a mock manifest after `MANIFEST_SENTINEL`.
    """
    values = [values] if isinstance(values, str) else list(values)
    form_name = "bokmål" if record.form == "nb" else "nynorsk"
    negative_texts = {neg.text for neg in record.planted_negatives}
    subject = record.person.full_name if getattr(record, "person", None) is not None else None
    lines, manifest = [], [f"SEED|{record.doc_seed}", "INSERT|1"]
    for value in values:
        pv = next((p for p in record.planned if p.value == value), None)
        if value in negative_texts:
            what = "en nøytral formulering som skal stå ordrett som en egen setning"
        elif pv is not None and pv.anchor:
            what = (f"rolleordet til {pv.anchor}, rett foran eller rett etter navnet "
                    f"(for eksempel «{value} {pv.anchor}»)")
        elif pv is not None and pv.type == "GENDER":
            who = subject if pv.party in (None, "subject") else (pv.hint or "personen")
            who = who or "hovedpersonen"
            what = (f"kjønnet til {who}, som del av en beskrivelse av personen (for eksempel «en {value} som ...»; "
                    f"aldri «{who} er en {value}»)")
        elif pv is not None and pv.value_kind == "value":
            what = pv.field_label + (f" ({pv.hint})" if pv.hint else "")
        else:
            what = "en opplysning om hovedpersonen, i en hel setning"
        lines.append(f"- {what}: «{value}»")
        manifest.append(f"MISSING|{value}")
        if pv is not None and pv.anchor:
            manifest.append(f"ROLE|{value}|{pv.anchor}")
    block = "\n".join(lines)
    weave = ("Setningen skal være saksbehandlingstekst der verdien inngår i noe som sies om saken (for eksempel "
             "«Utbetalingen skjer til konto ...», «Saken er registrert på studentnummer ...», «Kontakt skjer på "
             "e-post ...», «Opplysningene ble gitt ... »), ikke bare si at personen har den. Den skal ikke ha formen "
             "«Han har <ting> <verdi>» eller «<Navn> har <ting> <verdi>», og ikke begynne med et navn eller "
             "«Han»/«Hun» og «har». ")
    if len(values) == 1:
        task = (f"Skriv EN ny setning (høyst 30 ord) som passer inn i teksten over og som inneholder «{values[0]}» "
                f"ordrett. {weave}")
        end = "Svar bare med setningen."
    else:
        task = (f"Skriv {len(values)} nye setninger, én per punkt og i samme rekkefølge (høyst 30 ord hver), som "
                f"passer inn i teksten over. Hver setning skal inneholde sin verdi ordrett, tegn for tegn. {weave}")
        end = "Svar bare med setningene, én setning per linje, uten nummer og uten punkttegn."
    prompt = (
        f"Nedenfor er en del av et dokument på {form_name}. Det mangler "
        f"{'én ting' if len(values) == 1 else 'noe'} som må stå ORDRETT, tegn for tegn:\n{block}\n\n"
        f"{DRAFT_OPEN}\n{draft}\n{DRAFT_CLOSE}\n\n"
        f"Oppgave: {task}Ikke gjenta noe som står i teksten. Ikke skriv nye navn, datoer eller tall: bruk bare "
        f"navn som allerede står i teksten eller i punktene over, eller et pronomen. Ikke legg til noe annet om "
        f"personen. {end}"
    )
    return prompt + "\n" + MANIFEST_SENTINEL + "\n" + "\n".join(manifest)


def insert_sentences(draft: str, reply: str, values: Sequence[str]) -> str:
    """Place the sentences a model wrote for the missing values in a section draft.

    Each value takes the first reply line that holds it verbatim; a line that holds none of them is ignored,
    so what is added is always a sentence with a value the section needs. The draft is otherwise untouched.
    """
    lines = [re.sub(r"^\s*(?:[-*•]|\d+[.)])\s*", "", ln).strip().strip("«»\"") for ln in reply.splitlines()]
    lines = [ln for ln in lines if ln]
    result = draft
    used: Set[int] = set()
    for value in values:
        for i, ln in enumerate(lines):
            if i not in used and value in ln and not natural.is_template_sentence(ln):
                used.add(i)
                result = insert_sentence(result, ln)
                break
    return result


# Types whose value is a field of an identification block when the section has one.
FIELD_LINE_TYPES = {"NATIONAL_ID", "STUDENT_ID", "VISA_NUMBER", "PASSPORT", "DRIVER_LICENSE", "IDENTITY_CARD",
                    "CASE_NUMBER", "TAX_ID", "MILITARY_ID", "INSURANCE_NUMBER", "PHONE", "EMAIL", "BANK_ACCOUNT",
                    "IBAN", "ADDRESS", "ORG_NUMBER", "LICENSE_PLATE"}


def _field_block_end(lines: List[str]) -> Optional[int]:
    """Index of the last line of the first run of field lines in the first dozen lines, or None."""
    start = next((i for i, ln in enumerate(lines[:12]) if gates.is_field_line(ln.strip())), None)
    if start is None:
        return None
    end = start
    while end + 1 < len(lines) and gates.is_field_line(lines[end + 1].strip()):
        end += 1
    return end


def place_values(record: Record, draft: str, values: Sequence[str]) -> Tuple[str, List[str], List[dict]]:
    """Put the missing values where a real document would have them, without a model call.

    * An identifier of the subject goes into the section's field block as a `Label: value` line, when the
      section opens with one.
    * A gender word goes after the first mention of the person it describes, as an appositive: `Kari Hansen (kvinne)`.

    Everything else is left for a sentence the model writes. The draft is otherwise untouched.

    Returns:
        `(draft, values still missing, what was placed)`.
    """
    placed: List[dict] = []
    left: List[str] = []
    text = draft
    for value in values:
        pv = next((p for p in record.planned if p.value == value), None)
        done = False
        if pv is not None and not pv.anchor and pv.value_kind == "value":
            if pv.type in FIELD_LINE_TYPES and getattr(pv, "party", None) in (None, "subject"):
                lines = text.split("\n")
                end = _field_block_end(lines)
                if end is not None:
                    label = genres_mod.field_label(pv.type, record.form)
                    lines.insert(end + 1, f"{label}: {value}")
                    text = "\n".join(lines)
                    placed.append({"value": value, "how": "field_line", "label": label})
                    done = True
            elif pv.type == "GENDER":
                if getattr(pv, "party", None) in (None, "subject"):
                    person = getattr(record, "person", None)
                else:
                    party = next((p for p in record.parties if p.role == pv.party), None)
                    person = party.person if party is not None else None
                name = person.full_name if person is not None else None
                m = re.search(re.escape(name) + r"(?![\w(])(?!\s*\()", text) if name else None
                if m:
                    text = text[:m.end()] + f" ({value})" + text[m.end():]
                    placed.append({"value": value, "how": "appositive", "name": name})
                    done = True
        if not done:
            left.append(value)
    return text, left, placed


def insert_sentence(draft: str, sentence: str) -> str:
    """Place a new sentence in a section draft: at the end of its last body paragraph.

    A body paragraph is a block of at least 40 characters that is not a field line or a table row, so a
    closing greeting or a signature stays last. The draft is otherwise untouched.
    """
    sentence = sentence.strip().strip("«»\"").splitlines()[0].strip() if sentence.strip() else ""
    if not sentence:
        return draft
    blocks = re.split(r"(\n\s*\n)", draft)
    for i in range(len(blocks) - 1, -1, -1):
        block = blocks[i]
        if i % 2 == 0 and len(block.strip()) >= 40 and not gates.is_field_line(block.strip().split("\n")[0]) \
                and not gates.is_table_line(block.strip().split("\n")[0]):
            blocks[i] = block.rstrip() + " " + sentence
            return "".join(blocks)
    return draft.rstrip() + "\n\n" + sentence


_CONTINUATION_DESC = ("løpende tekst i hele setninger, som fortsettelsen av et dokument der de "
                      "tidligere delene allerede er skrevet")


# The types of the subject's own identifiers that belong in the opening identification block of a case file or a
# dense document, as `Label: value` lines (at most four, with the name line the block's five).
ID_BLOCK_FIELD_TYPES = ("NATIONAL_ID", "STUDENT_ID", "VISA_NUMBER", "PASSPORT", "DRIVER_LICENSE", "IDENTITY_CARD",
                        "CASE_NUMBER", "TAX_ID", "MILITARY_ID", "INSURANCE_NUMBER", "PHONE", "EMAIL")
ID_BLOCK_MAX_LINES = 4


def _id_block_lines(record: Record, items: Sequence[PlannedValue], value_lines: List[str]) -> List[str]:
    """Ask the first section to give the subject's identifiers as field lines of the identification block.

    An identifier written into running text became "Han har studentnummer 2798664."; in the block it is
    `Studentnummer: 2798664`, where a case file keeps it. Only values of the subject are moved, and at most
    `ID_BLOCK_MAX_LINES` of them.
    """
    out = list(value_lines)
    moved = 0
    for pv in items:
        if moved >= ID_BLOCK_MAX_LINES:
            break
        if pv.type not in ID_BLOCK_FIELD_TYPES or pv.value_kind != "value" or pv.anchor \
                or getattr(pv, "party", None) not in (None, "subject"):
            continue
        for i, line in enumerate(out):
            if line.startswith(f"- «{pv.value}» –"):
                label = genres_mod.field_label(pv.type, record.form)
                out[i] = (f"- «{pv.value}» – {pv.field_label.lower()}: skriv den som en linje i identifikasjonsblokken "
                          f"øverst, slik: «{label}: {pv.value}» (og ikke en gang til i løpende tekst)")
                moved += 1
                break
    return out


def build_section_prompt(record: Record, plan: "sections_mod.SectionPlan", k: int,
                         previous: Sequence[str], rng: Optional[random.Random] = None) -> str:
    """Build the prompt for section `k` of a sectioned document.

    The call carries the genre, form and register; the facts about the subject
    and the cast that every section needs to stay coherent; what is already
    written (truncated from the oldest end, the first section always kept); the
    section's role and heading; and only this section's values, clauses and
    negatives, verbatim. Every rule of the whole-document prompt applies. The model
    is told to write this section only, to repeat or summarise nothing, and to
    close the document only if this is the last section.

    Args:
        record: The record being realised.
        plan: The document's section plan.
        k: Which section to write.
        previous: Accepted texts of sections 0..k-1.
        rng: RNG for clause order and position hints; defaults to one seeded
            from the record and the section.

    Returns:
        The prompt, with a machine-readable manifest after `MANIFEST_SENTINEL`
        (`SECTION|k|n|kind`, `HEADING|...`, then this section's items) that
        `MockBackend` reads to fill exactly one section.
    """
    section = plan.sections[k]
    n = len(plan.sections)
    rng = rng or random.Random(record.doc_seed ^ 0x5EC7 ^ (k * 7919) ^ (section.attempts * 104729))
    nb = record.form == "nb"
    genre_spec = genres_mod.GENRES[record.genre]
    title = genre_spec["title_nb"] if nb else genre_spec["title_nn"]
    lo_words = max(25, round(section.chars[0] / 6.5 / 5) * 5)
    hi_words = max(lo_words + 15, round(section.chars[1] * 0.85 / 6.5 / 5) * 5)
    variant = _VARIANT_DESC[record.variant] if k == 0 else _CONTINUATION_DESC
    if nb:
        header = (f"Du skriver del {k + 1} av {n} av et offisielt norsk dokument av typen '{title}'. "
                  f"Form: {variant}. Skriv utelukkende på bokmål, med korrekt og naturlig register for en "
                  "norsk offentlig etat eller virksomhet. Hele dokumentet blir omtrent "
                  f"{record.length_band[0]}–{record.length_band[1]} tegn; denne delen skal være omtrent "
                  f"{lo_words}–{hi_words} ord, aldri mer enn {hi_words} ord.")
    else:
        header = (f"Du skriv del {k + 1} av {n} av eit offisielt norsk dokument av typen '{title}'. "
                  f"Form: {variant}. Skriv utelukkande på nynorsk, med korrekt og naturleg register for eit "
                  "norsk offentleg organ eller ei verksemd. Heile dokumentet blir om lag "
                  f"{record.length_band[0]}–{record.length_band[1]} teikn; denne delen skal vere om lag "
                  f"{lo_words}–{hi_words} ord, aldri meir enn {hi_words} ord.")

    # What the program writes (the header and closing blocks of a case file) is not asked of the model.
    items = [record.planned[i] for i in section.items if i not in section.fixed]
    negatives = [record.planted_negatives[i] for i in section.negatives]
    value_lines, clause_lines, negative_lines, item_manifest, marked = _item_blocks(
        record, items, negatives, rng)
    if k == 0 and record.profile in ("case_file", "dense") and not plan.header:
        value_lines = _id_block_lines(record, items, value_lines)
    last = k == n - 1
    role = [f"Denne delen er {section.desc}."]
    if section.heading is not None:
        role.append(f"Første linje i svaret er overskriften «{section.heading}», skrevet nøyaktig slik og alene "
                    "på linjen, uten nummer og uten kolon. Bruk ingen andre overskrifter i delen.")
    else:
        role.append("Delen har ingen overskrift: skriv den som løpende avsnitt, uten overskrifter og uten "
                    "nummerering.")
    role.append("Skriv bare denne delen. Ikke gjenta, omskriv eller oppsummer det som står i tidligere deler, "
                "og ikke skriv noen hilsen, signatur, avslutning eller oppsummering"
                + (" – bortsett fra at dette er siste del, så dokumentet avsluttes her på den måten sjangeren krever."
                   if last else " – dokumentet fortsetter i neste del."))
    role.append("Har du ikke mer nytt å skrive i denne delen, så skriv den kortere: fyll aldri på med fakta, "
                "hendelser eller setninger som allerede står i tidligere deler.")
    role.append("Det som allerede er sagt om en person (arbeidsgiver, slektskap, saksbehandler, datoer, nummer) sier du "
                "ikke en gang til i andre ord: omtal personen med navn eller pronomen og skriv bare det som er nytt.")
    if section.avoid:
        role.append("Disse formuleringene står allerede i tidligere deler og skal ikke skrives igjen: "
                    + "; ".join(f"«{ph[:140]}»" for ph in section.avoid[:3]) + ".")
    if not items and not negatives:
        role.append("Denne delen har ingen oppgitte verdier: skriv nøytral saksbehandlingstekst som passer til "
                    "rollen, uten nye personopplysninger.")
    if k == 0 and plan.header:
        role.append("Dokumentets identifikasjonsblokk (feltlinjene med navn, nummer og andre opplysninger om "
                    "hovedpersonen) er allerede skrevet og står øverst; du skriver teksten som kommer etter den, "
                    "ikke blokken og ingen feltlinjer. Hovedpersonen kan omtales med navn eller pronomen.")
    if last and plan.closing:
        role.append("Kontaktblokken (kontaktperson, e-post, telefon) settes inn av oss etter teksten din; skriv "
                    "ingen kontaktlinjer, ingen e-postadresser og ingen telefonnumre selv.")
    if section.material:
        lo_s, hi_s = casefile_mod.MATERIAL_SENTENCES
        role.append("Selve saksinnholdet i denne delen er det som hører til saksbehandlingen og ikke er personopplysninger. "
                    "Skriv om dette med egne ord, så langt det passer i delen: "
                    + "; ".join(section.material)
                    + f". Omfanget er {lo_s}–{hi_s} setninger, ikke mer. Ingen nye navn, datoer eller tall utover "
                    "paragrafhenvisningene, og aldri fakta om personene som allerede står i tidligere deler eller i "
                    "listen. Er det mer plass i delen enn dette og verdiene trenger, skriv den kortere.")
    if record.profile == "case_file" and not _genre_has_opposing_party(record.genre):
        role.append("Dokumentet har ingen motpart. Hovedpersonen omtales med navn eller pronomen, aldri som "
                    "«motparten», «saksøkte», «siktede» eller «fornærmede».")

    context = sections_mod.previous_context(previous)
    parts = [header, _subject_line(record), " ".join(role)]
    if context:
        parts.append("Det som allerede er skrevet i tidligere deler (skal ikke gjentas; fortsett der teksten "
                     f"slutter):\n<<<TIDLIGERE>>>\n{context}\n<<<SLUTT PÅ TIDLIGERE>>>")
    if value_lines:
        parts.append("Verdier som skal stå ordrett i denne delen:\n" + "\n".join(value_lines))
    if clause_lines:
        parts.append("Opplysninger som skal stå ordrett inne i løpende setninger i denne delen:\n"
                     + "\n".join(clause_lines))
    if negative_lines:
        parts.append(_NEGATIVE_INTRO.strip("\n") + "\n" + "\n".join(negative_lines))
    rules = _prompt_rules(record, {pv.type for pv in items}, marked, first_part=k == 0 and not plan.header,
                          section=True, items=items, negatives=bool(negatives))
    rules.append("Bruk bare personer, verdier og opplysninger som står i listen for denne delen eller i tidligere "
                 "deler; ikke legg til noe nytt om noen.")
    parts.append("Regler:\n" + "\n".join(f"{i}. {r}" for i, r in enumerate(rules, 1)))
    manifest = [f"SEED|{record.doc_seed}", f"META|form={record.form}",
                f"SECTION|{k}|{n}|{section.kind}"]
    if section.heading is not None:
        manifest.append(f"HEADING|{section.heading}")
    if last:
        manifest.append("LAST|1")
    manifest += item_manifest
    # The role words of the other sections' people: this section may not use them either.
    manifest += [f"AVOID|{pv.value}" for i, pv in enumerate(record.planned)
                 if pv.anchor and i not in section.items]
    return "\n\n".join(parts) + "\n" + MANIFEST_SENTINEL + "\n" + "\n".join(manifest)


# ---------------------------------------------------------------------------
# Labelling
# ---------------------------------------------------------------------------

def strip_markers(text: str, known_types: Set[str]) -> Tuple[str, Dict[str, List[str]], bool, Optional[str]]:
    """Strip `⟦TYPE: text⟧` markers from generated text and collect their spans.

    Args:
        text: Raw generated text, possibly containing marked clauses.
        known_types: Type names considered valid inside a marker.

    Returns:
        Tuple of (clean text with markers removed, {type: [inner texts]},
        whether marker discipline held, an error message if not).
    """
    if text.count("⟦") != text.count("⟧"):
        return text, {}, False, "unbalanced markers"

    spans: Dict[str, List[str]] = collections.defaultdict(list)
    error = None

    def _replace(m: "re.Match") -> str:
        nonlocal error
        etype, inner = m.group(1), m.group(2).strip()
        if etype not in known_types:
            error = f"unknown marked type: {etype}"
        spans[etype].append(inner)
        return inner

    clean = MARKER_RE.sub(_replace, text)
    if "⟦" in clean or "⟧" in clean:
        return text, {}, False, "leftover marker characters"
    return clean, dict(spans), error is None, error


def build_output(record: Record, clean_text: str, marked_spans: Dict[str, List[str]]) -> Dict[str, List[str]]:
    """Locate every planned value and marked span in the text by exact substring search.

    Args:
        record: The record whose planned values must be located.
        clean_text: Generated text after marker stripping.
        marked_spans: Type -> inner texts collected from markers.

    Returns:
        `{TYPE: [unique verbatim spans]}` in the same shape as `data/gold/*_gold.jsonl`.
    """
    output: Dict[str, List[str]] = collections.defaultdict(list)
    for pv in record.planned:
        if pv.anchor:
            # A role word opening a sentence is capitalised by the model; both forms are the same
            # word, and the role gate has already refused every occurrence that is not the person's.
            for variant in gates.role_variants(pv.value):
                if variant in clean_text and variant not in output[pv.type]:
                    output[pv.type].append(variant)
            continue
        literal = pv.value if pv.value_kind == "value" or pv.strategy == "seeded" else None
        if literal and literal in clean_text and literal not in output[pv.type]:
            output[pv.type].append(literal)
    for etype, spans in marked_spans.items():
        for span in spans:
            if span in clean_text and span not in output[etype]:
                output[etype].append(span)
    # ANNOTATION_SPEC nesting rule: a postal code written inside an address value
    # is tagged POSTAL_CODE as well as being part of the ADDRESS span.
    for address in output.get("ADDRESS", []):
        for code in re.findall(r"(?<!\d)\d{4}(?!\d)", address):
            if code not in output["POSTAL_CODE"]:
                output["POSTAL_CODE"].append(code)
        # v2 LOCATION rule: the place name after the postal code inside an address
        # value is LOCATION too, nested in the ADDRESS span.
        place = re.search(r"(?<!\d)\d{4}\s+([A-ZÆØÅ][\wæøåÆØÅ.\- ]*?)\s*$", address)
        if place and place.group(1) not in output["LOCATION"]:
            output["LOCATION"].append(place.group(1))
    # B13: a date or bare year inside a narrative clause is also DATE_TIME.
    clause_types = {pv.type for pv in record.planned if pv.value_kind == "clause"}
    for etype in clause_types:
        for span in output.get(etype, []):
            for date in clause_dates(span):
                if date not in output["DATE_TIME"] and date not in output.get("DATE_OF_BIRTH", []):
                    output["DATE_TIME"].append(date)
    return {k: v for k, v in output.items() if v}


_CLAUSE_DATE_RE = re.compile(
    rf"(?<![\w./-])\d{{1,2}}\.\s?(?:{gates._MONTHS})\s\d{{4}}(?![\w/-])"
    rf"|(?<![\w./-])\d{{1,2}}\.\d{{1,2}}\.\d{{4}}(?![\w/-])"
    rf"|(?<![\w./-])(?:{gates._MONTHS})\s(?:19|20)\d{{2}}(?![\w/-])"
    r"|(?<![\w./-])(?:19|20)\d{2}(?![\w/-]|\.\d)",
    re.IGNORECASE,
)


_YEAR_CUES = {
    "i", "fra", "frå", "siden", "sidan", "før", "etter", "innen", "til", "og", "mellom",
    "høsten", "hausten", "våren", "sommeren", "sommaren", "vinteren", "året", "år", "uke",
    "veke", "januar", "februar", "mars", "april", "mai", "juni", "juli", "august",
    "september", "oktober", "november", "desember", "dømt", "domfelt", "anmeldt",
    "siktet", "sikta", "tiltalt", "diagnostisert", "innlagt", "utskrevet", "utskriven",
}


def clause_dates(span: str) -> List[str]:
    """Return the dates and bare years ANNOTATION_SPEC B13 nests inside a clause.

    Longest form first (`3. mars 2021`, `12.05.2019`, `mars 2021`, then a bare
    year as its own token), so a year that belongs to a fuller date is not
    emitted twice. Digits glued to `/`, `-` or another digit are part of an
    identifier (`2018/45678`, `2018-475963`) and are left alone, per B13.

    Args:
        span: A labelled clause.

    Returns:
        The date substrings, in order of appearance, without duplicates.
    """
    found: List[str] = []
    taken: List[Tuple[int, int]] = []
    for m in _CLAUSE_DATE_RE.finditer(span):
        if any(a < m.end() and m.start() < b for a, b in taken):
            continue
        if re.fullmatch(r"(?:19|20)\d{2}", m.group(0)):
            # A bare four-digit number is a year only with a temporal cue before it;
            # `betalte 2000 kroner` and `2000 høner` are amounts.
            prev = re.findall(r"[\wæøåÆØÅ]+", span[:m.start()])
            if not prev or prev[-1].lower() not in _YEAR_CUES:
                continue
        taken.append((m.start(), m.end()))
        if m.group(0) not in found:
            found.append(m.group(0))
    return found


# ---------------------------------------------------------------------------
# Gate orchestration per document
# ---------------------------------------------------------------------------

_TIER_A_VALIDATORS = {
    "NATIONAL_ID": ident.is_valid_fodselsnummer,
    "ORG_NUMBER": ident.is_valid_org_number,
    "BANK_ACCOUNT": ident.is_valid_bank_account,
    "IBAN": ident.is_valid_iban_no,
    "CREDIT_CARD": ident.is_valid_luhn,
    "TAX_ID": ident.is_valid_tax_id,
    # Only the IMEI branch of DEVICE_ID declares a checksum at all; a UUID or a
    # MAC address is recorded with checksum_valid=None and never reaches here.
    "DEVICE_ID": ident.is_valid_luhn,
}

# Identifiers with no checksum but a closed set of generated shapes. The record
# declares them valid, so G4 fails a value that no longer matches any shape
# (a mangled planned string) the way it fails a broken check digit.
_TIER_A_FORMAT_VALIDATORS = {
    "FIREARMS_LICENSE": ident.is_valid_firearms_license,
    "VESSEL_REGISTRATION": ident.is_valid_vessel_registration,
}


def build_tier_a_findings(record: Record) -> List[dict]:
    """Build G4 findings: declared vs. actual checksum validity for Tier A values."""
    findings = []
    for pv in record.planned:
        if pv.tier == "A" and pv.type in _TIER_A_FORMAT_VALIDATORS:
            findings.append({
                "type": pv.type, "value": pv.value, "declared_valid": True,
                "actual_valid": _TIER_A_FORMAT_VALIDATORS[pv.type](pv.value),
            })
            continue
        if pv.tier != "A" or pv.checksum_valid is None:
            continue
        validator = _TIER_A_VALIDATORS.get(pv.type)
        if validator is None:
            continue
        findings.append({
            "type": pv.type, "value": pv.value,
            "declared_valid": pv.checksum_valid, "actual_valid": validator(pv.value),
        })
    return findings


@dataclass
class GenerationConfig:
    """Run-wide configuration threaded through document generation."""

    strategy: str
    invalid_checksum_rate: float
    retries: int
    near_dup_threshold: float
    g7_policy: str  # "reject" or "report"
    max_new_tokens: int = 700
    temperature: float = 0.75
    batch_size: int = 4
    repair_temperature: float = 0.3
    max_repairs: int = 2
    repair_max_missing: int = 2
    repair_missing_per_values: int = 8
    length_factor: float = 1.9
    repetition_threshold: float = 0.06
    hard_max_chars: int = 10000
    audit: bool = True
    max_audit_repairs: int = 1
    audit_max_new_tokens: int = 512
    nynorsk_gate: bool = True  # act on G17 (repair, then reject); the count is recorded either way
    max_nynorsk_repairs: int = 1
    dataset: str = "train"
    difficulty_weights: Optional[Dict[str, float]] = None
    negative_bank: Dict[str, List[dict]] = field(default_factory=dict)
    negative_cap: int = dataset_mod.NEGATIVE_CAP_PER_RUN
    negative_ledger: Optional[NegativeLedger] = None
    sectioning: str = "auto"  # "auto", "off" or "always"; see gendoc_sections.needs_sections
    section_retries: int = 3  # generations per section: the first and two regenerations
    section_join_redos: int = 3  # sections regenerated because the joined document failed
    known_clause_texts: List[str] = field(default_factory=list)  # every literal clause text of the dataset's bank (G6)
    coherence_log: List[dict] = field(default_factory=list)  # one CoherenceReport.as_dict() per record that went on
    coherence_rejected: int = 0  # records `check_record_coherence` refused before any model call
    max_coherence_redraws: int = 5  # fresh samples tried for one attempt before giving up
    recall_tagger: Optional[object] = None  # a `gendoc_recall` tagger (RecallTagger / MockTagger); None: no recall auditor
    recall_max_new_tokens: int = 320
    restatement_check: bool = False  # G19_restatement: one targeted model call per document (the CLI turns it on)
    insert_repair: bool = True  # a section missing values gets them inserted in sentences of their own (never rewritten)
    insert_max_new_tokens: int = 110
    cross_section_repeat_factor: float = 3.0  # a section is refused at this multiple of `repetition_threshold` against earlier sections
    recall_types: List[str] = field(default_factory=list)  # the type names `validate_labels` allows


@dataclass
class DocPlan:
    """What the batch plan fixes for one document before any attempt is made.

    The plan owns density, not the sampler: genre, length band, profile, type
    target, Art. 9 cap and any coverage-scheduled types are all decided for the
    whole batch up front, so density and coverage are batch properties and every
    retry of a document keeps the same shape.
    """

    idx: int
    genre: str
    variant: str
    form: str
    length_band: Tuple[int, int]
    forced_types: List[str]
    profile: str = "typical"
    type_target: int = 7
    art9_cap: int = 1
    pii_free: bool = False
    near_miss_only: bool = False  # no personal data, only planted near-misses; the label set is `{}`
    n_negatives: int = 0
    instances: Dict[str, int] = field(default_factory=dict)  # repeatable type -> instances planned (2..4)
    id_block: List[str] = field(default_factory=list)  # types the document's identification block must carry


@dataclass
class DocState:
    """Per-document progress across attempts, repairs and batches."""

    plan: DocPlan
    attempt: int = 0
    repairs: int = 0  # repair passes used in the current attempt
    repairs_total: int = 0
    gate_log: List[dict] = field(default_factory=list)
    record: Optional[Record] = None
    last_text: Optional[str] = None
    gen_seconds: float = 0.0
    generate_calls: int = 0
    audit_repairs: int = 0  # audit repair passes used in the current attempt
    audit_repairs_total: int = 0
    audit_calls: int = 0
    audit_seconds: float = 0.0
    audit_log: List[dict] = field(default_factory=list)
    nynorsk_repairs: int = 0  # G17 rewrite passes used in the current attempt
    nynorsk: Optional[dict] = None  # G17 count of the current attempt, before and after the rewrite
    meta_removed: Dict[int, List[dict]] = field(default_factory=dict)  # G16: section index (-1: whole text) -> sentences deleted
    result: Optional[dict] = None
    section_plan: Optional["sections_mod.SectionPlan"] = None
    queued: Set[int] = field(default_factory=set)  # sections with a job queued or in flight
    section_calls: int = 0
    coherence_log: List[dict] = field(default_factory=list)  # this document's share of `config.coherence_log`
    coherence_rejected: int = 0  # this document's share of `config.coherence_rejected`
    recall: Optional[dict] = None  # the recall auditor's candidates and replies for the current attempt
    recall_log: Optional[dict] = None  # what the recall auditor found and decided (kept for the metadata)
    recall_tagger_seconds: float = 0.0
    recall_llm_seconds: float = 0.0
    recall_added: List[Tuple[str, str]] = field(default_factory=list)  # `(type, span)` the auditor labelled
    restate: Optional[dict] = None  # the targeted restatement check in flight (clauses asked about)
    restate_log: Optional[dict] = None  # what the check asked, answered and added (kept for the metadata)
    restate_added: List[Tuple[str, str]] = field(default_factory=list)  # `(type, span)` the check labelled
    restate_seconds: float = 0.0
    surfaces: Dict[str, str] = field(default_factory=dict)  # planned identifier/date -> the other valid form the text wrote


def _doc_seed(base_seed: int, idx: int, attempt: int) -> int:
    return base_seed * 100003 + idx * 97 + attempt


def check_record_coherence(record: Record) -> List[Tuple[str, str, int]]:
    """Test a sampled record's cast against the rules of `gendoc_coherence`.

    Returns:
        `(rule, role, age)` for each violation; empty when the cast is possible or the record
        has no subject.
    """
    if record.person is None:
        return []
    members = [coherence.Member(p.role or "subject", p.person.age(record.today))
               for p in record.parties if not p.is_subject]
    return coherence.check(record.person.age(record.today), members)


def new_attempt_record(state: DocState, base_seed: int, taxonomy_index: Dict[str, dict],
                       clause_bank: dict, public_figures: Set[str], config: GenerationConfig) -> Record:
    """Sample the record for the state's next attempt, deterministically from its doc seed.

    The sampler repairs an impossible cast (`gendoc_coherence.enforce_cast`); this is the
    independent test of the result. A record that still fails it is released and sampled
    again from a derived seed -- before any prompt is built, so no model call is spent on it
    -- and counted in `config.coherence_rejected`.
    """
    state.attempt += 1
    state.repairs = 0
    state.audit_repairs = 0
    state.nynorsk_repairs = 0
    state.nynorsk = None
    state.recall = None
    state.recall_log = None
    state.recall_added = []
    state.restate = None
    state.restate_log = None
    state.restate_added = []
    state.restate_seconds = 0.0
    state.meta_removed = {}
    state.surfaces = {}
    state.section_plan = None
    state.queued = set()
    plan = state.plan
    if config.negative_ledger is None:
        config.negative_ledger = NegativeLedger(config.negative_cap)
    if state.record is not None:
        config.negative_ledger.release(state.record.planted_negatives)
    for redraw in range(config.max_coherence_redraws + 1):
        doc_seed = _doc_seed(base_seed, plan.idx, state.attempt) + redraw * 7_919_000
        rng = random.Random(doc_seed)
        record = sample_record(
            rng, doc_seed, plan, config.strategy, taxonomy_index, clause_bank, public_figures,
            negative_bank=config.negative_bank, difficulty_weights=config.difficulty_weights,
            dataset=config.dataset, negative_ledger=config.negative_ledger,
        )
        if not check_record_coherence(record):
            break
        config.coherence_rejected += 1
        state.coherence_rejected += 1
        config.negative_ledger.release(record.planted_negatives)
    else:
        raise RuntimeError(f"no coherent record for plan {plan.idx} after {config.max_coherence_redraws} redraws")
    if record.coherence is not None:
        config.coherence_log.append(record.coherence)
        state.coherence_log.append(record.coherence)
    for pv in record.planned:
        if pv.tier == "A" and pv.checksum_valid is not None and rng.random() < config.invalid_checksum_rate:
            value, valid = _generate_value_kind(pv.type, random.Random(doc_seed + 1), record.person,
                                                invalid_rate=1.0, today=record.today)
            if valid is not None:
                pv.value, pv.checksum_valid = value, valid
    state.record = record
    return record


_BIRTH_CUE_RE = re.compile(r"(?:født|fødd|fødselsdato|fødselsdag|f\.)\s*(?:den\s*|:\s*)?$", re.IGNORECASE)


def _date_of_birth_forms(person: Person) -> Set[str]:
    d = person.birth_date
    return {
        f"{d.day:02d}.{d.month:02d}.{d.year}", f"{d.day}.{d.month}.{d.year}",
        f"{d.day:02d}.{d.month:02d}.{d.year % 100:02d}", f"{d.day}. {_MONTHS_NB[d.month - 1]} {d.year}",
    }


def _conventions_after_additions(text: str, output: Dict[str, List[str]], types: Sequence[str]) -> Dict[str, List[str]]:
    """Apply the label conventions again to the labels a later pass added (the auditor's, the restatement check's).

    Those spans come in after `evaluate_candidate` applied the conventions, so a `45 år` the auditor wrote is
    not yet `45 år gammel`. The result is used only when it still validates.
    """
    new, _changes, _problems = review.apply_conventions(text, output)
    new = _prune_redundant_nested(text, new)
    if validate_record({"text_input": text, "output": new}, list(types)):
        return output
    return new


def _prune_redundant_nested(text: str, output: Dict[str, List[str]]) -> Dict[str, List[str]]:
    """Drop a span every occurrence of which sits inside a longer span of the same type.

    Labelling `Dr. Kari Hansen` from the sweep when `Kari Hansen` was planned
    would otherwise tag one mention twice, which `validate_labels.py` rejects
    as REDUNDANT_NESTED.
    """
    return review.prune_redundant_nested(text, output)


_AGE_ABSORBERS = ("FAMILY_RELATION", "AGE_INFO", "ANIMAL_INFO")


def _drop_absorbed_spans(text: str, output: Dict[str, List[str]],
                         agency_names: Set[str]) -> Dict[str, List[str]]:
    """Drop labels that ANNOTATION_SPEC says a larger span absorbs.

    The labeller marks every occurrence of a planned string, so a string whose
    every occurrence lies inside a span of another type is a label the spec does
    not allow:

    * an AGE inside a FAMILY_RELATION, AGE_INFO or ANIMAL_INFO span ("12 år" in
      "to barn på 15 og 12 år") is not tagged again;
    * a LOCATION inside an organisation's or authority's own name ("Fredrikstad"
      in "Fredrikstad Sjømat AS") is not a LOCATION. A city inside an ADDRESS is,
      and is left alone;
    * a date or year whose every occurrence lies inside an identifier (`2022` in the case number
      `2022/44917`) is not a date.

    Args:
        text: The document.
        output: `{TYPE: [spans]}`.
        agency_names: Known authority and institution names.

    Returns:
        The output without the absorbed spans; types left empty are removed.
    """
    def intervals(spans: Sequence[str]) -> List[Tuple[int, int]]:
        return gates._covered_intervals(text, spans)

    def absorbed(span: str, wide: List[Tuple[int, int]]) -> bool:
        spots = intervals([span])
        return bool(spots) and all(any(lo <= a and b <= hi for lo, hi in wide) for a, b in spots)

    out = {k: list(v) for k, v in output.items()}
    wide_age = [iv for t in _AGE_ABSORBERS for iv in intervals(out.get(t, []))]
    out["AGE"] = [s for s in out.get("AGE", []) if not absorbed(s, wide_age)]
    names = list(out.get("ORGANIZATION", [])) + [a for a in agency_names if a in text]
    wide_org = intervals(names) + [(m.start(), m.end()) for m in review._ORG_NAME_RE.finditer(text)]
    out["LOCATION"] = [s for s in out.get("LOCATION", []) if not absorbed(s, wide_org)]
    wide_id = [iv for t in review._IDENTIFIER_TYPES for iv in intervals(out.get(t, []))]
    for etype in ("DATE_TIME", "DATE_OF_BIRTH"):
        out[etype] = [s for s in out.get(etype, []) if not absorbed(s, wide_id)]
    return {k: v for k, v in out.items() if v}


def _seeded_clause_literals(record: Record) -> List[str]:
    """The seeded clause texts of a record: the words G6 and G12 must not count as the model's prose."""
    return [pv.value for pv in record.planned if pv.value_kind == "clause" and pv.value]


def _ownership_context(record: Record) -> Optional[dict]:
    """Whose-value context for G14: the subject's names and pronouns, and the clinicians' names.

    A planned HPR number is a clinician's; the gate rejects it when the text writes it next to
    the subject (or the subject's pronoun) and not next to a clinician's name or title.
    """
    if record.person is None:
        return None
    person = record.person
    pronouns = {("M", "nb"): ["han", "ham", "hans"], ("F", "nb"): ["hun", "henne", "hennes"],
                ("M", "nn"): ["han", "hans"], ("F", "nn"): ["ho", "henne", "hennar"]}[(person.gender, record.form)]
    clinicians = []
    for party in record.parties:
        if party.role in _CLINICIAN_ROLES or (party.role == "author" and (record.signatory_role or "") in _CLINICAL_TITLES):
            clinicians += [party.person.full_name, party.person.last_name]
    return {"subject_refs": [person.full_name, person.first_name, person.last_name, *pronouns],
            "clinician_refs": clinicians}


def _role_specs(record: Record) -> List[dict]:
    """The planted role words as the dicts `gates.role_word_violations` takes."""
    return [{"word": pv.value, "name": pv.anchor, "definite": pv.value in genres_mod.DEFINITE_ROLE_WORDS}
            for pv in record.planned if pv.anchor]


def _relabelled_roles(specs: Sequence[dict], text: str) -> Tuple[List[dict], Dict[str, str]]:
    """Rewrite planted role words to the inflected surface the model wrote, where that is safe.

    The model often writes "fastlegen Kari Hansen" for the planted "fastlege". When every
    occurrence of the planted string is that one inflected form and stands beside the person's
    name (`gates.relabel_inflected_roles`), the planted EMPLOYMENT value becomes the written
    surface, the way a seeded clause is extended to what the model wrote; otherwise the specs are
    returned unchanged and G2/G14 judge the text as before.

    Args:
        specs: `_role_specs` of the record.
        text: The document or section.

    Returns:
        `(specs with the relabelled words, {planted word: surface})`.
    """
    surfaces = gates.relabel_inflected_roles(text, specs)
    return [{**spec, "word": surfaces.get(spec["word"], spec["word"])} for spec in specs], surfaces


def _record_with_roles(record: "Record", surfaces: Dict[str, str]) -> "Record":
    """A copy of the record whose planted role words are the relabelled surfaces (the original is untouched).

    The original stays as planned because a later attempt may write the bare word, and the
    repair prompt must still ask for what was planned.
    """
    if not surfaces:
        return record
    planned = [dataclasses.replace(pv, value=surfaces[pv.value]) if pv.anchor and pv.value in surfaces else pv
               for pv in record.planned]
    return dataclasses.replace(record, planned=planned)


def _diagnose_missing(planned: Sequence[PlannedValue], missing: Sequence[str], text: str) -> List[dict]:
    """How the model handled each planned string G2 did not find: another form, other words, left out (see `gates.diagnose_missing`)."""
    by_value = {pv.value: pv for pv in planned if pv.value}
    out = []
    for value in missing:
        pv = by_value.get(value)
        if pv is None:
            out.append({"value": value, "type": "NEGATIVE", "class": "negative", "found": None})
        else:
            out.append(gates.diagnose_missing(value, pv.type, pv.value_kind, text))
    return out


def _surface_forms(planned: Sequence[PlannedValue], text: str) -> Dict[str, str]:
    """Planned identifiers and dates the text writes in another valid surface form: `{planned: written}`.

    An IBAN in groups of four, an account number without its dots, `891 920 210 MVA`, a phone number with or
    without `+47`, `8. juni 2024` for `08.06.2024` is the planned value; its label takes the form that was
    written (`gates.surface_variant`: identical digits or letters, or the identical calendar date). A form
    that two planned values would share, or that is itself another planned string, is not taken.
    """
    planned_values = {pv.value for pv in planned if pv.value}
    forms: Dict[str, str] = {}
    for pv in planned:
        if not pv.value or pv.value_kind != "value" or pv.anchor or pv.value in text:
            continue
        written = gates.surface_variant(pv.value, pv.type, text)
        if written and written not in planned_values:
            forms[pv.value] = written
    counts = collections.Counter(forms.values())
    return {planned_value: written for planned_value, written in forms.items() if counts[written] == 1}


def _record_with_surfaces(record: Record, forms: Dict[str, str]) -> Record:
    """The record with each planned value that was written in another form replaced by that form."""
    if not forms:
        return record
    planned = [dataclasses.replace(pv, value=forms[pv.value]) if pv.value in forms and not pv.anchor else pv
               for pv in record.planned]
    return dataclasses.replace(record, planned=planned)


def _verbatim_with_roles(planned_values: Sequence[str], role_values: Sequence[str],
                         negative_texts: Sequence[str], text: str) -> Tuple[bool, List[str]]:
    """G2 over the literals, the negatives and the role words.

    A role word is present in either capitalisation (it opens a sentence as often as not), as a
    whole word; every other literal is exact. Returns `(all present, the missing strings)`.
    """
    roles = set(role_values)
    ok, missing = gates.gate_verbatim([v for v in planned_values if v not in roles] + list(negative_texts), text)
    role_missing = [w for w in role_values if not gates.role_present(w, text)]
    return ok and not role_missing, missing + role_missing


def evaluate_candidate(
    state: DocState, raw_text: str, finished: bool, *, taxonomy_index: Dict[str, dict],
    public_figures: Set[str], place_names: Set[str], agency_names: Set[str],
    config: GenerationConfig, accepted_ngrams: List[Set[Tuple[str, ...]]],
) -> Tuple[str, Optional[List[str]]]:
    """Run every per-document gate on one generated (or repaired) text.

    Args:
        state: The document's state; its `record` is the record being realised.
        raw_text: Backend output.
        finished: Whether the backend stopped on end-of-sequence rather than
            on the token budget.
        taxonomy_index: Type name -> taxonomy entry.
        public_figures: Embedded public-figure set (G3).
        place_names: Known place names (G7).
        agency_names: Known agency names (G7).
        config: Run configuration.
        accepted_ngrams: 5-gram sets of already-accepted documents (G6).

    Returns:
        ("accepted", None) with `state.result` filled in; ("repair", missing
        values) when G2 found only a few missing values and a repair pass is
        still allowed; or ("retry", None) for any other failure. Every outcome
        is appended to `state.gate_log`.
    """
    record = state.record
    attempt = state.attempt
    stage_tag = {"attempt": attempt, "repair": state.repairs}
    clause_literals = _seeded_clause_literals(record)

    def fail(stage: str, detail) -> Tuple[str, None]:
        state.gate_log.append({**stage_tag, "stage": stage, "ok": False, "detail": detail})
        return "retry", None

    raw_text = raw_text.strip()
    state.last_text = raw_text
    if config.strategy == "seeded":
        # The seeded prompt never asks for markers, so any ⟦ ⟧ is the model
        # copying syntax it was not given (pilot_v1 accepted a HEALTH span
        # "setning" this way); it is never parsed as a label.
        if "⟦" in raw_text or "⟧" in raw_text:
            return fail("marker_leak", "marker characters in a seeded-strategy document")
        clean_text, marked_spans = raw_text, {}
    else:
        clean_text, marked_spans, marker_ok, marker_err = strip_markers(raw_text, set(taxonomy_index))
        if not marker_ok:
            return fail("marker", marker_err)
    state.last_text = clean_text

    if not finished:
        return fail("G10_truncated", "generation hit the token budget before end of sequence")
    if state.section_plan is None:
        clean_text, dropped_lines = review.drop_defective_lines(clean_text, _document_literals(record) + [
            span for spans in marked_spans.values() for span in spans])
        if dropped_lines:
            state.gate_log.append({**stage_tag, "stage": "defective_lines_dropped", "ok": True, "detail": dropped_lines})
    placeholders_ok, placeholder_hits = gates.gate_placeholders(clean_text)
    if not placeholders_ok:
        return fail("G0_placeholder", placeholder_hits)
    clean_text, meta_ok, meta_hits = _drop_meta_statements(
        state, -1, clean_text,
        _document_literals(record) + [span for spans in marked_spans.values() for span in spans],
        delete=state.section_plan is None)
    if not meta_ok:
        return fail("G16_meta_statement", meta_hits)
    # A cast parenthetical ("(vitne til hendelsen; kvinne, 17 år)") belongs to the first mention of the person
    # only; a later copy is taken out, the first one stays.
    clean_text, stripped_parens = natural.strip_repeated_cast_parentheticals(clean_text)
    if stripped_parens:
        state.gate_log.append({**stage_tag, "stage": "cast_parentheticals_stripped", "ok": True,
                               "detail": stripped_parens})
    clean_text, birth_rewrites = natural.rewrite_birth_cue(
        clean_text, [pv.value for pv in record.planned if pv.type == "NATIONAL_ID" and pv.value])
    if birth_rewrites:
        state.gate_log.append({**stage_tag, "stage": "birth_cue_rewritten", "ok": True, "detail": birth_rewrites})
    state.last_text = clean_text
    length_ok, length = gates.gate_length(clean_text, config.hard_max_chars)
    if not length_ok:
        return fail("G10_length", {"length": length, "band_max": record.length_band[1],
                                   "hard_max": config.hard_max_chars})
    # In a sectioned document the form fields and headings that legitimately repeat from section to section
    # are not counted; the threshold for prose is the same one.
    repetition_ok, repetition = gates.gate_internal_repetition(
        gates.prose_lines(clean_text) if state.section_plan is not None else clean_text,
        config.repetition_threshold, exempt=clause_literals)
    if not repetition_ok:
        detail = {"repeat_8gram_share": repetition, "threshold": config.repetition_threshold}
        if state.section_plan is not None:
            detail["breakdown"] = gates.repetition_breakdown([sec.text for sec in state.section_plan.sections])
        return fail("G12_repetition", detail)
    literal_values = [
        pv.value for pv in record.planned
        if pv.value is not None and (pv.value_kind == "value" or pv.strategy == "seeded")
    ]
    no_subject = record.pii_free or record.near_miss_only
    if no_subject and literal_values:
        return fail("plan_inconsistent", "a PII-free record must plan no values")
    negative_texts = _realise_negatives(record.planted_negatives, clean_text)
    # A role word written only in one inflected form, always beside its person's name, is relabelled
    # to that form before G2 and G14 look at it (see `_relabelled_roles`); from here `record` is the
    # relabelled copy, so the labels, the G7 role sweep and the accepted result all use the surface.
    _specs, role_surfaces = _relabelled_roles(_role_specs(record), clean_text)
    record = _record_with_roles(record, role_surfaces)
    # An identifier or date written in another valid surface form stays the planned value (checksums are
    # read from the planned form); its label takes the written form.
    checksum_record = record
    value_surfaces = _surface_forms(record.planned, clean_text)
    if value_surfaces:
        record = _record_with_surfaces(record, value_surfaces)
        state.surfaces.update(value_surfaces)
        state.gate_log.append({**stage_tag, "stage": "surface_forms", "ok": True,
                               "detail": [{"planned": a, "written": b} for a, b in value_surfaces.items()]})
    literal_values = [
        pv.value for pv in record.planned
        if pv.value is not None and (pv.value_kind == "value" or pv.strategy == "seeded")
    ]
    role_values = [pv.value for pv in record.planned if pv.anchor]
    g2_ok, g2_missing = _verbatim_with_roles(literal_values, role_values, negative_texts, clean_text)
    # A planted near-miss sentence the model did not write costs the document one negative, not its labels
    # (nothing about a negative is labelled), so it is not worth a rewrite; a document made of negatives
    # alone keeps the rule, since without them it has no content.
    if not record.near_miss_only:
        absent = [m for m in g2_missing if m in negative_texts]
        if absent:
            g2_missing = [m for m in g2_missing if m not in absent]
            negative_texts = [n for n in negative_texts if n not in absent]
            g2_ok = not g2_missing
            state.gate_log.append({**stage_tag, "stage": "negatives_not_written", "ok": True, "detail": absent})
    missing_marks = [pv.type for pv in record.planned if pv.strategy == "marked" and pv.type not in marked_spans]
    if not g2_ok or missing_marks:
        state.gate_log.append({**stage_tag, "stage": "G2_verbatim", "ok": False,
                               "detail": {"missing_values": g2_missing, "missing_marked_types": missing_marks,
                                          "diagnosis": _diagnose_missing(record.planned, g2_missing, clean_text)}})
        # A 600-character note plants five values and a case file plants
        # twenty-five; allowing the same two missing values in both meant every
        # case file was discarded for one inflected string out of twenty-five,
        # which threw away a document whose other twenty-four labels were
        # correct. The repair allowance scales with how much was planted.
        n_planted = max(1, len(literal_values) + len(negative_texts))
        allowance = max(config.repair_max_missing, n_planted // config.repair_missing_per_values)
        if (not missing_marks and len(g2_missing) <= allowance
                and state.repairs < config.max_repairs):
            return "repair", g2_missing
        return "retry", None

    clauses = [pv.value for pv in record.planned if pv.value_kind == "clause" and pv.value]
    clauses += [span for spans in marked_spans.values() for span in spans]
    placement_ok, placement_hits = gates.gate_negative_placement(clean_text, negative_texts, clauses)
    if not placement_ok:
        return fail("G15_negative_placement", placement_hits)
    slot_ok, slot_hits = gates.gate_slot_labels(clean_text, clauses + negative_texts)
    if not slot_ok:
        return fail("G9_slot", slot_hits)
    tabular_ok, tabular_hits = gates.gate_tabular_dump(clean_text, literal_values + negative_texts)
    if not tabular_ok:
        return fail("G13_tabular", tabular_hits)
    roles_ok, role_hits = gates.gate_identifier_roles(
        clean_text, [(pv.type, pv.value) for pv in record.planned if pv.value_kind == "value"],
        literal_values + negative_texts, owners=_ownership_context(record),
        role_words=_role_specs(record))
    if not roles_ok:
        return fail("G14_roles", role_hits)
    # A FAX_NUMBER is only a fax number under a fax label (B20); a number the text introduces as a phone or
    # case number is another type, and one string cannot carry two.
    fax_hits = [{"value": pv.value, "verdict": verdict} for pv in record.planned
                if pv.type == "FAX_NUMBER" and pv.value and (verdict := review.fax_retype(clean_text, pv.value))]
    if fax_hits:
        return fail("G14_fax_cue", fax_hits)
    # G18: a later sentence that says a listed clause again in other words is a restatement (B6), which exact
    # search cannot label, so the document is written again.
    restated = review.restated_clauses(
        clean_text, [(pv.type, pv.value) for pv in record.planned if pv.value_kind == "clause" and pv.value]
        + [(etype, span) for etype, spans in marked_spans.items() for span in spans])
    if restated:
        return fail("G18_restatement", restated)

    # G18: a record defect makes the whole document untrustworthy, whatever its labels say: a truncated
    # or filler field value, a repeated paragraph, a birth date on or after the document's date, two
    # fødselsnummer for one person, a kin clause whose object is its own subject.
    defects = review.document_defects(
        clean_text, persons=[p.person.full_name for p in record.parties],
        national_ids=[pv.value for pv in record.planned if pv.type == "NATIONAL_ID" and pv.value],
        document_date=record.today)
    if defects:
        return fail("G18_record_defect", defects)

    # G21: prose that reads like a template: a run of "<subject> har <noun> <value>." sentences, the cast
    # parenthetical again, or the same facts said again in other words in several paragraphs.
    template = natural.template_prose(clean_text)
    if template:
        return fail("G21_template_prose", [{**h, "match": h["sentences"][0]} for h in template])
    parens = natural.repeated_cast_parentheticals(clean_text)
    if parens:
        return fail("G21_cast_parenthetical", parens)
    restating = natural.cross_section_restatement(clean_text)
    if restating:
        return fail("G22_restated_sentences", [{**h, "match": h["sentence"]} for h in restating])
    again = natural.repeated_statements(
        clean_text, clauses=_planned_clauses(record) + [span for spans in marked_spans.values() for span in spans])
    if again:
        return fail("G22_restated_sentences", again)
    noun = natural.party_noun_misuse(clean_text, record.genre)
    if noun:
        return fail("G23_party_noun", noun)
    clashes = natural.cast_name_clashes([p.person.full_name for p in record.parties])
    if clashes:
        return fail("G23_cast_names", clashes)

    names_to_check = [p.person.full_name for p in record.parties]
    g3_ok, g3_hits = gates.gate_name_collision(names_to_check, clean_text, public_figures, place_names, agency_names)
    if not g3_ok:
        return fail("G3_name_collision", g3_hits)

    tier_a_findings = build_tier_a_findings(checksum_record)
    g4_ok, g4_bad = gates.gate_identifier_checksums(tier_a_findings)
    if not g4_ok:
        return fail("G4_checksum", g4_bad)

    # G6 compares prose with prose. Two documents that draw the same bank clause (or the same
    # pair of clauses of one type) look more alike by that clause alone, so the windows that
    # overlap any clause text of the dataset's bank, and this document's own literals, are not
    # part of the fingerprint.
    ngrams = gates.word_ngrams(clean_text, exempt=clause_literals + config.known_clause_texts)
    g6_ok, g6_sim = gates.gate_near_duplicate(clean_text, ngrams, accepted_ngrams, config.near_dup_threshold)
    if not g6_ok:
        return fail("G6_near_duplicate", g6_sim)

    # G19: a document that contradicts itself (a fødselsnummer against the stated birth date, a man who is a
    # `søster`, `skilt` with a current `ektefelle`, a decision dated after the document, two employers).
    parties_for_check = [{"name": p.person.full_name, "gender": p.person.gender, "birth_date": p.person.birth_date}
                         for p in record.parties]
    fnr_owners = [(pv.value, p.person.full_name) for pv in record.planned if pv.type == "NATIONAL_ID" and pv.value
                  for p in record.parties if pv.hint and p.person.full_name in pv.hint]
    conflicts = consistency.check(clean_text, people=parties_for_check, owners=fnr_owners,
                                  document_date=record.today)
    if conflicts:
        return fail("G19_consistency", conflicts)
    repeated_lists = gates.degenerate_lists(clean_text)
    if repeated_lists:
        return fail("G12_degenerate_list", repeated_lists)

    output = build_output(record, clean_text, marked_spans)

    # docs/ANNOTATION_SPEC.md wants the full clause, and the model finishes a
    # seeded one often enough to matter: "sidan hausten" came back as "sidan
    # hausten 2025". Extending is only safe for the closed set of completions
    # `extend_seeded_clause_spans` allows.
    seeded_clauses = [pv.value for pv in record.planned
                      if pv.value_kind == "clause" and pv.value and pv.type in output]
    extensions, n_extended = gates.extend_seeded_clause_spans(clean_text, seeded_clauses)
    if extensions:
        for pv in record.planned:
            if pv.value in extensions and pv.type in output:
                spans = output[pv.type]
                output[pv.type] = [extensions.get(sp, sp) if sp == pv.value else sp for sp in spans]

    # B38: `27.10.2024 kl. 14:35` is one DATE_TIME span, so a planned date that the model followed
    # with a clock time is labelled with it. A date that also occurs without a time cannot be
    # labelled by exact strings, so the document is written again.
    date_extensions, mixed_dates = gates.extend_date_time_spans(clean_text, output.get("DATE_TIME", []))
    if mixed_dates:
        return fail("B38_date_time_mixed", mixed_dates)
    if date_extensions:
        output["DATE_TIME"] = list(dict.fromkeys(
            form for span in output["DATE_TIME"] for form in date_extensions.get(span, [span])))

    for neg in record.planted_negatives:
        for etype, sub in neg.also_labelled.items():
            if sub in clean_text and sub not in output.get(etype, []):
                output.setdefault(etype, []).append(sub)
    covered = [v for vals in output.values() for v in vals] + negative_texts
    g7_ok, g7_findings = gates.gate_unplanned_pii(clean_text, covered, place_names, agency_names)
    # A PII-free or near-miss-only document planned nothing (a near-miss is covered, but it is not
    # a value), so there is no owner the sweep could attribute a hit to. Every finding rejects,
    # including the ones a normal document would be allowed to label.
    if no_subject:
        if g7_findings:
            return fail("G7_unplanned_pii", g7_findings)
    else:
        rejecting = [f for f in g7_findings if f["action"] == "reject"]
        if rejecting and config.g7_policy == "reject":
            return fail("G7_unplanned_pii", rejecting)

    # Unplanned full names, honorific+surname forms and dates are labelled
    # rather than regenerated (safe because their span boundaries are unambiguous). A name the
    # model invented still has to clear the public-figure check.
    dob_forms = set().union(*[_date_of_birth_forms(p.person) for p in record.parties]) if record.parties else set()
    birth_years = {p.person.birth_date.year for p in record.parties}
    labelled = []
    for f in g7_findings:
        if f["action"] != "label":
            continue
        etype = f["label_type"]
        if f["pattern"] == "birth_year" and int(f["match"]) not in birth_years:
            return fail("G7_unplanned_pii", [{**f, "action": "reject", "pattern": "contradictory_birth_date"}])
        if etype == "DATE_TIME" and f["match"] in dob_forms:
            etype = "DATE_OF_BIRTH"
        elif etype == "DATE_TIME" and _BIRTH_CUE_RE.search(clean_text[max(0, f["start"] - 30):f["start"]]):
            # An invented birth date that disagrees with the fødselsnummer is
            # an incoherent record, and labelling it DATE_TIME would be wrong too.
            return fail("G7_unplanned_pii", [{**f, "action": "reject", "pattern": "contradictory_birth_date"}])
        if etype == "PERSON":
            bare = re.sub(r"^(?:Fru|Herr|Frk\.|Frøken|Dr\.|Mr\.|Mrs\.|Ms\.)\s+", "", f["match"])
            if bare in public_figures or f["match"] in public_figures:
                return fail("G3_name_collision", [f["match"]])
        if f["match"] not in output.get(etype, []):
            output.setdefault(etype, []).append(f["match"])
            labelled.append({"type": etype, "text": f["match"], "pattern": f["pattern"]})
    # A role word beside a person nothing planned a role for is an incompleteness of the same kind
    # as the unplanned name (docs/ANNOTATION_SPEC.md: the role word of a specific individual is
    # EMPLOYMENT). `sweep_unplanned_roles` labels the string when every occurrence of it is a role
    # word of a labelled person and rejects the document when one is not.
    if not no_subject:
        role_findings = gates.sweep_unplanned_roles(
            clean_text, output.get("PERSON", []), genres_mod.professional_lexicon(), role_values,
            output.get("EMPLOYMENT", []))
        g7_findings = g7_findings + role_findings
        rejecting_roles = [f for f in role_findings if f["action"] == "reject"]
        if rejecting_roles and config.g7_policy == "reject":
            return fail("G7_unplanned_pii", rejecting_roles)
        for f in role_findings:
            if f["action"] == "label" and f["match"] not in output.get("EMPLOYMENT", []):
                output.setdefault("EMPLOYMENT", []).append(f["match"])
                labelled.append({"type": "EMPLOYMENT", "text": f["match"], "pattern": f["pattern"]})
    # Kin, marital and employer mentions and bare kin nouns (`ektefellen Astrid Knudsen`, `ansatt hos X`,
    # `gift med Trine Vaage`) are FAMILY_RELATION / MARITAL_STATUS with the person nested.
    if not no_subject:
        kin_findings = review.sweep_mentions(clean_text, output, gates._covered_intervals(clean_text, negative_texts))
        for f in kin_findings:
            output.setdefault(f["label_type"], []).append(f["match"])
            labelled.append({"type": f["label_type"], "text": f["match"], "pattern": f["pattern"]})
    # An animal is no subject of a person-type clause: a text that says `hunden er onkel til X` is garbled, and
    # the label would be wrong whichever way it is read, so the document is written again.
    animal = [{"type": t, "span": sp} for t in review._PERSON_TYPE_CLAUSES for sp in output.get(t, [])
              if review.animal_subject_only(clean_text, sp)]
    if animal:
        return fail("G18_animal_subject", animal)
    # The label conventions of docs/ANNOTATION_SPEC.md that need only the text and the labels.
    output, convention_changes, convention_problems = review.apply_conventions(
        clean_text, output, birth_forms=dob_forms)
    if convention_problems:
        return fail("G18_label_convention", convention_problems)
    output = _drop_absorbed_spans(clean_text, output, agency_names)
    output = _prune_redundant_nested(clean_text, output)
    # G19: one current spouse, one account per person, one number per company, a table cell of the type its
    # header names, no other script, no English words. The names are every labelled person, the ones the model
    # invented included.
    names_all = list(dict.fromkeys([p.person.full_name for p in record.parties] + output.get("PERSON", [])))
    conflicts_p5 = consistency.text_checks(clean_text, names_all)
    if conflicts_p5:
        return fail("G19_consistency", conflicts_p5)
    # G20: gates on the finished labels: no clause label inside a denial (B15), INSURANCE_NUMBER only beside an
    # insurance word, no two names run together into one PERSON.
    label_defects = review.label_gate_defects(clean_text, output)
    if label_defects:
        return fail("G20_label_gate", label_defects)

    state.gate_log.append({**stage_tag, "stage": "accepted", "ok": True,
                           "g7_findings": g7_findings, "g7_policy": config.g7_policy,
                           "convention_changes": convention_changes})
    tabular = gates.tabular_profile(clean_text, literal_values + negative_texts)
    state.result = {
        "accepted": True, "record": record, "text": clean_text, "output": output,
        "ngrams": ngrams, "tier_a_findings": tier_a_findings, "g7_labelled": labelled,
        "clause_extensions": extensions, "clause_extensions_count": n_extended,
        "date_time_extensions": date_extensions,
        "tabular": tabular,
    }
    return "accepted", None


def _drop_meta_statements(state: DocState, key: int, text: str, protected: Sequence[str],
                          delete: bool = True) -> Tuple[str, bool, List[dict]]:
    """G16: delete the sentences that comment on which persons or data a text holds.

    A sentence that also carries a planted string cannot be deleted without losing a label, and
    with `delete=False` (the joined text of a sectioned document, whose sections were already
    cleaned one by one) nothing is deleted: either way the hits are returned as a failure.

    Args:
        state: The document's state; the deleted sentences are recorded in `state.meta_removed[key]`.
        key: The section index, or -1 for a whole-document text.
        text: The generated text.
        protected: Every planted string the text must keep.
        delete: Whether removable sentences are deleted, as opposed to rejected.

    Returns:
        `(text, passed, hits)`: the text without the deleted sentences, False when something was
        left that could not be deleted, and those sentences.
    """
    if not delete:
        hits = prose.meta_statements(text)
        return text, not hits, hits
    cleaned, removed, stuck = prose.strip_meta_statements(text, protected)
    state.meta_removed[key] = [{"pattern": h["pattern"], "sentence": h["sentence"]} for h in removed]
    return cleaned, not stuck, stuck


def _realise_negatives(negatives: Sequence[PlantedNegative], text: str) -> List[str]:
    """Record on each planted negative the form it takes in `text`, and return those forms.

    Args:
        negatives: The negatives planted in the text's document.
        text: The generated document or section.

    Returns:
        One string per negative, in order: the planted text, or the same text with its
        first letter in the other case when that is what the model wrote.
    """
    surfaces = gates.resolve_surfaces([neg.text for neg in negatives], text)
    for neg, surface in zip(negatives, surfaces):
        neg.surface = surface
    return surfaces


def _document_literals(record: Record) -> List[str]:
    """Every literal string the record plants anywhere: values, seeded clauses, negatives."""
    literals = [pv.value for pv in record.planned
                if pv.value is not None and (pv.value_kind == "value" or pv.strategy == "seeded")]
    return literals + [neg.found for neg in record.planted_negatives]


def _genre_has_opposing_party(genre: str) -> bool:
    return genre in natural.OPPOSING_PARTY_GENRES


def _planned_clauses(record: Record) -> List[str]:
    """The planted clause strings of a record (labelled tier B/C spans whose wording the document must keep)."""
    return [pv.value for pv in record.planned if pv.value_kind == "clause" and pv.value]


def evaluate_section(
    state: DocState, k: int, raw_text: str, finished: bool, *, taxonomy_index: Dict[str, dict],
    place_names: Set[str], agency_names: Set[str], config: GenerationConfig,
) -> Tuple[str, Optional[List[str]]]:
    """Run the per-section gates on one generated (or repaired) section.

    The gates that look at one passage run here, so a failure is attributed to its
    section and only that section is repaired or regenerated: the model's output
    is complete, G0 placeholders, G2 that this section's own values and negatives
    are present, G9 that no heading or label names a category, G13 and G14 on the
    section's fields and identifiers, G7 that nothing unplanned appeared. The gates
    that need the whole document (G1, G3, G4, G6, G12 across sections, G11, the
    total length) run on the joined text in `evaluate_candidate`.

    Args:
        state: The document's state; `state.section_plan` is the plan.
        k: Index of the section.
        raw_text: Backend output for the section.
        finished: Whether the backend stopped on end-of-sequence.
        taxonomy_index: Type name -> taxonomy entry.
        place_names: Known place names (G7).
        agency_names: Known agency names (G7).
        config: Run configuration.

    Returns:
        ("ok", None) with the section's `raw` and `text` set; ("repair", missing
        values) when a repair of this section is allowed; ("retry", None) when the
        section must be regenerated. Every failure is appended to `state.gate_log`
        with the section's index.
    """
    record, plan = state.record, state.section_plan
    section = plan.sections[k]
    tag = {"attempt": state.attempt, "section": k, "section_attempt": section.attempts,
           "repair": section.repairs, "scope": "section"}

    def fail(stage: str, detail) -> Tuple[str, None]:
        entry = {**tag, "stage": stage, "ok": False, "detail": detail}
        state.gate_log.append(entry)
        section.log.append(entry)
        return "retry", None

    # The header and closing blocks of a case file are the program's lines: a draft that comes back for repair
    # carries them already, so they are taken off here and put on again once the text is cleaned.
    has_header = k == 0 and bool(plan.header)
    has_closing = k == len(plan.sections) - 1 and bool(plan.closing)
    if has_header:
        raw_text = raw_text.replace(plan.header, "")
    if has_closing:
        raw_text = raw_text.replace(plan.closing, "")
    text, heading_problems = sections_mod.normalise_section(raw_text, section.heading)
    # `født 13090389143` is the national identity number written as a birth: it is said with its own word.
    text, birth_rewrites = natural.rewrite_birth_cue(
        text, [pv.value for pv in record.planned if pv.type == "NATIONAL_ID" and pv.value])
    if birth_rewrites:
        entry = {**tag, "stage": "birth_cue_rewritten", "ok": True, "detail": birth_rewrites}
        state.gate_log.append(entry)
        section.log.append(entry)
    # `Fødselsnummer: 4114 5323` with a planned telephone number after the label is that number under the wrong
    # label, not a cut fødselsnummer: the label is corrected and the value stays.
    text, relabelled_ids = review.relabel_misplaced_id_labels(
        text, [(pv.type, pv.value) for pv in (record.planned[i] for i in section.items) if pv.value],
        lambda etype: genres_mod.field_label(etype, record.form))
    if relabelled_ids:
        entry = {**tag, "stage": "id_label_corrected", "ok": True, "detail": relabelled_ids}
        state.gate_log.append(entry)
        section.log.append(entry)
    text, meta_ok, meta_hits = _drop_meta_statements(state, k, text, _document_literals(record))
    # A header line with a cut, filler or invented value is taken out rather than the section written again.
    text, dropped_lines = review.drop_defective_lines(text, _document_literals(record), allow_date_header=(k == 0))
    if dropped_lines:
        entry = {**tag, "stage": "defective_lines_dropped", "ok": True, "detail": dropped_lines}
        state.gate_log.append(entry)
        section.log.append(entry)
    # A cast parenthetical already written in an earlier section (or earlier in this one) is taken out.
    earlier_text = "\n\n".join(sec.text for sec in plan.sections[:k] if sec.text)
    text, stripped_parens = natural.strip_repeated_cast_parentheticals(text, earlier_text)
    if stripped_parens:
        entry = {**tag, "stage": "cast_parentheticals_stripped", "ok": True, "detail": stripped_parens}
        state.gate_log.append(entry)
        section.log.append(entry)
    if has_header:
        text = sections_mod.put_header(text, plan.header, section.heading)
    if has_closing:
        text = sections_mod.put_closing(text, plan.closing)
    section.draft = text
    if not finished:
        return fail("G10_truncated", "generation hit the token budget before end of sequence")
    if config.strategy == "seeded":
        if "⟦" in text or "⟧" in text:
            return fail("marker_leak", "marker characters in a seeded-strategy section")
        clean, marked_spans = text, {}
    else:
        clean, marked_spans, marker_ok, marker_err = strip_markers(text, set(taxonomy_index))
        if not marker_ok:
            return fail("marker", marker_err)
    if heading_problems:
        return fail("G9_slot", [{"kind": "category_heading", "clause": None, "line": p["heading"]}
                                for p in heading_problems])
    if not meta_ok:
        return fail("G16_meta_statement", meta_hits)
    placeholders_ok, placeholder_hits = gates.gate_placeholders(clean)
    if not placeholders_ok:
        return fail("G0_placeholder", placeholder_hits)
    field_defects = review.field_value_defects(clean)
    if field_defects:
        return fail("G18_record_defect", [
            {**d, "line": next((ln.strip()[:160] for ln in clean.split("\n") if d["match"] in ln), None)}
            for d in field_defects])
    section_max = min(config.hard_max_chars, 2 * section.chars[1] + 800)
    length_ok, length = gates.gate_length(clean, section_max)
    if not length_ok:
        return fail("G10_length", {"length": length, "section_max": section_max})
    repetition_ok, repetition = gates.gate_internal_repetition(
        clean, config.repetition_threshold, exempt=_seeded_clause_literals(record))
    if not repetition_ok:
        return fail("G12_repetition", {"repeat_8gram_share": repetition,
                                       "threshold": config.repetition_threshold})

    # Prose that restates what an earlier accepted section already says is refused here, while only this
    # section has to be written again; at the join the same repeats cost the document a section redo each.
    earlier_prose = "\n\n".join(sec.text for sec in plan.sections[:k] if sec.text)
    if earlier_prose and section_repeat_threshold(config) is not None:
        repeat_share, repeat_phrases = gates.cross_section_repeat(
            earlier_prose, clean, exempt=_seeded_clause_literals(record))
        if repeat_share > section_repeat_threshold(config):
            section.avoid = repeat_phrases
            return fail("G12_cross_section", {"repeat_8gram_share": round(repeat_share, 4),
                                              "threshold": section_repeat_threshold(config),
                                              "phrases": repeat_phrases})

    repeated_lists = gates.degenerate_lists(clean)
    if repeated_lists:
        return fail("G12_degenerate_list", repeated_lists)

    # G21: a run of "<subject> har <noun> <value>." sentences, or a section made of them, is a list written as
    # prose. G22: sentences that say again, in the same content words, what an earlier section says.
    template = natural.template_prose(clean)
    if template:
        return fail("G21_template_prose", [{**h, "match": h["sentences"][0]} for h in template])
    restating = natural.cross_section_restatement(clean, earlier_prose, limit=natural.SECTION_LIMIT)
    if restating:
        section.avoid = [h["restates"] for h in restating][:3]
        return fail("G22_restated_sentences", [{**h, "match": h["sentence"]} for h in restating])
    # G22, widened: a planted clause already said in an earlier section, a short sentence said twice, "X har
    # handsama saka" said again.
    again = natural.repeated_statements(clean, earlier_prose, _planned_clauses(record))
    if again:
        section.avoid = [h["match"] for h in again][:3]
        return fail("G22_restated_sentences", again)
    noun = natural.party_noun_misuse(clean, record.genre)
    if noun:
        return fail("G23_party_noun", noun)

    planned = [record.planned[i] for i in section.items]
    negatives = [record.planted_negatives[i] for i in section.negatives]
    literals = [pv.value for pv in planned
                if pv.value is not None and (pv.value_kind == "value" or pv.strategy == "seeded")]
    negative_texts = _realise_negatives(negatives, clean)
    # Same relabelling as the joined document: a role word written in one inflected form beside its
    # person's name passes this section as that form. The joined text decides whether the whole
    # document is consistent (a bare use in another section makes it mixed there).
    _specs, role_surfaces = _relabelled_roles(_role_specs(record), clean)
    # A word an earlier, accepted section already wrote bare is a mixed use the moment this section
    # writes it inflected, so it is refused now rather than at the join. Otherwise the joined text
    # decides whether the sections agree on one surface.
    earlier = "\n\n".join(sec.text for sec in plan.sections[:k])
    role_surfaces = {w: sf for w, sf in role_surfaces.items() if not gates.role_present(w, earlier)}
    role_specs = [{**spec, "word": role_surfaces.get(spec["word"], spec["word"])} for spec in _role_specs(record)]
    planned = [dataclasses.replace(pv, value=role_surfaces[pv.value])
               if pv.anchor and pv.value in role_surfaces else pv for pv in planned]
    value_surfaces = _surface_forms(planned, clean)
    if value_surfaces:
        planned = [dataclasses.replace(pv, value=value_surfaces[pv.value])
                   if pv.value in value_surfaces and not pv.anchor else pv for pv in planned]
        state.surfaces.update(value_surfaces)
        entry = {**tag, "stage": "surface_forms", "ok": True,
                 "detail": [{"planned": a, "written": b} for a, b in value_surfaces.items()]}
        state.gate_log.append(entry)
        section.log.append(entry)
    literals = [pv.value for pv in planned
                if pv.value is not None and (pv.value_kind == "value" or pv.strategy == "seeded")]
    g2_ok, g2_missing = _verbatim_with_roles(
        literals, [pv.value for pv in planned if pv.anchor], negative_texts, clean)
    if not record.near_miss_only:
        absent = [m for m in g2_missing if m in negative_texts]
        if absent:
            g2_missing = [m for m in g2_missing if m not in absent]
            negative_texts = [n for n in negative_texts if n not in absent]
            g2_ok = not g2_missing
            entry = {**tag, "stage": "negatives_not_written", "ok": True, "detail": absent}
            state.gate_log.append(entry)
            section.log.append(entry)
    missing_marks = [pv.type for pv in planned if pv.strategy == "marked" and pv.type not in marked_spans]
    if not g2_ok or missing_marks:
        entry = {**tag, "stage": "G2_verbatim", "ok": False,
                 "detail": {"missing_values": g2_missing, "missing_marked_types": missing_marks,
                            "diagnosis": _diagnose_missing(planned, g2_missing, clean)}}
        state.gate_log.append(entry)
        section.log.append(entry)
        # A section lists up to seven items, so two missing is the same share as a quarter of the
        # list; the allowance follows the list, as a whole document's does, up to four.
        n_listed = len(literals) + len(negative_texts)
        allowance = (min(5, max(config.repair_max_missing, math.ceil(0.6 * n_listed))) if config.insert_repair
                     else min(4, max(config.repair_max_missing, n_listed // 2)))
        if (not missing_marks and len(g2_missing) <= allowance
                and section.repairs < config.max_repairs):
            return "repair", g2_missing
        return "retry", None

    clauses = [pv.value for pv in planned if pv.value_kind == "clause" and pv.value]
    clauses += [span for spans in marked_spans.values() for span in spans]
    placement_ok, placement_hits = gates.gate_negative_placement(clean, negative_texts, clauses)
    if not placement_ok:
        return fail("G15_negative_placement", placement_hits)
    slot_ok, slot_hits = gates.gate_slot_labels(clean, clauses + negative_texts)
    if not slot_ok:
        return fail("G9_slot", slot_hits)
    # The header and closing blocks are field lines by design; the whole document is measured at the join.
    block_values = {record.planned[i].value for i in section.fixed}
    tabular_ok, tabular_hits = gates.gate_tabular_dump(
        clean, [v for v in literals if v not in block_values] + negative_texts)
    if not tabular_ok:
        return fail("G13_tabular", tabular_hits)
    everything = _document_literals(record) + list(value_surfaces.values())
    # Every planted role word of the document is checked in every section: a section that uses
    # another section's word for someone else is as wrong as one that misuses its own.
    roles_ok, role_hits = gates.gate_identifier_roles(
        clean, [(pv.type, pv.value) for pv in planned if pv.value_kind == "value"], everything,
        owners=_ownership_context(record), role_words=role_specs, earlier=earlier)
    if not roles_ok:
        return fail("G14_roles", role_hits)
    covered = everything + [sub for neg in record.planted_negatives for sub in neg.also_labelled.values()]
    _g7_ok, g7_findings = gates.gate_unplanned_pii(clean, covered, place_names, agency_names)
    rejecting = [f for f in g7_findings if f["action"] == "reject"]
    if rejecting and config.g7_policy == "reject":
        return fail("G7_unplanned_pii", rejecting)

    entry = {**tag, "stage": "section_accepted", "ok": True}
    state.gate_log.append(entry)
    section.log.append(entry)
    section.raw, section.text = text, clean
    return "ok", None


def section_repeat_threshold(config: "GenerationConfig") -> Optional[float]:
    """Share of a section's 8-word windows that may already stand in the earlier sections (None: no check).

    The document's threshold for prose is `config.repetition_threshold`; this earlier check is three times that, so
    it refuses a section that is plainly a copy and leaves the borderline cases to the join.
    """
    return config.cross_section_repeat_factor * config.repetition_threshold if config.cross_section_repeat_factor else None


def _token_budget(config: GenerationConfig, max_chars: int) -> int:
    # Norwegian runs ~2.6 characters per token under the Qwen tokenizer. The
    # model overshoots its band by 20-40%, and overshoot is accepted, so the
    # budget leaves 60% headroom for it to finish; only output that still hits
    # the budget is truncated and rejected.
    return min(max(config.max_new_tokens, int(max_chars * config.length_factor / 2.6) + 120),
               int(config.hard_max_chars / 2.6) + 120)


def known_clause_texts_of(clause_bank: dict) -> List[str]:
    """Every literal clause text of a bank: the wording G6 must not count as the model's prose."""
    return sorted({
        e["text"] for etype, entries in clause_bank.items() if etype != "negatives"
        for e in entries if "{" not in e["text"] and len(e["text"].split()) >= 3})


def run_generation(
    plans: List[DocPlan], base_seed: int, taxonomy_index: Dict[str, dict], clause_bank: dict,
    public_figures: Set[str], place_names: Set[str], agency_names: Set[str], backend,
    config: GenerationConfig, progress=None,
    accepted_ngrams: Optional[List[Set[Tuple[str, ...]]]] = None,
    before_generate: Optional[Callable[[str, int], None]] = None,
) -> Tuple[List[DocState], dict]:
    """Generate every planned document, `config.batch_size` prompts per backend call.

    A job is one of several kinds, and jobs of different kinds never share a
    backend call because they need different sampling: a fresh attempt (a new
    record from the attempt's doc seed, at the run temperature), a G2 repair of
    the current draft (lower temperature, so the repair stays close to the
    draft), a G11 content audit of an otherwise-accepted document (temperature
    0, because the same document must audit the same way every time), and a G11
    repair that deletes or neutralises what the audit found.

    A document with more than about ten planned items, and every dense or
    case-file document, is generated in sections instead (`gendoc_sections`):
    `section` jobs write one section each, in order, from the sections before it;
    `section_repair` repairs one section's missing values; `section_audit_repair`
    repairs one section's G11 findings. A section that fails its own gates is
    repaired or regenerated alone, up to `config.section_retries` times, and only
    then does the document get a new record. When all sections are in, the joined
    text goes through `evaluate_candidate` (G1-bound checks, G3, G4, G6, G12 across
    sections, the total length) and, if it fails in a way that can be traced to one
    section, that section alone is regenerated.

    Jobs from different documents share a call. Each document's record, prompt
    and gate outcome depend only on its own seed and outputs, so batching
    changes throughput, not which records are sampled.

    A document is only finalised once it has passed every per-document gate and
    audited clean, which is also when its 5-grams join the near-duplicate
    reference set: a document accepted by the gates and then rejected by the
    audit must not make its own regeneration look like a duplicate of itself.

    Args:
        plans: One `DocPlan` per document, in output order.
        base_seed: Run seed.
        taxonomy_index: Type name -> taxonomy entry.
        clause_bank: Loaded clause bank.
        public_figures: Public-figure set (G3).
        place_names: Known place names (G7).
        agency_names: Known agency names (G7).
        backend: Generation backend.
        config: Run configuration.
        progress: Optional callable(state) invoked when a document finishes.
        accepted_ngrams: The near-duplicate reference list (G6). Documents accepted here are appended
            to it, so a caller that runs the plans in several calls, or resumes a run, passes the
            list it rebuilt from the documents already written. None starts empty.
        before_generate: Optional callable(kind, n_jobs) invoked before every backend call, for
            stop-file and GPU-contention checks. It cannot cancel the call; a stop is honoured by
            the caller once the documents in flight are finished.

    Returns:
        Tuple of (final states in plan order, run statistics).
    """
    states = [DocState(plan) for plan in plans]
    queue: collections.deque = collections.deque()
    if not config.known_clause_texts:
        config.known_clause_texts = known_clause_texts_of(clause_bank)
    if config.negative_ledger is None:
        config.negative_ledger = NegativeLedger(config.negative_cap)
    if accepted_ngrams is None:
        accepted_ngrams = []
    stats: collections.Counter = collections.Counter()

    def _purge(st: DocState) -> None:
        """Drop the document's queued jobs: they belong to a record that is being replaced."""
        for job in [j for j in queue if j[0] is st]:
            queue.remove(job)

    def _begin(st: DocState) -> None:
        """Sample the next record and queue its first job: the whole text or section 0."""
        _purge(st)
        new_attempt_record(st, base_seed, taxonomy_index, clause_bank, public_figures, config)
        rec = st.record
        n_items = len(rec.planned) + len(rec.planted_negatives)
        if sections_mod.needs_sections(st.plan.profile, n_items, rec.pii_free or rec.near_miss_only,
                                       config.sectioning):
            st.section_plan = sections_mod.build_plan(rec, random.Random(rec.doc_seed ^ 0x5EC7))
            stats["sectioned_attempts"] += 1
            _advance(st)
        else:
            queue.append((st, "fresh", None))

    def _advance(st: DocState) -> None:
        """Queue the next section that still needs writing, or join and gate the document."""
        plan = st.section_plan
        for sec in plan.sections:
            if not sec.done and sec.index not in st.queued:
                st.queued.add(sec.index)
                sec.repairs = 0
                queue.append((st, "section", sec.index))
                return
        if not st.queued:
            _join_and_gate(st)

    def _finalize(st: DocState) -> None:
        accepted_ngrams.append(st.result["ngrams"])
        if progress:
            progress(st)

    def _queue_repairs(st: DocState, findings: List[dict]) -> None:
        """Queue the repair of an accepted text: the whole text, or each section holding a finding."""
        if st.section_plan is None:
            queue.appendleft((st, "audit_repair", findings))
            return
        spans = sections_mod.section_spans([s_.text for s_ in st.section_plan.sections])
        by_section: Dict[int, List[dict]] = collections.defaultdict(list)
        for f in findings:
            idx = sections_mod.section_at(spans, f["start"])
            by_section[idx if idx is not None else len(spans) - 1].append(f)
        for idx, fs in sorted(by_section.items()):
            st.queued.add(idx)
            st.section_plan.sections[idx].audit_repairs += 1
            queue.appendleft((st, "section_audit_repair", (idx, fs, st.attempt)))

    def _after_accept(st: DocState) -> None:
        """An otherwise-accepted text: G17 on a Nynorsk one, then the G11 audit, then done.

        The Bokmål-only forms are counted and written to the metadata whatever happens. Above the
        threshold the sentences holding them go back to the model once, to be rewritten in Nynorsk
        with every listed value verbatim; the rewrite passes every gate again and returns here, and
        a text still over the threshold is regenerated.
        """
        if st.record.form == "nn":
            check = prose.nynorsk_check(st.result["text"], exempt=_document_literals(st.record))
            first = st.nynorsk["count_before_rewrite"] if st.nynorsk else check["count"]
            st.nynorsk = {"count": check["count"], "per_100_words": check["per_100_words"],
                          "forms": check["forms"], "over_threshold": check["over_threshold"],
                          "count_before_rewrite": first, "rewrites": st.nynorsk_repairs}
            if config.nynorsk_gate and check["over_threshold"]:
                if st.nynorsk_repairs < config.max_nynorsk_repairs:
                    st.nynorsk_repairs += 1
                    stats["nynorsk_rewrites"] += 1
                    _queue_repairs(st, [
                        {"reason": audit.REASON_CODES["NYNORSK"], "kind": "NYNORSK", "quote": sent["quote"],
                         "residue": sent["quote"], "start": sent["start"], "end": sent["end"],
                         "raw_quote": None, "forms": sent["forms"]} for sent in check["sentences"]])
                else:
                    stats["nynorsk_regenerations"] += 1
                    _retry_or_give_up(st, "nynorsk_bokmal")
                return
        if config.audit:
            queue.appendleft((st, "audit", None))
        else:
            _after_audit(st)

    def _after_audit(st: DocState) -> None:
        """The audit is clean: the targeted restatement check, then the recall auditor, then the document is done.

        The restatement check is one model call per document that asks, for every planned clause, whether
        another sentence states it again; `_decide_restatement` labels what the model writes.
        """
        if config.restatement_check:
            clauses = recall.restatement_clauses(
                st.result["output"], [(pv.type, pv.value) for pv in st.record.planned if pv.value])
            if clauses:
                st.restate = {"clauses": clauses}
                queue.appendleft((st, "restate", None))
                return
        _start_recall(st)

    def _decide_restatement(st: DocState, reply: str) -> None:
        """The restatement reply is in: label the spans it wrote, or reject the document (G19_restatement)."""
        info = st.restate
        text = st.result["text"]
        protected = [iv for neg in st.record.planted_negatives for iv in review.occurrences(text, neg.found)]
        verdict = recall.decide_restatement(text, st.result["output"], info["clauses"], reply, sorted(taxonomy_index),
                                            config.recall_types or sorted(taxonomy_index), protected)
        st.restate_log = {"clauses": len(info["clauses"]), "llm_seconds": round(st.restate_seconds, 2),
                          "added": [{"type": a["type"], "span": a["span"], "clause": a["clause"],
                                     "sentence": a["sentence"]} for a in verdict["added"]],
                          "problems": verdict["problems"]}
        st.restate = None
        stats["restatement_checks"] += 1
        stats["restatement_clauses"] += len(info["clauses"])
        if not verdict["ok"]:
            stats["restatement_rejections"] += 1
            st.gate_log.append({"attempt": st.attempt, "repair": st.repairs, "stage": "G19_restatement", "ok": False,
                                "detail": verdict["problems"]})
            _fail_after_accept(st, "G19_restatement", [x for p in verdict["problems"] for x in (p.get("span"), p.get("clause")) if x])
            return
        stats["restatement_spans_added"] += len(verdict["added"])
        if verdict["added"]:
            stats["restatement_docs_with_additions"] += 1
            st.result["output"] = _conventions_after_additions(text, verdict["output"], config.recall_types or sorted(taxonomy_index))
            st.restate_added = [(a["type"], a["span"]) for a in verdict["added"]]
            st.gate_log.append({"attempt": st.attempt, "repair": st.repairs, "stage": "restatement_added", "ok": True,
                                "detail": [{"type": a["type"], "span": a["span"]} for a in verdict["added"]]})
        _start_recall(st)

    def _fail_after_accept(st: DocState, reason: str, needles: Sequence[str]) -> None:
        """A gate that runs after a document was accepted rejected it.

        A sectioned document redoes the one section that holds the text the gate points at (as a failure of the
        joined document does); anything else, or a section out of attempts, is a new record.
        """
        plan = st.section_plan
        if plan is not None and plan.redos_after_join < config.section_join_redos:
            texts = [s_.text for s_ in plan.sections]
            k = next((i for needle in needles for i, t in enumerate(texts) if needle and needle[:60] in t), None)
            if k is not None and plan.sections[k].attempts < config.section_retries:
                plan.redos_after_join += 1
                stats["join_redos"] += 1
                _purge(st)
                st.result = None
                if _redo_section(st, k, reason):
                    return
        _retry_or_give_up(st, reason)

    def _start_recall(st: DocState) -> None:
        """Run the recall auditor if there is one, else the document is done.

        The tagger reads the accepted text on the CPU, here and now; every sentence holding a prediction
        that no label covers becomes a `recall` job for the model. The document is finalised when
        `_decide_recall` has every reply.
        """
        if config.recall_tagger is None:
            _finalize(st)
            return
        text, output = st.result["text"], st.result["output"]
        started = time.time()
        predictions = config.recall_tagger.predict(text)
        st.recall_tagger_seconds += time.time() - started
        protected = [iv for neg in st.record.planted_negatives for iv in review.occurrences(text, neg.found)]
        cands = recall.find_candidates(text, output, predictions, protected)
        stats["recall_tagger_docs"] += 1
        stats["recall_candidate_sentences"] += len(cands)
        st.recall = {"candidates": cands, "replies": {}, "protected": protected,
                     "predicted": sum(len(v) for v in predictions.values())}
        if not cands:
            _decide_recall(st)
            return
        for i in range(len(cands)):
            queue.appendleft((st, "recall", i))

    def _decide_recall(st: DocState) -> None:
        """Every reply is in (or there were no candidates): accept the additions or reject the document (G19_recall)."""
        info = st.recall
        cands = info["candidates"]
        replies = [info["replies"].get(i, "") for i in range(len(cands))]
        text = st.result["text"]
        verdict = recall.decide(text, st.result["output"], cands, replies, sorted(taxonomy_index),
                                config.recall_types or sorted(taxonomy_index), info["protected"])
        st.recall_log = {"candidates": [
            {"sentence": d["sentence"], "predicted": d["predicted"], "outcome": d["outcome"], "added": d["added"],
             "reply": d["reply"]} for d in verdict["decisions"]],
            "tagger_predictions": info["predicted"], "tagger_seconds": round(st.recall_tagger_seconds, 2),
            "llm_seconds": round(st.recall_llm_seconds, 2), "problems": verdict["problems"]}
        st.recall = None
        if not verdict["ok"]:
            stats["recall_rejections"] += 1
            st.gate_log.append({"attempt": st.attempt, "repair": st.repairs, "stage": "G19_recall", "ok": False,
                                "detail": verdict["problems"]})
            _fail_after_accept(st, "G19_recall", [x for p in verdict["problems"] for x in (p.get("span"), p.get("sentence")) if x])
            return
        stats["recall_spans_added"] += len(verdict["added"])
        if verdict["added"]:
            stats["recall_docs_with_additions"] += 1
            st.result["output"] = _conventions_after_additions(text, verdict["output"], config.recall_types or sorted(taxonomy_index))
            st.recall_added = [(a["type"], a["span"]) for a in verdict["added"]]
            st.gate_log.append({"attempt": st.attempt, "repair": st.repairs, "stage": "recall_added", "ok": True,
                                "detail": [{"type": a["type"], "span": a["span"]} for a in verdict["added"]]})
        _finalize(st)

    def _retry_or_give_up(st: DocState, reason: str) -> None:
        if st.attempt < config.retries:
            _begin(st)
        else:
            _purge(st)
            st.result = {"accepted": False, "reason": reason}
            if st.record is not None:
                config.negative_ledger.release(st.record.planted_negatives)
            if progress:
                progress(st)

    def _redo_section(st: DocState, k: int, reason: str) -> bool:
        """Regenerate section k alone; False when its attempts or the join redos are used up."""
        plan = st.section_plan
        sec = plan.sections[k]
        if sec.attempts >= config.section_retries:
            return False
        sec.done = False
        st.queued.add(k)
        queue.append((st, "section", k))
        stats["section_regenerations"] += 1
        stats[f"section_regenerations_{reason}"] += 1
        return True

    def _section_failed(st: DocState, k: int) -> None:
        st.queued.discard(k)
        if not _redo_section(st, k, "gate"):
            stats["section_gave_up"] += 1
            _retry_or_give_up(st, "section_failure")

    def _join_and_gate(st: DocState) -> None:
        """All sections are in: run the document-level gates on the joined text."""
        plan = st.section_plan
        joined = sections_mod.join_sections([s.raw for s in plan.sections])
        outcome, _ = evaluate_candidate(
            st, joined, True, taxonomy_index=taxonomy_index, public_figures=public_figures,
            place_names=place_names, agency_names=agency_names, config=config,
            accepted_ngrams=accepted_ngrams)
        if outcome == "accepted":
            _after_accept(st)
            return
        k = _attribute_failure(st)
        if (k is not None and plan.redos_after_join < config.section_join_redos
                and plan.sections[k].attempts < config.section_retries):
            plan.redos_after_join += 1
            stats["join_redos"] += 1
            _redo_section(st, k, "joined")
        else:
            _retry_or_give_up(st, "gate_failure")

    def _attribute_failure(st: DocState) -> Optional[int]:
        """Trace the joined document's last gate failure to the one section that caused it."""
        plan = st.section_plan
        failures = [e for e in st.gate_log if not e.get("ok") and "section" not in e]
        if not failures:
            return None
        stage, detail = failures[-1]["stage"], failures[-1]["detail"]
        texts = [s.text for s in plan.sections]
        spans = sections_mod.section_spans(texts)

        def containing(needle: str) -> Optional[int]:
            return next((i for i, t in enumerate(texts) if needle and needle in t), None)

        if stage == "G16_meta_statement" and isinstance(detail, list) and detail:
            return containing(detail[0]["sentence"][:60])
        if stage == "G12_repetition":
            return sections_mod.repeated_section(texts)
        if stage == "G10_length":
            return max(range(len(texts)), key=lambda i: len(texts[i]))
        if stage == "G7_unplanned_pii" and isinstance(detail, list) and detail:
            return sections_mod.section_at(spans, detail[0].get("start", -1))
        if stage == "G9_slot" and isinstance(detail, list) and detail:
            return containing(detail[0].get("line", "")[:60])
        if stage == "G15_negative_placement" and isinstance(detail, list) and detail:
            return containing(detail[0]["negatives"][0])
        if stage == "G14_roles" and isinstance(detail, list) and detail:
            if detail[0].get("kind") == "generic_role_word":
                return sections_mod.section_at(spans, detail[0].get("start", -1))
            return containing(str(detail[0].get("value", "")))
        if stage == "G3_name_collision" and isinstance(detail, list) and detail:
            return containing(str(detail[0]))
        if stage == "G18_restatement" and isinstance(detail, list) and detail:
            return containing(detail[0].get("sentence", "")[:60])
        if stage in ("G18_record_defect", "G19_consistency", "G20_label_gate", "G21_template_prose",
                     "G21_cast_parenthetical", "G22_restated_sentences", "G23_party_noun") and isinstance(detail, list) and detail:
            for item in detail:
                if not isinstance(item, dict):
                    continue
                for key in ("quote", "match", "paragraph"):
                    k = containing(str(item.get(key) or "")[:60])
                    if k is not None:
                        return k
            return None
        if stage == "G13_tabular":
            return max(range(len(texts)), key=lambda i: sum(
                1 for line in texts[i].split("\n")
                if gates.is_table_line(line) or gates.is_field_line(line)))
        return None

    def _covered_spans(st: DocState) -> List[str]:
        return [v for vals in st.result["output"].values() for v in vals]

    def _exempt_spans(st: DocState) -> List[str]:
        return [neg.found for neg in st.record.planted_negatives]

    def _section_keep(st: DocState, k: int) -> List[str]:
        sec = st.section_plan.sections[k]
        return ([st.surfaces.get(st.record.planned[i].value, st.record.planned[i].value)
                 for i in sec.items if st.record.planned[i].value]
                + [st.record.planted_negatives[j].found for j in sec.negatives])

    for st in states:
        _begin(st)

    while queue:
        kind = queue[0][1]
        jobs = [j for j in queue if j[1] == kind][:config.batch_size]
        for j in jobs:
            queue.remove(j)
        prompts, budgets = [], []
        for st, _kind, payload in jobs:
            if kind == "fresh":
                prompts.append(build_prompt(st.record))
                budgets.append(_token_budget(config, st.record.length_band[1]))
            elif kind == "repair":
                prompts.append(build_repair_prompt(st.record, st.last_text, payload))
                budgets.append(_token_budget(config, max(st.record.length_band[1], len(st.last_text))))
            elif kind == "section":
                sec = st.section_plan.sections[payload]
                sec.attempts += 1
                previous = [s.text for s in st.section_plan.sections[:payload]]
                prompts.append(build_section_prompt(st.record, st.section_plan, payload, previous))
                budgets.append(_token_budget(config, sec.chars[1]))
            elif kind == "section_repair":
                k, missing = payload
                sec = st.section_plan.sections[k]
                prompts.append(build_repair_prompt(st.record, sec.draft, missing))
                budgets.append(_token_budget(config, max(sec.chars[1], len(sec.draft))))
            elif kind == "section_insert":
                k, missing = payload
                sec = st.section_plan.sections[k]
                prompts.append(build_insert_prompt(st.record, sec.draft, missing))
                budgets.append(min(4, len(missing)) * config.insert_max_new_tokens)
            elif kind == "section_audit_repair":
                k, findings, _attempt = payload
                sec = st.section_plan.sections[k]
                prompts.append(audit.build_audit_repair_prompt(
                    sec.text, findings, _section_keep(st, k), st.record.form, st.record.doc_seed))
                budgets.append(_token_budget(config, max(sec.chars[1], len(sec.text))))
            elif kind == "audit":
                prompts.append(audit.build_audit_prompt(
                    st.result["text"], _covered_spans(st), st.record.doc_seed,
                    clauses=[(pv.type, pv.value) for pv in st.record.planned
                             if pv.value_kind == "clause" and pv.value],
                    negatives=[(neg.type, neg.found) for neg in st.record.planted_negatives]))
                budgets.append(config.audit_max_new_tokens)
            elif kind == "restate":
                clauses = st.restate["clauses"]
                prompts.append(recall.build_restatement_prompt(st.result["text"], clauses, sorted(taxonomy_index),
                                                               st.record.doc_seed))
                budgets.append(min(1400, recall.RESTATE_TOKENS_BASE + recall.RESTATE_TOKENS_PER_CLAUSE * len(clauses)))
            elif kind == "recall":
                cand = st.recall["candidates"][payload]
                text = st.result["text"]
                spans = recall.sentences(text)
                before, after = recall.context_of(text, spans, cand["index"])
                here = [(t, sp) for t, sps in st.result["output"].items() for sp in sps if sp in cand["sentence"]]
                prompts.append(recall.build_recall_prompt(cand, before, after, here, sorted(taxonomy_index),
                                                          st.record.doc_seed))
                budgets.append(config.recall_max_new_tokens)
            else:
                keep = [pv.value for pv in st.record.planned if pv.value] + _exempt_spans(st)
                prompts.append(audit.build_audit_repair_prompt(
                    st.result["text"], payload, keep, st.record.form, st.record.doc_seed))
                budgets.append(_token_budget(config, max(st.record.length_band[1],
                                                         len(st.result["text"]))))

        def _salt(st: DocState, payload) -> int:
            k = payload if isinstance(payload, int) else (payload[0] if isinstance(payload, tuple) else 0)
            sec = st.section_plan.sections[k] if st.section_plan is not None and kind.startswith("section") else None
            return (st.record.doc_seed * 10 + st.repairs + 3 * st.audit_repairs
                    + (k * 17 + sec.attempts * 31 + sec.repairs * 7 if sec else 0))

        call_seed = hash(tuple(_salt(st, payload) for st, _k, payload in jobs)) & 0x7FFFFFFF
        temperature = {
            "fresh": config.temperature, "repair": config.repair_temperature,
            "section": config.temperature, "section_repair": config.repair_temperature,
            "section_insert": config.repair_temperature, "section_audit_repair": config.repair_temperature,
            "audit": 0.0, "audit_repair": config.repair_temperature, "recall": 0.0, "restate": 0.0,
        }[kind]
        if before_generate is not None:
            before_generate(kind, len(jobs))
        started = time.time()
        texts = backend.generate(prompts, max_new_tokens=max(budgets), temperature=temperature,
                                 seed=call_seed)
        elapsed = time.time() - started
        finished_flags = getattr(backend, "last_finished", None) or [True] * len(texts)
        stats["generate_calls"] += 1
        stats[f"{kind}_jobs"] += len(jobs)
        stats["oom_batch_splits"] = getattr(backend, "oom_splits", 0)
        stats["oom_single_prompt_failures"] = getattr(backend, "oom_failures", 0)
        if kind == "audit":
            stats["audit_seconds"] += elapsed

        for (st, _k, payload), text, finished in zip(jobs, texts, finished_flags):
            share = elapsed / len(jobs)
            if kind == "section_audit_repair" and (
                    payload[2] != st.attempt or (st.result is not None and not st.result.get("accepted"))):
                continue  # the document was given a new record, or given up, since this job was queued
            if kind == "restate":
                if st.restate is None or st.result is None or not st.result.get("accepted"):
                    continue  # the document was given a new record, or given up, since this job was queued
                st.restate_seconds += share
                stats["restatement_seconds"] += share
                _decide_restatement(st, text if finished else "")
                continue
            if kind == "recall":
                if st.recall is None or st.result is None or not st.result.get("accepted"):
                    continue  # the document was given a new record, or given up, since this job was queued
                st.recall_llm_seconds += share
                st.recall["replies"][payload] = text if finished else ""
                stats["recall_replies"] += 1
                if len(st.recall["replies"]) == len(st.recall["candidates"]):
                    _decide_recall(st)
                continue
            if kind == "audit":
                st.audit_seconds += share
                st.audit_calls += 1
                document = st.result["text"]
                if not text.strip() and not finished:
                    # An audit that produced nothing (the backend returns "" when a single
                    # prompt cannot fit under the shared card's memory cap) is not a clean
                    # audit; accepting it would let unaudited documents through.
                    stats["audit_oom"] = stats.get("audit_oom", 0) + 1
                    _retry_or_give_up(st, "audit_did_not_run")
                    continue
                pairs = audit.parse_audit_reply(text)
                findings = audit.filter_audit_findings(
                    document, _covered_spans(st), pairs, exempt_spans=_exempt_spans(st))
                st.audit_log.append({
                    "attempt": st.attempt, "audit_repairs": st.audit_repairs,
                    **audit.audit_stats(pairs, findings),
                    "exempt_negative_quotes": audit.exempt_quote_count(
                        document, pairs, _exempt_spans(st)),
                    "findings": [{k: v for k, v in f.items() if k != "residue"} for f in findings],
                })
                stats["audit_raw_quotes"] += len(pairs)
                stats["audit_kept_findings"] += len(findings)
                conflicts = [f for f in findings if f["reason"] == "inconsistency"]
                if conflicts:
                    # A contradiction inside the document cannot be repaired: nothing says which of the two
                    # sentences is the true one. The document is written again (G19_consistency).
                    stats["audit_inconsistency_rejections"] += 1
                    st.gate_log.append({"attempt": st.attempt, "repair": st.repairs, "stage": "G19_consistency",
                                        "ok": False, "detail": [{"quote": f["quote"], "source": "audit"}
                                                                for f in conflicts]})
                    _retry_or_give_up(st, "G19_consistency")
                    continue
                if not findings:
                    _after_audit(st)
                    continue
                stats["audit_docs_with_findings"] += 1
                if st.audit_repairs < config.max_audit_repairs:
                    st.audit_repairs += 1
                    st.audit_repairs_total += 1
                    _queue_repairs(st, findings)
                else:
                    stats["audit_regenerations"] += 1
                    _retry_or_give_up(st, "audit_findings_remain")
                continue

            st.gen_seconds += share
            st.generate_calls += 1

            if kind in ("section", "section_repair", "section_insert", "section_audit_repair"):
                k = payload if kind == "section" else payload[0]
                sec = st.section_plan.sections[k]
                st.section_calls += 1
                if kind == "section_insert":
                    # the model wrote one sentence; the section is its draft with that sentence placed in it
                    text = insert_sentences(sec.draft, text, payload[1]) if finished else sec.draft
                    finished = True
                outcome, missing = evaluate_section(
                    st, k, text, finished, taxonomy_index=taxonomy_index, place_names=place_names,
                    agency_names=agency_names, config=config)
                if kind == "section_repair":
                    stats["section_repairs_succeeded" if outcome == "ok" else "section_repairs_failed"] += 1
                if kind == "section_insert":
                    stats["section_inserts_succeeded" if outcome == "ok" else "section_inserts_failed"] += 1
                if kind == "section_audit_repair":
                    stats["section_audit_repairs_gated_ok" if outcome == "ok"
                          else "section_audit_repairs_gated_fail"] += 1
                if outcome == "ok":
                    sec.done = True
                    st.queued.discard(k)
                    _advance(st)
                elif outcome == "repair":
                    # Missing values are put back in sentences of their own, the draft kept as it is; the
                    # whole section is written out again only when insertion is switched off.
                    use_insert = config.insert_repair and kind in ("section", "section_insert")
                    sec.repairs += 1
                    sec.repairs_total += 1
                    if use_insert:
                        # what has a natural fixed place (a field line, an appositive) is placed without a model call
                        placed_text, still_missing, placed = place_values(st.record, sec.draft, missing)
                        if placed:
                            stats["section_values_placed"] += len(placed)
                            st.gate_log.append({"attempt": st.attempt, "section": k, "scope": "section",
                                                "stage": "values_placed", "ok": True, "detail": placed})
                            outcome, again = evaluate_section(
                                st, k, placed_text, True, taxonomy_index=taxonomy_index, place_names=place_names,
                                agency_names=agency_names, config=config)
                            if outcome == "ok":
                                sec.done = True
                                st.queued.discard(k)
                                _advance(st)
                                continue
                            if outcome != "repair":
                                sec.done = False
                                _section_failed(st, k)
                                continue
                            missing = again
                        stats["section_inserts"] += 1
                    queue.appendleft((st, "section_insert" if use_insert else "section_repair", (k, missing)))
                else:
                    sec.done = False
                    _section_failed(st, k)
                continue

            outcome, missing = evaluate_candidate(
                st, text, finished, taxonomy_index=taxonomy_index, public_figures=public_figures,
                place_names=place_names, agency_names=agency_names, config=config,
                accepted_ngrams=accepted_ngrams,
            )
            if kind == "repair":
                stats["repairs_succeeded" if outcome == "accepted" else "repairs_failed"] += 1
            if kind == "audit_repair":
                stats["audit_repairs_gated_ok" if outcome == "accepted"
                      else "audit_repairs_gated_fail"] += 1
            if outcome == "accepted":
                _after_accept(st)
            elif outcome == "repair":
                st.repairs += 1
                st.repairs_total += 1
                queue.appendleft((st, "repair", missing))
            else:
                _retry_or_give_up(st, "gate_failure")
    stats["audit_seconds"] = round(stats["audit_seconds"], 1)
    return states, dict(stats)


# ---------------------------------------------------------------------------
# Batch-level gates (G1, G5, G8) and CLI
# ---------------------------------------------------------------------------

def run_g1_validate_labels(batch_path: str, types_config_path: str) -> Tuple[bool, str]:
    """Run `tools/validate_labels.py --config` on the output batch and capture the result."""
    script = os.path.join(os.path.dirname(os.path.abspath(__file__)), "validate_labels.py")
    proc = subprocess.run(
        [sys.executable, script, batch_path, "--config", types_config_path],
        capture_output=True, text=True,
    )
    return proc.returncode == 0, proc.stdout + proc.stderr


def gate_g5_distribution(accepted_meta: List[dict], requested_genres: List[str]) -> dict:
    """Compare realised genre/form/length/type distribution against the plan."""
    genre_counts = collections.Counter(m["genre"] for m in accepted_meta)
    type_counts = collections.Counter(t for m in accepted_meta for t in m.get("types", []))
    form_counts = collections.Counter(m["form"] for m in accepted_meta)
    lengths = [m["length"] for m in accepted_meta]
    return {
        "genre_counts": dict(genre_counts),
        "requested_genres": requested_genres,
        "missing_genres": [g for g in requested_genres if genre_counts.get(g, 0) == 0],
        "form_counts": dict(form_counts),
        "nn_share": form_counts.get("nn", 0) / len(accepted_meta) if accepted_meta else 0.0,
        "length_min": min(lengths) if lengths else None,
        "length_max": max(lengths) if lengths else None,
        "length_mean": sum(lengths) / len(lengths) if lengths else None,
        "over_band_max": sum(1 for m in accepted_meta if m.get("band") and m["length"] > m["band"][1]),
        "type_counts": dict(type_counts.most_common()),
    }


def gate_g6_aggregate(texts: List[str]) -> dict:
    """Aggregate diversity report: distinct skeleton-hash ratio."""
    hashes = [gates.skeleton_hash(t) for t in texts]
    return {
        "documents": len(texts),
        "distinct_skeletons": len(set(hashes)),
        "distinct_ratio": len(set(hashes)) / len(texts) if texts else 0.0,
    }


def write_sample_dump(path: str, records: List[dict], n: int, rng: random.Random) -> None:
    """Write a human-readable Markdown sample of N random accepted documents."""
    sample = rng.sample(records, k=min(n, len(records)))
    lines = ["# Synthetic document sample dump\n"]
    for r in sample:
        rec = r["record"]
        lines.append(f"## {r['id']} -- {rec.genre} / {rec.variant} / {rec.form} / "
                     f"{rec.profile}{' / PII-free' if rec.pii_free else ''}{' / near-miss only' if rec.near_miss_only else ''} / "
                     f"{len(r['text'])} tegn\n")
        lines.append("**Text:**\n")
        lines.append("```\n" + r["text"] + "\n```\n")
        lines.append("**Labels:**\n")
        for etype, spans in sorted(r["output"].items()):
            lines.append(f"- `{etype}`: {spans}")
        if not r["output"]:
            lines.append("- (none: PII-free document)")
        if r.get("clause_extensions"):
            lines.append(f"\n**Clause labels extended over a completing date:** "
                         f"{r['clause_extensions']}")
        state = r["state"]
        if state.section_plan is not None:
            lines.append("\n**Sections:** " + "; ".join(
                f"{s.index + 1}. {s.role_heading if s.heading else '(flowing)'} "
                f"[{s.kind}, {s.load} items, {s.attempts} call(s), {s.repairs_total} repair(s)]"
                for s in state.section_plan.sections))
        if rec.planted_negatives:
            lines.append("\n**Planted hard negatives (verbatim in the text, unlabelled by design):**")
            for neg in rec.planted_negatives:
                lines.append(f"- `{neg.type}`: {neg.text!r}"
                             + (f" (labelled as its own type: {neg.also_labelled})" if neg.also_labelled else ""))
        audit_findings = [f for entry in r["state"].audit_log for f in entry["findings"]]
        if audit_findings:
            lines.append("\n**G11 audit findings (never labels; repaired or regenerated):**")
            for finding in audit_findings:
                lines.append(f"- `{finding['reason']}`: {finding['quote']!r}")
        lines.append("")
    with open(path, "w", encoding="utf-8") as handle:
        handle.write("\n".join(lines))


def measure_g7_false_positive_rate(paths: List[str], place_names: Set[str], agency_names: Set[str], max_docs: int = 20) -> dict:
    """Run the G7 sweep read-only over a few gold documents to estimate its false-positive rate.

    Since gold documents have no "planned span manifest" the way synthetic ones
    do, every already-labeled gold span is treated as covered and only spans
    the sweep finds beyond that are counted; a manual sample is returned for
    inspection rather than an automatic verdict, per the project's own rule
    that a regex count is not evidence about spans without reading the matches.
    """
    results = []
    for path in paths[:max_docs]:
        if not os.path.exists(path):
            continue
        with open(path, encoding="utf-8") as handle:
            for line in handle:
                line = line.strip()
                if not line:
                    continue
                rec = json.loads(line)
                text = rec.get("text_input", "")
                covered = [s for v in rec.get("output", {}).values() for s in v]
                ok, findings = gates.gate_unplanned_pii(text, covered, place_names, agency_names)
                results.append({"id": rec.get("id"), "clean": ok, "findings": findings})
                break  # one document per file is enough for a spot measurement
    total_findings = sum(len(r["findings"]) for r in results)
    return {
        "docs_checked": len(results), "total_findings": total_findings,
        "docs_rejected": sum(1 for r in results if not r["clean"]),
        "reject_findings": sum(1 for r in results for f in r["findings"] if f["action"] == "reject"),
        "label_findings": sum(1 for r in results for f in r["findings"] if f["action"] == "label"),
        "detail": results,
    }


# Share of documents planned in Nynorsk. The plan calls
# for a deliberate mix and the project's target is 35% accepted. Pilot v2
# planned 35% and accepted 26%, because a Nynorsk document fails the verbatim
# gate more often -- the model drifts into Bokmål inflections around a seeded
# Bokmål-free clause. A document's form is fixed by the plan and every retry
# keeps it, so the fix is to plan a higher share rather than to let a failed
# Nynorsk document come back as Bokmål.
NN_PLAN_SHARE = 0.45

# Genres in which a real document would carry a phone number or an email
# address. Pilot v2 accepted 1 PHONE and 2 EMAIL spans in 46 documents, which
# is not what Norwegian correspondence looks like; these genres get a floor.
CONTACT_FLOOR_SHARE = 0.38

# Share of letter and decision documents (`gendoc_genres.ID_BLOCK_GENRES`, never minimal or
# PII-free ones) whose identification block carries the subject's address. The gold set has
# an address block in nearly every official document about a named person; pilot v4's
# generated ones had it in a quarter. The postal code needs no separate item: it is the four
# digits inside the address span and `build_output` labels it POSTAL_CODE by the nesting rule.
ID_BLOCK_P = 0.85

# How many coverage-scheduled types one document may be asked to host, by
# density profile. A 600-character note cannot absorb a forced type without
# becoming the checklist pilot v1 produced; a case file absorbs several.
MAX_FORCED_BY_PROFILE = {
    "pii_free": 0, "near_miss_only": 0, "minimal": 0, "light": 1, "typical": 2, "dense": 5, "case_file": 8,
}


def _draw_profiles(rng: random.Random, n: int, shares: Optional[Dict[str, float]] = None) -> List[str]:
    """Allocate density profiles across a batch by their target shares.

    Quotas are allocated by largest remainder rather than by an independent draw
    per document, so a 16-document smoke run still contains a case file and a
    PII-free document instead of depending on luck.

    Args:
        rng: Run-level RNG, used only to shuffle the allocation.
        n: Number of documents.
        shares: Profile shares overriding `gendoc_genres.PROFILES`, which is how
            a benchmark leans toward dense and case-file documents.

    Returns:
        One profile name per document, in shuffled order.
    """
    quotas = {name: (shares or {}).get(name, genres_mod.PROFILES[name]["share"]) * n
              for name in genres_mod.PROFILE_ORDER}
    counts = {name: int(q) for name, q in quotas.items()}
    remainder = n - sum(counts.values())
    for name, _frac in sorted(quotas.items(), key=lambda kv: -(kv[1] - int(kv[1])))[:remainder]:
        counts[name] += 1
    profiles = [name for name, count in counts.items() for _ in range(count)]
    rng.shuffle(profiles)
    return profiles


def _contact_types_for(genre: str) -> List[str]:
    """Return the contact types a genre should be nudged to carry, if it hosts them."""
    spec = genres_mod.GENRES[genre]
    return [t for t in ("PHONE", "EMAIL") if t in spec["values"] or t in spec["core"]]


def plan_batch(
    rng: random.Random, n: int, genre_list: List[str], forced_types: List[str],
    rare_force_share: float, coverage_target: int = 0,
    schedulable_types: Optional[List[str]] = None,
    mode: Optional[dataset_mod.DatasetMode] = None, clause_bank: Optional[dict] = None,
    coverage_margin: int = 0,
    natural_probe: Optional[Callable[[DocPlan, int], Set[str]]] = None,
) -> Tuple[List[DocPlan], dict]:
    """Fix genre, variant, form, density profile, length, type target and forced types.

    Density is a batch property. `_draw_profiles` allocates the profile mix,
    each profile draws its own length band, and the type target is the profile's
    range clamped by `gendoc_genres.type_ceiling` for the chosen genre and
    length -- so a dense document is long *and* type-rich and a short one stays
    writable.

    A `near_miss_only` plan draws one of `gendoc_genres.NEAR_MISS_GENRES` and plans nothing but its
    two to four negatives; neither it nor a PII-free plan is ever given a coverage-scheduled type, an
    instance count or an identification block, and no ordinary plan is given a genre of either kind.

    Coverage is a batch property too. With `coverage_target = K`, every
    schedulable type is scheduled into at least K documents, always in a genre
    `gendoc_genres.genres_hosting` says the type is plausible in, and never more
    than `MAX_FORCED_BY_PROFILE` of them into one document. Genres are chosen
    greedily to maximise the number of still-deficient types a document can
    host, which is what lets a 50-document run reach most of a 59-type taxonomy
    without any document turning into a checklist. Without `coverage_target`,
    genres cycle and only `gendoc_genres.RARE_TYPES` are scheduled, as before.

    Args:
        rng: Run-level RNG.
        n: Number of documents.
        genre_list: Genres the run may use.
        forced_types: Types the user forces into every record (`--force-types`).
        rare_force_share: Share of documents that get one scheduled rare type
            when coverage scheduling is off.
        coverage_target: K -- minimum documents per schedulable type, or 0 to
            disable coverage scheduling.
        schedulable_types: Types coverage scheduling should cover; defaults to
            every type any requested genre hosts.
        mode: Dataset mode; sets the profile shares and how many hard negatives
            each document plans. None is the training distribution.
        clause_bank: The clause bank the run samples from. Coverage scheduling
            only places a clause type in a genre the bank can actually fill.
        coverage_margin: Extra documents a type is aimed at on top of
            `coverage_target`, to absorb discards and sampler drops.
        natural_probe: `(plan, k) -> types the sampler draws for that plan with
            nothing forced`. When given, a type that the plans already carry often
            enough on their own is scheduled fewer times, which is what leaves room
            for the scarce ones.

    Returns:
        Tuple of (one `DocPlan` per document, a scheduling report with the
        planned per-type document counts, the shortfalls and the types no
        requested genre can host).
    """
    profiles = _draw_profiles(rng, n, mode.profile_shares if mode else None)
    pii_free_genres = [g for g in genre_list if g in genres_mod.PII_FREE_GENRES]
    near_miss_genres = [g for g in genre_list if g in genres_mod.NEAR_MISS_GENRES]
    plans: List[DocPlan] = []
    for i, profile in enumerate(profiles):
        pii_free = profile == "pii_free" and bool(pii_free_genres)
        near_miss = profile == "near_miss_only" and bool(near_miss_genres)
        if (profile == "pii_free" and not pii_free_genres) or (profile == "near_miss_only" and not near_miss_genres):
            profile = "minimal"
        if pii_free:
            genre = rng.choice(pii_free_genres)
        elif near_miss:
            genre = rng.choice(near_miss_genres)
        else:
            # A circular has no data subject by definition, so it is only ever
            # drawn for a PII-free plan: the smoke run produced a "Rundskriv"
            # addressed to one named person whose whole content was her postal
            # code, which is not a document anybody writes. The genres of a
            # near-miss-only document (anonymised summaries, guidance and statistics
            # notes) are likewise never given a subject.
            ordinary = [g for g in genre_list if g not in genres_mod.NO_SUBJECT_GENRES] or genre_list
            genre = ordinary[i % len(ordinary)]
        band = rng.choice(genres_mod.PROFILES[profile]["bands"])
        plans.append(DocPlan(
            idx=i, genre=genre, variant=rng.choice(genres_mod.GENRES[genre]["variants"]),
            form="nn" if rng.random() < NN_PLAN_SHARE else "nb",
            length_band=band, forced_types=list(forced_types), profile=profile,
            type_target=rng.randint(*genres_mod.PROFILES[profile]["types"]),
            art9_cap=genres_mod.art9_cap(rng, profile), pii_free=pii_free, near_miss_only=near_miss,
        ))

    if coverage_target > 0:
        natural = (_natural_expectation(plans, natural_probe) if natural_probe else None)
        report = _schedule_coverage(rng, plans, genre_list, coverage_target, schedulable_types or [],
                                    clause_bank=clause_bank, margin=coverage_margin, natural=natural)
    else:
        report = _schedule_rare_types(rng, plans, rare_force_share)

    # Instances and the identification block are drawn from their own stream, after the
    # coverage scheduling has settled each plan's genre.
    irng = random.Random(rng.getrandbits(32))
    for plan in plans:
        if plan.pii_free or plan.near_miss_only:
            continue
        spec = genres_mod.GENRES[plan.genre]
        ceiling = genres_mod.type_ceiling(plan.length_band[1], spec.get("density_factor", 1.0))
        plan.type_target = max(1, min(plan.type_target, ceiling))
        plan.instances = genres_mod.draw_instance_counts(irng, plan.genre, plan.profile)
        if (plan.genre in genres_mod.ID_BLOCK_GENRES and plan.profile != "minimal"
                and irng.random() < ID_BLOCK_P):
            plan.id_block = ["ADDRESS"]
        # A contact floor, applied where the genre hosts one: pilot v2's
        # accepted batch carried one phone number in 46 documents.
        contact = _contact_types_for(plan.genre)
        if (contact and plan.profile not in ("pii_free", "minimal")
                and not any(t in plan.forced_types for t in contact)
                and rng.random() < CONTACT_FLOOR_SHARE):
            plan.forced_types.append(rng.choice(contact))
    if mode and mode.negatives_by_profile:
        for plan in plans:
            lo, hi = mode.negatives_by_profile.get(plan.profile, (0, 0))
            plan.n_negatives = 0 if plan.pii_free else rng.randint(lo, hi)
    report["dataset"] = mode.name if mode else "train"
    report["planned_negatives"] = sum(p.n_negatives for p in plans)
    report["planned_profiles"] = dict(collections.Counter(p.profile for p in plans))
    report["planned_pii_free"] = sum(1 for p in plans if p.pii_free)
    report["planned_near_miss_only"] = sum(1 for p in plans if p.near_miss_only)
    report["planned_instances"] = {
        "documents_with_a_repeated_type": sum(1 for p in plans if p.instances),
        "by_type": dict(collections.Counter(t for p in plans for t in p.instances)),
        "by_count": dict(sorted(collections.Counter(n for p in plans for n in p.instances.values()).items())),
    }
    report["planned_id_block_address"] = sum(1 for p in plans if p.id_block)
    report["planned_nn_share"] = round(sum(1 for p in plans if p.form == "nn") / max(1, len(plans)), 3)
    report["planned_type_target"] = {
        "min": min((p.type_target for p in plans), default=None),
        "max": max((p.type_target for p in plans), default=None),
        "mean": round(sum(p.type_target for p in plans) / max(1, len(plans)), 2),
    }
    return plans, report


def _schedule_rare_types(rng: random.Random, plans: List[DocPlan], rare_force_share: float) -> dict:
    """Schedule `gendoc_genres.RARE_TYPES` across the batch, one per chosen document."""
    scheduled: collections.Counter = collections.Counter()
    for plan in plans:
        if plan.pii_free or plan.near_miss_only or MAX_FORCED_BY_PROFILE[plan.profile] == 0:
            continue
        spec = genres_mod.GENRES[plan.genre]
        plausible = [t for t in genres_mod.RARE_TYPES
                     if t in spec["judgement"] and t not in plan.forced_types
                     and (t != "ETHNICITY" or plan.genre in genres_mod.ETHNICITY_ALLOWED_GENRES)]
        if plausible and rng.random() < rare_force_share:
            low = min(scheduled[t] for t in plausible)
            pick = rng.choice([t for t in plausible if scheduled[t] == low])
            scheduled[pick] += 1
            plan.forced_types.append(pick)
    return {"mode": "rare_types", "scheduled": dict(scheduled.most_common()),
            "coverage_target": 0, "shortfall": [], "unreachable": []}


# How often a document of each profile survives every gate, lowest risk first.
# Pilot v3 discarded 7 of 50 documents and every one of them was dense or a case
# file (7 of 17); none of the 33 lighter ones. A type scheduled only into dense
# and case-file documents therefore reached its target only when none of them
# was lost, which is why CREDIT_CARD and CRYPTO, scheduled three times each into
# the same three large documents, were absent from the output.
_PROFILE_RISK = {"pii_free": 0, "near_miss_only": 0, "minimal": 0, "light": 0, "typical": 0, "dense": 1, "case_file": 2}

# Share of documents of each profile that survive every gate: pilot v3 lost 4 of
# its 10 dense documents and 3 of its 7 case files, and none of the other 33.
_PROFILE_SURVIVAL = {"dense": 0.6, "case_file": 0.57}
_DEFAULT_SURVIVAL = 0.97
_FORCED_SLOT_SURVIVAL = 0.85
NATURAL_PROBES = 3


def _natural_expectation(plans: List[DocPlan], probe: Callable[[DocPlan, int], Set[str]]) -> Dict[str, float]:
    """Estimate how many surviving documents carry each type with nothing forced.

    Coverage scheduling used to treat every type as absent until forced, so it
    spent a case file's eight slots on PERSON-adjacent types that appear in half
    the batch anyway and starved the scarce ones. The sampler is cheap, so the
    estimate is the sampler itself: each non-PII-free plan is drawn
    `NATURAL_PROBES` times with no forced types and the type's share of those
    draws is weighted by the profile's survival rate.

    Args:
        plans: The plans, with their genres as drawn before scheduling.
        probe: `(plan, k) -> set of types the k-th draw carries`.

    Returns:
        `{type: expected surviving documents}`.
    """
    expected: collections.Counter = collections.Counter()
    for plan in plans:
        if plan.pii_free or plan.near_miss_only:
            continue
        survival = _PROFILE_SURVIVAL.get(plan.profile, _DEFAULT_SURVIVAL)
        for k in range(NATURAL_PROBES):
            for etype in probe(plan, k):
                expected[etype] += survival / NATURAL_PROBES
    return dict(expected)


def _schedule_coverage(
    rng: random.Random, plans: List[DocPlan], genre_list: List[str], target: int,
    schedulable: List[str], clause_bank: Optional[dict] = None, margin: int = 0,
    natural: Optional[Dict[str, float]] = None,
) -> dict:
    """Assign genres and forced types so every schedulable type reaches K documents.

    The pass is greedy and deliberately simple: each document is given the genre
    that covers the largest remaining deficit, and the deficit types that genre
    hosts are attached to it up to its profile's limit. A type whose host genres
    are all outside `genre_list`, or that the clause bank cannot fill in any of
    them, is reported as unreachable rather than forced somewhere implausible.

    Three things were added after pilot v3 realised 54 of 57 types:

    * **Reliable documents first.** Plans are visited light and typical before
      dense before case file, and the scarcest types pick first, so the types
      that are hardest to land are scheduled into the documents least likely to
      be discarded.
    * **A margin.** Each type is scheduled `target + margin` times, because a
      forced slot is lost to a discard or a sampler drop about a third of the
      time and exactly K slots meant exactly K chances.
    * **Budgets the sampler enforces.** A type is only scheduled into a document
      whose Art. 9 and health-family budgets still have room, so the sampler does
      not silently drop it (GENETIC_DATA in a typical-profile health genre, whose
      core HEALTH had already used the one health-family slot).

    Args:
        rng: Run-level RNG, for tie-breaking.
        plans: The plans to mutate in place.
        genre_list: Genres the run may use.
        target: Documents each type should reach.
        schedulable: Types to cover.
        clause_bank: Clause bank to check clause types against; None skips it.
        margin: Documents each type is aimed at beyond `target`.
        natural: Expected surviving documents per type that the plans carry with
            nothing forced (`_natural_expectation`). A type's slots are then only
            the shortfall, divided by the survival rate a forced slot has; None
            schedules the full `target + margin` for every type.

    Returns:
        A scheduling report.
    """
    hosts = {t: [g for g in genres_hosting_cached(t, clause_bank) if g in genre_list] for t in schedulable}
    unreachable = sorted(t for t, gs in hosts.items() if not gs)
    want = target + margin
    if natural is None:
        deficit = {t: want for t in schedulable if hosts[t]}
    else:
        deficit = {t: math.ceil(max(0.0, want - natural.get(t, 0.0)) / _FORCED_SLOT_SURVIVAL)
                   for t in schedulable if hosts[t]}
    assignable = [p for p in plans
                  if not (p.pii_free or p.near_miss_only) and MAX_FORCED_BY_PROFILE[p.profile] > 0]
    order = sorted(assignable, key=lambda p: (_PROFILE_RISK[p.profile], -MAX_FORCED_BY_PROFILE[p.profile], p.idx))
    scheduled: collections.Counter = collections.Counter()

    used_genres: collections.Counter = collections.Counter(p.genre for p in plans)
    for plan in order:
        room = MAX_FORCED_BY_PROFILE[plan.profile] - len(plan.forced_types)
        if room <= 0:
            continue
        wanted = [t for t, d in deficit.items() if d > 0 and t not in plan.forced_types]
        if not wanted:
            break
        # Score a genre by how much *scarce* deficit it can absorb, not by how
        # many types it hosts: MILITARY_ID has one possible genre and PHONE has
        # twenty, so a plain count would spend every forced slot on the types
        # that were going to appear anyway. The novelty divisor keeps the
        # scheduler from collapsing the batch onto the three or four broadest
        # genres, which would trade the Section 4 genre spread for coverage.
        best_genre, best_types, best_score = None, [], 0.0
        for genre in genre_list:
            if genre in genres_mod.NO_SUBJECT_GENRES:
                continue
            hostable = _hostable_for(genre, wanted, hosts, plan.art9_cap,
                                     genres_mod.health_family_cap(plan.profile))[:room]
            if not hostable:
                continue
            score = (sum(1.0 / len(hosts[t]) for t in hostable)
                     / (1.0 + 0.60 * used_genres[genre]))
            if score > best_score:
                best_genre, best_types, best_score = genre, hostable, score
        if best_genre is None:
            continue
        if best_genre != plan.genre:
            used_genres[plan.genre] -= 1
            used_genres[best_genre] += 1
            plan.genre = best_genre
            plan.variant = rng.choice(genres_mod.GENRES[best_genre]["variants"])
            if plan.profile == "pii_free":
                plan.pii_free = best_genre in genres_mod.PII_FREE_GENRES
        for etype in best_types:
            plan.forced_types.append(etype)
            deficit[etype] -= 1
            scheduled[etype] += 1

    shortfall = [{"type": t, "scheduled": scheduled[t], "target": want}
                 for t in sorted(deficit) if deficit[t] > 0]
    return {"mode": "coverage_target", "coverage_target": target, "coverage_margin": margin,
            "scheduled": dict(scheduled.most_common()), "shortfall": shortfall,
            "unreachable": unreachable}


def _hostable_for(
    genre: str, wanted: Sequence[str], hosts: Dict[str, List[str]], art9_cap: int,
    health_cap: int = 99,
) -> List[str]:
    """Return the deficient types a genre can host, scarcest first, within the sampler's budgets.

    A document's Art. 9 and health-family budgets are decided by its profile, so
    the scheduler must respect them: scheduling three special categories into a
    short document only to have the sampler drop two of them wastes the forced
    slots and is why RELIGIOUS_BELIEF and GENETIC_DATA reached no document in an
    earlier run. The health-family cap is the same trap: a typical-profile
    `hospital_discharge` already carries HEALTH in its core, which uses its one
    health-family slot, so a scheduled GENETIC_DATA was refused there.

    Args:
        genre: Candidate genre id.
        wanted: Types still short of their target.
        hosts: Type -> the requested genres that host it.
        art9_cap: How many Art. 9 categories this document may carry.
        health_cap: How many health-family types this document may carry.

    Returns:
        Hostable type names, scarcest host set first.
    """
    core = genres_mod.GENRES[genre]["core"]
    budget = max(0, art9_cap - sum(1 for t in core if t in genres_mod.SPECIAL_CATEGORIES))
    health_budget = max(0, health_cap - sum(1 for t in core if t in genres_mod.HEALTH_FAMILY))
    hostable = sorted((t for t in wanted if genre in hosts[t]),
                      key=lambda t: (len(hosts[t]), t))
    picked, art9_used, health_used = [], 0, 0
    for etype in hostable:
        if etype in genres_mod.SPECIAL_CATEGORIES and art9_used >= budget:
            continue
        if etype in genres_mod.HEALTH_FAMILY and health_used >= health_budget:
            continue
        art9_used += etype in genres_mod.SPECIAL_CATEGORIES
        health_used += etype in genres_mod.HEALTH_FAMILY
        picked.append(etype)
    return picked


_HOSTS_CACHE: Dict[Tuple[str, int], List[str]] = {}


def genres_hosting_cached(etype: str, clause_bank: Optional[dict] = None) -> List[str]:
    """Memoised `gendoc_genres.genres_hosting`; the scheduler calls it O(n*genres) times."""
    key = (etype, id(clause_bank))
    if key not in _HOSTS_CACHE:
        _HOSTS_CACHE[key] = genres_mod.genres_hosting(etype, clause_bank)
    return _HOSTS_CACHE[key]


def _bucket(value: int, edges: Sequence[int]) -> str:
    """Return the label of the histogram bucket a value falls in."""
    for lo, hi in zip(edges, list(edges[1:]) + [None]):
        if hi is None or value < hi:
            return f"{lo}-{hi - 1}" if hi else f"{lo}+"
    return str(value)


def coverage_report(
    accepted_meta: List[dict], schedulable: List[str], target: int, plan_report: dict,
) -> dict:
    """Report how many accepted documents each type reached, and what fell short.

    The 57-type taxonomy is to become project-wide, so a type that the synthetic
    data never exercises is a gap that has to be found now rather than after the
    gold set is relabelled.

    Args:
        accepted_meta: One dict per accepted document with its realised `types`.
        schedulable: Types coverage scheduling aimed to cover.
        target: Documents per type the run aimed for.
        plan_report: The scheduling report from `plan_batch`.

    Returns:
        The coverage section of the gate report.
    """
    counts: collections.Counter = collections.Counter()
    for meta in accepted_meta:
        counts.update(sorted(set(meta["types"])))
    below = [{"type": t, "documents": counts.get(t, 0), "target": target}
             for t in schedulable if counts.get(t, 0) < target]
    return {
        "target_documents_per_type": target,
        "types_seen": len(counts),
        "per_type_documents": dict(counts.most_common()),
        "types_absent": sorted(t for t in schedulable if not counts.get(t)),
        "types_below_target": sorted(below, key=lambda r: (r["documents"], r["type"])),
        "unreachable_in_requested_genres": plan_report.get("unreachable", []),
        "planned_schedule": plan_report,
    }


def sectioning_report(accepted: List[dict], states: List[DocState], plans: List[DocPlan]) -> dict:
    """Report how much of the batch was generated in sections and how the sections fared.

    The number that matters is the acceptance rate of the dense and case-file
    profiles: pilot v4 accepted 6 of 26 of them, and a benchmark whose large
    documents are lost is easier than planned. Section-level failures are counted
    apart from document-level ones so a run shows where the retries went.

    Args:
        accepted: Accepted document dicts.
        states: Every document state.
        plans: Every plan.

    Returns:
        The sectioning section of the gate report.
    """
    sectioned = [r for r in accepted if r["state"].section_plan is not None]
    per_profile = {}
    for profile in sorted({p.profile for p in plans}):
        wanted = [st for st in states if st.plan.profile == profile]
        got = [st for st in wanted if st.result and st.result.get("accepted")]
        per_profile[profile] = {
            "planned": len(wanted), "accepted": len(got),
            "sectioned_accepted": sum(1 for st in got if st.section_plan is not None)}
    section_events = [e for st in states for e in st.gate_log if e.get("scope") == "section"]
    doc_events = [e for st in states for e in st.gate_log if not e.get("ok") and "section" not in e]
    loads = [s.load for r in sectioned for s in r["state"].section_plan.sections]
    return {
        "accepted_sectioned": len(sectioned),
        "accepted_total": len(accepted),
        "sectioned_share_of_accepted": round(len(sectioned) / len(accepted), 3) if accepted else 0.0,
        "sections_per_doc": dict(sorted(collections.Counter(
            len(r["state"].section_plan.sections) for r in sectioned).items())),
        "items_per_section": {"max": max(loads, default=0), "mean": round(sum(loads) / len(loads), 2)
                              if loads else None,
                              "over_cap": sum(1 for n in loads if n > sections_mod.MAX_ITEMS)},
        "headings_visible_share": round(sum(1 for r in sectioned
                                            if r["state"].section_plan.headings_visible) / len(sectioned), 3)
        if sectioned else None,
        "per_profile": per_profile,
        "section_failure_stages": dict(collections.Counter(
            e["stage"] for e in section_events if not e.get("ok"))),
        "joined_failure_stages": dict(collections.Counter(e["stage"] for e in doc_events)),
        "section_calls": sum(st.section_calls for st in states),
        "section_attempts": sum(s.attempts for st in states if st.section_plan for s in st.section_plan.sections),
        "section_repairs": sum(s.repairs_total for st in states if st.section_plan
                               for s in st.section_plan.sections),
        "redos_after_join": sum(st.section_plan.redos_after_join for st in states if st.section_plan),
        "headline_headings": dict(collections.Counter(
            s.role_heading for r in sectioned for s in r["state"].section_plan.sections).most_common(20)),
    }


def density_report(accepted: List[dict], plans: List[DocPlan]) -> dict:
    """Report the realised density distribution: types, distinct spans and length.

    A fixed type band is itself a pattern a detector learns, so the run aims at
    a distribution and has to be able to show the one it hit.

    Args:
        accepted: Accepted document dicts.
        plans: Every plan, so planned and realised profiles can be compared.

    Returns:
        The density section of the gate report.
    """
    types_per_doc = [len(r["output"]) for r in accepted]
    spans_per_doc = [sum(len(v) for v in r["output"].values()) for r in accepted]
    lengths = [len(r["text"]) for r in accepted]
    ages = [r["record"].person.age(r["record"].today) for r in accepted if r["record"].person]
    contact = sum(1 for r in accepted if r["output"].get("PHONE") or r["output"].get("EMAIL"))
    parties = [len(r["record"].parties) for r in accepted]
    # The type ceiling is computed from the planned length band, but the model
    # decides the realised length, and a model that undershoots a 6,000-character
    # case file by half reproduces pilot v1's failure -- too many types in too
    # little text -- without any gate firing. This counts it rather than
    # rejecting on it: rejecting would discard documents whose labels are
    # perfectly correct, and the number is what says whether the length prompt
    # or the profile's band needs changing.
    over_dense = [
        {"id": r["id"], "types": len(r["output"]), "length": len(r["text"]),
         "ceiling_at_realised_length": genres_mod.type_ceiling(
             len(r["text"]), genres_mod.GENRES[r["record"].genre].get("density_factor", 1.0))}
        for r in accepted
        if len(r["output"]) > genres_mod.type_ceiling(
            len(r["text"]), genres_mod.GENRES[r["record"].genre].get("density_factor", 1.0))
    ]
    return {
        "profiles_planned": dict(collections.Counter(p.profile for p in plans)),
        "profiles_accepted": dict(collections.Counter(r["record"].profile for r in accepted)),
        "pii_free_planned": sum(1 for p in plans if p.pii_free),
        "pii_free_accepted": sum(1 for r in accepted if r["record"].pii_free),
        "near_miss_only_planned": sum(1 for p in plans if p.near_miss_only),
        "near_miss_only_accepted": sum(1 for r in accepted if r["record"].near_miss_only),
        "types_per_doc_hist": dict(sorted(collections.Counter(
            _bucket(t, [0, 1, 3, 6, 10, 15, 20, 26]) for t in types_per_doc).items())),
        "distinct_spans_per_doc_hist": dict(sorted(collections.Counter(
            _bucket(t, [0, 1, 5, 10, 20, 35, 55, 80]) for t in spans_per_doc).items())),
        "length_hist": dict(sorted(collections.Counter(
            _bucket(t, [0, 400, 800, 1600, 2800, 4000, 5500, 7000]) for t in lengths).items())),
        "distinct_spans": {"min": min(spans_per_doc, default=None), "max": max(spans_per_doc, default=None),
                           "mean": round(sum(spans_per_doc) / len(spans_per_doc), 2) if spans_per_doc else None},
        "parties_per_doc": {"min": min(parties, default=None), "max": max(parties, default=None),
                            "mean": round(sum(parties) / len(parties), 2) if parties else None},
        "subject_age_hist": dict(sorted(collections.Counter(
            _bucket(a, [0, 18, 30, 45, 60, 68, 76]) for a in ages).items())),
        "subject_age_mean": round(sum(ages) / len(ages), 1) if ages else None,
        "phone_or_email_share": round(contact / len(accepted), 3) if accepted else 0.0,
        "over_dense_for_realised_length": over_dense,
    }


def multi_instance_report(accepted: List[dict], plans: List[DocPlan], clause_types: Sequence[str]) -> dict:
    """Report how many spans of each clause type the accepted documents carry, and where.

    Pilot v4 had exactly one span per clause type per document in all 39 documents, so the
    number to show is the histogram itself: for each clause type, how many documents carry
    1, 2, 3 or 4 spans of it. The per-family table is the comparison with the gold set
    (inspection reports average 5.3 CRIMINAL spans, concern reports 8.1 HEALTH spans), and
    the planned-versus-realised table says how much of what was planned the record could
    supply.

    Args:
        accepted: Accepted document dicts.
        plans: Every plan.
        clause_types: Taxonomy types of kind `clause`.

    Returns:
        The multi-instance section of the gate report.
    """
    import gendoc_sections as sec
    hist: Dict[str, Dict[int, int]] = {}
    for etype in clause_types:
        counts = collections.Counter(len(r["output"][etype]) for r in accepted if etype in r["output"])
        if counts:
            hist[etype] = dict(sorted(counts.items()))
    families: Dict[str, List[dict]] = collections.defaultdict(list)
    for r in accepted:
        families[sec.family_for(r["record"].genre)].append(r)
    by_family = {}
    for fam, docs in sorted(families.items()):
        n = len(docs)
        by_family[fam] = {
            "documents": n,
            "CRIMINAL_spans_per_doc": round(sum(len(d["output"].get("CRIMINAL", [])) for d in docs) / n, 2),
            "HEALTH_spans_per_doc": round(sum(len(d["output"].get("HEALTH", [])) for d in docs) / n, 2),
            "docs_with_2plus_CRIMINAL": sum(1 for d in docs if len(d["output"].get("CRIMINAL", [])) >= 2),
            "docs_with_2plus_HEALTH": sum(1 for d in docs if len(d["output"].get("HEALTH", [])) >= 2),
        }
    n_all = max(1, len(accepted))
    planned_vs_realised = {}
    for etype in genres_mod.MULTI_INSTANCE_TYPES:
        asked = [r for r in accepted if etype in r["record"].instances_planned]
        planned_vs_realised[etype] = {
            "documents_planned_repeated": len(asked),
            "realised_repeated": sum(1 for r in asked if r["record"].instances_realised.get(etype, 0) >= 2),
            "instances_asked": sum(r["record"].instances_planned[etype] for r in asked),
            "instances_realised": sum(r["record"].instances_realised.get(etype, 1) if etype in
                                      r["record"].instances_planned and etype in r["output"] else 0
                                      for r in asked),
        }
    items_by_profile: Dict[str, List[int]] = collections.defaultdict(list)
    for r in accepted:
        items_by_profile[r["record"].profile].append(len(r["record"].planned) + len(r["record"].planted_negatives))
    return {
        "spans_per_document_histogram": hist,
        "criminal_and_health_by_genre_family": by_family,
        "all_documents": {
            "CRIMINAL_spans_per_doc": round(sum(len(r["output"].get("CRIMINAL", [])) for r in accepted) / n_all, 2),
            "HEALTH_spans_per_doc": round(sum(len(r["output"].get("HEALTH", [])) for r in accepted) / n_all, 2),
        },
        "planned_vs_realised": planned_vs_realised,
        "planned_items_per_document": {p: {"mean": round(sum(v) / len(v), 1), "max": max(v)}
                                       for p, v in sorted(items_by_profile.items())},
        "political_hosts": dict(collections.Counter(
            r["record"].genre for r in accepted if "POLITICAL" in r["output"])),
    }


def coherence_report(config: GenerationConfig) -> dict:
    """Report what the cast-coherence check found, repaired and rejected in the run."""
    return coherence.summarise(config.coherence_log, config.coherence_rejected)


def identification_report(accepted: List[dict]) -> dict:
    """Report how often the documents carry an address block, a postal code, an e-mail and a case number.

    The gold set carries these in nearly every official document about a named person; pilot v4's
    generated ones in a quarter. The second rate leaves out PII-free and minimal documents and
    the genres that are not letters or decisions about a named person, which is the population the
    identification-block change is aimed at.

    Args:
        accepted: Accepted document dicts.

    Returns:
        Rates of ADDRESS, POSTAL_CODE, EMAIL and CASE_NUMBER overall and in letter and decision genres.
    """
    def rates(docs: List[dict]) -> dict:
        n = max(1, len(docs))
        return {"documents": len(docs),
                **{t: round(sum(1 for d in docs if t in d["output"]) / n, 3)
                   for t in ("ADDRESS", "POSTAL_CODE", "EMAIL", "CASE_NUMBER")}}

    letters = [r for r in accepted if r["record"].genre in genres_mod.ID_BLOCK_GENRES
               and not r["record"].pii_free and not r["record"].near_miss_only
               and r["record"].profile != "minimal"]
    return {"all_documents": rates(accepted), "letter_and_decision_documents": rates(letters)}


def negatives_report(accepted: List[dict], states: List[DocState], plans: List[DocPlan]) -> dict:
    """Report what happened to the planted hard negatives.

    A negative that is in an accepted document is, by G2, verbatim in its text;
    what the run still has to show is that none was *labelled* (apart from the
    declared `also_labelled` value of another type) and how often the auditor
    wanted to flag one and was overruled by the exemption.

    Args:
        accepted: Accepted document dicts.
        states: Every document state.
        plans: Every plan.

    Returns:
        The hard-negative section of the gate report.
    """
    planted = [(r["id"], neg) for r in accepted for neg in r["record"].planted_negatives]
    labelled_by_mistake = []
    for doc_id, neg in planted:
        record = next(r for r in accepted if r["id"] == doc_id)
        for etype, spans in record["output"].items():
            allowed = neg.also_labelled.get(etype)
            for span in spans:
                if span == allowed or len(span) < 4:
                    continue
                if re.search(r"(?<!\w)" + re.escape(span) + r"(?!\w)", neg.found) or neg.found in span:
                    labelled_by_mistake.append({"id": doc_id, "type": etype, "span": span,
                                                "negative": neg.text})
    template_use = collections.Counter(neg.template for _doc, neg in planted)
    return {
        "planned": sum(p.n_negatives for p in plans),
        "planted_in_accepted_documents": len(planted),
        "distinct_templates": len(template_use),
        "max_reuse_of_one_text": max(template_use.values(), default=0),
        "reuse_histogram": dict(sorted(collections.Counter(template_use.values()).items())),
        "per_document": dict(sorted(collections.Counter(
            len(r["record"].planted_negatives) for r in accepted).items())),
        "by_form": dict(collections.Counter(r["record"].form for r in accepted
                                            for _neg in r["record"].planted_negatives)),
        "kept_verbatim": sum(1 for doc_id, neg in planted
                             if gates.negative_occurrences(
                                 next(r for r in accepted if r["id"] == doc_id)["text"], neg.text)),
        "capitalised_at_sentence_start": sum(1 for _doc, neg in planted if neg.found != neg.text),
        "labelled_by_mistake": labelled_by_mistake,
        "audit_quotes_overruled_by_exemption": sum(
            e.get("exempt_negative_quotes", 0) for st in states for e in st.audit_log),
        "by_type": dict(collections.Counter(neg.type for _doc, neg in planted)),
        "distinct_texts": len({neg.text for _doc, neg in planted}),
    }


def tabular_report(accepted: List[dict]) -> dict:
    """Report the table and field share of the accepted documents (G13's measurements).

    Args:
        accepted: Accepted document dicts, each with the `tabular` profile
            `evaluate_candidate` measured.

    Returns:
        Per-document shares, their summary, and how many documents carry a table.
    """
    profiles = {r["id"]: r.get("tabular", {}) for r in accepted}
    table = [p.get("table_line_share", 0.0) for p in profiles.values()]
    field = [p.get("field_line_share", 0.0) for p in profiles.values()]
    slots = [p.get("value_slot_share", 0.0) for p in profiles.values()]
    mean = lambda xs: round(sum(xs) / len(xs), 3) if xs else None  # noqa: E731
    return {
        "per_document": {i: {k: p.get(k) for k in ("table_line_share", "field_line_share", "table_rows",
                                                   "value_slot_share", "values_in_slots")}
                         for i, p in profiles.items()},
        "table_line_share": {"mean": mean(table), "max": max(table, default=None)},
        "field_line_share": {"mean": mean(field), "max": max(field, default=None)},
        "value_slot_share": {"mean": mean(slots), "max": max(slots, default=None)},
        "documents_with_a_table": sum(1 for p in profiles.values() if p.get("table_rows")),
    }


CLAUSE_REPETITION_SHARE = 0.05


def clause_repetition_report(accepted: List[dict]) -> dict:
    """How often the same clause string recurs across the run's documents.

    The clause bank is small, and one clause drawn into many documents is a string a model can memorise
    and a benchmark can no longer be said to test. Reported, not acted on (`clause_bank.json` stays as it
    is): the strings in more than `CLAUSE_REPETITION_SHARE` of the documents, with the count.
    """
    docs = len(accepted)
    counts: collections.Counter = collections.Counter()
    for r in accepted:
        for clause in set(r.get("clause_literals", [])):
            counts[clause] += 1
    ranked = sorted(counts.items(), key=lambda item: (-item[1], item[0]))
    over = [{"clause": c, "documents": n, "share": round(n / docs, 3)} for c, n in ranked
            if docs and n / docs > CLAUSE_REPETITION_SHARE and n >= 2]
    return {"threshold_share": CLAUSE_REPETITION_SHARE, "documents": docs, "distinct_clauses": len(counts),
            "over_threshold": over,
            "max_share": round(ranked[0][1] / docs, 3) if ranked and docs else 0.0}


def audit_report(states: List[DocState], accepted: List[dict], wall_seconds: float) -> dict:
    """Report what G11 found, what it repaired and what it cost.

    Args:
        states: Every document state, accepted or not.
        accepted: Accepted document dicts.
        wall_seconds: Total run wall time, for the per-document audit cost share.

    Returns:
        The G11 section of the gate report.
    """
    audit_seconds = sum(st.audit_seconds for st in states)
    reasons: collections.Counter = collections.Counter()
    kept = raw = 0
    for st in states:
        for entry in st.audit_log:
            raw += entry["raw_quotes"]
            kept += entry["kept"]
            for finding in entry["findings"]:
                reasons[finding["reason"]] += 1
    audited = sum(1 for st in states if st.audit_calls)
    return {
        "documents_audited": audited,
        "audit_passes": sum(st.audit_calls for st in states),
        "raw_quotes": raw,
        "findings_kept_after_substring_and_label_filter": kept,
        "findings_by_reason": dict(reasons),
        "documents_with_findings": sum(1 for st in states if any(e["kept"] for e in st.audit_log)),
        "audit_repairs": sum(st.audit_repairs_total for st in states),
        "audit_seconds_total": round(audit_seconds, 1),
        "audit_seconds_per_audited_doc": round(audit_seconds / audited, 1) if audited else None,
        "audit_share_of_wall_time": round(audit_seconds / wall_seconds, 3) if wall_seconds else None,
        "findings_are_never_labels": True,
    }


def prose_report(accepted: List[dict]) -> dict:
    """Report G16 and G17 over the accepted documents: what was deleted and how Nynorsk it is.

    Args:
        accepted: Accepted document dicts, each with the `prose` block of its metadata (None for a
            document written before the block existed).

    Returns:
        Counts of deleted meta-statements by pattern and, for the Nynorsk documents, the distribution
        of Bokmål-only forms per document before and after the rewrite, and how many were rewritten.
    """
    blocks = [r.get("prose") for r in accepted if r.get("prose")]
    patterns = collections.Counter(h["pattern"] for b in blocks for h in b["meta_statements_removed"])
    nn = [b["nynorsk"] for b in blocks if b.get("nynorsk")]
    return {
        "G16_meta_statements": {
            "documents_with_a_deleted_sentence": sum(1 for b in blocks if b["meta_statements_removed"]),
            "sentences_deleted": sum(patterns.values()), "by_pattern": dict(patterns)},
        "G17_nynorsk": {
            "documents": len(nn), "threshold_forms": prose.NYNORSK_MIN_FORMS,
            "short_text_rule": [prose.NYNORSK_SHORT_MIN_FORMS, prose.NYNORSK_SHORT_RATE],
            "forms_per_document_before_rewrite": dict(sorted(collections.Counter(
                n["count_before_rewrite"] for n in nn).items())),
            "forms_per_document_accepted": dict(sorted(collections.Counter(n["count"] for n in nn).items())),
            "documents_rewritten": sum(1 for n in nn if n["rewrites"])},
    }


def _make_natural_probe(run_seed: int, taxonomy_index: Dict[str, dict], clause_bank: dict,
                        public_figures: Set[str]) -> Callable[[DocPlan, int], Set[str]]:
    """Build the sampler-backed probe `plan_batch` uses to estimate natural coverage."""
    def probe(plan: DocPlan, k: int) -> Set[str]:
        bare = dataclasses.replace(plan, forced_types=[], n_negatives=0)
        seed = run_seed * 31 + plan.idx * 7 + k + 1_000_003
        record = sample_record(random.Random(seed), seed, bare, "seeded", taxonomy_index,
                               clause_bank, public_figures)
        return {pv.type for pv in record.planned}
    return probe


def state_stats(st: DocState) -> dict:
    """Everything the gate report needs from a document's state, as plain JSON.

    Written into every accepted document's metadata and every discard record, so the report can
    be rebuilt from the files alone, mid-run or after.
    """
    plan = st.section_plan
    return {
        "attempts": st.attempt, "repairs": st.repairs_total, "audit_repairs": st.audit_repairs_total,
        "audit_calls": st.audit_calls, "audit_seconds": round(st.audit_seconds, 1),
        "generate_calls": st.generate_calls, "gen_seconds": round(st.gen_seconds, 1),
        "section_calls": st.section_calls,
        "section_attempts": sum(s.attempts for s in plan.sections) if plan else 0,
        "section_repairs": sum(s.repairs_total for s in plan.sections) if plan else 0,
        "redos_after_join": plan.redos_after_join if plan else 0,
        "headings_visible": plan.headings_visible if plan else None,
        "coherence_log": st.coherence_log, "coherence_rejected": st.coherence_rejected,
    }


def discard_record(st: DocState, dataset: str) -> dict:
    """The line `discarded.jsonl` gets for a document that was given up on."""
    return {
        "index": st.plan.idx, "genre": st.plan.genre, "variant": st.plan.variant,
        "form": st.plan.form, "profile": st.plan.profile, "pii_free": st.plan.pii_free,
        "near_miss_only": st.plan.near_miss_only,
        "dataset": dataset, "reason": st.result.get("reason"), "gate_log": st.gate_log,
        "sectioned": st.section_plan is not None,
        "section_plan": (sections_mod.summary(st.section_plan, st.record)
                         if st.section_plan is not None and st.record else None),
        "audit_log": st.audit_log, "recall": st.recall_log, "last_text": st.last_text,
        "planned": [dataclasses.asdict(pv) for pv in st.record.planned] if st.record else None,
        "state_stats": state_stats(st),
    }


def accepted_lines(st: DocState, mode: dataset_mod.DatasetMode, strategy: str) -> Tuple[dict, dict]:
    """Return `(batch line, meta line)` for an accepted document."""
    rec, result = st.record, st.result
    doc_id = f"{mode.id_prefix}-{st.plan.idx:06d}"
    text, output = result["text"], result["output"]
    batch_line = {"id": doc_id, "text_input": text, "output": output}
    meta = {
        "id": doc_id, "dataset": rec.dataset, "genre": rec.genre, "variant": rec.variant,
        "form": rec.form,
        "profile": rec.profile, "pii_free": rec.pii_free, "near_miss_only": rec.near_miss_only,
        "role_words": [{"word": pv.value, "person": pv.anchor, "role": pv.party}
                       for pv in rec.planned if pv.anchor],
        "strategy": strategy, "seed": rec.doc_seed, "length": len(text),
        "length_band": list(rec.length_band),
        "planned_types": sorted({pv.type for pv in rec.planned}),
        "planned_items": len(rec.planned) + len(rec.planted_negatives),
        "instances_planned": rec.instances_planned, "instances_realised": rec.instances_realised,
        "id_block": st.plan.id_block, "cast_coherence": rec.coherence,
        "forced_types": st.plan.forced_types, "dropped_forced": rec.dropped_forced,
        "planted_negatives": [
            {"type": neg.type, "text": neg.text, "template": neg.template,
             "why_not": neg.why_not, "also_labelled": neg.also_labelled,
             "surface": neg.found, "in_text": bool(gates.negative_occurrences(text, neg.text))}
            for neg in rec.planted_negatives],
        "document_date": rec.today.isoformat(), "tabular": result["tabular"],
        "type_target": st.plan.type_target, "art9_cap": st.plan.art9_cap,
        "realised_types": sorted(output),
        "distinct_spans": sum(len(v) for v in output.values()),
        "parties": [{"role": p.role or ("subject" if p.is_subject else None),
                     "gender": p.person.gender, "age": p.person.age(rec.today),
                     "nationality": p.person.nationality} for p in rec.parties],
        "subject": ({"gender": rec.person.gender, "age": rec.person.age(rec.today),
                     "nationality": rec.person.nationality} if rec.person else None),
        "sectioned": st.section_plan is not None,
        "section_plan": (sections_mod.summary(st.section_plan, rec)
                         if st.section_plan is not None else None),
        "section_calls": st.section_calls,
        "section_attempts": ([s.attempts for s in st.section_plan.sections]
                             if st.section_plan is not None else None),
        "section_repairs": ([s.repairs_total for s in st.section_plan.sections]
                            if st.section_plan is not None else None),
        "section_redos_after_join": (st.section_plan.redos_after_join
                                     if st.section_plan is not None else None),
        "num_attempts": st.attempt, "num_repairs": st.repairs_total,
        "num_audit_repairs": st.audit_repairs_total,
        "generate_calls": st.generate_calls, "gen_seconds": round(st.gen_seconds, 1),
        "audit_calls": st.audit_calls, "audit_seconds": round(st.audit_seconds, 1),
        "audit_log": st.audit_log,
        "prose": {"meta_statements_removed": [h for _k, hits in sorted(st.meta_removed.items()) for h in hits],
                  "nynorsk": st.nynorsk if rec.form == "nn" else None},
        "clause_extensions": result.get("clause_extensions", {}),
        "date_time_extensions": result.get("date_time_extensions", {}),
        "g7_labelled": result["g7_labelled"],
        "provenance": recall.provenance(output, [(pv.type, pv.value) for pv in rec.planned if pv.value],
                                        st.recall_added, st.restate_added),
        "recall": st.recall_log,
        "restatement": st.restate_log,
        "gate_log": st.gate_log, "tier_a_findings": result["tier_a_findings"],
        "seeded_clause_literals": _seeded_clause_literals(rec),
        "state_stats": state_stats(st),
    }
    return batch_line, meta


# ---------------------------------------------------------------------------
# Rebuilding a run from its files
# ---------------------------------------------------------------------------

@dataclass
class StoredState:
    """A finished document's state as far as the gate report reads it, rebuilt from its record."""

    plan: DocPlan
    attempt: int
    result: dict
    gate_log: List[dict]
    audit_log: List[dict]
    audit_calls: int
    audit_seconds: float
    audit_repairs_total: int
    section_calls: int
    section_plan: Optional[SimpleNamespace]


def doc_index(doc_id: str) -> int:
    """Return the plan index encoded in a document id such as `SYN-000042`."""
    return int(doc_id.rsplit("-", 1)[1])


def _stored_section_plan(summary: Optional[List[dict]], stats: dict) -> Optional[SimpleNamespace]:
    if summary is None:
        return None
    return SimpleNamespace(
        sections=[SimpleNamespace(
            index=s["index"], kind=s["kind"], heading=s["heading"], role_heading=s["role_heading"],
            load=s["items"] + s["negatives"], attempts=s["attempts"], repairs_total=s["repairs"])
            for s in summary],
        headings_visible=stats.get("headings_visible"), redos_after_join=stats["redos_after_join"])


def _stored_state(plan: DocPlan, record: dict, accepted: bool, reason: Optional[str]) -> StoredState:
    stats = record["state_stats"]
    result = {"accepted": True} if accepted else {"accepted": False, "reason": reason}
    return StoredState(
        plan=plan, attempt=stats["attempts"], result=result, gate_log=record["gate_log"],
        audit_log=record["audit_log"], audit_calls=stats["audit_calls"],
        audit_seconds=stats["audit_seconds"], audit_repairs_total=stats["audit_repairs"],
        section_calls=stats["section_calls"],
        section_plan=_stored_section_plan(record.get("section_plan"), stats))


def stored_accepted(batch_line: dict, meta: dict, plan: DocPlan) -> dict:
    """Rebuild the accepted-document dict the report functions take, from its two lines."""
    subject = meta["subject"]
    record = SimpleNamespace(
        genre=meta["genre"], variant=meta["variant"], form=meta["form"], profile=meta["profile"],
        pii_free=meta["pii_free"], near_miss_only=meta.get("near_miss_only", False),
        dataset=meta["dataset"], length_band=tuple(meta["length_band"]),
        today=(date.fromisoformat(meta["document_date"]) if meta.get("document_date")
               else REFERENCE_DATE),  # stores written before per-document dates have none
        # The stored age is already the age on the document date, so the day is ignored.
        person=SimpleNamespace(age=lambda _today=None, age=subject["age"]: age) if subject else None,
        parties=[None] * len(meta["parties"]),
        planned=[None] * (meta["planned_items"] - len(meta["planted_negatives"])),
        planted_negatives=[PlantedNegative(n["type"], n["text"], n["why_not"], n["also_labelled"],
                                           template=n["template"], surface=n.get("surface", ""))
                           for n in meta["planted_negatives"]],
        instances_planned=meta["instances_planned"], instances_realised=meta["instances_realised"],
        dropped_forced=meta["dropped_forced"])
    return {
        "id": batch_line["id"], "record": record, "text": batch_line["text_input"],
        "output": batch_line["output"], "gate_log": meta["gate_log"],
        "tier_a_findings": meta["tier_a_findings"], "g7_labelled": meta["g7_labelled"],
        "clause_extensions": meta["clause_extensions"],
        "date_time_extensions": meta.get("date_time_extensions", {}), "tabular": meta["tabular"],
        "clause_literals": meta["seeded_clause_literals"], "prose": meta.get("prose"),
        "state": _stored_state(plan, meta, True, None),
    }


def rebuild_cross_doc_state(
    store: store_mod.ShardStore, below_idx: int, known_clause_texts: List[str], cap: int,
) -> Tuple[List[Set[Tuple[str, ...]]], NegativeLedger]:
    """Rebuild what documents share, from the accepted documents with a plan index below `below_idx`.

    The near-duplicate reference list is each accepted document's 5-grams, in write order -- the
    order a live run appends them, which matters because G6 stops at the first match over the
    threshold and logs that similarity. The reuse ledger is the planted-negative templates of the
    accepted documents; a discarded document gave its claims back when it was given up.

    Args:
        store: A loaded store.
        below_idx: Only documents with a smaller plan index count.
        known_clause_texts: The bank's literal clause texts (G6 exempts them).
        cap: Most plantings of one negative text in the run.

    Returns:
        Tuple of (5-gram sets, ledger).
    """
    ngrams: List[Set[Tuple[str, ...]]] = []
    ledger = NegativeLedger(cap)
    for batch_line, meta in store.accepted:
        if doc_index(meta["id"]) >= below_idx:
            continue
        ngrams.append(gates.word_ngrams(
            batch_line["text_input"], exempt=meta["seeded_clause_literals"] + known_clause_texts))
        for neg in meta["planted_negatives"]:
            ledger.used[neg["template"]] += 1
    return ngrams, ledger


# ---------------------------------------------------------------------------
# Context, plan and manifest
# ---------------------------------------------------------------------------

TOOLS_DIR = os.path.dirname(os.path.abspath(__file__))

# Arguments that change where or how a run is operated but not which documents it produces.
OPERATIONAL_ARGS = {"out", "gpu_fraction", "resume", "resume_force", "report_only", "status", "stop_file",
                    "yield_when_gpu_busy", "sample_dump_n", "gold_sample_glob", "types_config"}
EPHEMERAL_ARGS = {"resume", "resume_force", "report_only", "status"}


@dataclass
class RunContext:
    """Everything loaded from the arguments and the data files, shared by run, resume and report."""

    mode: dataset_mod.DatasetMode
    run_seed: int
    taxonomy: dict
    taxonomy_index: Dict[str, dict]
    clause_bank: dict
    negative_bank: dict
    partition: dict
    public_figures: Set[str]
    place_names: Set[str]
    agency_names: Set[str]
    genre_list: List[str]
    forced_types: List[str]
    schedulable: List[str]
    types_config_path: str
    used_fallback_taxonomy: bool
    used_fallback_clause_bank: bool


def build_parser() -> argparse.ArgumentParser:
    """Return the command-line parser."""
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--backend", choices=["mock", "hf"], default="mock")
    parser.add_argument("--model", help="HF repo id, required for --backend hf")
    parser.add_argument("--gpu-fraction", type=float, default=None,
                        help="cap this process at this share of GPU memory, to share the card; "
                             "a batch that hits the cap is split and retried")
    parser.add_argument("--load-in-4bit", action="store_true",
                        help="load the hf model in bitsandbytes NF4 (fp16 compute) to fit beside other GPU jobs")
    parser.add_argument("--n", type=int, default=50)
    parser.add_argument("--genres", default=",".join(genres_mod.genre_names()))
    parser.add_argument("--strategy", choices=["seeded", "marked"], default="seeded")
    parser.add_argument("--seed", type=int, default=1)
    parser.add_argument("--out", required=True)
    parser.add_argument("--taxonomy", default="data/synthetic/taxonomy.json")
    parser.add_argument("--types-config", default="data/synthetic/types_config.yaml")
    parser.add_argument("--clause-bank", default="data/synthetic/clause_bank.json")
    parser.add_argument("--invalid-checksum-rate", type=float, default=0.05)
    parser.add_argument("--retries", type=int, default=4)
    parser.add_argument("--near-dup-threshold", type=float, default=0.7)
    parser.add_argument("--g7-policy", choices=["reject", "report"], default="reject")
    parser.add_argument("--sample-dump-n", type=int, default=10)
    parser.add_argument("--force-types", default="", help="comma-separated types to force into every record")
    parser.add_argument("--batch-size", type=int, default=4, help="prompts per backend generate() call")
    parser.add_argument("--max-repairs", type=int, default=2,
                        help="targeted repair passes per attempt when G2 finds 1-2 missing values")
    parser.add_argument("--rare-force-share", type=float, default=0.5,
                        help="share of documents that get one scheduled rare type (Section 5), "
                             "used only when --coverage-target is 0")
    parser.add_argument("--coverage-target", type=int, default=3, metavar="K",
                        help="schedule every schedulable type into at least K documents; 0 disables "
                             "coverage scheduling and falls back to rare-type forcing")
    parser.add_argument("--coverage-margin", type=int, default=1, metavar="M",
                        help="aim each type at K+M documents, because a forced slot is lost to a "
                             "discard or a sampler drop about a fifth of the time; forced capacity "
                             "is finite, and in a 50-document batch M=2 already leaves 15 types short")
    parser.add_argument("--dataset", choices=sorted(dataset_mod.MODES), default="train",
                        help="train: the large, easier set. benchmark: held out, hard, with hard "
                             "negatives planted; draws only from the benchmark share of the clause "
                             "bank and name pools (see tools/gendoc_dataset.py)")
    parser.add_argument("--partition", default=dataset_mod.PARTITION_PATH,
                        help="benchmark/training partition file")
    parser.add_argument("--profile-shares", default="", metavar="P=S,...",
                        help="density-profile shares overriding the dataset's (for example case_file=0.4,dense=0.4,"
                             "typical=0.2; unnamed profiles get none; must sum to 1), for smoke runs "
                             "weighted to one kind of document")
    parser.add_argument("--sectioning", choices=["auto", "off", "always"], default="auto",
                        help="auto: generate dense and case-file documents, and any plan with more than "
                             f"{sections_mod.SECTION_ITEM_THRESHOLD} planned items, in sections of at most "
                             f"{sections_mod.MAX_ITEMS} items, one model call each; off: whole documents "
                             "only; always: section every document that plans something")
    parser.add_argument("--section-retries", type=int, default=3,
                        help="generations of one section (the first and its regenerations) before the "
                             "document is given a new record")
    parser.add_argument("--negative-cap", type=int, default=dataset_mod.NEGATIVE_CAP_PER_RUN,
                        help="most times one negative text may be planted in the run")
    parser.add_argument("--no-audit", dest="audit", action="store_false",
                        help="skip the G11 content audit (a second model pass per document)")
    parser.add_argument("--no-nynorsk-check", dest="nynorsk_gate", action="store_false",
                        help="count the Bokmål-only forms of Nynorsk documents (G17) but do not rewrite or reject")
    parser.add_argument("--recall-auditor", action=argparse.BooleanOptionalAction, default=True,
                        help="after every other gate, read the accepted text with the CPU span tagger and let the "
                             "generator's own model decide each sentence the tagger flags and no label covers "
                             "(gate G19_recall); --no-recall-auditor skips it")
    parser.add_argument("--restatement-check", action=argparse.BooleanOptionalAction, default=True,
                        help="after the audit, ask the generator's model once per document whether another sentence "
                             "states each planned clause again and label what it writes (gate G19_restatement); "
                             "--no-restatement-check skips it")
    parser.add_argument("--recall-tagger", default=None, metavar="PATH",
                        help="tagger checkpoint directory for the recall auditor (default: "
                             "models/tagger_norbert3_small_d2_2); `mock` selects the harness's stand-in")
    parser.add_argument("--max-audit-repairs", type=int, default=1,
                        help="targeted repair passes per attempt when G11 finds unlabelled "
                             "sensitive content")
    parser.add_argument("--gold-sample-glob", nargs="*", default=[],
                         help="gold files to spot-measure the G7 false-positive rate on (read-only)")
    parser.add_argument("--shard-size", type=int, default=250,
                        help="accepted documents per output shard (synthetic_batch_00000.jsonl, ...); "
                             "fixed for the life of a run")
    parser.add_argument("--window", type=int, default=None,
                        help="documents generated together before the next ones start; defaults to "
                             "--batch-size. Cross-document state (G6, the negative ledger) is exact at "
                             "window boundaries, which is what makes a resume reproduce an "
                             "uninterrupted run; a stop finishes the current window, so a smaller "
                             "window yields the GPU sooner and a larger one batches better")
    parser.add_argument("--resume", action="store_true",
                        help="continue the run in --out from its run_manifest.json; refuses when the "
                             "generator source or the data files changed since it started")
    parser.add_argument("--resume-force", action="store_true",
                        help="with --resume, continue although the code or data hashes differ; the "
                             "override is recorded in the manifest history")
    parser.add_argument("--stop-file", default=None,
                        help="a graceful stop is requested when this file exists (default OUT/STOP)")
    parser.add_argument("--yield-when-gpu-busy", type=int, default=None, metavar="MB",
                        help="before each generate() call, stop gracefully if other processes use more "
                             "than MB of GPU memory according to nvidia-smi")
    parser.add_argument("--report-only", action="store_true",
                        help="rebuild gate_report.json and sample_dump.md from the shards in --out "
                             "and exit; safe while a run is writing")
    parser.add_argument("--status", action="store_true",
                        help="print progress, ETA, accepted/discarded by profile and coverage for --out")
    return parser


def merge_with_manifest(parser: argparse.ArgumentParser, cli: argparse.Namespace,
                        manifest: dict) -> Tuple[Optional[argparse.Namespace], List[str]]:
    """Take the run-defining arguments from the manifest, the operational ones from the command line.

    A run-defining flag given on the command line with a value that is neither its default nor the
    manifest's is a conflict: it would describe a different run.

    Returns:
        Tuple of (merged namespace, conflict descriptions); the namespace is None on conflict.
    """
    stored = manifest["args"]
    defaults = vars(parser.parse_args(["--out", cli.out]))
    merged = dict(vars(cli))
    conflicts = []
    for key, value in stored.items():
        if key in OPERATIONAL_ARGS or key not in merged:
            continue
        given = merged[key]
        if given != defaults.get(key) and given != value:
            conflicts.append(f"--{key.replace('_', '-')}: manifest has {value!r}, command line has {given!r}")
        merged[key] = value
    return (None, conflicts) if conflicts else (argparse.Namespace(**merged), [])


def load_context(args: argparse.Namespace) -> Optional[RunContext]:
    """Load the taxonomy, banks and pools a run draws from; None if the genre list is invalid."""
    mode = dataset_mod.MODES[args.dataset]
    if getattr(args, "profile_shares", ""):
        given = {k.strip(): float(v) for k, v in (item.split("=") for item in args.profile_shares.split(","))}
        unknown = [k for k in given if k not in genres_mod.PROFILE_ORDER]
        if unknown or abs(sum(given.values()) - 1.0) > 1e-6:
            print(f"--profile-shares must name known profiles and sum to 1 (unknown: {unknown})", file=sys.stderr)
            return None
        shares = {name: given.get(name, 0.0) for name in genres_mod.PROFILE_ORDER}
        mode = dataclasses.replace(mode, profile_shares=shares)
    taxonomy = data.load_taxonomy(args.taxonomy if os.path.exists(args.taxonomy) else None)
    full_bank = data.load_clause_bank(args.clause_bank if os.path.exists(args.clause_bank) else None)
    partition = dataset_mod.load_partition(args.partition)
    clause_bank = dataset_mod.select_clause_bank(full_bank, partition, args.dataset)
    negative_bank = clause_bank.pop("negatives") if mode.negatives_by_profile else {}
    clause_bank.pop("negatives", None)
    data.use_pools(dataset_mod.select_pools(partition, args.dataset))
    genre_list = [g.strip() for g in args.genres.split(",") if g.strip()]
    unknown = [g for g in genre_list if g not in genres_mod.GENRES]
    if unknown:
        print(f"unknown genres: {unknown}", file=sys.stderr)
        return None
    types_config_path = args.types_config
    if not os.path.exists(types_config_path):
        types_config_path = os.path.join(args.out, "types_config.generated.yaml")
        data.write_types_config_yaml(taxonomy, types_config_path)
    return RunContext(
        mode=mode, run_seed=args.seed + mode.seed_offset, taxonomy=taxonomy,
        taxonomy_index=data.taxonomy_index(taxonomy), clause_bank=clause_bank,
        negative_bank=negative_bank, partition=partition, public_figures=set(data.PUBLIC_FIGURES),
        place_names={p for _c, p in data.POSTAL_PAIRS}, agency_names=set(data.AGENCY_NAMES),
        genre_list=genre_list, forced_types=[t.strip() for t in args.force_types.split(",") if t.strip()],
        schedulable=genres_mod.coverage_types([entry["name"] for entry in taxonomy["types"]]),
        types_config_path=types_config_path,
        used_fallback_taxonomy=not os.path.exists(args.taxonomy),
        used_fallback_clause_bank=not os.path.exists(args.clause_bank))


def make_config(args: argparse.Namespace, ctx: RunContext) -> GenerationConfig:
    """Build the generation configuration a run uses."""
    return GenerationConfig(
        strategy=args.strategy, invalid_checksum_rate=args.invalid_checksum_rate,
        retries=args.retries, near_dup_threshold=args.near_dup_threshold,
        g7_policy=args.g7_policy, batch_size=args.batch_size, max_repairs=args.max_repairs,
        audit=args.audit, max_audit_repairs=args.max_audit_repairs, nynorsk_gate=args.nynorsk_gate,
        recall_types=validate_labels_load_types(ctx.types_config_path),
        restatement_check=getattr(args, "restatement_check", True),
        dataset=args.dataset, difficulty_weights=ctx.mode.difficulty_weights,
        negative_bank=ctx.negative_bank, negative_cap=args.negative_cap, sectioning=args.sectioning,
        section_retries=args.section_retries,
        known_clause_texts=known_clause_texts_of(ctx.clause_bank))


def derive_plans(args: argparse.Namespace, ctx: RunContext) -> Tuple[List[DocPlan], dict]:
    """Derive the whole run's plan from the seed. Pure: the same arguments give the same plan."""
    return plan_batch(
        random.Random(ctx.run_seed), args.n, ctx.genre_list, ctx.forced_types, args.rare_force_share,
        coverage_target=args.coverage_target, schedulable_types=ctx.schedulable,
        mode=ctx.mode, clause_bank=ctx.clause_bank, coverage_margin=args.coverage_margin,
        natural_probe=_make_natural_probe(ctx.run_seed, ctx.taxonomy_index, ctx.clause_bank,
                                          ctx.public_figures))


def plans_as_json(plans: List[DocPlan]) -> List[dict]:
    """Return the plans as JSON-normalised dicts, the form they are stored and compared in."""
    return json.loads(json.dumps([dataclasses.asdict(p) for p in plans]))


def plans_from_json(rows: List[dict]) -> List[DocPlan]:
    return [DocPlan(**{**row, "length_band": tuple(row["length_band"])}) for row in rows]


def plan_digest(plan_rows: List[dict]) -> str:
    return hashlib.sha256(json.dumps(plan_rows, sort_keys=True).encode()).hexdigest()


def data_file_hashes(args: argparse.Namespace) -> Dict[str, Optional[str]]:
    """Hash the data files whose contents decide what is generated."""
    return {"taxonomy": store_mod.sha256_file(args.taxonomy),
            "clause_bank": store_mod.sha256_file(args.clause_bank),
            "benchmark_partition": store_mod.sha256_file(args.partition)}


def plan_summary(plan_rows: List[dict], plan_report: dict, window: int) -> dict:
    """The planned schedule in brief, for the manifest; the full plan is in `plan.json`."""
    keys = ("planned_profiles", "planned_pii_free", "planned_near_miss_only", "planned_negatives", "planned_nn_share",
            "planned_type_target", "planned_id_block_address", "dataset")
    return {"documents": len(plan_rows), "window": window,
            "windows": -(-len(plan_rows) // window), "plan_sha256": plan_digest(plan_rows),
            "genres": dict(collections.Counter(p["genre"] for p in plan_rows)),
            **{k: plan_report.get(k) for k in keys}}


def fresh_progress(n: int) -> dict:
    return {"status": "not started", "done": 0, "accepted": 0, "discarded": 0, "remaining": n,
            "last_update": store_mod.now_iso(), "wall_seconds_total": 0.0, "run_stats": {},
            "run_stats_through_idx": 0, "stop_reason": None, "pid": None}


# ---------------------------------------------------------------------------
# Reports
# ---------------------------------------------------------------------------

def shard_g1(store: store_mod.ShardStore, shard: int, types_config_path: str) -> dict:
    """Validate one closed shard (its labelled file and its whole batch) and cache the verdict."""
    cache_path = os.path.join(store.out_dir, store_mod.G1_NAME)
    cache = json.load(open(cache_path, encoding="utf-8")) if os.path.exists(cache_path) else {}
    digest = store_mod.sha256_file(store.path(shard))
    entry = cache.get(str(shard))
    if entry and entry.get("sha256") == digest:
        return entry
    ok, output = run_g1_validate_labels(store.path(shard, "labelled"), types_config_path)
    full_ok, full_output = run_g1_validate_labels(store.path(shard), types_config_path)
    entry = {"sha256": digest, "checked": store_mod.now_iso(), "passed": ok, "output": output,
             "full_batch_passed": full_ok, "full_batch_output": full_output}
    cache[str(shard)] = entry
    store_mod.atomic_write_json(cache_path, cache)
    return entry


def g1_over_all_shards(store: store_mod.ShardStore, types_config_path: str) -> dict:
    """Run G1 over every committed document of every shard, and per closed shard."""
    tag = os.getpid()
    batch_path = os.path.join(store.out_dir, f".g1_all_batch.{tag}.jsonl")
    labelled_path = os.path.join(store.out_dir, f".g1_all_labelled.{tag}.jsonl")
    try:
        with open(batch_path, "w", encoding="utf-8") as batch_f, \
                open(labelled_path, "w", encoding="utf-8") as lab_f:
            for line, _meta in store.accepted:
                text = json.dumps(line, ensure_ascii=False) + "\n"
                batch_f.write(text)
                if line["output"]:
                    lab_f.write(text)
        ok, output = run_g1_validate_labels(labelled_path, types_config_path)
        full_ok, full_output = run_g1_validate_labels(batch_path, types_config_path)
    finally:
        for path in (batch_path, labelled_path):
            if os.path.exists(path):
                os.remove(path)
    per_shard = {str(s): shard_g1(store, s, types_config_path) for s in store.closed_shards()}
    pattern = os.path.join(store.out_dir, f"{store.stem}_batch_*_labelled.jsonl")
    return {
        "G1_validate_labels": {
            "passed": ok and all(e["passed"] for e in per_shard.values()), "path": pattern,
            "output": output, "per_shard": {s: e["passed"] for s, e in per_shard.items()}},
        "G1_validate_labels_full_batch": {
            "passed": full_ok, "path": pattern.replace("_labelled", ""),
            "note": "exits 1 when the batch contains PII-free documents; validate_labels.py "
                    "treats any empty output as an unfinished annotation. Semantics unchanged.",
            "output": full_output},
    }


def build_report(args: argparse.Namespace, ctx: RunContext, plans: List[DocPlan], plan_report: dict,
                 store: store_mod.ShardStore, manifest: dict) -> Tuple[dict, List[dict]]:
    """Build the gate report from what is on disk.

    The same function produces the report at the end of a run, when a run stops, and for
    `--report-only`, and it reads nothing but the shards, `plan.json` and the manifest's progress,
    so the three cannot differ.

    Returns:
        Tuple of (the report, the accepted-document dicts in plan order).
    """
    by_idx = {p.idx: p for p in plans}
    accepted = sorted((stored_accepted(line, meta, by_idx[doc_index(meta["id"])])
                       for line, meta in store.accepted), key=lambda r: doc_index(r["id"]))
    discarded_records = sorted(store.discarded, key=lambda d: d["index"])
    states = sorted(
        [r["state"] for r in accepted]
        + [_stored_state(by_idx[d["index"]], d, False, d.get("reason")) for d in discarded_records],
        key=lambda st: st.plan.idx)
    progress = manifest["progress"]
    wall_seconds = progress["wall_seconds_total"]
    n_done = len(accepted) + len(discarded_records)
    stats_all = [m["state_stats"] for _l, m in store.accepted] + [d["state_stats"] for d in discarded_records]
    coherence_log = [entry for s in stats_all for entry in s["coherence_log"]]
    coherence_rejected = sum(s["coherence_rejected"] for s in stats_all)

    g1 = g1_over_all_shards(store, ctx.types_config_path)
    accepted_meta_for_g5 = [
        {"genre": r["record"].genre, "form": r["record"].form, "length": len(r["text"]),
         "band": r["record"].length_band, "types": list(r["output"])}
        for r in accepted]
    g5_report = gate_g5_distribution(accepted_meta_for_g5, ctx.genre_list)
    g6_report = gate_g6_aggregate([r["text"] for r in accepted])
    g7_fp_report = (measure_g7_false_positive_rate(args.gold_sample_glob, ctx.place_names, ctx.agency_names)
                    if args.gold_sample_glob else None)
    g7_mock_findings = sum(
        1 for r in accepted for entry in r["gate_log"] if entry.get("stage") == "accepted"
        for f in entry.get("g7_findings", []) if f.get("action") == "reject")
    total_spans = sum(len(v) for r in accepted for v in r["output"].values())
    labelled_spans = sum(len(r["g7_labelled"]) for r in accepted)
    types_per_doc = [len(r["output"]) for r in accepted]
    ledger = NegativeLedger(args.negative_cap)
    for r in accepted:
        for neg in r["record"].planted_negatives:
            ledger.used[neg.template] += 1
    window = args.window or args.batch_size
    report = {
        "requested": args.n, "done": n_done, "remaining": args.n - n_done,
        "complete": n_done == args.n, "accepted": len(accepted), "discarded": len(discarded_records),
        "backend": args.backend, "model": args.model, "strategy": args.strategy,
        "batch_size": args.batch_size, "window": window, "shard_size": args.shard_size,
        "shards": len(store.shard_numbers()), "audit_enabled": args.audit,
        "wall_seconds": round(wall_seconds, 1),
        "wall_seconds_per_requested_doc": round(wall_seconds / max(1, args.n), 1),
        "wall_seconds_per_accepted_doc": round(wall_seconds / len(accepted), 1) if accepted else None,
        "attempts_total": sum(st.attempt for st in states),
        "run_stats": progress["run_stats"], "run_stats_through_idx": progress["run_stats_through_idx"],
        "types_per_accepted_doc": {"min": min(types_per_doc, default=None),
                                   "max": max(types_per_doc, default=None),
                                   "mean": round(sum(types_per_doc) / len(types_per_doc), 2)
                                   if types_per_doc else None},
        "g7_labelled_spans": {"count": labelled_spans, "total_spans": total_spans,
                              "share": round(labelled_spans / total_spans, 4) if total_spans else 0.0},
        "repetition_share": {
            "max": max((gates.repetition_share(r["text"], exempt=r["clause_literals"])
                        for r in accepted), default=None),
            "threshold": GenerationConfig.repetition_threshold,
        },
        "clause_extension_fired": sum(len(r["clause_extensions"]) for r in accepted),
        "clause_extension_docs": sum(1 for r in accepted if r["clause_extensions"]),
        "failure_stages": dict(collections.Counter(
            e["stage"] for st in states for e in st.gate_log if not e.get("ok"))),
        "discard_reasons": dict(collections.Counter(
            d.get("reason") or "unknown" for d in discarded_records)),
        "used_fallback_taxonomy": ctx.used_fallback_taxonomy,
        "used_fallback_clause_bank": ctx.used_fallback_clause_bank,
        "types_config_used": ctx.types_config_path,
        **g1,
        "G5_distribution": g5_report,
        "G6_diversity": g6_report,
        "G7_unplanned_pii_on_accepted": {"policy": args.g7_policy, "residual_findings": g7_mock_findings},
        "G7_false_positive_measurement_on_gold": g7_fp_report,
        "G11_content_audit": audit_report(states, accepted, wall_seconds),
        "G19_recall_auditor": {"enabled": bool(getattr(args, "recall_auditor", False)),
                               "tagger": getattr(args, "recall_tagger", None)
                               or (recall.MOCK_TAGGER if args.backend == "mock" else recall.DEFAULT_TAGGER),
                               **recall.recall_report([m for _l, m in store.accepted]),
                               "documents_rejected": sum(
                                   1 for d in discarded_records
                                   if any(e["stage"] == "G19_recall" and not e.get("ok") for e in d["gate_log"])),
                               "clause_bank_repetition": clause_repetition_report(accepted)},
        "G19_restatement_check": {
            "enabled": bool(getattr(args, "restatement_check", False)),
            "documents_asked": sum(1 for _l, m in store.accepted if m.get("restatement")),
            "clauses_asked": sum((m.get("restatement") or {}).get("clauses", 0) for _l, m in store.accepted),
            "spans_added": sum(len((m.get("restatement") or {}).get("added", [])) for _l, m in store.accepted),
            "documents_with_additions": sum(1 for _l, m in store.accepted if (m.get("restatement") or {}).get("added")),
            "llm_seconds": round(sum((m.get("restatement") or {}).get("llm_seconds", 0.0) for _l, m in store.accepted), 1),
            "llm_seconds_per_accepted_document": round(
                sum((m.get("restatement") or {}).get("llm_seconds", 0.0) for _l, m in store.accepted)
                / max(1, len(store.accepted)), 2),
            "rejections_in_failure_stages": sum(
                1 for st in states for e in st.gate_log if not e.get("ok") and e.get("stage") == "G19_restatement"),
            "rejections_by_problem": dict(collections.Counter(
                p.get("code", "?") for st in states for e in st.gate_log
                if not e.get("ok") and e.get("stage") == "G19_restatement" for p in e["detail"]))},
        "G20_label_gate": {"rejections_in_failure_stages": sum(
            1 for st in states for e in st.gate_log if not e.get("ok") and e.get("stage") == "G20_label_gate"),
            "by_code": dict(collections.Counter(
                f.get("code", "?") for st in states for e in st.gate_log
                if not e.get("ok") and e.get("stage") == "G20_label_gate" for f in e["detail"]))},
        "G19_consistency": {"rejections_in_failure_stages": sum(
            1 for st in states for e in st.gate_log if not e.get("ok") and e.get("stage") == "G19_consistency"),
            "by_code": dict(collections.Counter(
                f.get("code", f.get("source", "?")) for st in states for e in st.gate_log
                if not e.get("ok") and e.get("stage") == "G19_consistency" for f in e["detail"]))},
        "G16_G17_prose": prose_report(accepted),
        "coverage": coverage_report(accepted_meta_for_g5, ctx.schedulable, args.coverage_target, plan_report),
        "density": density_report(accepted, plans),
        "sectioning": sectioning_report(accepted, states, plans),
        "dataset": args.dataset,
        "partition": {"path": args.partition, "counts": ctx.partition.get("counts")},
        "hard_negatives": {**negatives_report(accepted, states, plans), "run_ledger": ledger.report()},
        "tabular": tabular_report(accepted),
        "multi_instance": multi_instance_report(accepted, plans, sorted(
            t for t, entry in ctx.taxonomy_index.items() if entry.get("value_kind") == "clause")),
        "cast_coherence": coherence.summarise(coherence_log, coherence_rejected),
        "identification_block": identification_report(accepted),
        "forced_types_dropped_by_sampler": dict(collections.Counter(
            t for r in accepted for t in r["record"].dropped_forced)),
    }
    return report, accepted


def write_report(args: argparse.Namespace, ctx: RunContext, plans: List[DocPlan], plan_report: dict,
                 store: store_mod.ShardStore, manifest: dict) -> Tuple[dict, str]:
    """Build the report and write `gate_report.json` and `sample_dump.md`; return the report and its path."""
    report, accepted = build_report(args, ctx, plans, plan_report, store, manifest)
    report_path = os.path.join(args.out, "gate_report.json")
    store_mod.atomic_write_json(report_path, report)
    if accepted:
        write_sample_dump(os.path.join(args.out, "sample_dump.md"), accepted, args.sample_dump_n,
                          random.Random(ctx.run_seed ^ 0xD0C5))
    return report, report_path


def print_report(report: dict, report_path: str, store: store_mod.ShardStore) -> None:
    printable = {k: v for k, v in report.items()
                 if k not in ("G1_validate_labels", "G1_validate_labels_full_batch")}
    print(json.dumps(printable, ensure_ascii=False, indent=2, default=str))
    print("\nG1 validate_labels.py output (labelled subset, all shards):\n"
          + report["G1_validate_labels"]["output"])
    print(f"\n{report['accepted']}/{report['requested']} accepted, {report['discarded']} discarded, "
          f"in {report['shards']} shard(s) under {store.out_dir}")
    print(f"Gate report: {report_path}")


# ---------------------------------------------------------------------------
# Status
# ---------------------------------------------------------------------------

def _duration(seconds: float) -> str:
    seconds = int(seconds)
    days, rest = divmod(seconds, 86400)
    hours, rest = divmod(rest, 3600)
    return (f"{days}d " if days else "") + f"{hours}h {rest // 60:02d}m"


def print_status(out_dir: str) -> int:
    """Print where a run in `out_dir` stands, from its files, without modifying anything."""
    manifest_path = os.path.join(out_dir, store_mod.MANIFEST_NAME)
    if not os.path.exists(manifest_path):
        print(f"no {store_mod.MANIFEST_NAME} in {out_dir}: nothing has been started here", file=sys.stderr)
        return 2
    manifest = json.load(open(manifest_path, encoding="utf-8"))
    args = manifest["args"]
    mode = dataset_mod.MODES[args["dataset"]]
    store = store_mod.ShardStore(out_dir, mode.file_stem, args["shard_size"]).load(repair=False)
    n = args["n"]
    progress = manifest["progress"]
    accepted, discarded = store.n_accepted, len(store.discarded)
    done = accepted + discarded
    stats = [m["state_stats"] for _l, m in store.accepted] + [d["state_stats"] for d in store.discarded]
    seconds = sum(s["gen_seconds"] + s["audit_seconds"] for s in stats)
    per_doc = seconds / done if done else None
    state = progress["status"]
    pid = progress.get("pid")
    if state == "running" and pid:
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            state = "interrupted (the process is gone without a clean stop; resume is safe)"
        except PermissionError:
            pass
    print(f"run        {out_dir}  dataset={args['dataset']} backend={args['backend']} model={args['model']}"
          f" seed={args['seed']}")
    print(f"state      {state}" + (f"  (stopped: {progress['stop_reason']})" if progress.get("stop_reason") else ""))
    print(f"progress   {done}/{n} done ({accepted} accepted, {discarded} discarded), {n - done} remaining;"
          f" {len(store.shard_numbers())} shard(s) of {args['shard_size']}")
    print(f"last update {progress['last_update']}   wall time generating {_duration(progress['wall_seconds_total'])}")
    if per_doc and seconds >= 1:
        print(f"speed      {per_doc:.1f} s per finished document (model time, gaps excluded);"
              f" ETA {_duration((n - done) * per_doc)} of GPU time for the remaining {n - done}")
    else:
        print("speed      nothing measurable yet, no ETA")
    profiles = collections.defaultdict(lambda: [0, 0])
    for _l, m in store.accepted:
        profiles[m["profile"]][0] += 1
    for d in store.discarded:
        profiles[d["profile"]][1] += 1
    print("by profile (accepted / discarded):")
    for name in genres_mod.PROFILE_ORDER:
        if name in profiles:
            print(f"  {name:<12} {profiles[name][0]:>5} / {profiles[name][1]}")
    reasons = collections.Counter(d.get("reason") or "unknown" for d in store.discarded)
    if reasons:
        print("discard reasons: " + ", ".join(f"{k}={v}" for k, v in reasons.most_common()))
    taxonomy = data.load_taxonomy(args["taxonomy"] if os.path.exists(args["taxonomy"]) else None)
    schedulable = genres_mod.coverage_types([e["name"] for e in taxonomy["types"]])
    counts: collections.Counter = collections.Counter()
    for _l, m in store.accepted:
        counts.update(set(m["realised_types"]))
    target = args["coverage_target"]
    absent = sorted(t for t in schedulable if not counts.get(t))
    below = sorted(t for t in schedulable if 0 < counts.get(t, 0) < target)
    print(f"coverage   {len(schedulable) - len(absent)}/{len(schedulable)} schedulable types seen;"
          f" target {target} documents per type: {len(schedulable) - len(absent) - len(below)} reached,"
          f" {len(below)} below, {len(absent)} absent")
    if absent:
        print("  absent: " + ", ".join(absent))
    if below:
        print("  below target: " + ", ".join(f"{t}({counts[t]})" for t in below))
    for note in store.repairs:
        print(f"note       a writer is mid-append or a kill left: {note} (ignored; a resume repairs it)")
    return 0


# ---------------------------------------------------------------------------
# The run
# ---------------------------------------------------------------------------

def _log(message: str) -> None:
    print(message, file=sys.stderr, flush=True)


def _refuse(message: str) -> int:
    print(message, file=sys.stderr)
    return 2


def new_manifest(args: argparse.Namespace, ctx: RunContext, plan_rows: List[dict], plan_report: dict,
                 window: int) -> dict:
    code = store_mod.code_hashes(TOOLS_DIR)
    return {
        "format": store_mod.MANIFEST_FORMAT, "created": store_mod.now_iso(),
        "args": {k: v for k, v in vars(args).items() if k not in EPHEMERAL_ARGS}, "model": args.model, "dataset": args.dataset, "seed": args.seed,
        "run_seed": ctx.run_seed, "n": args.n,
        "git_commit": store_mod.git_commit(TOOLS_DIR),
        "source_hashes": code, "source_sha256": store_mod.combined_hash(code),
        "data_hashes": data_file_hashes(args),
        "plan_summary": plan_summary(plan_rows, plan_report, window),
        "history": [{"event": "start", "time": store_mod.now_iso(), "argv": sys.argv,
                     "git_commit": store_mod.git_commit(TOOLS_DIR)}],
        "progress": fresh_progress(args.n),
    }


def check_resumable(manifest: dict, args: argparse.Namespace, force: bool) -> Tuple[bool, dict, str]:
    """Compare the manifest's code and data hashes with the files now on disk.

    Returns:
        Tuple of (may continue, changed files as `{name: {was, now}}`, a refusal message).
    """
    changed = {
        **{f"source:{k}": v for k, v in store_mod.changed_hashes(
            manifest["source_hashes"], store_mod.code_hashes(TOOLS_DIR)).items()},
        **{f"data:{k}": v for k, v in store_mod.changed_hashes(
            manifest["data_hashes"], data_file_hashes(args)).items()}}
    if not changed:
        return True, {}, ""
    listing = "\n".join(f"  {name}: {(v['was'] or 'missing')[:12]} -> {(v['now'] or 'missing')[:12]}"
                        for name, v in changed.items())
    if force:
        return True, changed, ""
    return False, changed, (
        "refusing to resume: the generator or its data changed since this run started:\n" + listing +
        "\nA changed generator mid-run mixes two data distributions in one dataset. If that is what "
        "you want, repeat the command with --resume-force; the override is recorded in the "
        f"history of {store_mod.MANIFEST_NAME}.")


def save_progress(manifest: dict, manifest_path: str, store: store_mod.ShardStore, n: int,
                  status: str, reason: Optional[str] = None) -> None:
    done = store.n_accepted + len(store.discarded)
    manifest["progress"].update({
        "status": status, "done": done, "accepted": store.n_accepted, "discarded": len(store.discarded),
        "remaining": n - done, "last_update": store_mod.now_iso(), "stop_reason": reason,
        "pid": os.getpid() if status == "running" else None})
    store_mod.atomic_write_json(manifest_path, manifest)


def run_windows(args: argparse.Namespace, ctx: RunContext, plans: List[DocPlan],
                store: store_mod.ShardStore, manifest: dict, manifest_path: str,
                controller: store_mod.StopController) -> Tuple[bool, Optional[object]]:
    """Generate the plans window by window, writing each document as it finishes.

    A window is `--window` consecutive plan indices generated together. Cross-document state is
    exact at window boundaries, so a window interrupted by a kill is generated again from its
    start with the state of the windows before it; documents of it already on disk are not
    written twice, and the ones still missing come out as an uninterrupted run would have
    produced them.

    Returns:
        Tuple of (whether every document is done, the backend if one was loaded).
    """
    n = args.n
    window = args.window or args.batch_size
    config = make_config(args, ctx)
    # The tagger is loaded once per run, on the CPU, and only when the recall auditor is on.
    if getattr(args, "recall_auditor", False):
        config.recall_tagger = recall.load_tagger(
            args.recall_tagger or (recall.MOCK_TAGGER if args.backend == "mock" else None))
    else:
        config.recall_tagger = None
    done = {doc_index(m["id"]) for _l, m in store.accepted} | {d["index"] for d in store.discarded}
    spans = [(s, min(s + window, n)) for s in range(0, n, window)]
    first = next((i for i, (a, b) in enumerate(spans) if any(k not in done for k in range(a, b))), len(spans))
    if first < len(spans) and any(k >= spans[first][1] for k in done):
        raise store_mod.StoreError("documents exist beyond the first incomplete window; the files do "
                                   "not belong to this plan")
    below = spans[first][0] if first < len(spans) else n
    ngrams, config.negative_ledger = rebuild_cross_doc_state(
        store, below, config.known_clause_texts, args.negative_cap)
    stats = collections.Counter(manifest["progress"]["run_stats"])
    backend = None
    session_started = time.time()
    wall_base = manifest["progress"]["wall_seconds_total"]

    def on_finished(st: DocState) -> None:
        idx = st.plan.idx
        if idx in done:
            return
        if st.result.get("accepted"):
            batch_line, meta = accepted_lines(st, ctx.mode, args.strategy)
            closed = store.append_accepted(batch_line, meta)
            outcome = "accepted"
        else:
            store.append_discarded(discard_record(st, args.dataset))
            closed, outcome = None, "DISCARDED"
        done.add(idx)
        _log(f"[{len(done)}/{n}] {ctx.mode.id_prefix}#{idx} {st.plan.genre}/{st.plan.form}/"
             f"{st.plan.profile} {outcome} after {st.attempt} attempt(s), {st.repairs_total} repair(s), "
             f"{st.audit_repairs_total} audit repair(s), {wall_base + time.time() - session_started:.0f}s")
        if closed is not None:
            verdict = shard_g1(store, closed, ctx.types_config_path)
            _log(f"shard {closed:05d} closed ({args.shard_size} documents): G1 validate_labels "
                 f"{'passed' if verdict['passed'] else 'FAILED, see ' + store_mod.G1_NAME}")

    for position in range(first, len(spans)):
        if controller.poll():
            break
        start, end = spans[position]
        if backend is None:
            loading = time.time()
            backend = build_backend(args.backend, args.model, load_in_4bit=args.load_in_4bit,
                                    gpu_fraction=args.gpu_fraction)
            controller.own_gpu_mb = backend.gpu_memory_mb
            manifest["progress"]["model_load_seconds"] = round(time.time() - loading, 1)
        replay = any(k in done for k in range(start, end))
        _, window_stats = run_generation(
            plans[start:end], ctx.run_seed, ctx.taxonomy_index, ctx.clause_bank, ctx.public_figures,
            ctx.place_names, ctx.agency_names, backend, config, progress=on_finished,
            accepted_ngrams=ngrams, before_generate=lambda _kind, _jobs: controller.poll())
        if replay:
            ngrams, config.negative_ledger = rebuild_cross_doc_state(
                store, end, config.known_clause_texts, args.negative_cap)
        stats.update(window_stats)
        manifest["progress"]["run_stats"] = dict(stats)
        manifest["progress"]["run_stats_through_idx"] = end
        manifest["progress"]["wall_seconds_total"] = round(
            wall_base + time.time() - session_started, 1)
        save_progress(manifest, manifest_path, store, n, "running")
    return len(done) == n, backend


def main() -> int:
    """CLI entry point."""
    parser = build_parser()
    cli = parser.parse_args()
    if cli.status:
        return print_status(cli.out)
    out = cli.out
    manifest_path = os.path.join(out, store_mod.MANIFEST_NAME)
    plan_path = os.path.join(out, store_mod.PLAN_NAME)
    resuming = cli.resume or cli.report_only
    if resuming:
        if not os.path.exists(manifest_path):
            return _refuse(f"nothing to {'resume' if cli.resume else 'report on'}: no "
                           f"{store_mod.MANIFEST_NAME} in {out}")
        manifest = json.load(open(manifest_path, encoding="utf-8"))
        args, conflicts = merge_with_manifest(parser, cli, manifest)
        if args is None:
            return _refuse("these flags describe a different run than the one in " + out + ":\n  "
                           + "\n  ".join(conflicts))
    else:
        args = cli
        stem = dataset_mod.MODES[args.dataset].file_stem
        if os.path.exists(manifest_path) or store_mod.ShardStore(out, stem, args.shard_size).has_output():
            return _refuse(f"{out} already holds a run; continue it with --resume or choose a new --out "
                           f"(an existing run is never overwritten)")
    os.makedirs(out, exist_ok=True)
    args.stop_file = args.stop_file or os.path.join(out, "STOP")
    if args.window is not None and args.window < 1 or args.shard_size < 1:
        return _refuse("--window and --shard-size must be at least 1")
    window = args.window = args.window or args.batch_size
    ctx = load_context(args)
    if ctx is None:
        return 2
    store = store_mod.ShardStore(out, ctx.mode.file_stem, args.shard_size)

    if cli.report_only:
        store.load(repair=False)
        stored = json.load(open(plan_path, encoding="utf-8"))
        report, report_path = write_report(args, ctx, plans_from_json(stored["plans"]),
                                           stored["plan_report"], store, manifest)
        print_report(report, report_path, store)
        return 0 if report["G1_validate_labels"]["passed"] else 1

    if cli.resume:
        try:
            store.load(repair=True)
        except store_mod.StoreError as err:
            return _refuse(f"cannot resume: {err}")
        for note in store.repairs:
            _log(f"repaired on load: {note}")
        ok, changed, message = check_resumable(manifest, args, cli.resume_force)
        if not ok:
            return _refuse(message)
        stored = json.load(open(plan_path, encoding="utf-8"))
        plans, plan_report = derive_plans(args, ctx)
        rows = plans_as_json(plans)
        plan_differs = rows != stored["plans"]
        if plan_differs and not changed:
            return _refuse("refusing to resume: the plan derived from the seed differs from plan.json "
                           "although no source or data file changed; the generator is not deterministic here")
        plan_rows, plan_report = (stored["plans"], stored["plan_report"]) if plan_differs else (rows, plan_report)
        history = {"event": "resume-force" if changed else "resume", "time": store_mod.now_iso(),
                   "argv": sys.argv, "git_commit": store_mod.git_commit(TOOLS_DIR),
                   "documents_done": store.n_accepted + len(store.discarded)}
        if changed:
            history.update({"overridden": changed, "plan_rederived_differs": plan_differs,
                            "plan_used": "stored plan.json" if plan_differs else "re-derived (identical)"})
            code = store_mod.code_hashes(TOOLS_DIR)
            manifest.update({"source_hashes": code, "source_sha256": store_mod.combined_hash(code),
                             "data_hashes": data_file_hashes(args), "git_commit": history["git_commit"]})
            _log("--resume-force: continuing with changed code or data; recorded in " + store_mod.MANIFEST_NAME)
        manifest["history"].append(history)
        plans = plans_from_json(plan_rows)
    else:
        plans, plan_report = derive_plans(args, ctx)
        plan_rows = plans_as_json(plans)
        store_mod.atomic_write_json(plan_path, {"plan_report": plan_report, "plans": plan_rows})
        manifest = new_manifest(args, ctx, plan_rows, plan_report, window)
        store_mod.atomic_write_json(manifest_path, manifest)
        store_mod.touch(store.discarded_path)
    stored = json.load(open(plan_path, encoding="utf-8"))
    plan_report = stored["plan_report"]

    controller = store_mod.StopController(args.stop_file, args.yield_when_gpu_busy, _log)
    controller.install_signal_handlers()
    save_progress(manifest, manifest_path, store, args.n, "running")
    backend = None
    try:
        complete, backend = run_windows(args, ctx, plans, store, manifest, manifest_path, controller)
    except BaseException as err:
        save_progress(manifest, manifest_path, store, args.n, "crashed", f"{type(err).__name__}: {err}")
        raise
    if backend is not None:
        backend.close()
    done = store.n_accepted + len(store.discarded)
    if complete:
        save_progress(manifest, manifest_path, store, args.n, "finished")
    else:
        save_progress(manifest, manifest_path, store, args.n, "stopped", controller.reason)
    report, report_path = write_report(args, ctx, plans, plan_report, store, manifest)
    print_report(report, report_path, store)
    if complete:
        return 0 if report["G1_validate_labels"]["passed"] else 1
    print(f"\nStopped cleanly ({controller.reason}): {done}/{args.n} documents are on disk "
          f"({store.n_accepted} accepted, {len(store.discarded)} discarded), {args.n - done} remaining.\n"
          f"Continue with: python3 tools/generate_documents.py --resume --out {out}"
          + (f"   (remove {args.stop_file} first)" if os.path.exists(args.stop_file) else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main())
