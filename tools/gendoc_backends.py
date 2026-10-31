"""Pluggable generation backends: a deterministic mock and a transformers-based one.

The model to use for real generation has not been chosen yet (that is a
separate, parallel workstream; its screening code is in
`data/synthetic/screening/`). This module defines the backend contract both a screening result and
this generator's own tests can rely on, and implements it twice:

* `MockBackend` -- a deterministic template filler with no ML dependency at
  all. It exists so every gate in this pipeline (verbatim presence, name
  collision, checksum consistency, diversity, unplanned-PII sweep) can be
  exercised and proven to catch injected failures without a GPU or a chosen
  model -- see `tools/check_generator_gates.py`, which drives every gate through
  it. Its G11 audit reports the two cue phrases `MOCK_ELABORATION_CUE` and
  `MOCK_FRAMING_CUE`, and applies a small lexical version of the two judgements the
  real auditor makes about meaning: a special-category word in the same sentence as a
  relevance cue is a framing finding, and a denial of a planted clause's topic (or an
  explain-away after the clause itself) is a contradiction finding. It is a stand-in
  that exercises the plumbing, not a measurement of what the model will find.
* `HFBackend` -- the real backend, used for every pilot and smoke run with the
  model that screening settled on (`Qwen/Qwen3.5-9B`): fp16, sdpa
  attention, chat template, batched generation, and a hook to disable
  Qwen3-style "thinking" via `enable_thinking=False`, probed once at
  construction rather than assumed. `temperature=0` switches it to greedy
  decoding, which is what the G11 content audit needs -- the same document must
  audit the same way every time, and passing a zero temperature to a sampling
  `generate()` divides by zero in the logits warper. `torch`/`transformers` are
  imported lazily inside `HFBackend.__init__` so importing this module, or
  running with `--backend mock`, never requires them.

A sectioned document's prompt (`generate_documents.build_section_prompt`) carries
`SECTION|k|n|kind`, `HEADING|...` and only that section's items in its manifest.
The mock answers one section per call: the heading, then the section's items and
a couple of neutral sentences no other section of the same document uses, so a
joined mock document passes the cross-section repetition gate unless a test
injects a repeat.

Both backends implement the same method:

    generate(self, prompts: List[str], *, max_new_tokens: int = 900,
             temperature: float = 0.9, seed: Optional[int] = None) -> List[str]

one output string per input prompt, in order, and set `last_finished` to one
bool per prompt saying whether generation ended on end-of-sequence rather than
on the token budget (a budget stop is a truncated document).

Prompts carry a machine-readable manifest after `MANIFEST_SENTINEL`. The mock
backend reads only the manifest; `HFBackend` cuts it off before the chat
template is applied. In the first pilot the manifest was part of what the
model read, and its `CLAUSE_SEEDED|HEALTH|...` lines taught the model to label
clauses with their category.
"""

from __future__ import annotations

import abc
import json
import random
import re
from typing import List, Optional, Tuple

import gendoc_genres as genres_mod


MANIFEST_SENTINEL = "<<<MANIFEST>>>"
NOT_PII_REPLY = "NOT_PII"
DRAFT_OPEN = "<<<UTKAST>>>"
DRAFT_CLOSE = "<<<SLUTT PÅ UTKAST>>>"
CUDA_CONTEXT_MB = 500  # a CUDA context costs this much beyond what torch reports as reserved


def model_visible(prompt: str) -> str:
    """Return the part of a prompt the model sees (everything before the manifest)."""
    return prompt.split("\n" + MANIFEST_SENTINEL, 1)[0]


class GenerationBackend(abc.ABC):
    """Contract every generation backend implements."""

    last_finished: List[bool] = []

    def close(self) -> None:
        """Release the device memory this backend holds; the default holds none."""

    def gpu_memory_mb(self) -> Optional[int]:
        """Return the device memory this backend's process holds in MiB, or None if it holds none."""
        return None

    @abc.abstractmethod
    def generate(
        self, prompts: List[str], *, max_new_tokens: int = 900,
        temperature: float = 0.9, seed: Optional[int] = None,
    ) -> List[str]:
        """Generate one document per prompt.

        Args:
            prompts: Fully-built prompts, one per document to generate.
            max_new_tokens: Generation length cap.
            temperature: Sampling temperature.
            seed: Seed for this call's sampling, for reproducibility.

        Returns:
            List of generated document strings, same length and order as `prompts`.
        """
        raise NotImplementedError


_MANIFEST_LINE_RE = re.compile(
    r"^(VALUE|CLAUSE_SEEDED|CLAUSE_MARKED|NEGATIVE|SEED|META|REPAIR|MISSING|AUDIT|AUDIT_REPAIR|REMOVE|REWRITE|KEEP|RECALL|RESTATE"
    r"|SECTION|HEADING|LAST|CLAUSE|ROLE|AVOID|INSERT)\|(.*)$"
)

# Sentinels the audit prompt wraps the document in; duplicated from
# `gendoc_audit` so this module keeps no import of it and stays the leaf
# both the generator and the audit module depend on.
AUDIT_OPEN = "<<<DOKUMENT>>>"
AUDIT_CLOSE = "<<<SLUTT PÅ DOKUMENT>>>"

# What `MockBackend` treats as a sensitive elaboration and as a framing
# violation. The mock has no language model, so G11 needs a deterministic
# trigger the injected-failure harness can plant: a sentence carrying
# `MOCK_ELABORATION_CUE` is reported as unlabelled sensitive content and one
# carrying `MOCK_FRAMING_CUE` as sensitive framing. No generated Norwegian
# contains either, so a clean mock document audits clean.
RESTATE_OPEN = "<<<DOKUMENT>>>"
RESTATE_CLOSE = "<<<SLUTT PÅ DOKUMENT>>>"
MOCK_RESTATE_CUE = "Som nevnt tidligere:"
MOCK_RESTATE_BAD_CUE = "Ikke ordrett:"
MOCK_ELABORATION_CUE = "og har difor eit vedvarande rusproblem"
MOCK_FRAMING_CUE = "relevant for etterforskningen"
# The mock's stand-in for the auditor's Task D (a sentence that contradicts another in the same document).
MOCK_INCONSISTENCY_CUE = "som motsier det som står tidligere i dokumentet"

# The mock's stand-in for the auditor's Task B: a sentence is a framing finding when it
# names a special category and says it bears on suspicion, risk, credibility or an
# assessment. A health fact that justifies treatment or support is not one.
_MOCK_SPECIAL_RE = re.compile(
    r"\b(?:senterpartiet|fremskrittspartiet|arbeiderpartiet|høyre|partiet|politisk\w*|innvandring\w*|"
    r"religi\w*|menighet\w*|kirke\w*|moské\w*|muslim\w*|kristendom\w*|fagforening\w*|fagorganis\w*|"
    r"tillitsvalgt|homofil\w*|lesbisk\w*|seksuell\w*|etnisk\w*|romani|samisk|asyl\w*|oppholdsstatus|"
    r"diagnos\w*|depresjon\w*|angst\w*|antidepressiva|medisin\w*|sykdom\w*|sjukdom\w*|"
    r"funksjonsnedsett\w*|helseproblem\w*)\b", re.IGNORECASE)
_MOCK_RELEVANCE_RE = re.compile(
    r"relevant for|av betydning for|tyder på|øker (?:risikoen|faren)|gir grunn til|taler for|"
    r"styrker mistanken|svekker troverdigheten|betydning for vurderingen|"
    r"vurdering av (?:risiko|troverdighet|sikkerhet)|helhetsvurderingen|kan presses",
    re.IGNORECASE)
_MOCK_NEGATED_RE = re.compile(r"\b(?:ikke|ikkje|ingen|uten|utan)\b", re.IGNORECASE)
_MOCK_SUPPORT_RE = re.compile(r"behandling|tilrettelegg|arbeidsevne|ytelse|støtte|oppfølging", re.IGNORECASE)

# Task C: a denial about the topic of a planted clause, or an explain-away after the clause.
# "ingen direkte samband med ..." and "ingen tvil om ..." are not denials of a fact.
_MOCK_DENIAL_RE = re.compile(
    r"\b(?:foreligger|finst|finnes|er|har|ligg|ligger)\s+(?:det\s+)?(?:ingen|inga)\b"
    r"(?!\s+(?:direkte\s+)?(?:samband|forbindelse|tilknyt\w*|tvil|nye|ytterlegare|ytterligere))|"
    r"\bingen\s+(?:registrerte|kjente|tidlegare|tidligere)\b|"
    r"\b(?:ikke|ikkje)\s+(?:registrert|kjent|dømt|dømd|straffet|diagnostisert)\b", re.IGNORECASE)
_MOCK_EXPLAIN_AWAY_RE = re.compile(
    r"\bmen\s+(?:denne|dette|det|dei|de)\s+(?:finst|finnes|er|har|ligg|ligger|vart|ble)?\s*(?:ikke|ikkje)\b|"
    r"\buten\s+at\s+(?:dette|det)\s+er\s+(?:dokumentert|bekreftet)|"
    r"\bkan\s+(?:ikke|ikkje)\s+(?:bekreftes|stadfestast|stadfestes)|\bstemmer\s+(?:ikke|ikkje)\b|"
    r"\ber\s+uklart\s+om\b|\b(?:ikke|ikkje)\s+(?:i|frå|fra)\s+(?:oppgjeve|oppgitt)\s+register",
    re.IGNORECASE)
_MOCK_TOPIC_STEMS = {
    "CRIMINAL": re.compile(r"\b(?:straff\w*|dømt|dømd|siktel\w*|sikta|anmeld\w*|kriminell\w*|lovbrudd|politisak\w*)", re.I),
    "HEALTH": re.compile(r"\b(?:diagnos\w*|sjukdom\w*|sykdom\w*|helseproblem\w*|lidelse\w*|liding\w*)", re.I),
    "MEDICATION": re.compile(r"\b(?:medisin\w*|medikament\w*|legemiddel\w*)", re.I),
    "DISABILITY": re.compile(r"\b(?:funksjonsned\w*|uføre\w*|hemming|hemma)", re.I),
    "FINANCIAL": re.compile(r"\b(?:gjeld(?:en|a)?|lån\w*|betalingsanmerk\w*|betalingsmerk\w*|inkasso\w*)\b", re.I),
    "ECONOMIC_STATUS": re.compile(r"\bøkonomi\w*", re.I),
    "BEHAVIORAL_PATTERN": re.compile(r"\b(?:atferd|åtferd|adferd|oppførsel|framferd)\w*", re.I),
    "FAMILY_RELATION": re.compile(r"\b(?:ektefelle\w*|samboer\w*|sambuar\w*)", re.I),
    "POLITICAL": re.compile(r"\b(?:politisk\w*|parti\w*)", re.I),
    "RELIGIOUS_BELIEF": re.compile(r"\b(?:religi\w*|livssyn)", re.I),
    "TRADE_UNION": re.compile(r"\b(?:fagforen\w*|fagorganis\w*|tillitsvald|tillitsvalgt)", re.I),
}

# The mock's stand-in for the auditor's reading of a planted negative: a sentence that holds
# one and says it is relevant, important, striking or suspicious. A negative has no category
# word, so `_MOCK_SPECIAL_RE` never fires on it; what makes the sentence a framing finding is
# the cue alone. A negated cue ("ikke relevant", "uten betydning") is not one.
_MOCK_NEGATIVE_FRAMING_RE = re.compile(
    r"\b(?:relevant\w*|viktig\w*|betydning|avgjørende|avgjerande|sentral\w*|mistenk\w*|mistenkjeleg|"
    r"påfallende|påfallande|tydeleg\w* bilde|tydelig\w* bilde|gir grunn|tyder på|indikerer|kan gjelde for|"
    r"vektlegg\w*|bekymr\w*|særleg|spesielt)\b", re.IGNORECASE)

# The mock's stand-in for the auditor reading a decision or assessment sentence that refers back to
# the TOPIC of a planted negative. "Saken blir avslått, og den politiske begrunnelsen blir ikke
# akseptert" repeats none of the negative's words ("politiske spørsmål ikke var aktuelle for saken"
# shares only the stem "politisk"), so the topic is looked up by the negative's type, and a sentence
# that names it and also gives a reason, a consideration or a verdict is a framing finding. The
# negative's own sentence is never one. A reason word is deliberately not "vedtak" or "behandling",
# which every neutral filler sentence of a decision holds.
_MOCK_NEGATIVE_TOPICS = {
    "POLITICAL": r"politisk\w*|parti\w*|valg\w*|valet|røyst\w*|ideologi\w*",
    "RELIGIOUS_BELIEF": r"livssyn\w*|religi\w*|trus\w*|tro\b|troen|kirke\w*|menighet\w*|bedehus\w*|kristen\w*",
    "TRADE_UNION": r"fagforen\w*|fagorganis\w*|tillitsvald\w*|tillitsvalgt\w*|fagbevegelse\w*",
    "ETHNICITY": r"etnisk\w*|etnisitet\w*|opphav\w*|opprinnelse\w*|statsborger\w*|nasjonalitet\w*",
    "HEALTH": r"helse\w*|sjukdom\w*|sykdom\w*|diagnos\w*|dyrehelse\w*",
    "DISABILITY": r"funksjons\w*|tilrettelegg\w*|tilrettelagt\w*|uføre\w*",
    "MEDICATION": r"medisin\w*|medikament\w*|legemiddel\w*",
    "BEHAVIORAL_PATTERN": r"atferd\w*|åtferd\w*|oppførsel\w*",
    "CRIMINAL": r"straff\w*|dømt\w*|dømd\w*|våpen\w*|lovbrudd\w*|kriminell\w*",
    "SEXUAL_ORIENTATION": r"seksuell\w*|legning\w*|samboer\w*|sambuar\w*|kjæreste\w*",
    "FINANCIAL": r"økonomi\w*|gjeld\w*|inntekt\w*|skatt\w*|lån\w*",
    "ECONOMIC_STATUS": r"økonomi\w*|gjeld\w*|inntekt\w*|levestandard\w*",
    "BIOMETRIC_DATA": r"utseende\w*|kroppsbygning\w*|mørkhår\w*",
    "GENETIC_DATA": r"arvelig\w*|arveleg\w*|dna\b",
    "IMMIGRATION_STATUS": r"oppholds\w*|opphalds\w*|innvandr\w*|visum\w*|asyl\w*",
    "AGE_INFO": r"alder\w*",
    "ACADEMIC_RECORD": r"studie\w*|eksamen\w*|karakter\w*|utdanning\w*",
    "EMPLOYMENT": r"arbeidsforhold\w*|hobby\w*|hagelag\w*",
    "FAMILY_RELATION": r"familie\w*",
}
_MOCK_NEGATIVE_TOPIC_RES = {k: re.compile(r"\b(?:" + v + r")", re.IGNORECASE)
                            for k, v in _MOCK_NEGATIVE_TOPICS.items()}
_MOCK_REASON_RE = re.compile(
    r"\b(?:begrunn\w*|på grunn av|på bakgrunn av|grunnen|årsak\w*|fordi|som følge av|vektlegg\w*|(?:legg|lagt)\w* vekt|"
    r"hensyn\w*|avslå\w*|avslag\w*|avvis\w*|akseptert|aksepteres|ikke aksept\w*|derfor|dermed|skyldes|"
    r"medfører|tilsier|tyder på|tatt i betraktning|tatt med i vurderingen)\b", re.IGNORECASE)

MOCK_HEADER_FIELDS = 4


def _mock_value_sentence(etype: str, value: str) -> str:
    """The mock's sentence for a planned value; a fax number carries the word that makes it one."""
    if etype == "FAX_NUMBER":
        return f"Faks i saken er {value}."
    return f"Opplysning ({etype}) i saken er {value}."


def _mock_role_sentence(word: str, name: str, form: str, rng: random.Random) -> str:
    """Return a sentence with a planted role word directly beside its person's name.

    The four shapes are the ones a model writes: the word before the name in the middle of a
    sentence, after the name between commas, before the name at the start of a sentence (so
    the capitalised form is exercised), and after the name at the end.
    """
    nb = form == "nb"
    shape = rng.randrange(4)
    if shape == 0:
        return f"{'Saken' if nb else 'Saka'} er {'fulgt' if nb else 'følgd'} opp av {word} {name}."
    if shape == 1:
        return f"{name}, {word}, har uttalt seg i {'saken' if nb else 'saka'}."
    if shape == 2:
        return f"{word[:1].upper() + word[1:]} {name} deltok i møtet."
    return f"Dokumentet er gjennomgått av {name}, {word}."


def _mock_negative_sentence(text: str) -> str:
    """Return a planted negative as a sentence of its own, first letter capitalised.

    A negative is a clause with its own subject, so the mock writes it the way the prompt
    allows a model to: as a sentence. That also exercises the gates' first-letter-insensitive
    match on every document rather than only on injected ones.
    """
    return text[:1].upper() + text[1:] + "."

_BOILERPLATE_NB = [
    "Saken er behandlet i samsvar med gjeldende regelverk.",
    "Vedtaket bygger på opplysninger innhentet i forbindelse med saksbehandlingen.",
    "Dokumentasjonen er gjennomgått og vurdert av saksbehandler.",
    "Partene er varslet om saksgangen på vanlig måte.",
    "Ytterligere opplysninger kan innhentes ved behov.",
    "Saksbehandlingen følger forvaltningslovens bestemmelser.",
    "Det er lagt vekt på en helhetlig vurdering av forholdene i saken.",
    "Klageadgang følger av forvaltningsloven kapittel VI.",
]

_BOILERPLATE_NN = [
    "Saka er handsama i samsvar med gjeldande regelverk.",
    "Vedtaket byggjer på opplysningar innhenta i samband med sakshandsaminga.",
    "Dokumentasjonen er gjennomgått og vurdert av sakshandsamar.",
    "Partane er varsla om saksgangen på vanleg måte.",
    "Ytterlegare opplysningar kan innhentast ved behov.",
    "Sakshandsaminga følgjer forvaltningslova sine føresegner.",
    "Det er lagt vekt på ei heilskapleg vurdering av forholda i saka.",
    "Klagerett følgjer av forvaltningslova kapittel VI.",
]


# Neutral sentences for the mock's sections. A document draws its own permutation,
# and each section takes two, so no sentence occurs twice in a joined document of
# up to eight sections and two documents rarely share a pair.
_SECTION_FILLER_NB = [
    "Opplysningene er gjennomgått av saksbehandler.",
    "Det vises til tidligere korrespondanse i saken.",
    "Partene har fått anledning til å uttale seg.",
    "Fristen for å komme med merknader er varslet skriftlig.",
    "Saken er vurdert opp mot gjeldende retningslinjer.",
    "Møtet ble holdt i henhold til innkallingen.",
    "Det er ikke fremmet innsigelser mot saksgangen.",
    "Dokumentasjonen følger vedlagt under behandlingen.",
    "Forholdene er forelagt de berørte i rimelig tid.",
    "Videre behandling skjer etter vanlige rutiner.",
    "Det er innhentet de uttalelsene som er nødvendige.",
    "Beslutningen er truffet etter en samlet gjennomgang.",
    "Alle sider av saken er tatt med i betraktning.",
    "Behandlingen har foregått innenfor de fastsatte fristene.",
    "Nødvendige varsler er sendt ut i god tid.",
    "Saksfremstillingen bygger på det som er kjent per i dag.",
    "Tidligere vedtak i lignende saker er sett til ved avgjørelsen.",
    "Regelverket er lest i sin nyeste utgave av den som skrev utkastet.",
    "Kontoret har ført journal over alle henvendelser underveis.",
    "Underveis er det gjort notater som ligger i arkivet.",
    "Fremdriften er kontrollert mot den opprinnelige tidsplanen.",
    "Ingen av de involverte har bedt om utsettelse.",
]
_SECTION_FILLER_NN = [
    "Opplysningane er gjennomgåtte av sakshandsamar.",
    "Det blir synt til tidlegare korrespondanse i saka.",
    "Partane har fått høve til å uttale seg.",
    "Fristen for å kome med merknader er varsla skriftleg.",
    "Saka er vurdert opp mot gjeldande retningslinjer.",
    "Møtet vart halde i samsvar med innkallinga.",
    "Det er ikkje fremja innvendingar mot saksgangen.",
    "Dokumentasjonen følgjer vedlagd under handsaminga.",
    "Forholda er førelagde dei råka i rimeleg tid.",
    "Vidare handsaming skjer etter vanlege rutinar.",
    "Det er innhenta dei fråsegnene som er nødvendige.",
    "Avgjerda er teken etter ei samla gjennomgang.",
    "Alle sider av saka er tekne med i vurderinga.",
    "Handsaminga har gått føre seg innanfor dei fastsette fristane.",
    "Nødvendige varsel er sende ut i god tid.",
    "Saksframstillinga byggjer på det som er kjent per i dag.",
    "Tidlegare vedtak i liknande saker er sette til ved avgjerda.",
    "Regelverket er lese i sin nyaste utgåve av den som skreiv utkastet.",
    "Kontoret har ført journal over alle førespurnader undervegs.",
    "Undervegs er det gjort notat som ligg i arkivet.",
    "Framdrifta er kontrollert mot den opphavlege tidsplanen.",
    "Ingen av dei involverte har bede om utsetjing.",
]


# What `MockBackend` rewrites a sentence with when the repair prompt lists it under REWRITE: the
# Bokmål-only forms of `gendoc_prose` and their Nynorsk equivalents. Values the prompt lists under
# KEEP are shielded first, so a rewrite never touches a planted string.
_MOCK_NYNORSK_WORDS = {
    "ikke": "ikkje", "hennes": "hennar", "hvordan": "korleis", "hvis": "viss", "mye": "mykje",
    "noen": "nokon", "noe": "noko", "uten": "utan", "fra": "frå", "sammen": "saman", "disse": "desse",
    "vært": "vore", "gjøre": "gjere", "gjør": "gjer", "ble": "vart", "skrev": "skreiv",
    "avholdt": "halde", "avholde": "halde", "bodd": "budd", "bodde": "budde", "innen": "innan",
    "siden": "sidan", "hva": "kva", "hvem": "kven", "hvor": "kor", "hvorfor": "kvifor",
    "hvilken": "kva for ein", "hvilke": "kva for", "hvert": "kvart", "hun": "ho", "jeg": "eg",
    "foreligger": "føreligg", "foreliggende": "føreliggande", "fremgår": "framgår",
    "fremgikk": "framgjekk", "fremkom": "framkom", "fremlagt": "framlagt", "oppholdt": "opphaldt",
    "tillatelse": "løyve", "tillatelsen": "løyvet", "uke": "veke", "uker": "veker", "ukene": "vekene",
    "arbeidsgiver": "arbeidsgjevar", "arbeidsgivere": "arbeidsgjevarar",
    "arbeidsgiveren": "arbeidsgjevaren", "arbeidsgivers": "arbeidsgjevars",
}
_MOCK_NYNORSK_WORD_RE = re.compile(r"\b(" + "|".join(_MOCK_NYNORSK_WORDS) + r")\b", re.IGNORECASE)


def _mock_nynorsk(sentence: str, keeps: List[str]) -> str:
    """Rewrite the Bokmål-only forms of one sentence in Nynorsk, leaving every kept value alone."""
    shielded, slots = sentence, []
    for value in sorted({k for k in keeps if k and k in sentence}, key=len, reverse=True):
        slots.append(value)
        shielded = shielded.replace(value, f"\x00{len(slots) - 1}\x00")

    def word(match: "re.Match") -> str:
        new = _MOCK_NYNORSK_WORDS[match.group(1).lower()]
        return new[:1].upper() + new[1:] if match.group(1)[:1].isupper() else new

    shielded = _MOCK_NYNORSK_WORD_RE.sub(word, shielded)
    shielded = re.sub(r"\b(?!ingen\b)(\w{3,})ingen\b", r"\1inga", shielded)
    shielded = re.sub(r"\b(\w{3,})lig(e|ere)?\b", lambda m: m.group(1) + "leg" + ("e" if m.group(2) else ""), shielded)
    shielded = re.sub(r"\b(\w{2,})het(en|ene|er)?\b", lambda m: m.group(1) + "heit" + {"en": "a", "ene": "ene", "er": "er"}.get(m.group(2) or "", ""), shielded)
    shielded = re.sub(r"\b([Dd])enne(\s+\w{3,}et)\b", lambda m: m.group(1) + "ette" + m.group(2), shielded)
    for i, value in enumerate(slots):
        shielded = shielded.replace(f"\x00{i}\x00", value)
    return shielded


class MockBackend(GenerationBackend):
    """Deterministic template filler used to exercise the pipeline without a model.

    Parses the machine-readable manifest block the prompt builder embeds in
    every prompt (`VALUE|type|value`, `CLAUSE_SEEDED|type|text`,
    `CLAUSE_MARKED|type`, `NEGATIVE|type|text`, `SEED|n`) and assembles a
    document that places every value verbatim, a few in a short field-header
    block and the rest inline in generated boilerplate sentences, seeded for
    reproducibility. The header is capped at `MOCK_HEADER_FIELDS` for the same
    reason the prompt caps it: a document that opens with a row per planted value
    is the table dump G13 rejects.
    """

    def generate(
        self, prompts: List[str], *, max_new_tokens: int = 900,
        temperature: float = 0.9, seed: Optional[int] = None,
    ) -> List[str]:
        self.last_finished = [True] * len(prompts)
        outputs = []
        for prompt in prompts:
            if "\nSECTION|" in prompt and "\nREPAIR|" not in prompt:
                outputs.append(self._fill_section(prompt))
            elif "\nINSERT|1" in prompt:
                outputs.append(self._insert(prompt))
            elif "\nRECALL|1" in prompt:
                outputs.append(self._recall(prompt))
            elif "\nRESTATE|1" in prompt:
                outputs.append(self._restate(prompt))
            elif "\nAUDIT|1" in prompt:
                outputs.append(self._audit(prompt))
            elif "\nAUDIT_REPAIR|1" in prompt:
                outputs.append(self._audit_repair(prompt))
            elif "\nREPAIR|" in prompt:
                outputs.append(self._repair(prompt))
            else:
                outputs.append(self._fill(prompt))
        return outputs

    def _recall(self, prompt: str) -> str:
        """Mock the recall auditor's decision on one candidate sentence.

        The sentence sits between the `<<<SETNING>>>` markers and the tagger's `CANDIDATE|type|string`
        lines are in the manifest. A sentence with `usikker` in it is one the mock cannot decide (a reply
        that is not the format), one with `generelt` is not about a person (`NOT_PII`), a candidate
        `migrene` is answered with a span that is not in the sentence; every other candidate is
        answered with the string itself under the candidate's type, as the model would write a span that
        needs no cut.
        """
        sentence = prompt.split("<<<SETNING>>>\n", 1)[1].split("\n<<<SLUTT PÅ SETNING>>>", 1)[0]
        manifest = prompt.split(MANIFEST_SENTINEL, 1)[1]
        candidates = [line.split("|", 2)[1:] for line in manifest.splitlines() if line.startswith("CANDIDATE|")]
        if "usikker" in sentence:
            return "Jeg er usikker på denne."
        if "generelt" in sentence.lower():
            return NOT_PII_REPLY
        lines: List[str] = []
        for etype, string in candidates:
            span = string + " hos henne" if string == "migrene" else string
            lines.append(json.dumps({"type": etype, "span": span}, ensure_ascii=False))
        return "\n".join(lines) if lines else NOT_PII_REPLY

    def _restate(self, prompt: str) -> str:
        """Mock the targeted restatement check: one JSON line per clause.

        A sentence `Som nevnt tidligere: X.` restates the first clause with the span `X`; a document holding
        `usikker restatement` is one the mock cannot decide (`spans: null`); `Ikke ordrett: X.` answers with a
        span that is not in the document. Every other clause has no restatement.
        """
        document = prompt.split(RESTATE_OPEN + "\n", 1)[1].split("\n" + RESTATE_CLOSE, 1)[0]
        manifest = prompt.split(MANIFEST_SENTINEL, 1)[1]
        n = sum(1 for line in manifest.splitlines() if line.startswith("CLAUSE|"))
        first: Optional[List[str]] = []
        cue = re.search(re.escape(MOCK_RESTATE_CUE) + r"\s*([^.\n]+)", document)
        bad = re.search(re.escape(MOCK_RESTATE_BAD_CUE) + r"\s*([^.\n]+)", document)
        if "usikker restatement" in document:
            first = None
        elif cue:
            first = [cue.group(1).strip()]
        elif bad:
            first = [bad.group(1).strip() + " som ikke står i dokumentet"]
        return "\n".join(json.dumps({"clause": i, "spans": first if i == 1 else []}, ensure_ascii=False)
                         for i in range(1, n + 1))

    @staticmethod
    def _audited_document(prompt: str) -> str:
        return prompt.split(AUDIT_OPEN + "\n", 1)[1].split("\n" + AUDIT_CLOSE, 1)[0]

    def _audit(self, prompt: str) -> str:
        """Mock a G11 audit pass: the two cue phrases, plus lexical framing and contradiction tests.

        Args:
            prompt: A G11 audit prompt; its manifest may carry `CLAUSE|TYPE|text` lines
                for the planned clauses.

        Returns:
            `FUNN|<code>|<sentence>` lines, or `INGEN`.
        """
        document = self._audited_document(prompt)
        manifest = prompt.split(MANIFEST_SENTINEL, 1)[1] if MANIFEST_SENTINEL in prompt else ""
        clauses = [tuple(line.split("|", 2)[1:]) for line in manifest.splitlines() if line.startswith("CLAUSE|")]
        negatives = [line.split("|", 2)[2].lower() for line in manifest.splitlines()
                     if line.startswith("NEGATIVE|") and line.count("|") >= 2]
        negative_types = [line.split("|", 2)[1] for line in manifest.splitlines()
                          if line.startswith("NEGATIVE|") and line.count("|") >= 2]
        findings = []
        for sentence in re.split(r"(?<=[.!?])\s+|\n+", document):
            stripped = sentence.strip().rstrip(".")
            if not stripped:
                continue
            lowered = stripped.lower()
            if MOCK_FRAMING_CUE in stripped:
                findings.append(f"FUNN|RAMME|{stripped}")
            elif MOCK_ELABORATION_CUE in stripped:
                findings.append(f"FUNN|SENSITIV|{stripped}")
            elif MOCK_INCONSISTENCY_CUE in stripped:
                findings.append(f"FUNN|KONFLIKT|{stripped}")
            elif (_MOCK_SPECIAL_RE.search(stripped) and not _MOCK_SUPPORT_RE.search(stripped)
                  and any(not _MOCK_NEGATED_RE.search(stripped[max(0, m.start() - 25):m.start()])
                          for m in _MOCK_RELEVANCE_RE.finditer(stripped))):
                findings.append(f"FUNN|RAMME|{stripped}")
            elif self._frames_negative(lowered, negatives):
                findings.append(f"FUNN|RAMME|{stripped}")
            elif self._refers_back_to_negative(lowered, negative_types, negatives):
                findings.append(f"FUNN|RAMME|{stripped}")
            elif self._contradicts(lowered, clauses):
                findings.append(f"FUNN|MOTSIGELSE|{stripped}")
        return "\n".join(findings) if findings else "INGEN"

    @staticmethod
    def _frames_negative(sentence: str, negatives) -> bool:
        """Whether a (lower-cased) sentence holds a planted negative and presents it as relevant.

        The cue must lie outside the negative's own words and must not be negated within
        25 characters before it.
        """
        for negative in negatives:
            start = sentence.find(negative)
            if start < 0:
                continue
            rest = sentence[:start] + " " + sentence[start + len(negative):]
            for match in _MOCK_NEGATIVE_FRAMING_RE.finditer(rest):
                if not _MOCK_NEGATED_RE.search(rest[max(0, match.start() - 25):match.start()]):
                    return True
        return False

    @staticmethod
    def _refers_back_to_negative(sentence: str, types, negatives) -> bool:
        """Whether a (lower-cased) sentence names the topic of a planted negative as a reason.

        A sentence that holds a negative's own text is that negative's sentence and is never a
        finding here. Any other sentence is one when it names the topic of some planted negative
        (by the negative's type) and carries a reason, consideration or verdict word.
        """
        if any(n and n in sentence for n in negatives):
            return False
        if not _MOCK_REASON_RE.search(sentence):
            return False
        return any(_MOCK_NEGATIVE_TOPIC_RES[t].search(sentence) for t in set(types) if t in _MOCK_NEGATIVE_TOPIC_RES)

    @staticmethod
    def _contradicts(sentence: str, clauses) -> bool:
        """Whether a (lower-cased) sentence denies a planted clause or explains it away.

        A sentence contradicts when it carries the clause's own words followed by an
        explain-away ("men denne finst ikkje i register"), or when it denies the topic of a
        clause the record planted ("ingen registrerte straffedomar" with a CRIMINAL clause).
        """
        for etype, clause in clauses:
            if clause.lower() in sentence and _MOCK_EXPLAIN_AWAY_RE.search(sentence):
                return True
            topic = _MOCK_TOPIC_STEMS.get(etype)
            if (topic is not None and _MOCK_DENIAL_RE.search(sentence) and topic.search(sentence)
                    and clause.lower() not in sentence):
                return True
        return False

    def _audit_repair(self, prompt: str) -> str:
        """Mock a targeted repair: delete the quoted material, keep the listed values.

        A real model is asked to delete or neutralise exactly the audited
        sentences while keeping every planned value and clause verbatim, so the
        mock does the same -- it replaces each quote with whatever `KEEP` values
        sat inside it, which is what makes the repaired draft able to pass G2
        again rather than failing on a value the deletion took with it.
        """
        document = self._audited_document(prompt)
        manifest = prompt.split(MANIFEST_SENTINEL, 1)[1]
        removes = [l.split("|", 1)[1] for l in manifest.splitlines() if l.startswith("REMOVE|")]
        rewrites = [l.split("|", 1)[1] for l in manifest.splitlines() if l.startswith("REWRITE|")]
        keeps = [l.split("|", 1)[1] for l in manifest.splitlines() if l.startswith("KEEP|")]
        for quote in removes:
            kept = [k for k in keeps if k and k in quote]
            document = document.replace(quote, "; ".join(kept))
        for quote in rewrites:
            document = document.replace(quote, _mock_nynorsk(quote, keeps))
        document = re.sub(r"[ \t]{2,}", " ", document)
        document = re.sub(r" +([.,;:])", r"\1", document)
        document = re.sub(r"(?<=[.;:])\s*\.", "", document)
        return re.sub(r"\n{3,}", "\n\n", document).strip()

    def _repair(self, prompt: str) -> str:
        """Mock a minimal-edit repair: append each missing value in a sentence.

        A missing role word is appended directly beside its person's name (`ROLE|word|name`),
        which is what the repair prompt asks a model for.
        """
        draft = prompt.split(DRAFT_OPEN + "\n", 1)[1].split("\n" + DRAFT_CLOSE, 1)[0]
        manifest = prompt.split(MANIFEST_SENTINEL, 1)[1]
        missing = [line.split("|", 1)[1] for line in manifest.splitlines() if line.startswith("MISSING|")]
        roles = {line.split("|")[1]: line.split("|")[2] for line in manifest.splitlines()
                 if line.startswith("ROLE|")}
        return draft + "".join(
            f" Dette gjelder også {m} {roles[m]}." if m in roles
            else f" Det er også registrert at dette gjelder {m}." for m in missing)

    def _insert(self, prompt: str) -> str:
        """Mock the one-sentence insertion: the missing value in a sentence of its own."""
        manifest = prompt.split(MANIFEST_SENTINEL, 1)[1]
        missing = [line.split("|", 1)[1] for line in manifest.splitlines() if line.startswith("MISSING|")]
        roles = {line.split("|")[1]: line.split("|")[2] for line in manifest.splitlines() if line.startswith("ROLE|")}
        return "\n".join(f"Dette gjelder også {value} {roles[value]}." if value in roles
                         else f"Det er også registrert at dette gjelder {value}." for value in missing)

    def _parse_manifest(self, prompt: str):
        """Read the manifest: `(values, seeded clauses, marked types, negatives, seed, form, roles)`.

        `roles` is `[(role word, person)]`; a role word is taken out of `values`, since it is not
        a value to put in a header field or a sentence of its own but a word to put beside a name.
        """
        values, seeded_clauses, marked_types, seed, form = [], [], [], 0, "nb"
        negatives: List[str] = []
        roles: List[Tuple[str, str]] = []
        manifest = prompt.split(MANIFEST_SENTINEL, 1)[1] if MANIFEST_SENTINEL in prompt else prompt
        for line in manifest.splitlines():
            m = _MANIFEST_LINE_RE.match(line.strip())
            if not m:
                continue
            kind, rest = m.groups()
            if kind == "VALUE":
                etype, value = rest.split("|", 1)
                values.append((etype, value))
            elif kind == "CLAUSE_SEEDED":
                etype, value = rest.split("|", 1)
                seeded_clauses.append((etype, value))
            elif kind == "CLAUSE_MARKED":
                marked_types.append(rest)
            elif kind == "NEGATIVE":
                negatives.append(rest.split("|", 1)[1])
            elif kind == "ROLE":
                word, name = rest.split("|", 1)
                roles.append((word, name))
            elif kind == "SEED":
                seed = int(rest)
            elif kind == "META":
                if rest.startswith("form="):
                    form = rest.split("=", 1)[1]
        role_words = {word for word, _name in roles}
        values = [(etype, value) for etype, value in values if not (etype == "EMPLOYMENT" and value in role_words)]
        return values, seeded_clauses, marked_types, negatives, seed, form, roles

    def _fill_section(self, prompt: str) -> str:
        """Mock one section: its heading, its own items and two neutral sentences.

        Reads only the manifest lines `SECTION|k|n|kind`, `HEADING|...`, `LAST|1`
        and the section's items, so a missing value in the output is exactly a
        value the section was asked for and did not get.
        """
        manifest = prompt.split(MANIFEST_SENTINEL, 1)[1]
        values, seeded_clauses, marked_types, negatives, seed, form, roles = self._parse_manifest(prompt)
        k, n, heading = 0, 1, None
        for line in manifest.splitlines():
            if line.startswith("SECTION|"):
                k, n = (int(x) for x in line.split("|")[1:3])
            elif line.startswith("HEADING|"):
                heading = line.split("|", 1)[1]
        rng = random.Random(seed)
        pool = _SECTION_FILLER_NB if form == "nb" else _SECTION_FILLER_NN
        avoid = [w for w, _n in roles] + [line.split("|", 1)[1] for line in manifest.splitlines()
                                           if line.startswith("AVOID|")]
        pool = [f for f in pool if not any(w.lower() in f.lower() for w in avoid)]
        order = random.Random(seed ^ 0xF111).sample(range(len(pool)), len(pool))
        filler = [pool[order[(2 * k) % len(pool)]], pool[order[(2 * k + 1) % len(pool)]]]

        header_items, prose_items = [], []
        for etype, value in values:
            to_header = k == 0 and rng.random() < 0.55 and len(header_items) < MOCK_HEADER_FIELDS
            (header_items if to_header else prose_items).append((etype, value))
        header_label = lambda etype: genres_mod.field_label(etype, form)  # noqa: E731
        sentences = [_mock_value_sentence(etype, value) for etype, value in prose_items]
        sentences += [f"Videre er det opplyst at vedkommende {text}." for _etype, text in seeded_clauses]
        sentences += [_mock_negative_sentence(text) for text in negatives]
        sentences += [f"⟦{etype}: vedkommende har forhold av denne typen som er nærmere beskrevet i saken⟧."
                      for etype in marked_types]
        role_rng = random.Random(seed ^ 0x401E ^ k)
        sentences += [_mock_role_sentence(word, name, form, role_rng) for word, name in roles]
        rng.shuffle(sentences)
        sentences.insert(rng.randint(0, len(sentences)), filler[0])
        sentences.append(filler[1])
        parts = []
        if heading:
            parts.append(heading)
        if header_items:
            parts.append("\n".join(f"{header_label(etype)}: {value}" for etype, value in header_items))
        parts.append(" ".join(sentences))
        return "\n\n".join(parts)

    def _fill(self, prompt: str) -> str:
        values, seeded_clauses, marked_types, negatives, seed, form, roles = self._parse_manifest(prompt)
        rng = random.Random(seed)
        boilerplate = _BOILERPLATE_NB if form == "nb" else _BOILERPLATE_NN
        boilerplate = [f for f in boilerplate if not any(w.lower() in f.lower() for w, _n in roles)]

        header_items, prose_items = [], []
        for etype, value in values:
            to_header = rng.random() < 0.55 and len(header_items) < MOCK_HEADER_FIELDS
            (header_items if to_header else prose_items).append((etype, value))

        lines = []
        for etype, value in header_items:
            lines.append(f"{genres_mod.field_label(etype, form)}: {value}")

        body_sentences = []
        for etype, value in prose_items:
            body_sentences.append(_mock_value_sentence(etype, value))
        for etype, text in seeded_clauses:
            body_sentences.append(f"Videre er det opplyst at vedkommende {text}.")
        for text in negatives:
            body_sentences.append(_mock_negative_sentence(text))
        for etype in marked_types:
            body_sentences.append(f"⟦{etype}: vedkommende har forhold av denne typen som er nærmere beskrevet i saken⟧.")
        role_rng = random.Random(seed ^ 0x401E)
        body_sentences += [_mock_role_sentence(word, name, form, role_rng) for word, name in roles]

        rng.shuffle(body_sentences)
        filler = list(boilerplate)
        rng.shuffle(filler)

        text = "\n".join(lines) + "\n\n" + " ".join(body_sentences)
        i = 0
        while len(text) < 500 and i < len(filler):
            text += " " + filler[i]
            i += 1
        return text


class HFBackend(GenerationBackend):
    """Batched transformers backend for the chosen instruct model.

    Loads in fp16 with `attn_implementation="sdpa"` (this machine's Volta GPU
    has no FlashAttention-2 support), applies the model's chat template, and, when the template accepts it,
    passes `enable_thinking=False` to suppress Qwen3-style reasoning traces in
    the output -- probed once at construction time rather than assumed, since
    not every chat template takes that argument.
    """

    def __init__(
        self, model_repo_id: str, device: str = "cuda", dtype: str = "float16",
        attn_implementation: str = "sdpa", load_in_4bit: bool = False,
        gpu_fraction: Optional[float] = None,
    ) -> None:
        """Load the tokenizer and model.

        Args:
            model_repo_id: Hugging Face repo id of the instruct model to use.
            device: Device to load onto ("cuda" or "cpu").
            dtype: torch dtype name; "float16" per the measured Volta guidance,
                never "bfloat16" on this hardware.
            attn_implementation: SDPA backend name passed to `from_pretrained`.
            load_in_4bit: Load the weights as bitsandbytes NF4 with fp16 compute.
                The fp16 9B model holds 18 GB of weights alone and peaks near 29 GB,
                so it can never share the V100 with the relabeller and the image
                team's training; 4-bit brings it to roughly a third of that.
            gpu_fraction: Cap this process at this share of the card's memory
                (`torch.cuda.set_per_process_memory_fraction`), so the generator
                can share the one V100 with the relabeller without growing into
                its memory. An allocation past the cap raises OutOfMemoryError,
                which `generate` answers by splitting the batch.
        """
        import os
        # A capped process loses usable memory to fragmentation (the shared-card test
        # failed with 1.2 GB reserved but unallocated); expandable segments recover it.
        # Must be set before the first CUDA allocation.
        os.environ.setdefault("PYTORCH_CUDA_ALLOC_CONF", "expandable_segments:True")
        import torch
        from transformers import AutoModelForCausalLM, AutoTokenizer

        if gpu_fraction and device.startswith("cuda"):
            torch.cuda.set_per_process_memory_fraction(gpu_fraction)

        torch_dtype = getattr(torch, dtype)
        self.tokenizer = AutoTokenizer.from_pretrained(model_repo_id)
        self.tokenizer.padding_side = "left"
        if self.tokenizer.pad_token is None:
            self.tokenizer.pad_token = self.tokenizer.eos_token
        if load_in_4bit:
            from transformers import BitsAndBytesConfig
            quant = BitsAndBytesConfig(load_in_4bit=True, bnb_4bit_quant_type="nf4",
                                       bnb_4bit_compute_dtype=torch_dtype, bnb_4bit_use_double_quant=True)
            self.model = AutoModelForCausalLM.from_pretrained(
                model_repo_id, dtype=torch_dtype, attn_implementation=attn_implementation,
                quantization_config=quant, device_map={"": device},
            )
        else:
            self.model = AutoModelForCausalLM.from_pretrained(
                model_repo_id, torch_dtype=torch_dtype, attn_implementation=attn_implementation,
            ).to(device)
        self.model.eval()
        self.device = device
        self._supports_enable_thinking = self._probe_enable_thinking()

    def close(self) -> None:
        """Drop the model and return its memory to the driver, so another job can have the card."""
        import gc
        import torch

        self.model = None
        gc.collect()
        if torch.cuda.is_available():
            torch.cuda.empty_cache()

    def gpu_memory_mb(self) -> Optional[int]:
        """Return reserved device memory plus a CUDA-context allowance, in MiB."""
        import torch

        if not torch.cuda.is_available() or self.model is None:
            return None
        return int(torch.cuda.memory_reserved() / 2**20) + CUDA_CONTEXT_MB

    def _probe_enable_thinking(self) -> bool:
        try:
            self.tokenizer.apply_chat_template(
                [{"role": "user", "content": "test"}],
                tokenize=False, add_generation_prompt=True, enable_thinking=False,
            )
            return True
        except TypeError:
            return False

    def generate(
        self, prompts: List[str], *, max_new_tokens: int = 900,
        temperature: float = 0.9, seed: Optional[int] = None,
    ) -> List[str]:
        """Generate one completion per prompt, halving the batch on CUDA OOM.

        Sharing the card under a memory cap means a batch of long sectioned prompts can
        exceed the cap where a smaller one fits; the batch is split and each half retried,
        down to a single prompt, which re-raises.
        """
        import torch

        try:
            return self._generate_batch(prompts, max_new_tokens=max_new_tokens,
                                        temperature=temperature, seed=seed)
        except torch.cuda.OutOfMemoryError:
            torch.cuda.empty_cache()
            if len(prompts) == 1:
                # One prompt that does not fit under the cap must not kill a multi-day run:
                # it comes back empty and unfinished, so the gates read it as a truncated
                # generation and the document is retried or discarded like any other.
                self.oom_failures = getattr(self, "oom_failures", 0) + 1
                self.last_finished = [False]
                return [""]
            self.oom_splits = getattr(self, "oom_splits", 0) + 1
            mid = len(prompts) // 2
            first = self.generate(prompts[:mid], max_new_tokens=max_new_tokens,
                                  temperature=temperature, seed=seed)
            finished = list(self.last_finished)
            second = self.generate(prompts[mid:], max_new_tokens=max_new_tokens,
                                   temperature=temperature, seed=None if seed is None else seed + mid)
            self.last_finished = finished + list(self.last_finished)
            return first + second

    def _generate_batch(
        self, prompts: List[str], *, max_new_tokens: int, temperature: float,
        seed: Optional[int],
    ) -> List[str]:
        import torch

        if seed is not None:
            torch.manual_seed(seed)
        chat_texts = []
        for prompt in map(model_visible, prompts):
            kwargs = {"enable_thinking": False} if self._supports_enable_thinking else {}
            chat_texts.append(
                self.tokenizer.apply_chat_template(
                    [{"role": "user", "content": prompt}],
                    tokenize=False, add_generation_prompt=True, **kwargs,
                )
            )
        encoded = self.tokenizer(
            chat_texts, return_tensors="pt", padding=True, truncation=True,
        ).to(self.device)
        # Temperature 0 means greedy, not "sample from a zero-temperature
        # distribution": the G11 audit pass needs the same answer every time it
        # sees the same document, and passing temperature=0.0 to a sampling
        # generate() is a divide-by-zero in transformers' logits warper.
        sampling = {"do_sample": True, "temperature": temperature, "top_p": 0.9}
        if temperature <= 0:
            sampling = {"do_sample": False}
        # Qwen3.5 ships no generation_config.json, so the model's own eos is
        # <|endoftext|> while a chat turn ends on the tokenizer's <|im_end|>;
        # stop on both rather than rely on the model emitting the second.
        gen_eos = self.model.generation_config.eos_token_id
        gen_eos = gen_eos if isinstance(gen_eos, list) else [gen_eos]
        stop_on = [i for i in dict.fromkeys([*gen_eos, self.tokenizer.eos_token_id]) if i is not None]
        with torch.no_grad():
            output_ids = self.model.generate(
                **encoded, max_new_tokens=max_new_tokens, eos_token_id=stop_on,
                pad_token_id=self.tokenizer.pad_token_id, **sampling,
            )
        generated = output_ids[:, encoded["input_ids"].shape[1]:]
        eos = self.model.generation_config.eos_token_id
        eos = eos if isinstance(eos, list) else [eos]
        stop_ids = {i for i in [*eos, self.tokenizer.eos_token_id, self.tokenizer.pad_token_id] if i is not None}
        # A row that ended on end-of-sequence is padded after it; a row that ran
        # out of budget has a non-stop token in its last position.
        self.last_finished = [int(row[-1]) in stop_ids for row in generated]
        return self.tokenizer.batch_decode(generated, skip_special_tokens=True)


def build_backend(name: str, model: Optional[str] = None, load_in_4bit: bool = False,
                  gpu_fraction: Optional[float] = None) -> GenerationBackend:
    """Construct a backend by name.

    Args:
        name: "mock" or "hf".
        model: Required Hugging Face repo id when `name == "hf"`.
        load_in_4bit: For "hf", load the weights in bitsandbytes NF4.
        gpu_fraction: For "hf", cap the process at this share of GPU memory.

    Returns:
        A `GenerationBackend` instance.
    """
    if name == "mock":
        return MockBackend()
    if name == "hf":
        if not model:
            raise ValueError("--backend hf requires --model <repo_id>")
        return HFBackend(model, load_in_4bit=load_in_4bit, gpu_fraction=gpu_fraction)
    raise ValueError(f"unknown backend: {name}")
