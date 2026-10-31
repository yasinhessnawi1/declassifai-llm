"""The shape of a case file: identifiers in a header block, contact details in a closing block, case content in between.

A real Norwegian case document opens with a block of fields (date, case number, the person's name and
identifiers) and closes with the case officer's contact details; its length comes from legal basis, procedure,
assessment criteria and appeal information, none of which is personal data. A generated case file that is asked
to carry forty personal values in running text writes the values into the prose one section at a time and fills
the rest by saying the same facts again. This module holds what the sectioned generator needs to build the
other shape:

* `header_plan` / `closing_plan`: which planned values stand in the header and in the closing block, and the
  lines they are written as. The lines are written by the program, not the model, and count as placed.
* `section_material`: the non-personal content a section is asked to write about, per genre and section role.

The labels the lines carry are those of `gendoc_genres.FIELD_LABELS` (in Nynorsk, `FIELD_LABELS_NN`).
"""

from __future__ import annotations

import random
from typing import Dict, List, Optional, Sequence, Tuple

import gendoc_genres as genres_mod

# -- the header block ---------------------------------------------------------------------------------------------

# Types of the subject's own values that stand in the header as `Label: value`, in the order they are printed.
HEADER_ORDER = (
    "DATE_TIME", "CASE_NUMBER", "PERSON", "NATIONAL_ID", "DATE_OF_BIRTH", "ADDRESS", "PHONE", "EMAIL", "FAX_NUMBER",
    "PASSPORT", "VISA_NUMBER", "IDENTITY_CARD", "DRIVER_LICENSE", "STUDENT_ID", "MILITARY_ID", "TAX_ID",
    "INSURANCE_NUMBER", "BANK_ACCOUNT", "IBAN", "LICENSE_PLATE", "FIREARMS_LICENSE", "VESSEL_REGISTRATION",
)
# Types whose value lies inside another header value (the postcode and the town of the address).
CONTAINED_TYPES = ("POSTAL_CODE", "LOCATION")
DOCUMENT_DATE_HINT = "dokumentets dato"


def _is_subject(pv) -> bool:
    return getattr(pv, "party", None) in (None, "subject")


def header_plan(record) -> List[Tuple[int, str, str]]:
    """The planned values that stand in the header block of a case file, as `(index, label, value)` in print order.

    The block holds the subject's name, the document's date, the case number and every identifier and contact
    value of the subject the record plans: the first value of each type, because two values of one type under
    one label read as a form filled in twice (the second stays in the running text). A value that lies inside
    another header value (the postcode and the town of an address) is placed by that line; it is returned with an
    empty label.

    Args:
        record: A `generate_documents.Record`.

    Returns:
        `(index into record.planned, label, value)`; empty when the record has no subject.
    """
    if getattr(record, "person", None) is None:
        return []
    chosen: Dict[str, int] = {}
    for i, pv in enumerate(record.planned):
        if pv.value_kind != "value" or not pv.value or pv.anchor or not _is_subject(pv):
            continue
        if pv.type == "PERSON":
            if pv.value == record.person.full_name and "PERSON" not in chosen:
                chosen["PERSON"] = i
        elif pv.type == "DATE_TIME":
            if DOCUMENT_DATE_HINT in (pv.hint or "") and "DATE_TIME" not in chosen:
                chosen["DATE_TIME"] = i
        elif pv.type in HEADER_ORDER and pv.type not in chosen:
            chosen[pv.type] = i
    out: List[Tuple[int, str, str]] = []
    for etype in HEADER_ORDER:
        if etype in chosen:
            pv = record.planned[chosen[etype]]
            label = pv.field_label if etype in genres_mod.FIELD_LABEL_VARIANTS else genres_mod.field_label(etype, record.form)
            out.append((chosen[etype], label, pv.value))
    block = "\n".join(value for _i, _l, value in out)
    taken = {i for i, _l, _v in out}
    for i, pv in enumerate(record.planned):
        if i in taken or pv.type not in CONTAINED_TYPES or not pv.value or pv.value_kind != "value" \
                or not _is_subject(pv) or pv.anchor:
            continue
        if pv.value in block:
            out.append((i, "", pv.value))
    return out


def header_text(lines: Sequence[Tuple[int, str, str]]) -> str:
    """The header block as text: one `Label: value` line per entry that has a label."""
    return "\n".join(f"{label}: {value}" for _i, label, value in lines if label)


# -- the closing block --------------------------------------------------------------------------------------------

CONTACT_TYPES = ("EMAIL", "PHONE", "FAX_NUMBER")
AUTHORITY_ROLES = ("author", "caseworker", "officer")
CONTACT_LABEL = {"nb": "Kontaktperson", "nn": "Kontaktperson"}


def closing_plan(record) -> Tuple[Optional[str], List[Tuple[int, str, str]]]:
    """The case officer's contact values that stand in the closing block.

    The officer is the document's signatory when that person has contact values planned, else the first of the
    authority roles (author, caseworker, officer) that has. Every e-mail address, telephone number and fax number
    planned for that person is a line.

    Returns:
        `(the officer's full name, [(index, label, value)])`; `(None, [])` when no authority person has a contact
        value.
    """
    roles = [r for r in AUTHORITY_ROLES if any(p.role == r for p in record.parties)]
    candidates = []
    for role in roles:
        idx = [i for i, pv in enumerate(record.planned)
               if getattr(pv, "party", None) == role and pv.type in CONTACT_TYPES
               and pv.value_kind == "value" and pv.value and not pv.anchor]
        if idx:
            candidates.append((role, idx))
    if not candidates:
        return None, []
    role, idx = next((c for c in candidates if c[0] == "author"), candidates[0])
    party = next(p for p in record.parties if p.role == role)
    lines = [(i, genres_mod.field_label(record.planned[i].type, record.form), record.planned[i].value)
             for i in sorted(idx, key=lambda j: CONTACT_TYPES.index(record.planned[j].type))]
    return party.person.full_name, lines


def closing_text(name: Optional[str], lines: Sequence[Tuple[int, str, str]], form: str) -> str:
    """The closing block as text: the contact person's name, then one line per contact value."""
    if not lines:
        return ""
    head = [f"{CONTACT_LABEL[form]}: {name}"] if name else []
    return "\n".join(head + [f"{label}: {value}" for _i, label, value in lines])


# -- what a section writes about: the case's own content, not personal data ---------------------------------------------

# Per genre: the legal basis the document rests on, and what it says about appeal, complaint or rights.
GENRE_CONTENT: Dict[str, Dict[str, List[str]]] = {
    "police_report": {
        "legal": ["politiloven § 2 om politiets oppgaver", "straffeprosessloven § 224 om påtalemyndighetens ansvar for etterforskningen",
                  "straffeprosessloven § 226 om formålet med etterforskningen"],
        "appeal": ["retten til å la seg bistå av forsvarer (straffeprosessloven § 94)", "retten til å se sakens dokumenter (straffeprosessloven § 242)",
                   "klage over henleggelse til nærmeste overordnede påtalemyndighet (straffeprosessloven § 59 a)"]},
    "prosecution_decision": {
        "legal": ["straffeprosessloven § 62 a om påtaleunnlatelse", "straffeprosessloven § 69 om henleggelse",
                  "kravet til bevis for at et forhold er straffbart"],
        "appeal": ["klage til overordnet påtalemyndighet innen tre uker (straffeprosessloven § 59 a)", "klagen sendes til den som har truffet avgjørelsen"]},
    "restraining_order": {
        "legal": ["straffeprosessloven § 222 a om kontaktforbud", "straffeloven § 168 om brudd på kontaktforbud"],
        "appeal": ["kjæremål til lagmannsretten etter straffeprosessloven kapittel 26", "retten til å la seg bistå av advokat"]},
    "court_judgment": {
        "legal": ["straffeprosessloven § 38 om hva en dom skal inneholde", "straffeloven § 78 om utmåling av straff"],
        "appeal": ["anke over bevisbedømmelsen, lovanvendelsen eller straffutmålingen innen to uker (straffeprosessloven § 310)",
                   "anken fremsettes for tingretten"]},
    "digital_forensics_report": {
        "legal": ["straffeprosessloven § 192 om beslag", "straffeprosessloven § 199 a om gjennomgang av elektronisk lagrede data"],
        "appeal": ["beslaget kan bringes inn for retten (straffeprosessloven § 208)", "retten til å uttale seg om hvilke data som gjennomgås"]},
    "nav_decision": {
        "legal": ["folketrygdloven kapittel 8 om stønad ved sykdom", "forvaltningsloven § 17 om utredning av saken",
                  "forvaltningsloven § 25 om begrunnelse av vedtaket"],
        "appeal": ["klagefrist på seks uker (folketrygdloven § 21-12)", "klagen sendes til NAV, som vurderer den før den går videre til NAV Klageinstans",
                   "retten til å se sakens dokumenter (forvaltningsloven § 18)"]},
    "housing_application": {
        "legal": ["helse- og omsorgstjenesteloven § 3-7 om bolig til vanskeligstilte", "forvaltningsloven § 17 om utredning av saken"],
        "appeal": ["klage innen tre uker (forvaltningsloven § 29)", "klagen sendes kommunen, som kan omgjøre vedtaket"]},
    "tax_assessment": {
        "legal": ["skatteloven § 2-1 om skatteplikt", "skatteforvaltningsloven § 12-1 om endring av skattemelding"],
        "appeal": ["klage til skatteklagenemnda innen seks uker (skatteforvaltningsloven § 13-3)", "klagen sendes skattekontoret"]},
    "udi_decision": {
        "legal": ["utlendingsloven § 28 om flyktningstatus", "utlendingsloven § 38 om oppholdstillatelse på humanitært grunnlag",
                  "forvaltningsloven § 25 om begrunnelse"],
        "appeal": ["klage til Utlendingsnemnda innen tre uker (utlendingsloven § 76)", "klagen sendes UDI, som vurderer den først"]},
    "udi_correspondence": {
        "legal": ["utlendingsloven § 9 om krav om oppholdstillatelse", "forvaltningsloven § 17 om utredning av saken"],
        "appeal": ["svar på henvendelsen innen fristen", "veiledning om partens rettigheter (forvaltningsloven § 11)"]},
    "admission_decision": {
        "legal": ["universitets- og høyskoleloven § 3-5 om opptak", "forskrift om opptak til høyere utdanning"],
        "appeal": ["klage innen tre uker (universitets- og høyskoleloven § 5-1)", "klagen behandles av en klagenemnd"]},
    "sickness_followup": {
        "legal": ["arbeidsmiljøloven § 4-6 om tilrettelegging for arbeidstakere med redusert arbeidsevne",
                  "folketrygdloven § 8-7 a om dialogmøter"],
        "appeal": ["retten til å uttale seg før NAV treffer vedtak", "klagefrist på seks uker (folketrygdloven § 21-12)"]},
    "gp_referral": {
        "legal": ["helsepersonelloven § 4 om forsvarlighet", "pasient- og brukerrettighetsloven § 2-2 om rett til nødvendig helsehjelp"],
        "appeal": ["klage til Statsforvalteren (pasient- og brukerrettighetsloven § 7-2)", "retten til innsyn i journalen (pasient- og brukerrettighetsloven § 5-1)"]},
    "hospital_discharge": {
        "legal": ["helsepersonelloven § 39 om journalføring", "spesialisthelsetjenesteloven om sykehusenes ansvar"],
        "appeal": ["klage til Statsforvalteren (pasient- og brukerrettighetsloven § 7-2)", "retten til innsyn i journalen (§ 5-1)"]},
    "psychologist_note": {
        "legal": ["helsepersonelloven § 21 om taushetsplikt", "helsepersonelloven § 39 om journalføring"],
        "appeal": ["retten til innsyn i journalen (pasient- og brukerrettighetsloven § 5-1)", "retten til å kreve retting av journalen (helsepersonelloven § 42)"]},
    "occupational_health": {
        "legal": ["arbeidsmiljøloven § 3-3 om bedriftshelsetjeneste", "helsepersonelloven § 21 om taushetsplikt"],
        "appeal": ["retten til innsyn i journalen", "at arbeidsgiveren bare får opplysninger som arbeidstakeren har samtykket til"]},
    "ppt_assessment": {
        "legal": ["opplæringsloven § 5-3 om sakkyndig vurdering", "opplæringsloven § 5-1 om rett til spesialundervisning"],
        "appeal": ["klage til Statsforvalteren innen tre uker (forvaltningsloven § 29)", "foreldrenes rett til å uttale seg før vedtak"]},
    "vet_clinical_record": {
        "legal": ["dyrehelsepersonelloven § 23 om journalføring", "dyrevelferdsloven § 3 om grunnleggende krav til dyrehold"],
        "appeal": ["dyreeierens rett til innsyn i journalen", "klage til Mattilsynet"]},
    "barnevern_concern": {
        "legal": ["barnevernsloven § 4-1 om hensynet til barnets beste", "barnevernsloven § 4-3 om undersøkelse", "barnevernsloven § 4-4 om hjelpetiltak"],
        "appeal": ["foreldrenes og barnets rett til å uttale seg (forvaltningsloven § 17)", "klage til Statsforvalteren innen tre uker (forvaltningsloven § 29)"]},
    "barnevern_care_plan": {
        "legal": ["barnevernsloven § 4-12 om omsorgsovertakelse", "barnevernsloven § 4-19 om samvær", "hensynet til barnets beste"],
        "appeal": ["saken kan bringes inn for fylkesnemnda for barnevern og sosiale saker", "partenes rett til advokat og til å uttale seg"]},
    "forsvaret_clearance": {
        "legal": ["sikkerhetsloven kapittel 8 om personkontroll og sikkerhetsklarering", "forvaltningsloven § 17 om utredning av saken"],
        "appeal": ["klage innen tre uker (forvaltningsloven § 29)", "retten til å se opplysningene avgjørelsen bygger på, med de begrensninger sikkerhetsloven setter"]},
    "whistleblowing_report": {
        "legal": ["arbeidsmiljøloven § 2 A-1 om retten til å varsle", "arbeidsmiljøloven § 2 A-2 om forsvarlig varsling",
                  "arbeidsmiljøloven § 2 A-4 om forbud mot gjengjeldelse"],
        "appeal": ["varslerens rett til å varsle eksternt til tilsynsmyndighet", "vern mot gjengjeldelse"]},
    "dismissal_letter": {
        "legal": ["arbeidsmiljøloven § 15-7 om saklig grunn for oppsigelse", "arbeidsmiljøloven § 15-4 om drøftelsesmøte",
                  "arbeidsmiljøloven § 15-3 om oppsigelsesfrist"],
        "appeal": ["krav om forhandlinger innen to uker (arbeidsmiljøloven § 17-3)", "søksmål innen åtte uker (arbeidsmiljøloven § 17-4)",
                   "retten til å la seg bistå av tillitsvalgt eller advokat"]},
    "hr_grievance": {
        "legal": ["arbeidsmiljøloven § 4-3 om psykososialt arbeidsmiljø", "arbeidsmiljøloven § 2-3 om arbeidstakernes medvirkning"],
        "appeal": ["saken kan tas videre til verneombud eller tillitsvalgt", "Arbeidstilsynet kan kontaktes"]},
    "employment_contract": {
        "legal": ["arbeidsmiljøloven § 14-6 om innholdet i arbeidsavtalen", "arbeidsmiljøloven § 15-3 om oppsigelsesfrist"],
        "appeal": ["partene kan kreve forhandlinger ved tvist (arbeidsmiljøloven § 17-3)", "retten til tillitsvalgt"]},
    "tenancy_dispute": {
        "legal": ["husleieloven § 9-5 om utleiers beføyelser ved mislighold", "husleieloven § 9-9 om heving"],
        "appeal": ["saken kan bringes inn for Husleietvistutvalget", "saken kan bringes inn for forliksrådet"]},
    "inkasso_notice": {
        "legal": ["inkassoloven § 9 om varsel før inkassokrav", "forsinkelsesrenteloven om rente ved forsinket betaling"],
        "appeal": ["innsigelse mot kravet må sendes skriftlig innen fristen", "kravet kan bringes inn for forliksrådet"]},
    "debt_counselling": {
        "legal": ["gjeldsordningsloven § 4-1 om vilkår for gjeldsordning", "gjeldsordningsloven § 4-2 om gjeldsordningens innhold"],
        "appeal": ["klage innen tre uker (forvaltningsloven § 29)", "retten til gratis veiledning fra kommunens gjeldsrådgiver"]},
    "bank_aml": {
        "legal": ["hvitvaskingsloven § 11 om kundetiltak", "hvitvaskingsloven § 25 om undersøkelsesplikt"],
        "appeal": ["kunden kan klage til bankens klageorgan og til Finansklagenemnda", "bankens plikt til å dokumentere kundetiltakene"]},
    "mattilsynet_inspection": {
        "legal": ["matloven § 5 om krav til virksomheten", "dyrevelferdsloven § 3 om grunnleggende krav til dyrehold", "matloven § 23 om pålegg"],
        "appeal": ["klage innen tre uker (forvaltningsloven § 29)", "mulig tvangsmulkt hvis pålegget ikke følges"]},
    "school_incident": {
        "legal": ["opplæringsloven § 9 A-2 om retten til et trygt skolemiljø", "opplæringsloven § 9 A-4 om aktivitetsplikt"],
        "appeal": ["foreldrene kan melde saken til Statsforvalteren (opplæringsloven § 9 A-6)", "elevens og foreldrenes rett til å uttale seg"]},
}
DEFAULT_CONTENT = {
    "legal": ["forvaltningsloven § 17 om utredning av saken", "forvaltningsloven § 24 og § 25 om begrunnelse av vedtak"],
    "appeal": ["klage innen tre uker (forvaltningsloven § 29)", "retten til å se sakens dokumenter (forvaltningsloven § 18)"],
}

# Per section family: how the matter is handled (procedure) and by what yardstick it is judged (criteria).
FAMILY_CONTENT: Dict[str, Dict[str, List[str]]] = {
    "police": {
        "procedure": ["hvordan saken ble registrert og tildelt en etterforsker", "hvilke etterforskningsskritt som vanligvis tas (avhør, innhenting av dokumenter, sikring av spor)",
                      "hvordan dokumentene i saken oppbevares"],
        "criteria": ["kravet til skjellig grunn til mistanke", "hva som må bevises for at et forhold er straffbart", "hensynet til forholdsmessighet"]},
    "forensics": {
        "procedure": ["hvordan utstyret ble sikret og oppbevart", "hvilke verktøy og metoder som er brukt, og hvordan funnene er kontrollert (sjekksummer)",
                      "hvem som har hatt tilgang til materialet"],
        "criteria": ["kravet til etterprøvbarhet", "skillet mellom funn og tolkning", "hva undersøkelsen ikke kan si noe om"]},
    "nav": {
        "procedure": ["hvordan søknaden ble mottatt og forberedt", "hvilke opplysninger som er innhentet, og at parten har fått uttale seg",
                      "saksbehandlingstiden og hvordan vedtaket treffes"],
        "criteria": ["vilkårene i regelverket og hvordan de er vurdert", "hva som kreves for å ha rett til ytelsen", "hensynet til likebehandling"]},
    "case_file": {
        "procedure": ["hvordan saken ble mottatt og registrert", "hvilke undersøkelser som er gjort, og hvordan parten er varslet",
                      "hvem som har behandlet saken, uten å nevne nye navn"],
        "criteria": ["hvilke vilkår som må være oppfylt", "hvordan opplysningene er veid mot hverandre", "hensynet til forholdsmessighet"]},
    "clinical": {
        "procedure": ["hvordan henvisningen ble mottatt og hva konsultasjonen bestod av", "hvilke undersøkelser som vanligvis inngår",
                      "hvordan journalen føres og oppbevares"],
        "criteria": ["hva en forsvarlig vurdering bygger på", "hva som avgjør behovet for videre oppfølging", "pasientens samtykke og medvirkning"]},
    "letter": {
        "procedure": ["hvordan saken har vært behandlet fram til dette brevet", "hvilke møter og skriftlige uttalelser som hører til prosessen",
                      "hva partene har fått anledning til å uttale seg om"],
        "criteria": ["vilkårene i regelverket", "hvordan hensyn og interesser er veid mot hverandre", "kravet til saklig grunn og forholdsmessighet"]},
    "incident": {
        "procedure": ["hvordan hendelsen ble meldt og registrert", "hvilke samtaler og undersøkelser som er gjort",
                      "hvem som følger opp saken videre"],
        "criteria": ["hva som regnes som et trygt miljø", "kravet til å handle når noe oppdages", "barnets beste"]},
    "inspection": {
        "procedure": ["hvordan tilsynet ble varslet og gjennomført", "hva et tilsyn vanligvis omfatter (gjennomgang av rutiner, dokumentasjon og lokaler)",
                      "hvordan funnene dokumenteres"],
        "criteria": ["kravene i regelverket som tilsynet kontrollerer", "skillet mellom avvik og merknad", "forholdsmessigheten av pålegget"]},
    "debt": {
        "procedure": ["hvordan kravet oppsto og hvordan det er fulgt opp", "hvilke varsler og frister som er gitt",
                      "hvordan betaling og avdrag registreres"],
        "criteria": ["vilkårene for å kreve eller ettergi", "hva som regnes som betalingsevne", "kravet til dokumentasjon"]},
    "request": {
        "procedure": ["hvordan henvendelsen ble mottatt og besvart", "hvilke opplysninger som er innhentet",
                      "hvordan saken følges opp videre"],
        "criteria": ["hva regelverket krever", "hvordan henvendelsen er vurdert", "kravet til dokumentasjon"]},
}

# Which kinds of material a section of this role is asked to write about.
KIND_MATERIAL: Dict[str, Tuple[str, ...]] = {
    "intro": ("legal",), "parties": ("procedure",), "background": ("procedure",), "facts": ("procedure",),
    "events": ("procedure",), "history": ("procedure",), "observations": ("criteria",),
    "assessment": ("criteria", "legal"), "decision": ("appeal", "legal"), "follow_up": ("appeal",),
    "contact": ("appeal",),
}
MATERIAL_SENTENCES = (2, 4)  # the range asked for, never a minimum to fill


def section_material(genre: str, family: str, kind: str, rng: random.Random, last: bool = False) -> List[str]:
    """The non-personal content a case-file section may write about.

    Args:
        genre: The document genre.
        family: The section family of the genre.
        kind: The section's role.
        rng: Plan RNG; picks up to three of the candidates.
        last: Whether the section closes the document, which adds the appeal and rights information.

    Returns:
        Short Bokmål phrases naming the material (a law and what it governs, a step of the procedure, a criterion,
        the appeal route); the section prompt asks for them in the model's own words.
    """
    content = GENRE_CONTENT.get(genre, DEFAULT_CONTENT)
    family_content = FAMILY_CONTENT.get(family, FAMILY_CONTENT["letter"])
    kinds = list(KIND_MATERIAL.get(kind, ("procedure",)))
    if last and "appeal" not in kinds:
        kinds.append("appeal")
    pool: List[str] = []
    for k in kinds:
        source = content if k in ("legal", "appeal") else family_content
        options = list(source.get(k) or DEFAULT_CONTENT.get(k, []))
        rng.shuffle(options)
        pool.extend(options[:2])
    return pool[:3]
