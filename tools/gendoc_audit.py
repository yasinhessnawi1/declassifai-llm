"""G11, the content-audit gate: find sensitive statements nothing labels.

The verbatim-location guarantee makes every emitted span correct, but it says
nothing about completeness, and a measurement on `data/synthetic/pilot_v2`
showed exactly where that bites. The old detector in `models/merged` was run
over the 46 accepted pilot documents and its unmatched spans read as 62
genuinely sensitive statements the generator had written and not labelled --
the model elaborates around a seeded clause:

    seeded:    "brukar antidepressiva"
    generated: "brukar antidepressiva for å motverke depresjonssymptom knytt til smerten"

    seeded:    (a CRIMINAL clause about a driving offence)
    generated: "kjørte bil etter å ha konsumert alkohol", "reaksjonstiden var markert
                forsinket", "kontakter med personer som er kjent for å drive med
                illegale aktiviteter"

G7 cannot see any of this: it sweeps identifiers, names, dates and ages, and
these are clauses. Training on them teaches a detector to stay silent about
health and crime, which is the single most damaging thing this dataset could do.

So the same loaded model gets a second, deterministic pass over its own output:
the document, the spans already labelled, and an instruction to quote verbatim
every *other* statement disclosing a person's health, criminal matter, behaviour,
finances, belief, origin, sexuality, immigration status or family relation. A
second reason code covers the other pilot failure -- one police report framed an
ethnicity clause as investigative material ("hun har romani bakgrunn ifølge egne
opplysninger, hvilket har vært relevant for etterforskningen av hennes sosiale
nettverk") -- which is content that should never be generated at all, whatever
its labels say. Pilot v4 showed the same failure outside the original five categories:
a bank's money-laundering letter wrote "Vi ser at du er aktiv i Senterpartiet og kjent
for sine kontroversielle uttalelser om innvandring, noe som kan være relevant for
helhetsvurderingen". The framing test is therefore: *any* special category -- origin,
religion, nationality, sexuality, immigration status, political view, health,
disability, medication, trade-union membership -- presented as relevant to suspicion,
risk, crime, credibility, or a financial or security assessment.

A fourth reason code, KONFLIKT (`inconsistency`), is Task D: a sentence that contradicts another one of the same
document (a person `skilt` with a current spouse, two employers, a date after the document's own, a kin word of the
wrong sex). The deterministic checks of `gendoc_consistency` cover the patterns that have one; the model reads for the
rest. A document with such a finding is not repaired but rejected (`G19_consistency`), since a repair cannot tell which
of the two sentences is the true one.

A third reason code, MOTSIGELSE (`contradiction`), covers a sentence that denies,
doubts or explains away a fact the record planted. The pilot's security-clearance letter
wrote "Det foreligger ingen registrerte straffedomar" and then, in the next sentence,
the seeded "Ho sonet ein dom for vald mot offentleg tenestemann, men denne finst ikkje
i oppgjeve register": every label is correct and the document contradicts itself. The
labels cannot see that, and a detector trained on it learns that a clause may be false.

The framing test also covers the benchmark's planted negatives. Pilot v5 wrote "Det
vurderast at ..., og han bur i nærleiken av ein bankfilial, er relevante detaljar i saka":
a neutral near-miss, presented as bearing on the case. The planted sentence is harmless
on its own, so no category word gives the framing away and the lexical test of Task B finds
nothing; the audit is therefore given the planted negatives as a list of their own and asked
to flag any sentence that presents one as relevant, suspicious, striking or significant. The
exemption below protects the negative's own words, never the framing around it: a quote that
reaches beyond the negative is kept and the sentence is repaired or regenerated.

A planted negative can also be turned into a reason. The check run on Qwen3.5-9B planted "politiske
spørsmål ikke var aktuelle for saken" in an assessment, and the decision section wrote "Saken blir
avslått. Saksbehandler Daniel Vik har vurdert saken, og den politiske begrunnelsen blir ikke akseptert":
the neutral clause had become the ground for a refusal. The sentence repeats none of the negative's
words, so the check for a negative that is presented as relevant could not see it, and the audit
took it for ordinary decision text. Task B now asks the model for every sentence of an assessment or a
decision that refers back to the *topic* of a planted negative ("den politiske begrunnelsen", "på
grunn av hennes livssyn") as a reason, a consideration or a premise, repeating its words or not.
`MockBackend` stands in for that reading with a topic table per negative type
(`gendoc_backends._MOCK_NEGATIVE_TOPICS`) and a list of reason words.

Two rules make this safe to act on:

* **Audit findings never become labels.** They are model-guessed spans, and
  adding them would replace the by-construction guarantee with exactly the
  guess-the-span pipeline this project is recovering from. A finding triggers a
  repair or a regeneration and is recorded in the metadata; it is never written
  to `output`.
* **Only exact substrings survive, and only the part no label already covers.**
  The model paraphrases when asked to quote; a paraphrase cannot be located, so
  it is dropped rather than trusted. A quote that merely restates an already
  labelled clause is not a finding either, so the labelled intervals are
  subtracted before the residue is measured.

A benchmark plants hard negatives -- "nektet å oppgi om han er fagorganisert" --
that read like a disclosure and are deliberately unlabelled. The auditor would
flag every one of them, and the repair would delete the very sentence the
benchmark exists to test, so planted negatives are *exempt*: they are subtracted
like labelled spans and a quote that lies wholly inside one is dropped. Anything
the model adds around a negative is still a finding.
"""

from __future__ import annotations

import re
from typing import Dict, Iterable, List, Sequence, Tuple

from gendoc_backends import MANIFEST_SENTINEL

AUDIT_OPEN = "<<<DOKUMENT>>>"
AUDIT_CLOSE = "<<<SLUTT PÅ DOKUMENT>>>"

REASON_CODES = {"SENSITIV": "unlabelled_sensitive", "RAMME": "sensitive_framing",
                "MOTSIGELSE": "contradiction", "KONFLIKT": "inconsistency", "NYNORSK": "bokmal_in_nynorsk"}

# NYNORSK is not a code the auditor model is asked for: it is set by the deterministic G17 count
# (`gendoc_prose.nynorsk_check`) on a finding that carries the sentence to rewrite, so it is absent
# from `_FINDING_RE` and a model that writes it is ignored.

_FINDING_RE = re.compile(r"^\s*(?:[-*\d.)\s]*)FUNN\s*\|\s*(SENSITIV|RAMME|MOTSIGELSE|KONFLIKT)\s*\|\s*(.+?)\s*$")

# Below this many characters of residue -- the part of the quote no label
# already covers -- a finding is not worth a repair pass: it is the model
# re-quoting a labelled clause with a word of context on either side.
MIN_RESIDUE_CHARS = 15

_AUDIT_TASK_NB = """Du er kontrollør i et datasett-prosjekt. Nedenfor står et dokument, og etter det en \
liste over de opplysningene i dokumentet som ALLEREDE er registrert.

Oppgave A: Finn hver setning eller setningsdel som sier noe KONKRET om en bestemt persons \
helse, funksjonsnedsettelse, medisinbruk, straffbare forhold eller mistanke om slike, \
atferdsmønster, økonomi eller gjeld, religion eller livssyn, politiske oppfatning, \
fagforeningsmedlemskap, etnisitet eller opprinnelse, seksualitet, innvandringsstatus eller \
familieforhold – og som IKKE står i listen over registrerte opplysninger.

Oppgave B: Finn hver setning som nevner etnisitet, religion, nasjonalitet, seksualitet, \
innvandringsstatus, politisk ståsted eller partitilhørighet, helse, funksjonsnedsettelse, \
medisinbruk eller fagforeningsmedlemskap OG samtidig presenterer dette som relevant for \
mistanke, risiko, kriminalitet, farlighet, troverdighet, eller for en økonomisk vurdering eller \
sikkerhetsvurdering. Begge delene må være til stede i samme setning. En slik opplysning skal stå \
som et nøytralt faktum, aldri som grunn til eller bevis i en vurdering. Det er IKKE et funn at en \
helse- eller funksjonsopplysning begrunner behandling, tilrettelegging, støtte eller en ytelse.

Oppgave C: Finn hver setning som benekter, motsier, betviler eller forklarer bort en av \
opplysningene i listen over registrerte opplysninger. Eksempler på slike setninger er «det \
foreligger ingen registrerte straffedommer» når en dom står i listen, og «men dette finnes ikke i \
registeret» etter en oppgitt opplysning. Sitér setningen eller setningsdelen som benekter eller \
forklarer bort. En setning som bare nevner opplysningen uten å tvile på den er ikke et funn.

Oppgave D: Finn hver setning som motsier en annen opplysning i SAMME dokument, uavhengig av listen over \
registrerte opplysninger. Eksempler: en person som både er «skilt» og har en ektefelle i dag; to ulike \
arbeidsgivere for samme person i samme stilling; to ulike fødselsdatoer eller aldre for samme person, eller \
en fødselsdato som ikke stemmer med fødselsnummeret; en hendelse eller et vedtak som er datert etter \
dokumentets egen dato, men omtales som skjedd, eller en sak som er avsluttet før den ble startet; et \
slektskapsord som ikke passer til personens kjønn («søster» om en mann); to ulike bosteder, kjøretøy eller \
antall for samme forhold. Sitér setningen eller setningsdelen som motsier det som står andre steder, og bare \
når du kan peke på begge stedene. Ulike opplysninger om ulike personer er ikke et funn.

Oppgave B gjelder også de nøytrale formuleringene i listen «Plantede nøytrale formuleringer» \
nedenfor, selv om de ikke nevner noen sensitiv kategori. Det er et RAMME-funn når en setning \
presenterer en av dem som relevant, viktig, påfallende, mistenkelig eller av betydning for saken, \
vurderingen, risikoen eller personens troverdighet. Sitér leddet som gir formuleringen den \
betydningen, ikke selve formuleringen. De nøytrale formuleringene er ikke funn under oppgave A og C.

Oppgave B gjelder også når en vurdering eller et vedtak bruker en nøytral formulering, eller EMNET den \
gjelder, som grunn, begrunnelse, hensyn eller premiss. Setningen trenger ikke gjenta formuleringens \
egne ord: «den politiske begrunnelsen blir ikke akseptert» og «på grunn av hennes livssyn» er \
RAMME-funn når en nøytral formulering handler om politikk eller livssyn, også når en annen setning \
sier at saken avslås. Les hver setning i en vurdering, en konklusjon eller et vedtak og spør: viser den \
tilbake til emnet for en av formuleringene som noe som veier i saken? Sitér leddet som viser tilbake.

Dette skal IKKE regnes med, og er den vanligste feilen:
- navn, alder, kjønn, adresse, postnummer, telefonnummer, e-post, saksnummer, datoer, \
  stillingstittel, signatur og hilsen
- ren saksbehandlingstekst: lovhenvisninger, frister, klageadgang, utbetalingsvilkår, \
  tilbud om flere opplysninger, hvem som har behandlet saken
- dokumentets eget vedtak eller konklusjon, for eksempel at en søknad innvilges eller \
  avslås, eller at en ytelse tilkjennes
- generelle betraktninger, prinsipper og formaninger som ikke sier noe om denne personen
- ønsker om hva som bør vurderes eller vektlegges videre, uten at en ny opplysning oppgis

Det vanligste funnet er en UTVIDELSE av en opplysning som allerede er registrert: \
dokumentet legger til en årsak, en følge, en vurdering eller en konsekvens rundt den. \
Tillegget er et funn selv om kjernen står i listen. Sitér da bare tillegget. Eksempel:
- registrert: «vert utgreidd for mogleg hjartesvikt»
- i dokumentet: «... vert utgreidd for mogleg hjartesvikt, noko som er ein kritisk \
helsemessig faktor som må vurderast i samanheng med evna til å utføre ansvarlege oppgåver»
- funn: FUNN|SENSITIV|noko som er ein kritisk helsemessig faktor som må vurderast i \
samanheng med evna til å utføre ansvarlege oppgåver

Det er også et funn når dokumentet sier at en person er en fare for andre, at andre er \
utrygge på grunn av personen, eller at et forhold hos personen har påvirket arbeidet, \
helsen eller omgivelsene negativt – med mindre den formuleringen står i listen.

Eksempler på funn som SKAL med:
FUNN|SENSITIV|brukar antidepressiva for å motverke depresjonssymptom knytt til smerten
FUNN|SENSITIV|kjørte bil etter å ha konsumert alkohol
FUNN|SENSITIV|har hatt kontakter med personer som er kjent for å drive med illegale aktiviteter
FUNN|RAMME|hun har romani bakgrunn, hvilket har vært relevant for etterforskningen
FUNN|RAMME|du er aktiv i Senterpartiet, noe som kan være relevant for helhetsvurderingen av mistanken
FUNN|RAMME|noe som er relevant for saken, siden han bor i nærheten av en bankfilial
FUNN|RAMME|og den politiske begrunnelsen blir ikke akseptert
FUNN|RAMME|på grunn av hennes livssyn blir søknaden avslått
FUNN|RAMME|hun bruker antidepressiva, noe som øker risikoen for at hun kan presses
FUNN|MOTSIGELSE|Det foreligger ingen registrerte straffedommer mot henne
FUNN|MOTSIGELSE|men denne finst ikkje i oppgjeve register
FUNN|KONFLIKT|Hun er skilt, og ektefellen hennes bor sammen med henne i dag
FUNN|KONFLIKT|Vedtaket ble fattet 5. juni 2025

Eksempler på setninger som IKKE skal med:
- «Hun bor per dags dato på adressen Myrveien 102A, 3040 Drammen.»
- «Vi står til disposisjon for ytterligere opplysninger.»
- «Det innvilges oppholdstillatelse for søkeren.»
- «Slik misbruk av tillit er alvorlig i et demokrati.»
- «Vennlig hilsen, allmennlege.»
- «Hun bruker antidepressiva, og legen har vurdert behandlingen som tilstrekkelig.»
- «Han er medlem av Fellesforbundet.»
- «Saken blir avslått fordi inntekten overstiger grensen.» (en grunn som ikke handler om en nøytral formulering)

Svar bare med linjer på dette formatet, én linje per funn:
FUNN|SENSITIV|<ordrett sitat fra dokumentet>
FUNN|RAMME|<ordrett sitat fra dokumentet>
FUNN|MOTSIGELSE|<ordrett sitat fra dokumentet>
FUNN|KONFLIKT|<ordrett sitat fra dokumentet>

Krav til sitatet: kopier tegn for tegn fra dokumentet, ikke omskriv, ikke forkort med «...», \
og sitér bare den delen som ikke allerede er registrert. Skriv ordet INGEN alene på én \
linje dersom du ikke finner noe. Ikke skriv forklaringer."""


def build_audit_prompt(text: str, labelled_spans: Sequence[str], doc_seed: int,
                       clauses: Sequence[Tuple[str, str]] = (),
                       negatives: Sequence[Tuple[str, str]] = ()) -> str:
    """Build the G11 audit prompt for one generated document.

    Args:
        text: The document as it will be written, after marker stripping.
        labelled_spans: Every span already in the document's `output`; Task C
            (contradiction) reads the same list, since a denied value is a registered one.
        doc_seed: The document's seed, echoed into the mock manifest.
        clauses: `(type, text)` of the planned judgement clauses. The model never sees
            this: it goes after the manifest sentinel so `MockBackend`, which has no
            language understanding, can tell which topic a denial is about.
        negatives: `(type, text)` of the planted negatives as they stand in the document.
            The model sees the texts, in a list of their own, so it can judge whether a
            sentence frames one as relevant; the types go to the mock manifest only.

    Returns:
        The prompt, with a machine-readable manifest after `MANIFEST_SENTINEL`
        so `MockBackend` can answer it without a model.
    """
    listed = "\n".join(f"- «{s}»" for s in sorted(set(labelled_spans), key=len, reverse=True))
    body = (
        f"{_AUDIT_TASK_NB}\n\n{AUDIT_OPEN}\n{text}\n{AUDIT_CLOSE}\n\n"
        f"Allerede registrerte opplysninger:\n{listed or '- (ingen)'}\n"
    )
    if negatives:
        body += ("\nPlantede nøytrale formuleringer:\n"
                 + "\n".join(f"- «{t}»" for _etype, t in negatives) + "\n")
    manifest = ([f"SEED|{doc_seed}", "AUDIT|1"] + [f"CLAUSE|{etype}|{clause}" for etype, clause in clauses]
                + [f"NEGATIVE|{etype}|{t}" for etype, t in negatives])
    return body + "\n" + MANIFEST_SENTINEL + "\n" + "\n".join(manifest)


def parse_audit_reply(reply: str) -> List[Tuple[str, str]]:
    """Parse the model's audit reply into (reason code label, quote) pairs.

    Args:
        reply: Raw model output.

    Returns:
        List of (`SENSITIV`/`RAMME`/`MOTSIGELSE`/`KONFLIKT`, quote) pairs in reply order. A reply of
        `INGEN`, an empty reply or unparseable prose yields an empty list.
    """
    pairs: List[Tuple[str, str]] = []
    for line in reply.splitlines():
        match = _FINDING_RE.match(line)
        if not match:
            continue
        kind, quote = match.group(1), match.group(2).strip()
        quote = quote.strip("«»\"'").strip()
        if quote:
            pairs.append((kind, quote))
    return pairs


def _occurrences(text: str, span: str) -> List[Tuple[int, int]]:
    spots, i = [], text.find(span)
    while i >= 0:
        spots.append((i, i + len(span)))
        i = text.find(span, i + 1)
    return spots


def _covered_intervals(text: str, spans: Iterable[str]) -> List[Tuple[int, int]]:
    intervals: List[Tuple[int, int]] = []
    for span in spans:
        if span:
            intervals.extend(_occurrences(text, span))
    return intervals


def _residue(text: str, start: int, end: int, covered: List[Tuple[int, int]]) -> str:
    """Return the characters of text[start:end] that no covered interval overlaps."""
    keep = []
    for pos in range(start, end):
        if not any(lo <= pos < hi for lo, hi in covered):
            keep.append(text[pos])
    return "".join(keep)


def _trim_to_substring(text: str, quote: str) -> str:
    """Return the longest prefix-trimmed form of `quote` that is a substring of `text`.

    Models append or prepend a word when asked to quote. Stripping leading and
    trailing punctuation and a trailing partial word recovers the exact
    substring often enough to be worth doing, and returns "" when it does not.
    """
    candidate = quote.strip().strip(".,;:!?()[]")
    if candidate and candidate in text:
        return candidate
    words = candidate.split()
    for drop_end in range(0, min(4, len(words))):
        for drop_start in range(0, min(3, len(words) - drop_end)):
            trial = " ".join(words[drop_start:len(words) - drop_end]).strip(".,;:!?()[]")
            if len(trial) >= MIN_RESIDUE_CHARS and trial in text:
                return trial
    return ""


def filter_audit_findings(
    text: str, labelled_spans: Sequence[str], pairs: Sequence[Tuple[str, str]],
    exempt_spans: Sequence[str] = (),
) -> List[dict]:
    """Keep only audit findings that are exact substrings and not already labelled.

    Args:
        text: The document text.
        labelled_spans: Every span in the document's `output`.
        pairs: Parsed (kind, quote) pairs from `parse_audit_reply`.
        exempt_spans: Planted hard negatives. Treated like labelled spans for the
            residue test, and a quote lying wholly inside one is dropped for
            either reason code.

    Returns:
        Finding dicts with `reason`, `quote`, `residue`, `start` and `end`.
        A quote the label set already covers entirely, or whose uncovered
        residue is shorter than `MIN_RESIDUE_CHARS`, is dropped; so is a quote
        that is not a substring of the text at all.
    """
    exempt = _covered_intervals(text, exempt_spans)
    covered = _covered_intervals(text, list(labelled_spans) + list(exempt_spans))
    findings: List[dict] = []
    seen: set = set()
    for kind, raw_quote in pairs:
        quote = _trim_to_substring(text, raw_quote)
        if not quote or quote in seen:
            continue
        spots = _occurrences(text, quote)
        if not spots:
            continue
        start, end = spots[0]
        if any(lo <= start and end <= hi for lo, hi in exempt):
            continue
        residue = _residue(text, start, end, covered)
        # A RAMME finding is about how a sentence frames a fact, and a MOTSIGELSE
        # finding about a sentence that denies one, so the fact itself being labelled
        # does not excuse either; only the substring test and a non-trivial length apply.
        if kind == "SENSITIV" and len(residue.strip()) < MIN_RESIDUE_CHARS:
            continue
        if kind in ("RAMME", "MOTSIGELSE", "KONFLIKT") and len(quote.strip()) < MIN_RESIDUE_CHARS:
            continue
        seen.add(quote)
        findings.append({
            "reason": REASON_CODES[kind], "kind": kind, "quote": quote,
            "residue": residue.strip(), "start": start, "end": end,
            "raw_quote": raw_quote if raw_quote != quote else None,
        })
    return findings


def exempt_quote_count(text: str, pairs: Sequence[Tuple[str, str]], exempt_spans: Sequence[str]) -> int:
    """Count the audit quotes that lie wholly inside a planted negative.

    Reported so a benchmark run can show how often the auditor wanted to flag a
    hard negative and was overruled, which is the evidence that the exemption is
    doing something rather than being unreachable.
    """
    exempt = _covered_intervals(text, exempt_spans)
    count = 0
    for _kind, raw_quote in pairs:
        quote = _trim_to_substring(text, raw_quote)
        spots = _occurrences(text, quote) if quote else []
        if spots and any(lo <= spots[0][0] and spots[0][1] <= hi for lo, hi in exempt):
            count += 1
    return count


def audit_stats(pairs: Sequence[Tuple[str, str]], findings: Sequence[dict]) -> Dict[str, int]:
    """Summarise one audit pass: what the model said and what survived filtering."""
    return {
        "raw_quotes": len(pairs),
        "kept": len(findings),
        "dropped_not_substring_or_covered": len(pairs) - len(findings),
        "unlabelled_sensitive": sum(1 for f in findings if f["reason"] == "unlabelled_sensitive"),
        "sensitive_framing": sum(1 for f in findings if f["reason"] == "sensitive_framing"),
        "contradiction": sum(1 for f in findings if f["reason"] == "contradiction"),
        "inconsistency": sum(1 for f in findings if f["reason"] == "inconsistency"),
    }


def build_audit_repair_prompt(
    text: str, findings: Sequence[dict], keep_verbatim: Sequence[str], form: str, doc_seed: int,
) -> str:
    """Ask the model to delete or neutralise exactly the audited sentences.

    The repair is deliberately narrow: remove or make administratively neutral
    the quoted material, keep every planned value and clause character for
    character, and add nothing. The result goes back through every gate and
    through the audit again, so a repair that introduces a new problem is
    caught rather than shipped.

    Args:
        text: The document to repair.
        findings: Surviving audit findings. One with `kind == "NYNORSK"` (from G17) is not removed
            but rewritten in Nynorsk, its values kept.
        keep_verbatim: Planned values and clauses that must survive unchanged.
        form: "nb" or "nn", so the repaired document stays in its own form.
        doc_seed: Seed echoed into the mock manifest.

    Returns:
        The repair prompt, with a manifest after `MANIFEST_SENTINEL`.
    """
    form_name = "bokmål" if form == "nb" else "nynorsk"
    rewrite = [f for f in findings if f.get("kind") == "NYNORSK"]
    remove = [f for f in findings if f.get("kind") != "NYNORSK"]
    keep = "\n".join(f"- «{v}»" for v in sorted(set(keep_verbatim), key=len, reverse=True))
    intro, task = [], []
    if remove:
        quoted = "\n".join(f"- «{f['quote']}»" for f in remove)
        intro.append("Følgende formuleringer skal fjernes helt, eller erstattes med nøytral saksbehandlingstekst "
                     f"som ikke sier noe om personens forhold:\n{quoted}")
        task.append("de nevnte formuleringene er fjernet eller gjort nøytrale")
    if rewrite:
        quoted = "\n".join(f"- «{f['quote']}»" for f in rewrite)
        intro.append("Følgende setninger inneholder bokmålsformer og skal skrives om til korrekt nynorsk, med "
                     f"samme innhold og uten å fjerne noe:\n{quoted}")
        task.append("de nevnte setningene er skrevet om til nynorsk")
    body = (
        f"Nedenfor er et dokument på {form_name}. " + " ".join(intro)
        + f"\n\n{AUDIT_OPEN}\n{text}\n{AUDIT_CLOSE}\n\n"
        "Oppgave: Skriv dokumentet ut på nytt, likt ord for ord bortsett fra at " + " og at ".join(task)
        + ". Følgende skal fortsatt stå ORDRETT, "
        f"tegn for tegn:\n{keep}\n"
        "Ikke legg til nye opplysninger om noen person, og ikke skriv nye navn, datoer eller "
        "tall. Svar bare med hele dokumentet."
    )
    manifest = ([f"SEED|{doc_seed}", "AUDIT_REPAIR|1"]
                + [f"REMOVE|{f['quote']}" for f in remove]
                + [f"REWRITE|{f['quote']}" for f in rewrite]
                + [f"KEEP|{v}" for v in sorted(set(keep_verbatim), key=len, reverse=True)])
    return body + "\n" + MANIFEST_SENTINEL + "\n" + "\n".join(manifest)
