# Annotation Specification

This is the single authoritative annotation specification for the PII/sensitive-information labeling schema used on `combined_data.jsonl` (32,439 documents). It supersedes the four cluster-level drafts written in parallel (identifier types, economic/work types, personal-sensitive types, conduct/belief types) and incorporates the project owner's final decisions on every point where those drafts disagreed or where a draft's own supporting numbers were wrong. Where a rule below differs from what an earlier draft argued, that difference is a deliberate, final decision — it is not open for re-litigation during re-labeling.

**Version 2 (2026-10-08): the 59-type taxonomy.** The type inventory is now the one in `data/synthetic/taxonomy.json` (59 types, three tiers: 57, plus FIREARMS_LICENSE and VESSEL_REGISTRATION added by the owner the same day), owned by the synthetic-generation workstream; this document is the annotation rulebook for it and wins wherever the taxonomy's own one-line entries disagree with it (the disagreements are listed in Open questions). The 17-type version of this spec, which `data/gold/` and `data/slice/` were annotated under, is at commit `87cfb30`. Its rules carry over unchanged unless a section below says otherwise; the type names changed (`HEALTH_INFO` → `HEALTH`, `NO_ADDRESS` → `ADDRESS`, `NO_PHONE_NUMBER` → `PHONE`, `EMAIL_ADDRESS` → `EMAIL`, `CRIMINAL_RECORD` → `CRIMINAL`, `POLITICAL_CASE` → `POLITICAL`, `FINANCIAL_INFO` → `FINANCIAL`, `EMPLOYMENT_INFO` → `EMPLOYMENT`), six types were split (GOV_ID into the identifier types; HEALTH, DATE_TIME, EMPLOYMENT, FAMILY_RELATION and FINANCIAL each lost a narrower child type), and new types were added. `tools/migrate_to_v2.py` applies the renames and splits to the annotated sets and writes `data/gold_v2/` and `data/slice_v2/`.

**Rulings of 2026-10-27.** The owner ruled nine points after a reading pass over generated documents, and they are written into the rules below. NATIONALITY is the nationality alone, never `statsborger` or `statsborgerskap` (NATIONALITY). BEHAVIORAL_PATTERN drops a leading `har` and a bare pronoun subject like every other type, and keeps only a named or noun actor (B1, B18). Where a rule and its own example disagreed the rule won and the example was corrected (ETHNICITY, IMMIGRATION_STATUS, AGE_INFO, ACADEMIC_RECORD, BEHAVIORAL_PATTERN). A bare kin noun is FAMILY_RELATION (B39). A vague psychological finding about a person is HEALTH (B40). A placeholder value under a case-number label is still CASE_NUMBER (B41). A URL is labelled only when tied to a named person (B42). An organisation number written with `MVA` is TAX_ID (B43). An illegal strike is TRADE_UNION, not CRIMINAL (B44). The rulings were applied to `data/gold_v2/` and `data/gold2_v2/` through the correction and addition layers and logged post-edits (`data/v2_corrections.jsonl`, `data/v2_additions/zz_rulings_2026-10-27.tsv`, `data/gold_v2/post_edits_2026-10-27.jsonl`, `data/gold2_v2/post_edits_2026-10-27.jsonl`) and, with the same mechanism, to `data/slice_v2/` and `data/slice2_v2/` (`data/v2_additions/zz_rulings_slice_2026-10-27.tsv`, `data/slice_v2/post_edits_2026-10-27.jsonl`, `data/slice2_v2/post_edits_2026-10-27.jsonl`).

**Ruling of 2026-10-30.** The field label in front of a value is now its own non-PII type, FIELD_LABEL (B45). It adds spans and leaves every value span unchanged. It was applied to `data/gold_v2/` and `data/slice_v2/` through `data/v2_additions/zzz_field_label_2026-10-30.tsv` and the mirror logs `post_edits_2026-10-30.jsonl`, and to `data/gold2_v2/` and `data/slice2_v2/` by in-place logged post-edits (`tools/field_labels.py --in-place --log`). The 59-type headline excludes it.

**Ruling of 2026-11-07.** Two changes. B45 is widened: any word or phrase that announces a value is FIELD_LABEL, which adds the message-header labels (`Fra`, `Til`, `Emne`, ...) and a cue in running text that names the value's kind (`organisasjonsnummer 898358356`), and no longer limits the label before a colon to a closed word list. A new rule, B46, says a later mention of a labelled FINANCIAL fact spans the words that state it. B45 was re-applied to `data/gold_v2/`, `data/gold2_v2/`, `data/slice_v2/` and `data/slice2_v2/` as added labels only (`data/v2_additions/zzzz_field_label_widened_2026-11-07.tsv` and the logs `post_edits_2026-11-07.jsonl` in each set; `tools/field_labels.py --new-only`). B46 is not applied to the annotated sets, because finding a restatement is not mechanical; it applies from the next annotation pass and to generated documents.

All counts in this document were computed directly against `/home/coder/llm_finetune/data/combined_data.jsonl` and the evidence files under `scratchpad/evidence/`, except where a figure has been corrected below against the owner's own verification pass.

---

## Global rules

These four rules govern every type in the taxonomy and are not repeated inside each type's section unless a type needs to narrow or clarify one of them.

1. **Verbatim.** Every labeled span must be an exact, case-sensitive substring of `text_input`. Never translate, normalize, expand abbreviations, fix typos/casing, or synthesize punctuation the source doesn't contain. This is machine-enforced by `tools/validate_labels.py`. If a source string contains a typo (e.g. `ektektefelle`, a duplicated-syllable typo for `ektefelle`), tag the literal string as it appears — do not "fix" it. English-language source documents keep English-language spans; do not translate a span into Norwegian or vice versa just because most of the corpus is Norwegian.
2. **Full clause.** Tag the complete meaningful phrase — leading modifiers/adverbs, the head, and trailing qualifiers/appositives that are part of the same fact — never the bare minimal keyword. Example: `dømt for bedrageri i 2010`, not `bedrageri`. The single documented exception is POSTAL_CODE, whose own definition caps it at exactly 4 digits (see its section).
3. **Nesting is allowed and expected.** The same characters may legitimately carry two types at once, one nested inside the other. This is not a labeling defect to resolve by picking one type — both tags are correct simultaneously. Verified precedent: 94.0% (1,855 of 1,974, colloquially "~95%") of FAMILY_RELATION spans that contain a full proper name already have that name separately tagged PERSON. See "Cross-type precedence and overlap" for the full list of nesting pairs.
4. **Extraction, not summarization.** Copy the source's own wording, including specific nouns, vehicle/location/institution detail, and exact casing. Do not compress a specific description into a generic paraphrase. Real violation found and corrected in this corpus: a label read `'Hunden blir ofte etterlatt alene i bilen'` where the source actually read *"Hunden blir ofte etterlatt alene i en sølvgrå Volvo stasjonsvogn, registreringsnummer BC 12345."* The correct span is `'Hunden blir ofte etterlatt alene i en sølvgrå Volvo stasjonsvogn'` (stopping before the registration number, which is a separate identifier out of scope for that span).

### Additional mechanical rules

These are lower-level mechanics that recur across many types; they are stated once here instead of being repeated in every type section.

- **Field-label authority.** Most source documents are structured as `Label: value` (`Telefon:`, `Fødselsnummer:`, `Poststed:`, `Org.nr.:`, `Mottatt:`, `E-post:`). When a value's type is ambiguous from shape alone (a bare digit string, a redaction placeholder, a 4-digit number that could be a year or a postal code), **the immediately preceding field label is authoritative** and overrides shape-based guessing. This single rule resolves the large majority of the presence and type-migration conflicts documented in the type sections below (e.g. an 11-digit string under "Telefon:" is PHONE even though it is shaped like a fødselsnummer; the identical shape under "Fødselsnummer:" is NATIONAL_ID).
- **Redaction placeholders.** `[REDACTED]` / `[redacted]` are tagged with whatever type the adjacent field label indicates (NATIONAL_ID after "Fødselsnummer:", ORG_NUMBER after "Org.nr.:", CASE_NUMBER after "saksnummer:", PHONE after "Telefon:"/"Tlf:", EMAIL after "E-post:"). Never leave a redaction placeholder untagged when it follows a recognized label, and never tag it with more than one type. The same holds for an invented placeholder value under a case-number label (B41).
- **Reporting frames vs. diagnostic/evidentiary frames.** Verbs of attribution or self-report ("identifiserer seg som", "hevder", "erklærte seg som", "ifølge naboen", "rykter om", "mistenker at" when it is merely introducing who is speculating) sit **outside** the tagged clause and are cut. Verbs of diagnosis, treatment, conviction, or accusation ("diagnostisert med", "lider av", "behandles med", "mistanke om" the medical/legal hedge itself, "dømt for", "anmeldt for") sit **inside** the tagged clause — they are part of the fact being recorded, not commentary about it. A third-party allegation or rumour about a special-category fact (e.g. sexual orientation) is still tagged: the sensitivity attaches to the fact being processed/written down, not to whether it is proven true.
- **One clause, one fact.** If a sentence conjoins two distinct facts with "og"/"and" ("diagnostisert med diabetes type 2 og kronisk depresjon"; two separately named children), give each fact its own span rather than merging them because a conjunction sits between them.

### Clause boundary determination

These rules are normative for every narrative type — every type whose taxonomy
`value_kind` is `clause` (CRIMINAL, POLITICAL, RELIGIOUS_BELIEF, TRADE_UNION, FAMILY_RELATION,
BEHAVIORAL_PATTERN, HEALTH, MEDICATION, DISABILITY, ECONOMIC_STATUS, FINANCIAL, EMPLOYMENT,
SEXUAL_ORIENTATION, ETHNICITY, IMMIGRATION_STATUS, AGE_INFO, ACADEMIC_RECORD, BIOMETRIC_DATA,
GENETIC_DATA). They were added after a two-annotator trial on 22
documents scored strict F1 0.818 / relaxed 0.923, with 67% of all boundary disputes
traced to a single unanswered question: where does a clause start?

**B1 — Start at the predicate.** The span always begins at the fact itself. Drop the
grammatical subject and any linking verb, with no exceptions.

- Drop the subject **whatever it refers to** — a person (`Berg`, `Lothbroksson`, `han`),
  an animal (`Hunden`, `Hestene`, `Den`), a body part (`Øynene`, `Pelsen`) or an object.
  There is no person-only carve-out: one rule, applied everywhere.
- Drop a leading linking or auxiliary verb: `er`, `var`, `har`, `hadde`, `blir`, `ble`,
  and the hedges `virker`, `virket`, `fremstår`, together with the discontinuous
  `ser … ut` / `så … ut til å`. These only connect a subject to its predicate. A
  perfect-tense `har blitt` / `har vært` goes as one unit, and a connective `også` right
  after a dropped `har` or subject goes with it (`har også sett` → `sett`).
- This holds for BEHAVIORAL_PATTERN as for every other type: a leading `har` and a bare
  pronoun subject (`han`, `hun`, `jeg`, `de`) are cut there too. B18 keeps only a named or
  noun actor.
- **Keep** a leading verb or participle that carries the fact: `dømt for`, `anmeldt for`,
  `mistenkt for`, `siktet for`, `diagnostisert med`, `behandles med`, `lider av`,
  `medlem av`, `registrert som`, `innrømmet`, `erkjente`.
- `medlem av Fremskrittspartiet`, never `er medlem av Fremskrittspartiet`.
- `to barn`, never `Paret har to barn`.
- `ved flere anledninger truet med å ta seg av hundene`, never `Han har ved flere
  anledninger truet med å ta seg av hundene`.
- `litt sunkne`, never `Øynene virker litt sunkne`.
- `mager og har en matt fjærdrakt`, never `Den virker mager og har en matt fjærdrakt`.
- For a discontinuous `ser … ut`, tag only the predicate complement:
  `Hestene ser tynne ut` → `tynne`.
- Combined with "one clause, one fact", a multi-clause condition sentence yields one span
  per clause. `Hestene ser tynne ut, pelsen deres er rufsete og matt, og de virker
  apatiske.` → three HEALTH spans: `tynne`, `rufsete og matt`, `apatiske`.

**B2 — Drop a leading determiner.** Strip a leading `en` / `et` / `den` / `det` / `de`.
Numerals and quantifiers are part of the fact and are kept (`to barn`, `flere hester`).
- `tidligere dom for bedrageri i 2018`, never `en tidligere dom for bedrageri i 2018`.

**B3 — A case outcome is its own span.** An outcome clause separated by a comma or
conjunction is tagged separately, under the same type, rather than absorbed.
- `anmeldt for dyremishandling i 2018` **+** `sak henlagt grunnet bevisets stilling`
  = two CRIMINAL spans, not one.

**B4 — Parentheticals.** Absorb a parenthetical when it only *qualifies the fact the span
already states* — an age, or a quantity/amount. Do **not** absorb a parenthetical that
introduces a separate identifiable datum: a date, a fødselsnummer, or any other
identifier. There the span stops before the `(` and the identifier is tagged on its own.

- `to barn, Sondre (15) og Maren (12)` — absorbed (ages qualify the children).
- `betydelig gjeld (over 500.000 NOK)` — absorbed (the amount quantifies the debt); this
  is FINANCIAL, and the longer form is mandated by FINANCIAL's own section.
- `paratuberkulose (Johne's sykdom)` — absorbed (an alternative name for the same disease).
- `gift med Bjørn Harald Olsen (f. 12.05.1972, fødselsnummer 12057212345)` — **not**
  absorbed: MARITAL_STATUS `gift med Bjørn Harald Olsen`, DATE_OF_BIRTH `12.05.1972`,
  NATIONAL_ID `12057212345`.

**B5 — Never end a span mid-token or mid-parenthetical.** A span that opens a bracket or
quote must close it, or stop before it entirely.
- Where the source prints punctuation inside the closing quote (`partiet "Norges
  Fremtid," som`), the span runs through the quote and keeps that punctuation:
  `partiet "Norges Fremtid,"`. B5 outranks B9 here. Gold and the slice did this 15 times
  and left the quote open 11 times; the 11 are closed in `data/v2_corrections.jsonl`.

**B6 — Agency findings are taggable; boilerplate is not.** Case-specific factual findings
in an inspection or observation list (`Vi har observert:`) are tagged under whichever type
they state, exactly as they would be in running prose. Generic legal-citation or
requirement text is never tagged: `Kravene som gjelder:`,
`Regelverket som veiledningen bygger på:`, `Mattilsynet vurderer det slik:`.
  A restatement is its own span. Documents routinely state the same offence or
  condition twice — once in prose and again, in different words, in an observation
  bullet or an evaluation paragraph. Both are tagged. They are distinct strings of
  text, not a duplicate, and skipping the second as redundant was the single largest
  genuine recall gap measured in a single-pass batch (13 spans in 21 documents).

**B7 — A stated refusal to disclose is not a disclosure.** No fact is revealed, so nothing
is tagged: `nektet å oppgi sin seksuelle orientering`,
`nektet å oppgi informasjon om sin økonomiske situasjon`.

**B8 — A redaction placeholder standing in for a name is tagged PERSON**, consistent with
the placeholder rule for identifier, phone and email fields: `[Name Redacted]` following
`Kontaktperson hos Mattilsynet:` is PERSON.

**B9 — Never include terminal punctuation.** A span stops at the last word of the fact.
Trim a trailing full stop, comma, semicolon or colon. Internal punctuation inside the
clause is kept.
- `spesielt på morgenen`, never `spesielt på morgenen.`
- `Sauene står tett sammen og skjelver, spesielt på morgenen.` → `står tett sammen og
  skjelver, spesielt på morgenen` (internal comma kept, final stop trimmed, subject
  dropped per B1).

**B10 — Keep a possessive that modifies the tagged noun.** B1 drops a clause *subject*;
it does not drop a possessive pronoun or genitive that modifies the head noun of the span
itself. Keep it — it ties the fact to the data subject and there is no shorter alternative.
- `hans samboer, Astrid Olsen`, not `samboer, Astrid Olsen`.
- `hennes ektemann, Lars Erik Bergquist`; `deres felles barn`.
- This keeps a possessive the source already has; it never adds one. Where the source
  uses a definite form instead, tag it as it stands: `ektefellen Astrid Knudsen`,
  `ektemannen Per Hansen`.

**B11 — Itemisation is absorbed; a second distinct fact is split.** A trailing
`inkludert …` / `herunder …` phrase itemises the fact already stated and stays in the span.
A clause joined by a bare `og` / `men` that states a genuinely separate fact gets its own
span.
- One span: `utestående gjeld på over 700 000 NOK, inkludert ubetalt skatt på 150 000 NOK`.
- Two spans: `utestående gjeld på over 700 000 NOK` **+** `registrert med
  betalingsanmerkninger`.
- Two spans: `diabetes type 2` **+** `kronisk depresjon`.

**B12 — EMPLOYMENT: role and employer.** A bare role word is EMPLOYMENT; a bare company
name is ORGANIZATION when B19's subject test holds, and untagged otherwise. Merge a role and
its employer into one EMPLOYMENT span only when directly attached with no clause break;
split them when they state distinct facts. A subject organisation's name inside the merged
span is additionally ORGANIZATION (nested).
- One span: `ansatt Bergen Slakt AS` (EMPLOYMENT), with `Bergen Slakt AS` nested as
  ORGANIZATION.
- Two spans: `utdannet veterinærassistent` **+** `jobber for tiden i en dyrebutikk`
  (joined by `men`, two distinct facts).
- **Role words of named professionals** (decided 2026-10-09). A professional title attached
  to a named person who appears in the document is EMPLOYMENT; the name stays PERSON:
  `Inspektør` in `Inspektør Ingrid Olsen`, `saksbehandler` in `saksbehandler Anne Berit
  Olsen`, `fastlege` in `hans fastlege Dr. Aase Hansen`. Not tagged: generic or institutional
  role words (`kontakte veterinær`, `behandling hos psykolog`, `Mattilsynets inspektører`),
  role words for unnamed actors (`inspektørene`, `Veterinæren mente…`), negated ones (`jeg er
  ikke veterinær`), and form labels (`Kontaktperson:`). `dommer` meaning court rulings is
  CRIMINAL context, never a role word.

**B13 — A date inside a narrative clause is also tagged DATE_TIME.** When a clause tagged
as CRIMINAL, HEALTH or any other narrative type contains a calendar date or a
bare year as its own token, that date is additionally tagged DATE_TIME on the same
characters — or DATE_OF_BIRTH, when the date is a birth date. This mirrors the existing CASE_NUMBER-nests-inside-CRIMINAL rule and keeps
dates retrievable as entities in their own right.
- `dømt for bedrageri i 2018` → CRIMINAL `dømt for bedrageri i 2018`
  **+** DATE_TIME `2018` (nested).
- `diagnostisert med diabetes type 2 i mars 2021` → HEALTH for the clause
  **+** DATE_TIME `mars 2021`.
- This also recovers a date that B1 would otherwise discard. In
  `I 2018 var Sæther involvert i en hendelse…`, B1 drops `I 2018 var Sæther` from the
  CRIMINAL span because the span must stay contiguous; B13 tags `2018` as
  DATE_TIME so the year is not lost.
- **Not** when the digits are structurally part of an identifier rather than a date in
  their own right: `2018` inside the case number `2018/45678`, or the date-shaped prefix
  of a fødselsnummer, stays CASE_NUMBER or NATIONAL_ID only and is never additionally DATE_TIME.

**B14 — Deprivation is health; structure is not.** In an inspection-findings bullet
(`Vi har observert:`) or in running prose, a finding that the animal is denied a **basic
welfare need** is HEALTH: it states a fact about the animal's condition, not about
the premises. A finding about the **structure, cleanliness or layout** of the premises is
not tagged by any type.

The basic welfare needs are: **food, water, veterinary care, shelter or protection from
weather, grooming and basic care (`stell`), exercise, and social contact with its own
species.** Deprivation of any of these is HEALTH even when the sentence is phrased
as a property of the enclosure — `Burene har ingen beskyttelse mot vær og vind` deprives
the animal of shelter and is tagged, while `Burene er skitne` describes cleanliness and
is not. The test is whether a need of the animal is going unmet, not whether the
grammatical subject is the animal or the enclosure.
- HEALTH: `Utilstrekkelig fôring, vanning, og stell`, `Utilstrekkelig fôr og vann`,
  `mangle tilgang til vann`, `fortsatt ikke hadde tilgang til mat eller vann`,
  `ikke får den nødvendige veterinærbehandlingen`, `Ubehandlet skade på hund`.
- Also HEALTH: `ingen beskyttelse mot vær og vind`, `ikke noe tydelig ly`,
  `lite skygge`, `mangle tilstrekkelig bevegelse, stimulering og omsorg`,
  `isolert fra andre dyr av samme art`.
- Untagged: `Manglende renhold i dyrenes oppholdsområde`, `Dårlig hygiene i fjøset`,
  `Innhegningene er små og virker skitne`, `Manglende isolering av syke dyr`.
- **Inability to afford a welfare need is HEALTH, not ECONOMIC_STATUS.**
  `ikke har råd til dyrlege`, `ikke har råd til nødvendig veterinærbehandling` state that
  veterinary care is going unmet, which is this rule's test; the financial cause does not
  change what is disclosed. ECONOMIC_STATUS still takes hardship with no welfare need named
  (`sliter økonomisk`, `økonomiske problemer de siste årene`). The phrasing appears in 57
  corpus documents, so it is worth fixing rather than deciding case by case. Gold has one
  precedent (R003) and it reads this way. It applies to an assertion, not a question:
  `er bekymret for om han har råd til å ta godt vare på dyrene` wonders aloud and states no
  unmet need, so it stays untagged.
  **It also covers only a standalone affordability clause.** Where a hardship judgement
  leads and the affordability is its attached consequence, ECONOMIC_STATUS's own rule
  against truncating the clause wins and the whole thing is one ECONOMIC_STATUS span:
  `sliter økonomisk og ikke har råd til for til sauene`. The test is which fact the clause
  is built around — the unmet need, or the hardship.
- **Enclosure size and stocking density on their own are structure, not deprivation.**
  `Burene er for små`, `overfylte bur`, `Overbefolkning i primatavdelingen`, `lite og
  trangt` are untagged. Gold leaves this bare form untagged 28 times and tags it 3.
  A dimension becomes HEALTH only when the span also names the need going unmet
  (`altfor små til at kaninene kan bevege seg ordentlig`, `små bur uten mulighet for
  naturlig bevegelse`, `overfylte, skitne bur med lite tilgang til mat og vann`,
  `for lite, trangt og lite stimulerende`) or the animal's resulting state
  (`indikerer overbefolkning og stress`, `går i sirkel i sine trange bur`, `sår og
  skader på kroppen ... på grunn av overbefolkning`). Enrichment counts as a named
  need here: `stimulerende`, `berikelse`, `leker`, `klatremuligheter` all keep the span. An earlier revision of this rule said cramped space was itself
  deprivation of the exercise need; that was read off a keyword probe that counted
  documents rather than spans, and it contradicted this section's own untagged example.
  36 spans added under it have been removed.
- The rule is domain-neutral in the same way B6 is: it turns on whether the finding
  describes a living subject's deprivation, not on whether the premises house animals or
  serve food. A commercial hygiene finding (`Muggsopp på flere bakevarer`,
  `Manglende hygiene i produksjonslokalene`) is structural and stays untagged.

**B15 — An incriminating absence is tagged; a reassuring one is not.** A negated finding
that *is itself* the documented problem is tagged under the type it evidences. A negative
finding that records the absence of a problem is not tagged.
- Tagged: `fortsatt ikke hadde tilgang til mat eller vann`,
  `ikke får den nødvendige veterinærbehandlingen` (HEALTH).
- Untagged: `ingen synlige skader`, `Jeg så ingen lam` — nothing sensitive is disclosed.
- Where a negation wraps the subject and B1 cannot be applied without inverting the
  meaning (`uten at Olsen hadde kontaktet veterinær`), keep the span intact including the
  subject. Never emit a span whose meaning is the opposite of the source.

**B16 — An organisation's conduct is the named principal's conduct.** When a document
attributes an offence, neglect or other taggable conduct to a company, farm, congregation
or other organisation, and the document names a human principal for it — owner, sole
proprietor, daglig leder, leader — the clause IS tagged under whichever type applies. In a
one-principal organisation the conduct is in practice personal data about that person, and
these documents exist to record what the named party did.
- `Astrid Bjørgen Sjømat AS har systematisk feilmerket eksportprodukter` → CRIMINAL,
  where the document names Astrid Bjørgen as the owner.
- `Gårdens regnskap viser tegn på skatteunndragelse` → CRIMINAL, where the farm's
  owner is named.
- This rule licenses **tagging**; it does not change the boundary. B1 still applies, so the
  organisation name is dropped as the grammatical subject and the span begins at the
  predicate. The organisation's name is separately ORGANIZATION under B19.
- Where the document names **several** humans and none is identifiable as the responsible
  principal, leave it untagged: the referent is genuinely ambiguous and a guess would
  attribute an offence to the wrong person.

**B17 — When the subject *is* the fact, keep it.** B1 drops a subject that is a redundant
*referent* — `Hestene`, `Øynene`, `Den` — because what it names is recorded elsewhere. It
does **not** apply when the grammatical subject is a nominalised action or a
fact-bearing noun phrase that carries the disclosure itself. Dropping that would leave a
span with no content, or leave only vacuous evaluative filler.
- `Oppbevaring av uregistrert våpen er ulovlig` → CRIMINAL
  `Oppbevaring av uregistrert våpen`, never the bare adjective `ulovlig`.
- `Forfalskede veterinærattester ble funnet i hans besittelse` → CRIMINAL
  `Forfalskede veterinærattester`, since `Forfalskede` is the offence.
- `Mangel på mosjon er også en bekymring` → HEALTH `Mangel på mosjon`; the tail
  `er også en bekymring` is the commentary, not the fact.
- The test: after applying B1, would the span still state the disclosed fact on its own?
  If not, the subject was the fact — keep it and drop the evaluative predicate instead.

**B18 — BEHAVIORAL_PATTERN keeps a named or noun actor, never `har` or a pronoun.** This
type is the one documented exception to B1, and a narrow one. Its definition requires the
clause to show **who** performs the pattern, so a named person or a noun actor (`Frank
Olsen`, `Holmsen`, `eieren`, `Eier`, `bonden`) is kept and the span starts there. Everything
else B1 cuts is cut here too: a leading `har` and a bare pronoun subject (`han`, `hun`,
`jeg`, `de`) go, together with any witnessing wrapper that only introduces the actor.
- `Har sett eieren bli sint på hunden ved flere anledninger` → `eieren bli sint på hunden ved
  flere anledninger`.
- `har flere ganger hørt eieren rope og skrike til hundene` → `eieren rope og skrike til
  hundene`.
- `jeg har sett Frank Olsen oppføre seg uberegnelig` → `Frank Olsen oppføre seg uberegnelig`.
- A witnessing lead-in (`sett`, `hørt`, `observert`) is kept only when it is the sole actor
  marker, that is, when the actor is a pronoun or is absent: `Har sett ham bære inn flere
  akvarier` → `sett ham bære inn flere akvarier`. With a named or noun actor present, the
  lead-in goes.
- A negated lead-in states the fact itself and stays (B15): `Jeg har ikke sett eieren stelle
  med dyra på flere uker` → `ikke sett eieren stelle med dyra på flere uker`.
- A pronoun subject goes with its `har`: `Han har ved flere anledninger truet med å "ta seg
  av" hundene` → `ved flere anledninger truet med å "ta seg av" hundene`.
- Only a *leading* `har` is cut. A span that opens with a named or noun actor keeps the
  verbs after it: `Eieren har blitt observert kranglende med leverandører`, `Hansen har
  tidligere mottatt advarsler fra Mattilsynet`.
- No other type takes an exception to B1.

**B19 — The organisation in an employer field is ORGANIZATION.** The value of a
`Navn på dyreeier eller virksomhet:` field, and the organisation named in an
`Org.nr.: NNNNNNNNN (Name)` parenthetical, is the entity under inspection and is tagged
ORGANIZATION **when the organisation is a subject of the document** — the entity being
inspected or reported on, or the workplace of a named person who is themselves a subject.
(Under the 17-type spec this was EMPLOYMENT; v2 has a type for it.)
The test is the organisation's role in the document, not whether a human owner happens to
be named. A company that appears only incidentally — the reporter's own employer, a
neighbour's workplace — was not tagged under this rule; **superseded by the owner ruling of 2026-11-27 (ORGANIZATION section): such an organisation is now ORGANIZATION.**
Measured across the gold set, organisations in a subject slot are tagged 37 times and left
untagged 3. An earlier revision of this rule required a named **principal** (owner,
innehaver, daglig leder); that was inferred from too small a sample and contradicted by
`batch_h` H011 and `batch_l` L006, which tag `Slakteri AS` on the strength of the
`Org.nr.` parenthetical alone with only an `ansatt` named. The principal is sufficient, not
necessary. This holds regardless of what the
organisation does: a congregation is treated exactly like a farm or a company, because the
field means *employer*, not *belief*.
- `Org.nr.: 987654321 (Stavanger Menighetssenter)` → ORGANIZATION
  `Stavanger Menighetssenter`.
- Religious **affiliation** is RELIGIOUS_BELIEF, not ORGANIZATION: `medlem av Jehovas
  Vitner`, `tilhører Den norske kirke`. The distinction is between an organisation someone
  runs or works for and a belief someone holds.
- **Not** when the company appears only as a financial counterparty rather than an
  employer — a bank the subject owes money to (`Kreditbanken AS` as the creditor) is
  covered by FINANCIAL's own section and is not ORGANIZATION.
- **Not** a placeholder occupying the field without naming anything: `Privatperson`,
  `Ukjent`, `Not applicable`, `N/A`.
- A subject organisation's name is ORGANIZATION wherever it occurs in the document,
  including inside an EMPLOYMENT, FINANCIAL or CRIMINAL clause, where it nests.

**B32 — A named child's birth-year parenthetical is split out, unless the relation clause
already encloses it.** Where `Markus (f. 2005)` stands apart from the relation word, the
FAMILY_RELATION span stops before the name: tag the name PERSON and the year DATE_OF_BIRTH.
Gold and the slice split 35 such cases against 9. But where the clause enumerates the
children as part of the relation itself — `deler omsorgen for deres to barn, Magnus
(f. 2015) og Live (f. 2018)` — it stays one span, because splitting would fragment `to
barn, X og Y` and B4 cannot be applied without non-contiguous surgery.
- What is never right is a FAMILY_RELATION span with no relation word in it. `Martin (født
  2010)` alone is a PERSON and a DATE_OF_BIRTH; the relation is `to barn sammen`, and a span
  that omits it states no relationship at all. One such pair has been corrected.

**B33 — CRIMINAL and FINANCIAL absorb their elaborating parenthetical; B4 governs the
rest** (decided 2026-10-10 from gold practice: 237 gold CRIMINAL spans run through a
parenthetical, 43 stop before one). A parenthetical directly attached to a CRIMINAL or
FINANCIAL clause that elaborates the same offence or debt (case number, court, amount,
creditor, loan number) stays inside the span, with any identifier in it nested under its own
type: `tidligere dømt for bedrageri (sak nr. 2015/12345 ved Bergen Tingrett)`. A parenthetical
holding only a date or year is still split out under B4 (`dømt for bedrageri (2010)` →
CRIMINAL `dømt for bedrageri` + DATE_TIME `2010`), and for every other type B4 applies as
written.

**B34 — Regulatory breaches are not CRIMINAL unless framed as criminal** (decided
2026-10-10; old gold left about two thirds of case-specific breach findings untagged and almost all
boilerplate ones; the remaining 88 regulatory CRIMINAL spans in gold/slice were removed via
`data/v2_corrections.jsonl`). Weapons-law, customs, accounting-law and explicitly "illegal" acts count as framed. Administrative findings —
`brudd på dyrevelferdsloven`, `brudd på hygienereglene`, breaches of quarantine, permit,
labelling or storage rules, an expired licence — are untagged. They become CRIMINAL only when
the text frames them criminally: a police report, charge, conviction, criminal fine,
`politianmeldt`, or an act the text itself calls illegal, fraudulent or forged (`ulovlig
import`, `forfalsket`, `bedrageri`, `uregistrert våpen` stated as illegal). An illegal strike
is the exception: it is union activity, TRADE_UNION (B44).

**B35 — Small conventions** (decided 2026-10-10 from annotator questions):
- `Eier`/`Eieren` attached to a named person is EMPLOYMENT (B12); the name stays PERSON.
- A year range is one DATE_TIME span (`2021-2023`); a year list is one span per year
  (`2021`, `2022`, `2023` from `2021, 2022 og 2023`).
- Quotation marks printed around an organisation's name stay INSIDE the ORGANIZATION span, as
  the ORGANIZATION section says (`"Smak av Fjordene"`; gold: 174 spans with quotes vs 84 without).
  (Corrected the same day: a first draft of B35 said the opposite.)
- An 11-digit number after `f.` is NATIONAL_ID by shape (Identifier types), not DATE_OF_BIRTH.

**B36 — Evidential verbs are dropped like hedges** (decided 2026-10-10). A leading verb that
only reports how the fact came to light — `viste`, `viser`, `avdekket`, `tyder på`, `oppviser`
— is cut, as B1 cuts `virker`: `viste tegn på sykdom` → `tegn på sykdom`, `avdekket ulovlig
import av planter` → `ulovlig import av planter`. Gold had split on this (`avdekket` cut 33 times,
kept 8; `viste` cut 23, kept 24); this follows the majority and B1's "start at the fact". A main
verb that is itself the fact stays: `holdes i overfylte bur`, `mangler tilgang til vann`.
- A subject-first evidential frame goes with its subject (B1): `genetisk test viste anlegg for X` →
  `anlegg for X`. Participles are kept as part of the fact: `observert …`, `påvist …` (gold starts 16
  spans with `observert`).
- Evidential *noun* frames are not cut: `tegn på sykdom`, `indikasjoner på forfalskning` stay
  whole (gold keeps `tegn på` in 447 of 554 occurrences). Only the reporting verb before them goes.

**B37 — An outcome inside a parenthetical is still its own span (B3 over B33).** B33's
absorption covers the case number, court, amount and creditor; an outcome word in the same
parenthetical — `henlagt`, `frifunnet`, `ingen tiltale`, `ikke tiltalt` — is split out as its
own CRIMINAL span, as B3 requires for outcome clauses, without the brackets (`henlagt`, never
`(henlagt)`; gold 13:0). Gold splits 32 such outcomes and absorbs 14.
- `anmeldt for trusler (sak 2019/4521, henlagt grunnet bevisets stilling)` → CRIMINAL
  `anmeldt for trusler (sak 2019/4521` is NOT a valid span (B5); tag `anmeldt for trusler` and
  `henlagt grunnet bevisets stilling`, with `2019/4521` as CASE_NUMBER.

**B38 — A date with `kl.` and a time is one DATE_TIME span.** `27.10.2024 kl. 14:35` is one
span, as printed, running to the end of the time expression: a range (`kl. 14:35-15:10`),
seconds (`kl. 14:35:20`) and an hour-only time (`kl. 14`) are all inside. Gold does this 99 times with no contrary case.

**B39 — A bare kin noun is FAMILY_RELATION, named or not** (decided 2026-10-27 by the owner).
A kinship noun that refers to a person is a FAMILY_RELATION span on its own, with no name and
no clause around it: `datteren`, `barnet sitt`, `Ektefellens`, `to barn`, `sin mor`, `avdød
onkel`. This follows the `to barn` practice already in gold. B2 and B10 apply as usual: drop a
leading determiner (`en avdød onkel` → `avdød onkel`), keep numerals and quantifiers, and keep
a possessive that belongs to the kin phrase (`sin mor`, `deres to barn`, `barnebarna mine`,
`ektemannens`). Where a name follows, the longer span of FAMILY_RELATION's boundary rule still
applies (`ektefellen Astrid Knudsen`).
- Only a genuine kin reference to a person counts. Not tagged: a generic or category use
  (`terapiridning for barn med spesielle behov`, `klager fra foreldre`, `barna i barnehagen`);
  a word that only contains a kin word (`barnehage`, `faren for matforgiftning`); an animal's
  kin (`lammene gjemmer seg bak moren`); a negated or hypothetical mention (`ingen indikatorer
  på en partner`, `gift eller samboer` in a sentence denying either). A household's children
  with no stated tie to the data subject (`barna i huset`) are untagged.
- A collective is not a kin noun: a bare `familien` is untagged; `Familien Eriksen` stays
  FAMILY_RELATION as its section says.
- Where the kin noun already sits inside a span of a type that is exclusive with
  FAMILY_RELATION (MARITAL_STATUS, CRIMINAL, SEXUAL_ORIENTATION, HEALTH), that type keeps the
  characters. Inside any other span the kin noun is tagged on its own, nested
  (`ektemannens` inside ECONOMIC_STATUS `ektemannens økonomiske problemer`).

**B40 — A vague psychological finding about a person is HEALTH** (decided 2026-10-27). A
clause that states a person's own psychological, emotional or cognitive difficulty without
naming a diagnosis is HEALTH all the same: `utfordringer knyttet til sosial interaksjon og
emosjonell regulering`, `overarbeidet og stresset` said of an owner (B1 cuts the subject and
the hedge: `Eieren virker overarbeidet og stresset` → `overarbeidet og stresset`). Not
tagged: `personlige utfordringer` or `vanskeligheter` with nothing psychological in them; a
social circumstance (`isolert`, `ustabil oppvekst`); a demeanour observed at an inspection
(`fremsto utagerende`, BEHAVIORAL_PATTERN). An animal's stress was HEALTH already and does not
change.

**B41 — A placeholder value under a case-number label is still CASE_NUMBER** (decided
2026-10-27). `Saksnummer: 2024-0000`, `sak nr. 2021-00000`, `Saksnummer: [REDACTED]`: the
label decides the type (field-label authority) and a value that stands in for a number is
tagged as the number would be. An absence marker is not a placeholder value: `Deres ref: -`,
`(None provided)`, `(blank)`, `N/A` name no number and stay untagged.

**B42 — A URL is personal data only when it is tied to a named person** (decided 2026-10-27).
A personal page or profile is tagged URL (SOCIAL_MEDIA for a platform profile or handle). An
agency's website, a company site or a public page (`www.mattilsynet.no`, a shop's address) is
not tagged, the same test as SOCIAL_MEDIA. The test is whether the string, read alone, points
to a particular individual. This narrows the wording in `data/synthetic/taxonomy.json` (an
address tied to an organisation or a piece of evidence), which this document overrides.
**Owner ruling, 2026-11-24:** a person's profile on a platform (`linkedin.com/in/kari-nordmann`,
`github.com/knordmann`) is SOCIAL_MEDIA, never URL, with or without `https://` or `www.`. URL is
kept for a personal site that is not a platform profile (`karinordmann.no`).

**B43 — An organisation number written with `MVA` is TAX_ID** (decided 2026-10-27).
`963931972 MVA` is the VAT registration, a tax identifier, and is tagged as printed, `MVA`
included, even under an `Organisasjonsnummer` label. The same nine digits without `MVA` after
`Org.nr.:` stay ORG_NUMBER.

**B44 — An illegal strike is TRADE_UNION, not CRIMINAL** (decided 2026-10-27).
`deltok i ulovleg streik` and `mistenkjast for å ha organisert ein ulovleg streik gjennom
fagforeininga` are union activity. In Norway an unlawful strike is a breach of labour law
decided by Arbeidsretten, not a criminal offence, so B34's "an act the text itself calls
illegal" does not reach it. The whole clause is TRADE_UNION.

**B45 — Any word or phrase that announces a value is FIELD_LABEL, a non-PII type** (decided
2026-10-30, widened 2026-11-07). In `Fødselsnummer: 120378-12345` the value is NATIONAL_ID and the
word in front of it is a field label. The label is marked on its own, as `FIELD_LABEL`, so a model
learns to tell the two apart. FIELD_LABEL is **not one of the 59 types** and is **not personal
data**: a product never redacts it. It is a learned context signal, like the context words of a
rule-based detector, and it is kept out of the 59-type headline score and reported as its own row.

A label takes one of three forms. The first version of the rule knew only a closed word list in
form (a); the label before a colon is now an open set, and (b) and (c) are new.

- **(a) A label before a colon or a line break, from an open set.** Any short label (at most four
  words, starting with a capital letter or a known label word) that stands at the start of a field,
  directly before a colon or a line break, and in front of a value. The identifier and contact
  labels of the old list keep their special case: they are marked even when the value is masked,
  empty or malformed. Examples: `Telefon: 97512483`, `Postnummer: 5020`, `Mottatt: 17.10.2024
  14:35`, `Vår ref: 2024-10-27-0042`, `Kontaktperson hos Mattilsynet: Kari Nordmann`,
  `Våpenrelaterte hendelser: Anmeldt for ulovlig våpenbesittelse i 2021`, and a label alone on a
  line with the value on the next. The open set is bounded by the value: the label must announce a
  value that is itself a labelled span (or, for the identifier labels, a masked, empty or malformed
  one), and that value must end the field. A word that introduces a statement or a list is not a
  label (`Oppsummering: Berg har ...`, `Inspeksjonen omfattet: ...`, `Vi har observert:`), and a
  person's name in front of a colon is not a label (`Thomas Hansen: 050590-34567`).
- **(b) A message-header label.** The closed list `Fra` / `Frå` / `From`, `Til` / `To`, `Kopi` /
  `Cc`, `Sendt` / `Sent`, `Emne` / `Subject`, `Sendt per e-post til` / `Sent by e-mail to`, and
  `Dato` / `Date` when a value follows. A header label is marked with or without a colon:
  `Fra: Lars Olsen`, `Fra Lars Olsen Til Kari Nilsen`, `Emne: Betalingsavtale`, `Sendt per e-post
  til lars@x.no`, `Dato 27.10.2024`. Without a colon the value must be a labelled span that ends
  the header field. The word in running text (`Fra Oslo til Bergen`, `Til slutt`) is not a header.
- **(c) A cue in running text directly before a value**, when the cue names the value's kind:
  `organisasjonsnummer 898358356`, `registrert med 967037354 MVA`, `fødselsnummer 01019912345`,
  `telefon 912 34 567`, `kontonummer 1234.56.78901`, `e-post lars@x.no`, `sak nr. 2018-12345`.
  The cue is from a closed list of kind words (the identifier and contact words of the old list,
  plus `registrert med` before a tax identifier), only spaces or `nr.` / `no.` stand between the
  cue and the value, and the value is a labelled span of a type the cue names (`telefon` before a
  PHONE, not before a name). The span is the cue with its `nr.` / `no.` (`sak nr.`, `tlf. nr.`),
  without the value. A cue that does not name a kind is not a label (`oppga`, `identifisert med`),
  and neither is a cue followed by something else than its value.

Rules that hold for all three forms:
- **The span is the label text without the colon**, in the case the document uses it:
  `Fødselsnummer`, `E-post`, `Tlf.`, `Saksnummer`, `Org.nr.`, `Navn på varsler`, `Deres ref`,
  `Fra`, `organisasjonsnummer`. A bracket, bullet or quote in front of the label is not part of
  it: `(fødselsnummer: ...)` gives `fødselsnummer`.
- **The value span is unchanged**: it is the value only, never its label (the existing rule).
  FIELD_LABEL only adds spans. The value keeps whatever PII type this document would give it
  (B41: a placeholder under a case-number label is CASE_NUMBER); the label is marked either way.
  `Fødselsnummer: [sladdet]`, `Fødselsnummer: 4114 5323` and `Deres ref: -` are labelled in form (a).
- **Not marked:** a word that introduces a statement or a list rather than a value
  (`Oppsummering:`, `Konklusjon:`, `Vi har observert:`, `Mattilsynet vurderer det slik:`,
  `Inspeksjonen omfattet:`); a label whose value is a deliberately untagged identifier
  (`Referanse:`, `journalnummer:`, B20); a table header (out of scope for now); the same word in
  running prose with no value after it (`hans adresse er ukjent`).
- **One generic type, not one per PII type.** The value next to the label carries the PII type.
- **Nesting.** A label inside a longer label is not a second tag: `ref` inside `Deres ref`, and
  `til` inside `Sendt per e-post til`, are part of the longer label. The label strings of one
  document are distinct strings, like every other type; the tagger projection marks a string
  wherever a colon or line break follows it, or, for a header or cue string, wherever a value
  start follows after a space.
- Marked by `tools/field_labels.py` (the closed lists are its `IDENT`, `FIELD`, `HEADERS` and
  `_CUE_TYPES` tables, the open set its short-label test), then read by hand.

Examples: `Navn: Lars Kristian Olsen` → FIELD_LABEL `Navn`, PERSON `Lars Kristian Olsen`.
`Org.nr.: 987654321` → FIELD_LABEL `Org.nr.`, ORG_NUMBER `987654321`. `Fødselsnummer: 120378XXXXX` →
FIELD_LABEL `Fødselsnummer`, NATIONAL_ID `120378XXXXX`. `Deres ref: -` → FIELD_LABEL `Deres ref`, no
value span. `Fra: Lars Olsen` → FIELD_LABEL `Fra`, PERSON `Lars Olsen`. `Selskapet har
organisasjonsnummer 898358356` → FIELD_LABEL `organisasjonsnummer`, ORG_NUMBER `898358356`.
`registrert med 967037354 MVA` → FIELD_LABEL `registrert med`, TAX_ID `967037354 MVA` (B43).
`Ring på telefon 912 34 567` → FIELD_LABEL `telefon`, PHONE `912 34 567`. `Hun oppga sin
adresse` → nothing (no value). `Oppsummering: Berg har gjeld` → no FIELD_LABEL.

**B46 — A later mention of a labelled FINANCIAL fact spans the words that state it** (decided
2026-11-07; extended 2026-11-20 by the owner to every tier C type and to mentions before the fact). When a document has stated a financial fact and labelled it (`gjeld på 700 000 NOK`,
`utlegg i lønnen`), a later mention of the same fact still reveals it, and so it is tagged FINANCIAL
as well. The span is the words that state the fact in that sentence, not the bare noun and not the
sentence: `betalingsavtale for skulda`, `skulda er betalt`, `Betalingsavtale`, `Utlegget`. The
span follows B1 (it starts at the fact, not at its subject or a linking verb that only connects) and
B9 (no trailing punctuation), and it is its own span next to the first (B6: a restatement is its
own span).
- **Carries the fact**: `Betalingsavtale ble inngått i mai.` → FINANCIAL `Betalingsavtale`, and
  `Utlegget ble gjennomført.` → `Utlegget`. A word alone counts when it is the fact (`Utlegget`,
  `Betalingsavtale`), because the redacted first mention would otherwise leave the second readable.
- **Takes its predicate**: `Skulda er betalt.` → `skulda er betalt`, `det ble inngått
  betalingsavtale for skulda` → `betalingsavtale for skulda`. The words that state what happened
  to the fact are part of the span, because the predicate is what the sentence discloses
  (`betalt`, `avskrevet`, `under inndriving`).
- **Not a restatement:** a generic mention that states no fact of this person (`å skjule gjeld er
  et alvorlig lovbrudd`, `kravet til skikkethet`), the same word inside an earlier labelled span
  (nothing to add), or a word that refers to another type of fact.
- **Every tier C type** (owner, 2026-11-20): the same rule applies to a restated HEALTH, CRIMINAL,
  MEDICATION, IMMIGRATION_STATUS or other tier C fact (`Madoparen` after `står på Madopar 125 mg`),
  typed by the fact.
- **Mentions before the fact** (owner, 2026-11-20): a mention that comes before the labelled statement
  in reading order — a heading, a subject line (`Sv: Betalingsavtale`), an earlier message in a
  newest-first thread — is tagged the same way. It stays readable after redaction just like a later one.
- **Subject in the span** (owner, 2026-11-20): `skulda er betalt` keeps its subject because the subject
  noun itself carries the fact (`skulda`, `lånet`, `kravet`, `utlegget`). A subject that does not carry
  the fact (a person, a pronoun, `vi`) and a leading `har` are cut as B1 says.
- **Evaluative restatements** (owner, 2026-11-20): `økonomiske problemer` that restates a labelled debt
  is FINANCIAL (this rule); with no labelled financial fact behind it, it is ECONOMIC_STATUS.
- **Assessment paragraphs** (owner, 2026-11-20): under a heading such as `Mattilsynet vurderer det
  slik:` the heading stays untagged (B6), and the case-specific restatements inside the paragraph
  (what was found about this person's animals, this person's debt) are tagged by this rule.
- Not mechanical: a restatement is found by reading, not by a word list, so it is not applied by
  `tools/field_labels.py`.

**B47 — A consequence carries the fact** (decided 2026-11-07). A step that exists only because of
a sensitive fact reveals that fact when the fact itself is redacted, so it is tagged with the fact's
type. A reader who sees `krav om tvangssal av bilen` after a blacked-out debt knows there is an
unpaid debt, and can often work out the amount. The span is the words that state the step, by the
same boundary rules as the type (B1, B9); it is its own span next to the fact (B6).
- **FINANCIAL**: `krav om tvangssal av bilen`, `utlegg i lønnen`, `lønnstrekk`, `inkassovarsel`,
  `betalingsavtale`, `tvangsauksjon`, `gjeldsordning`.
- **CRIMINAL**: `soning`, `prøveløslatelse`, `besøksforbud`, `pågripelsen`, `erkjente ikke straffskyld`,
  `varetektsfengslet`, `samfunnsstraff`.
- **HEALTH**: a sick-leave period tied to the person (`sykmeldt i 12 uker`), `arbeidsavklaringspenger`,
  `innleggelsen`, `rehabiliteringsoppholdet`; DISABILITY, IMMIGRATION_STATUS and the other tier C
  types the same way (`hjelpestønad`, `utvisningsvedtaket`).
- **Negated or conditional mentions of a labelled fact** are tagged too when they still point at it
  (`depositumet er ikke innbetalt`, `dersom skulda ikke blir betalt`): the fact is readable from them.
- **Warned sanctions** (owner, 2026-11-20): a warning of what may follow is tagged when it is tied to
  this person's labelled fact (`dersom pålegget om å utbedre hundegården ikke følges, vil forholdet
  bli politianmeldt`). A standard sanctions paragraph that any letter of the kind carries
  (`Brudd på pålegg kan medføre tvangsmulkt eller politianmeldelse.`) is not tagged.
- **Treatment after a labelled diagnosis** (owner, 2026-11-20): a named drug or dose is MEDICATION
  (`står på Madopar 125 mg`); procedures, therapy, admissions and follow-up appointments are typed by
  the fact (HEALTH: `operert i kneet`, `timane hos psykologen`).
- **Benefits stated as income** (owner, 2026-11-20): `mottar 60 prosent uføretrygd`, `arbeidsavklaringspenger
  på 21 000 kr i måneden` are FINANCIAL (see the FINANCIAL section); a benefit named only as a step,
  with no income framing (`søkt om arbeidsavklaringspenger`), is typed by the fact.
- **Only steps specific to the fact.** Generic case words are never tagged (`saken`, `vedtaket`,
  `behandlingen`, `klagen`, `møtet`), nor a step any case could have. When in doubt, ask: would a
  reader of the redacted document learn the sensitive fact from this words alone? If not, leave it.
- Not mechanical; found by reading.

**B31 — A same-sex relationship is SEXUAL_ORIENTATION when the text states it** (narrowed
2026-10-10 by the owner). GDPR Art. 9 covers "sex life *or* sexual orientation", so a pairing the
text itself shows to be same-sex discloses orientation without a label: a male subject's
`tidligere forhold til en mann ved navn Lars Johannessen`, `homoseksuelt forhold`. `registrert
partnerskap` is a civil status (MARITAL_STATUS) and `registrert partner` a relationship noun
(FAMILY_RELATION) — neither states orientation by itself. **The partner's gender is never inferred from a first
name.** `gift med Per Hansen`, `Hans samboer, Kristian Bjørnstad`, `i et forhold med Bjørn Hansen`
stay MARITAL_STATUS (status word: gift, samboer, samboerskap, separert, skilt, partnerskap) or
FAMILY_RELATION (relationship noun: forhold, samboerforhold, partner, ektefelle, skilsmisse), even in a document that states the
subject's orientation elsewhere — that statement is tagged on its own. Old gold and slice used
MARITAL_STATUS for name-only pairings in over 100 cases; 17 name-inferred SEXUAL_ORIENTATION spans
there and 84 in gold2/slice2 were retyped to match.
- **The test is the partner's gender against the subject's, stated in the text.**
  `Hun ... er i et forhold med en mann` is opposite-sex and stays FAMILY_RELATION.
- Open relationships and polyamory (`lever i et åpent forhold`) are sex-life facts and stay
  SEXUAL_ORIENTATION regardless of gender.
- Where both types would reach a clause that does state a same-sex pairing, SEXUAL_ORIENTATION
  takes it per the precedence table, with any partner name nested as PERSON.

**B30 — A shortened name is its own PERSON span.** Once `Lars Magnus Olsen` is tagged, a
later `Lars Olsen` is tagged too. It is not the bare sub-token case -- a substring of a name already tagged, which is left
untagged (settled convention, see PERSON) -- because it is
not a substring of the full name — it is a different surface string, exactly as with the
honorific forms in B21. Gold and the slice split 14 to 12 on this before it was written
down, so there was no convention to preserve; the 12 misses are normalised.
- This does **not** reopen the bare-surname case. `Halvorsen` alone, after
  `Bjørnar Halvorsen`, stays untagged: it *is* a substring, and gold is unanimous at 0/743.

**B29 — The reporter's own address is ADDRESS.** `Jeg bor i nabohuset (Granveien 14)`,
`Jeg bor i nabobygget (Furulundveien 29)`. ADDRESS is not scoped to the document's
primary subject: the reporter is an identifiable person and this is their address. Gold and
the slice tag it 6 times against 1, and the exception was a miss. This is the same
reasoning as B26, where the reporter's own occupation is EMPLOYMENT.

**B28 — Concealment of income is CRIMINAL without an enumerated offence noun.**
`forsøk på å skjule inntekter for skattemyndighetene`, `skjule inntekter fra beskatning`,
`manipulert regnskapet for å redusere skattebelastningen` all assert intent to evade, which
is the offence, and gold tags this shape 13 times against 1. Do not require one of the
listed nouns (`skatteunndragelse`, `forfalskning`, `bedrageri`) to appear.
- The line is asserted intent, not irregularity. `uriktige opplysninger i skattemeldinger`
  and `uoverensstemmelser i regnskapet` state a discrepancy that may be error, and stay
  FINANCIAL or untagged.

**B27 — `X's økonomiske situasjon` keeps its noun phrase.** B1 drops a subject, but here
the subject *is* the disclosed fact, which is the B17 case: tag
`Lothbroks økonomiske situasjon er svært anstrengt`, not the bare adjective
`svært anstrengt`. Measured across gold and the slice, the noun phrase is kept 38 times and
dropped 8. Keep a possessive or genitive name where it is adjacent, as gold does in
`hans økonomiske situasjon er svært anstrengt`.
- This does not extend ECONOMIC_STATUS to every subject-initial sentence. Hardship stated
  without that noun phrase still follows B1: `sliter økonomisk`, `økonomiske problemer de
  siste årene`.

**B24 — A relationship with a minor is CRIMINAL, not SEXUAL_ORIENTATION.** The
disclosed fact is a criminal matter, and the parties' genders are beside the point. Gold
tags it this way three times (`involvert i en offentlig skandale knyttet til et forhold med
en mindreårig`, `pågående etterforskning knyttet til seksuelle overgrep mot mindreårige`)
against one contrary reading, which has been corrected. Where the same document also states
an orientation, that stays its own SEXUAL_ORIENTATION span -- A015 carries `åpent homofil`
and the scandal clause separately, and they do not merge.
- A refusal to disclose orientation discloses nothing and is untagged per B7:
  `har nektet å oppgi informasjon om sin seksuelle orientering` is not SEXUAL_ORIENTATION,
  and neither is `min seksuelle legning er privat og irrelevant`.

**B26 — The reporter's own occupation is EMPLOYMENT.** The interview template asks
`Har du et yrke eller en spesiell rolle som Mattilsynet bør vite om?`, and a substantive
answer is tagged: `utdannet sykepleier`, `jobber for tiden i en dyrebutikk`, `utdannet
veterinærassistent`, `pensjonert lærer`. Gold tags 51 such answers against 2. This does not
conflict with B19's exclusion of an incidental organisation -- that rule is about a company
name appearing in passing, while this is the person's own stated role, and two annotators
read the tension the same way before it was written down.
- A bare `Nei` or `Ingen` answers nothing and is untagged.
- Tag the role clause, not a standalone organisation name inside it.

**B25 — An address makes the subject of an allegation identifiable; nothing does not.**
CRIMINAL, and the other types that attach to a natural person, need a data subject.
Under GDPR Art. 4(1) that subject may be identified *indirectly*, so a specific address is
enough even when the owner field is a placeholder: a report naming
`Navn pa dyreeier eller virksomhet: Uklar` but `Adresse: Nedre Ila 47` supports tagging
`mistenker organisert virksomhet`. A report with a placeholder owner *and* a placeholder
address (`Adresse: Ukjent, mistenkes a vaere et lagerlokale i et industriomrade`) identifies
nobody, and its allegations stay untagged.
- **The address need not be in the `Adresse:` field.** A placeholder owner *and* a
  placeholder address field can still be accompanied by a specific address used as a
  landmark — `observert aktivitet i skogen bak Granåsveien 12`. That is a location
  identifier under Art. 4(1) and the allegations are tagged. The Extraction-not-
  summarisation section's `Mistenker organisert kamphundaktivitet` example is about
  where a span starts and stops, not about whether a data subject exists; do not read
  it as licensing a tag that this rule would otherwise exclude.
- The reporter and the receiving officer being named does not help. They are not the
  accused, and their presence cannot make an unnamed third party identifiable.
- **This rule is about identifying a natural person, and does not override B16.** Where the
  conduct belongs to an *organisation*, B16 governs and still requires a named principal;
  a commercial address does not substitute for one. A shop at `Storgata 42` relabelling
  expired dairy, with only the reporter and the intake officer named, stays untagged. The
  contrast with `Nedre Ila 47` is that a residential address is where a natural person
  keeps animals, while a business address identifies the business.
- **Animal-welfare facts are unaffected.** HEALTH does not require a human subject, so
  `alvorlig mishandling og skader` is tagged in both documents regardless.
- Two annotators reached opposite verdicts on these two documents and both were right; the
  fact patterns differ. This rule records the distinction so the next one does not have to
  rediscover it.

**B20 — An identifier is typed by what it identifies and who issued it, not by its shape.**
The 17-type spec had one GOV_ID type; v2 splits it into thirteen, and adds identifier types
for private issuers that used to have no home. Read the label in front of the value first —
the shapes collide (a `Førerkortnummer` can be 11 digits, exactly like a fødselsnummer) —
and fall back to shape only when there is no label. The full label-to-type table is in the
"Identifier types" section.
- **Public-authority identifiers** keep the issuer test: a number a public authority issued
  is tagged whatever the field is called — `Førerkortnummer` is DRIVER_LICENSE, `Passnummer`
  PASSPORT, `Oppholdstillatelse nr.` VISA_NUMBER, `HPR-nummer`/`Autorisasjonsnummer`
  MEDICAL_LICENSE, alongside NATIONAL_ID, ORG_NUMBER and CASE_NUMBER.
- **Private identifiers** are tagged only where v2 names a type for them: `Kontonummer` and
  `lånenummer` are BANK_ACCOUNT, `Polisenummer`/`Skadenummer` INSURANCE_NUMBER,
  `Studentnummer` STUDENT_ID, an IMEI or a device serial DEVICE_ID. Everything else stays
  untagged, as before: `journalnummer` and `pasientjournal` (a hospital's internal record),
  `medlemsnummer` (a private association's), `våpennummer`/`serienummer` (a manufacturer's
  serial on the weapon itself). The test is whether v2 has a type for the identifier, not
  whether it identifies a person — a hospital record number does identify someone, and is
  still untagged.
- **A firearms card or weapon licence is FIREARMS_LICENSE; a fishing vessel's registration
  mark is VESSEL_REGISTRATION.** Both are state-issued and identify the holder or owner:
  `Våpenkortnummer HG12345`, a weapon's `Lisensnummer`, a rifle's `registreringsnummer` in
  the state firearms register, a fiskefartøy's `reg.nr. SF-4278`. Tag the number alone. B20
  used to make both GOV_ID; v2 first had no home for them, and the owner added the two types
  on 2026-10-08 (24 spans in gold and the slice). Never LICENSE_PLATE.
- **A vehicle registration number is LICENSE_PLATE and is tagged as its own span.** The
  state assigns it and it identifies the registered keeper: `registreringsnummer DK 45778`,
  `Registreringsnummer: OS78945`, `reg.nr. BT 12345`. Tag the plate alone — never absorb it
  into the surrounding vehicle description, and never extend the span to cover the label
  word. `registreringsnummer` is generic, so the registered *object* decides: a car's is
  LICENSE_PLATE, a rifle's is FIREARMS_LICENSE and a fishing vessel's is VESSEL_REGISTRATION.
- Shape alone does not decide it. `AB12345` is a rifle serial and `HG12345` a firearms card
  number; both share the two-letters-five-digits form and go opposite ways: the serial is a
  private mark and untagged, the card is FIREARMS_LICENSE.
- `Referanse:` remains untagged regardless: it is the agency's own intake routing, not an
  identifier of a person.

**B21 — Honorific + surname is PERSON; the genitive `-s` is not part of the name.**
`Fru Olsen`, `Herr Hansen`, `Mr. Olsen`, `Dr. Eriksen` are all PERSON, whether or not the
same person's full name is tagged elsewhere in the document — the surface form differs, so
this is not the bare sub-token case (a substring of a name already tagged, left untagged). Measured before this rule was
written, gold tagged the form 65 times and missed it 16, with `Herr` carrying 10 of the 16;
those 16 have been normalised. A genitive occurrence is tagged in its bare form only
(`Fru Hansens personlige omstendigheter` → `Fru Hansen`), matching PERSON's general
treatment of possessives, which is unanimous at 31-0 across the gold set.


**B22 — Intoxication is typed by what the document asserts.** A named clinical condition
(`alkoholmisbruk`, `rusproblem`, `alkoholpåvirket tilstand`) is HEALTH; an offence
(`fyllekjøring`, `promillekjøring`) is CRIMINAL; recurring conduct with no clinical
term and no offence (`beruset ved flere anledninger`) is BEHAVIORAL_PATTERN. Gold splits
18 / 17 / 4 across those three readings, and the split follows this test rather than any
single keyword. HEALTH's own positive example `alkoholpåvirket tilstand` and the
HEALTH x BEHAVIORAL_PATTERN exclusivity note previously disagreed about this.
- **A dependency noun is always HEALTH, including when hedged or merely suspected.**
  `rusmisbruk`, `rusproblem`, `alkoholmisbruk`, `alkoholproblem` — and equally
  `mulig rusproblemer`, `tegn til rusmisbruk`, `eierens tilsynelatende alkoholproblem`.
  Measured across gold and the slice this is 21 HEALTH to 1, with no CRIMINAL
  at all. The removed-types table previously listed `mistenker rusmisbruk` as
  suspicion-of-crime phrasing; that entry was wrong and has been struck, since suspected
  dependency is a health matter and not an alleged offence.
- BEHAVIORAL_PATTERN therefore takes only conduct with no dependency noun in it:
  `beruset ved flere anledninger`, `observert ruset i hagen`.

**B23 — A case number takes its authority with it, preposition or not.** `2018-12345 Oslo
Tingrett`, `2019/12345 ved Bergen Politistasjon`, `18/00345 ved Ålesund Tingrett` and
`12-2017/0035, Nordland Tingrett` are all one CASE_NUMBER span. The rule's examples were all
juxtaposed, which two annotators read as limiting it to that shape and so emitted the bare
number wherever `ved`, `hos` or `i` intervened. Gold includes the authority in 46 spans and
uses the bare number in 0, so the connecting word makes no difference: extend the span to
the end of the authority name. **A comma counts as a connector too** — `2010-12345, Oslo Tingrett`, `saksnummer 2018-23456` following `dom i Stavanger Tingrett,`. Two annotators split on the comma form specifically; gold includes the authority in 15 such spans against 7 bare, and those 7 predate this rule and are fixed.
- **The rule extends forward only.** Where the authority *precedes* the number — `dom i Stavanger Tingrett, saksnummer 2018-23456` — tag the bare number. Gold does this 12 times against 2, and the asymmetry has a reason: `2018-12345 Oslo Tingrett` is one noun phrase, while a preceding authority belongs to the earlier verb (`dom i ...`) and pulling it in would swallow a separate fact. The 2 contrary spans are trimmed.

---

## Taxonomy

59 types in three tiers, from `data/synthetic/taxonomy.json` (version 2). Tier A is
mechanical — an identifier recognisable by label and shape. Tier B is a contextual value —
a name, place or demographic value read from context. Tier C is a judgement clause, most of
them GDPR Art. 9 or 10 special categories. The last column counts spans in `data/gold_v2/`
and `data/slice_v2/` (1,400 documents) after migration; a zero means the type has not yet
been annotated on this corpus or does not occur in it (see Open questions).

**Tier A — mechanical identifiers (30)**

| Type | GDPR | One-line definition | Spans in gold+slice v2 |
|---|---|---|---|
| BANK_ACCOUNT | — | A bank account or loan-account number (`Kontonummer`, `lånenummer`), tagged when the span is the number itself. | 3 |
| CASE_NUMBER | — | A police, court, or agency case/reference number (saksnummer, sak nr., Vår ref/Deres ref when populated). | 1,586 |
| CREDIT_CARD | — | A payment card number (typically 16 digits, sometimes grouped in 4s) or its expiry/CVV when directly attached. | 0 |
| CRYPTO | — | A cryptocurrency wallet address or exchange account identifier tied to a named person. | 0 |
| DATE_OF_BIRTH | — | A calendar date or year stated as someone's birth date — the date after `f.`, `født` or `Fødselsdato:`, or the year in `Markus (f. 2005)`. | 470 |
| DEVICE_ID | — | A hardware/device identifier (IMEI, MAC address, serial number of a personal device) tied to a named person. | 0 |
| DRIVER_LICENSE | — | A driver's licence number (Førerkortnummer), a public-authority-issued identifier per B20. | 9 |
| EMAIL | — | A complete local-part@domain email address. | 1,316 |
| FAX_NUMBER | — | A fax number under a "Faks:"/"Fax:" label. | 0 |
| FIREARMS_LICENSE | — | A firearms card or weapon licence number issued by the police, identifying the licence holder. | 18 |
| IBAN | — | An International Bank Account Number for a named person or organisation's account. | 0 |
| IDENTITY_CARD | — | A national identity card number issued by a public authority (politiet), per B20's issuer test. | 1 |
| INSURANCE_NUMBER | — | An insurance policy/claim number issued by a private insurer. | 0 |
| IP_ADDRESS | — | An IPv4 or IPv6 address tied to a named person's device or session. | 0 |
| LICENSE_PLATE | — | A road vehicle's registration number, tagged alone (B20). A weapon's or a vessel's registration is not a licence plate. | 14 |
| MEDICAL_LICENSE | — | A healthcare professional's authorisation/licence number issued by a public health authority (Helsedirektoratet). | 0 |
| MILITARY_ID | — | A Forsvaret (Norwegian Armed Forces) service/ID number, government-issued per B20. | 0 |
| NATIONAL_ID | — | Fødselsnummer or D-nummer: an 11-digit Norwegian national identity number. | 1,069 |
| ORG_NUMBER | — | Organisasjonsnummer: a 9-digit Norwegian organisation number (not when written with `MVA`, B43). | 679 |
| PASSPORT | — | A passport number, issued by the police (a public authority), per B20. | 7 |
| PASSWORD | — | A credential string (password, PIN, access code) attributed to a named person. | 0 |
| PHONE | — | A Norwegian telephone number under a Telefon/Tlf/Telefonnummer label. | 1,372 |
| POSTAL_CODE | — | The bare 4-digit Norwegian postal code, exactly as printed. | 1,479 |
| SOCIAL_MEDIA | — | A social media handle, profile URL, or platform username tied to a named person. | 0 |
| STUDENT_ID | — | A student identification number issued by an educational institution. | 0 |
| TAX_ID | — | A taxpayer identification number issued by Skatteetaten (a public tax authority), per B20, including an organisation number written with `MVA` (B43). | 3 |
| URL | — | A web address tied to a named person (B42); a generic or organisational web address is not tagged. | 0 |
| USERNAME | — | A login/account username distinct from a full email address, tied to a named person. | 0 |
| VESSEL_REGISTRATION | — | A fishing vessel's or boat's registration mark, identifying the registered owner. | 6 |
| VISA_NUMBER | — | An immigration visa/residence-permit number issued by UDI (a public authority), per B20. | 0 |

**Tier B — contextual values (13)**

| Type | GDPR | One-line definition | Spans in gold+slice v2 |
|---|---|---|---|
| ACADEMIC_RECORD | — | A named person's educational credential, degree, grade, or enrolment status at a specific institution. | 0 |
| ADDRESS | — | The Norwegian street-address portion of a location: street + house number, optional suffix/qualifier. | 1,692 |
| AGE | — | A person's or animal's age stated in years (`43 år gammel`, `13 år`, `5-årig`), when not already inside another tagged clause. | 1 |
| ANIMAL_INFO | — | The noun phrase identifying which living animal(s) a document is about — species or breed, count, and a pet's name — not the animal's condition. | 0 |
| DATE_TIME | — | Any explicit calendar date and/or clock time as printed, standalone or attached to an event/record. | 2,718 |
| EMPLOYMENT | — | A named person's occupation, job title, professional role or business ownership position, with any directly attached employer phrase. A bare organisation name is ORGANIZATION. | 1,216 |
| FAMILY_RELATION | — | A clause naming a kinship or intimate-partnership relationship between the data subject and another individual. A civil-status word (`gift`, `samboer`, `skilt`) with no kinship noun is MARITAL_STATUS. | 1,055 |
| GENDER | — | A person's stated biological sex or gender marker as a plain demographic field value (e.g. "Kjønn: Mann"). | 0 |
| LOCATION | — | A named place broader than a street address — country, county, municipality, city, village, named farm-as-place, or a public institution or venue used as a place. | 0 |
| MARITAL_STATUS | — | A person's civil status (`gift`, `samboer`, `skilt`, `separert`, `ugift`, `enke`), with any partner named in the same clause. | 370 |
| NATIONALITY | — | A person's stated nationality, the nationality alone (`polsk`, never `polsk statsborger`). | 0 |
| ORGANIZATION | — | The name of an organisation that is a subject of the document: the entity under inspection, or the workplace of a named subject (B19). | 776 |
| PERSON | — | The full referring expression for one identifiable, named human being — given name(s) + surname, plus any directly-adjacent honorific. | 3,635 |

**Tier C — judgement clauses (16)**

| Type | GDPR | One-line definition | Spans in gold+slice v2 |
|---|---|---|---|
| AGE_INFO | — | A clause where a person's age is itself the sensitive fact — vulnerability due to being a minor, elderly, or age-linked capacity — beyond a bare age numeral. | 0 |
| BEHAVIORAL_PATTERN | — | A clause describing a recurring or characteristic pattern of conduct performed by an identified natural person (never an animal's own conduct). | 722 |
| BIOMETRIC_DATA | Art. 9 | A clause disclosing biometric data used or intended for unique identification of a natural person (fingerprint, facial/iris scan, voice/gait pattern used as an ID method). | 0 |
| CRIMINAL | Art. 10 | A clause naming a conviction, sentence, criminal charge, formal accusation, police report, or investigator-stated suspicion of a specific criminal offense against an identified person. | 3,673 |
| DISABILITY | Art. 9 | A clause stating or strongly implying a physical or cognitive disability of a named person. | 0 |
| ECONOMIC_STATUS | — | A subjective, evaluative characterization of a person's or organization's overall financial condition, with no attached number, account, or named instrument. | 501 |
| ETHNICITY | Art. 9 | A clause disclosing a named person's racial or ethnic origin, stated neutrally in bureaucratic register. | 0 |
| FINANCIAL | — | A concrete, verifiable financial fact: a specific amount, account/loan/case number, named creditor or bank, or a specific named debt instrument. | 807 |
| GENETIC_DATA | Art. 9 | A clause disclosing genetic data about a named person (a DNA/genetic test result or a stated hereditary condition confirmed by genetic testing). | 0 |
| HEALTH | Art. 9 | A clause stating or strongly implying a medical condition, diagnosis, symptom or treatment — of a human or, in the animal-welfare threat model, of an animal whose condition evidences owner negligence. A named disability is DISABILITY and a medication fact is MEDICATION. | 8,420 |
| IMMIGRATION_STATUS | — | A clause disclosing a named person's immigration, residence, or asylum status. | 0 |
| MEDICATION | Art. 9 | A medication or treatment tied to a named person, as its own fact distinct from the diagnosis it treats. | 93 |
| POLITICAL | Art. 9 | A clause stating that an identified person holds, has stated, or is affiliated with a political party, movement, or opinion. | 802 |
| RELIGIOUS_BELIEF | Art. 9 | A clause stating or disclosing a named person's religious or philosophical belief or affiliation. | 87 |
| SEXUAL_ORIENTATION | Art. 9 | A clause stating, disclosing, or credibly alleging a named individual's sexual orientation, gender identity, or GDPR-Art.-9 'sex life' fact. | 549 |
| TRADE_UNION | Art. 9 | A clause disclosing a named person's trade union membership or organising activity. | 0 |

### Removed types

Two types that existed in earlier drafts of this schema are cut entirely. Neither appears in the taxonomy above, and neither should be re-labeled going forward. The first draft of the v2 taxonomy reinstated both (59 types); the project owner dropped them again on 2026-10-08 ("no need"), keeping the reasoning below.

**CONTEXT_SENSITIVE — cut (23,621 spans dropped).** This type had no positive membership test and behaved empirically as a dumping ground rather than a class: 3,345 presence conflicts (the highest of any type measured — worse than CRIMINAL's 2,015 and POLITICAL's 859 combined) and 338 type migrations spread across 11 different destination types. A keyword-bucket audit of its spans (buckets are non-exclusive, so they do not sum to 100%) shows no single category anywhere close to a majority: animal/disease content 10.6%, weapon mentions 9.9%, financial-crime words 7.6%, criminal-suspicion language 5.7%, bare organisation/business names 3.9%, political/organisation-affiliation words 1.5%, pure administrative form fields 0.4%. No category exceeds roughly 11% of the type's own content, confirming it is a dumping ground rather than a coherent class. It was also never wired into the training config (`entity_types`), so relabeling it would have produced zero training signal even before this cut. Its content is redistributed as follows, with each destination rule fully specified in that type's own section:

| Former CONTEXT_SENSITIVE content | New home |
|---|---|
| Suspicion-of-crime phrasing (`muligens ulovlig spillvirksomhet`, weapon possession, financial-fraud phrasing) | CRIMINAL |
| Political/organisation affiliation with a stated membership verb | POLITICAL |
| A person's own conduct/pattern (aggression, drinking, neglect performed by a named person) | BEHAVIORAL_PATTERN |
| Animal disease, animal physical condition, animal-only behaviour, and administrative metadata (Fylke/Kommune/Referanse/Poststed values, bare organisation names) | **not tagged at all** under the 17-type spec. In v2 the Fylke/Kommune/Poststed place names are LOCATION and a subject organisation's name is ORGANIZATION, each by its own section; `Referanse:` stays untagged — this is a distinct pool of spans from HEALTH's own animal-condition content (see HEALTH below); it is dropped, not migrated |
| A genuine "other sensitive fact" with no home in the remaining types | **drop, do not tag** — a spec that cannot state a positive rule for a residual case must not force an annotation |

**IDENTIFIABLE_IMAGE — cut (15,016 spans).** An earlier draft recommended cutting this type but justified it with an incorrect statistic, claiming 98.6–99.9% of spans matched a fixed animal-attachment template with a small (~9-span, 0.06%) genuine minority of person-depicting images worth preserving elsewhere. That specific claim does not hold up: the verified match rate against the animal-attachment template is only 55.2%, not 98.6–99.9%. The type is still cut, but for the correct reason, verified directly against the corpus: **these spans are overwhelmingly generic attachment references that identify nobody**, not narrowly a single template. The most common spans are `bilder av dyrene` (560×), `bilder og video av dyrene` (462×), `bilder` (395×), `bilder av hunden` (366×), `video tatt fra offentlig vei` (198×), and `video` (110×) — none of these disclose an identifiable person's likeness. A separate, targeted check specifically for person-referencing spans (candidates like a described photo of a named individual, or a social-media profile pointer) found **zero genuine hits** in the corpus. There is accordingly no minority worth preserving under any type, and nothing to fold into another type — the entire population is dropped.

---

## Cross-type precedence and overlap

### Precedence chains (same characters, choose one type when clauses compete for it)

- **Financial-crime cluster: CRIMINAL > FINANCIAL > ECONOMIC_STATUS.** Whenever a clause's head word/phrase names a criminal offense (`skatteunndragelse`, `forfalskning av skatte*`, `svindel`, `bedrageri`, `unndragelse`, `hvitvasking`, `underslag`), tag the whole clause CRIMINAL and nothing else on those characters. A bare offense noun is sufficient on its own — **no accompanying accusation/conviction verb is required.** A quantified amount standing separately in the same sentence, outside the offense-naming clause, still gets its own independent FINANCIAL span (e.g. "dømt for skatteunndragelse. Gjelden hans er 550 000 NOK" → `skatteunndragelse` = CRIMINAL, `550 000 NOK` = FINANCIAL, two spans). Below CRIMINAL, FINANCIAL wins over ECONOMIC_STATUS whenever a number, named creditor, or named instrument is present; ECONOMIC_STATUS is reserved for pure evaluative judgement with none of those. See the CRIMINAL, FINANCIAL, and ECONOMIC_STATUS sections for the full evidence and boundary rules.
- **Identifier types vs. FINANCIAL for a bare number:** FINANCIAL wins when the number is explicitly a monetary amount; the identifier type wins when the number is explicitly a fødselsnummer/case/account-style reference with no currency unit attached.
- **PERSON > EMPLOYMENT** for the name portion of any "Dr. `<Name>`" construction — EMPLOYMENT only ever owns the title/role words, never the name.
- **POLITICAL > EMPLOYMENT** for candidacy/elected-office spans (`kandidat til kommunestyret`).
- **EMPLOYMENT > FAMILY_RELATION** specifically for `forretningspartner` (business partner) — always employment, never kinship.
- **CRIMINAL > FAMILY_RELATION** for domestic-violence/legal-sanction vocabulary (`vold i nære relasjoner`, `besøksforbud`) even inside a sentence that also describes a family relationship.
- **CRIMINAL > SEXUAL_ORIENTATION** for `seksuell trakassering` and similar criminal-behaviour terms.
- **SEXUAL_ORIENTATION > FAMILY_RELATION** when a clause contains both a relationship noun and an orientation adjective in one phrase (`lesbisk forhold`, `homofilt forhold til Lars Olsen`) — tag the entire clause SEXUAL_ORIENTATION only.
- **The specific v2 child type wins over its parent** on the same characters: MARITAL_STATUS over FAMILY_RELATION for a civil-status clause with no kinship noun; MEDICATION and DISABILITY over HEALTH for a named person; DATE_OF_BIRTH over DATE_TIME for a birth date; the identifier types and BANK_ACCOUNT/IBAN/CREDIT_CARD/CRYPTO over FINANCIAL when the span *is* the identifier. A longer FINANCIAL clause that merely contains an account number stays FINANCIAL, with the number nested.
- **ORGANIZATION > LOCATION** for a subject organisation that is also a place (a farm, a school).
- **NATIONALITY > LOCATION** for a country stated as a person's citizenship or origin.
- **SEXUAL_ORIENTATION > MARITAL_STATUS** under B31, exactly as over FAMILY_RELATION.
- **Field-label wins over digit-shape** throughout the identifier types (see Additional mechanical rules above) — this is how NATIONAL_ID, ORG_NUMBER, CASE_NUMBER, PHONE, BANK_ACCOUNT (Kontonummer), POSTAL_CODE, and DATE_TIME are told apart when a bare digit string could shape-match more than one of them.

### Nesting (same characters legitimately carry two types)

- **PERSON nests inside FAMILY_RELATION.** When a FAMILY_RELATION clause names a person in full (given name + surname), that name is separately tagged PERSON on the same characters (94.0% of the corpus's own FAMILY_RELATION+name spans already do this). Exception: a bare surname attached to "Familien" (`Familien Eriksen`) is not additionally tagged PERSON, because it names a household, not one identified individual.
- **POSTAL_CODE nests inside ADDRESS — but only field-conditionally.** When the 4-digit postal code is physically written inside an "Adresse:" field's own value (`Fjellveien 12, 8300 Svolvær`), the whole clause is ADDRESS and the 4 digits are additionally, separately tagged POSTAL_CODE. This nesting does **not** happen on a standalone "Poststed: NNNN By" field — there, the 4 digits are POSTAL_CODE and the city name is LOCATION, side by side, and nothing is ADDRESS. See the ADDRESS and POSTAL_CODE sections for the full field-conditioned rule.
- **CASE_NUMBER nests inside CRIMINAL — not adjacent.** When a case/docket number is directly attached to a criminal-record clause, the CRIMINAL span runs through the number rather than stopping before it, and the number is additionally, separately tagged CASE_NUMBER on the same characters. Example: for "dømt for bedrageri i sak 12345/2018", CRIMINAL = `dømt for bedrageri i sak 12345/2018` (the whole clause) and CASE_NUMBER = `12345/2018` (nested). This is a deliberate double-tag, confirmed as final by the project owner, overriding an earlier draft's "stop before the number" adjacency rule. CASE_NUMBER still owns the number's *own* type identity when no criminal-record clause surrounds it at all: `12345/2018` on its own, with no accusation/conviction language nearby, is GOV_ID (now CASE_NUMBER) 117 times vs. CRIMINAL 2 times in the corpus. See CRIMINAL §Overlap policy and Precedence for the worked example.
- **Identifier types also nest inside FINANCIAL** full-clause spans on the same basis (e.g. a case/reference number inside a debt-description clause) — this resolves 32 CRIMINAL and 31 FINANCIAL historical "type migrations" that were really annotators picking only one of two valid simultaneous tags.
- **LOCATION nests inside ADDRESS** (the city) and inside a narrative clause that names a place (`innlagt på Haukeland universitetssykehus`). It never nests inside CASE_NUMBER or inside an organisation's own name.
- **ORGANIZATION nests inside EMPLOYMENT, FINANCIAL and CRIMINAL** when the subject organisation is named inside the clause (B19).
- **PERSON nests inside MARITAL_STATUS** exactly as inside FAMILY_RELATION (`gift med Astrid Olsen Åsberg`).
- **AGE never nests.** An age inside a FAMILY_RELATION, AGE_INFO or ANIMAL_INFO span stays in that span only.
- **PERSON nests inside SEXUAL_ORIENTATION** clauses that name a partner (`homofilt forhold til Lars Olsen`, `i et forhold med Karianne Nilsen`) — the name is separately PERSON while the whole clause stays SEXUAL_ORIENTATION.

### Mutually exclusive (same characters carry exactly one type, never two)

- HEALTH and BEHAVIORAL_PATTERN — pick HEALTH only when a named clinical/diagnostic term is present; otherwise BEHAVIORAL_PATTERN.
- HEALTH and FAMILY_RELATION — a plain kinship noun (`barn`) is never a health fact.
- FAMILY_RELATION and SEXUAL_ORIENTATION — see precedence above (SEXUAL_ORIENTATION wins when both are present in one clause).
- FAMILY_RELATION and CRIMINAL — see precedence above.
- SEXUAL_ORIENTATION and CRIMINAL — see precedence above.
- ADDRESS and POSTAL_CODE on a standalone "Poststed:" field — see nesting rule above; this is the one case where the two behave as mutually exclusive rather than nested.
- DATE_TIME and the identifier types — a run of digits is either a date or an ID reference, never both.
- DATE_TIME and DATE_OF_BIRTH — a date is one or the other, decided by a governing birth marker or label.
- ANIMAL_INFO and HEALTH — the animal's identity versus its condition.
- ANIMAL_INFO and PERSON — a pet's name is ANIMAL_INFO only.
- MARITAL_STATUS and FAMILY_RELATION — the lexical test in MARITAL_STATUS decides.
- ORGANIZATION and LOCATION — see precedence above.
- DATE_TIME and POSTAL_CODE — a 4-digit run is either a postal code or a year, disambiguated by field label/sentence context.
- NATIONAL_ID / ORG_NUMBER and PHONE — disambiguated purely by field label, never by digit count.
- ORG_NUMBER and BANK_ACCOUNT for a bare account-shaped number — disambiguated by field label ("Kontonummer:" → BANK_ACCOUNT; "Org.nr.:" → ORG_NUMBER) even when the digit shapes are identical.

---

## Type specifications

### PERSON

#### Definition
The complete referring expression for one identifiable, named human being — given name(s) plus surname, together with any honorific title that is directly and adjacently prefixed to the name with no intervening punctuation. Excludes animals, deities/mythological names used as pet names, organizations, and role/job descriptions.

#### Include
- Full name: first + last (`Marius Skatteboe`, `Per Arne Olsen`)
- Full name with middle name(s) (`Hans Petter Halvorsen`, `Liv Kristin Haugen`)
- Honorific/title directly prefixed, no comma (`Dr. Hans Petter Hansen`, `Dr. Per Hansen`, `Fru Berglund`, `Mr. Halvorsen`, `Mr. Bergquist`)
- Single given name when the surrounding context unambiguously identifies a human (a named "varsler" (reporter), "eier" (owner), sender/recipient of correspondence) — e.g. a first-name-only signer of a tip
- Initial + surname (`R. Lothbrok`) when used as a human signature/reference

#### Exclude
- Bare surname used as a family label, not naming an individual (owned by FAMILY_RELATION) — e.g. `Familien Eriksen`
- Animal/pet names, even proper nouns that look like personal names (`Rex`, `Balder`, `Odin`, `Thor`, `Luna`, `Snøball`, `Pus`, `Frøya`, `Birk`) — the entity referred to is not human; a pet's name is ANIMAL_INFO
- Role/appositive phrases separated from the name by a comma (`Senterets leder,` in "Senterets leder, Solveig Berg") — descriptive metadata, not part of the referring expression; only `Solveig Berg` is PERSON
- Deity/mythological single names used as commentary rather than as a name for a person or pet in context (rare, judged case by case)

#### Boundary rule
Full clause = **title (if directly adjacent, no comma) + full given name(s) + surname**, nothing more, nothing less.
- `Dr. Hans Petter Hansen` (title glued to name) — mandate the **longer** form whenever a title is directly adjacent.
- `Dr. Per Olsen`, `Mr. Halvorsen`, `Fru Berglund` — same rule.
- Stop before any comma, parenthesis, or role description: in `...Eieren, Astrid Solveig Hansen (Fødselsnummer:...` the PERSON span is `Astrid Solveig Hansen` only.
- Stop before job-title appositives: in `Senterets leder, Solveig Berg (fødselsnummer: 120378-12345)` the PERSON span is `Solveig Berg` only.
- Do not extend across "og" (and) to swallow a second person's given name into the first person's span: `Silje Lie` and `Erik Lie` are two separate PERSON spans in `...Silje Lie (fødselsnummer 15048823456, fiktivt) og Erik Lie (fødselsnummer 20109134567, fiktivt)`.

#### Overlap policy
- May co-occur (adjacent, non-overlapping) with the identifier types, PHONE, EMAIL, DATE_TIME, ADDRESS in the same record.
- Does not overlap FAMILY_RELATION spans on the exact same span boundaries, but a name inside a FAMILY_RELATION clause is separately, nested-tagged PERSON — see Cross-type precedence and overlap.

#### Positive examples
1. `Marius Skatteboe` — named recipient of a mottatt-melding ("Bekymringsmelding mottatt av Marius Skatteboe").
2. `Per Arne Olsen` — value of "Navn på dyreeier eller virksomhet:" field, a named animal owner.
3. `Liv Kristin Haugen` — value of "Navn på varsler:" (reporter's name) field.
4. `Hans Petter Halvorsen` — three-part full name, animal-owner field.
5. `Dr. Per Hansen` — title-glued form; majority corpus tagging (16 PERSON vs 1 EMPLOYMENT) supports including the title.

#### Negative examples
1. `Rex` — from `...men schæferen tror jeg heter ">>>Rex<<<"...` — a dog's name; not PERSON even though the old labels tagged it as one. It is ANIMAL_INFO.
2. `Balder` — ambiguous corpus token (25 PERSON, 3 former-CONTEXT_SENSITIVE); tag PERSON only when the surrounding sentence identifies a human referent, not when used as a pet's name.
3. `Familien Eriksen` — a family collective reference, not one named individual; FAMILY_RELATION, not PERSON.
4. `Senterets leder,` (in "Senterets leder, Solveig Berg") — a role/title appositive; excluded, though `Solveig Berg` itself is included.

#### Resolved conflicts
- Boundary conflicts (`Hans Petter Hansen` vs. `Dr. Hans Petter Hansen`, and 15 similar rows): mandate the **longer form including the adjacent honorific** in every case (Dr., Mr., Fru).
- Presence conflicts (`Astrid Eide`, `Harald Bjørklund`, `Lars Olsen`, etc. missed in one copy): always tag per the field-label rule.
- Presence conflicts where animal names appeared in the list (`Elvira`, `Bjørn`, `Balder`, `Frida`, `Zar`, `Zarina`, `Luna`, `Thor`, `Baron`, `Missy`): resolved as **exclude** in both copies — these are pet names.
- Type migration (`Leif Arnesen` PERSON vs. FAMILY_RELATION 1×, `Bjørn Olsen` PERSON 761 vs. FAMILY_RELATION 2×, etc.): PERSON wins whenever the span is a specific named individual; a relational phrase containing that name is additionally, separately FAMILY_RELATION (nested, not exclusive).

---

### DATE_TIME

#### Definition
Any explicit calendar date and/or clock time as printed in the source text — a document timestamp ("Mottatt: 24.10.2023 16:35"), an incident/event date, or a date embedded in prose ("22. september 2023"). The config's literal definition text ("dates tied to identifiable persons") does not match actual annotation practice — the overwhelming majority of DATE_TIME spans are standalone administrative/event timestamps with no grammatical tie to a specific person. This spec follows the data: standalone dates/times are DATE_TIME whether or not a person is named nearby (the config's definition text should be updated to match — see Open questions). **v2:** a birth date is DATE_OF_BIRTH and a stated age is AGE, each with its own section below; everything else stays here.

#### Include
- Full timestamp: `24.10.2023 16:35`, `27.10.2023 19:45`
- Date only, dotted: `22.10.2023`
- Date only, prose form with month name and year: `15. oktober 2023`, `22. september 2023`
- ISO date: `2023-11-02` (when standalone, not part of a case-number suffix)
- Compact multi-date prose expressions sharing one month/year, tagged as a single span: `15. og 22. september 2023`
- **A period (owner ruling, 2026-11-22):** `2019 – 2022`, `aug 2008 – nå`, `03/2015 - 06/2018`. Each printed end is its own DATE_TIME span (`2019` **+** `2022`; `aug 2008`; `nå` is not a date). A bare year is a date here: it marks a point in the person's history. Both readings are correct, so a scorer accepts one span over the whole period as matching its ends. Labels for training use the two spans.

#### Exclude
- A bare year or ISO-date-shaped string that is structurally the prefix of a case number or fødselsnummer (`2018` inside `2018/45678`; `121270` inside `12127012345`) — tag the whole thing CASE_NUMBER or NATIONAL_ID only.
- Vague/relative time expressions with no anchored calendar value: `nylig` ("recently"), `det siste året`, `flere anledninger` — not verifiable dates.
- Durations that are not calendar points: `14 dager` — a duration/quantity, not a date/time point.
- Deictic qualifiers trailing an actual date: in `17. mai` vs. `17. mai i år`, exclude the trailing `i år` — commentary, not a calendar-verifiable component.

#### Boundary rule
Full clause = the complete explicit date/time expression: day + month (name or number) + year (if printed) + clock time (if printed) — but stop before deictic/relative qualifiers and before any non-date reference-number suffix.
- `15. oktober` vs. `15. oktober 2023` → mandate the **longer** form; always include the year when adjacent and part of the same expression.
- `18. oktober` vs. `18. oktober 2023` → **longer** form, same reasoning.
- `17. mai` vs. `17. mai i år` → mandate the **shorter** form `17. mai`; exclude the trailing deictic `i år`.
- `22. september 2023` vs. `15. og 22. september 2023` → mandate the **longer**, compound form as a single span when two day-numbers share one trailing month/year.
- `2023` vs. `oktober 2023` → mandate the **longer** form when a month name is adjacent to the year.
- `2024.10.2024` vs. `2024-03-15-AB` (date vs. date+case-suffix): tag only the bare date as DATE_TIME and the full suffixed string as CASE_NUMBER instead — do not tag both.
- `Mottatt: 24.10.2024 15:32 Type:` — always include the time whenever it is printed immediately after the date with no intervening field label; `24.10.2024 15:32` is one DATE_TIME span, not two.

#### Overlap policy
- Mutually exclusive with the identifier types on the same characters — a run of digits is either a date or an ID, never both.
- Mutually exclusive with POSTAL_CODE on 4-digit strings — disambiguate by field label/sentence context ("Poststed:" → POSTAL_CODE; prose/timestamp context → DATE_TIME).
- May co-occur (adjacent, non-overlapping) with PERSON, ADDRESS and the identifier types in the same record.

#### Positive examples
1. `24.10.2023 14:35` — "Mottatt:" field, full timestamp.
2. `22.10.2023` — in-prose incident date ("Jeg besøkte MiniZoo Eventyr med familien min 22.10.2023").
3. `15. januar 2024, 14:37` — "Mottatt:" field with comma-separated time.
4. `27.10.2023 15:32` — "Mottatt:" field.
5. `22. september 2023` — prose date embedded in a sentence.

#### Negative examples
1. `2018` as the prefix of `2018/45678` — excluded; the whole `2018/45678` is CASE_NUMBER instead.
2. `121270` as the prefix of `12127012345` — excluded; the whole 11-digit string is NATIONAL_ID instead.
3. `14 dager` — excluded; a duration, not a date/time point.
4. `17. mai i år` — only `17. mai` is included; `i år` is excluded.

#### Resolved conflicts
- Boundary (88 rows): resolved per the Boundary rule — longer form wins when a year/month is genuinely part of the date; shorter form wins when the "extra" material is a deictic qualifier or an ID suffix.
- Presence (730 rows, e.g. `2023-11-08`, `2023-10-26`, `2018`, `2010`, `14 dager`): genuine standalone dates are always tagged; `14 dager` is excluded (duration) in every copy.
- Type migration (152 rows, 144 to GOV_ID, now CASE_NUMBER/NATIONAL_ID): date-shaped ID prefixes and full fødselsnummer strings are CASE_NUMBER/NATIONAL_ID only, never additionally DATE_TIME.

---

### DATE_OF_BIRTH

#### Definition
A calendar date or year stated as a person's birth date — split out of DATE_TIME in v2.

#### Include
- A date or year after a birth label: `f. 12.05.1972`, `født 3. mars 1980`, `Fødselsdato: 12.04.1978`, `født den 12. mai 1972`.
- A birth year in a name parenthetical: `Markus (f. 2005)` → `2005` (B32).
- An English-language document's `born 12 May 1972`, `DOB: 12.05.1972`.

#### Exclude
- The fødselsnummer itself, even though its first six digits encode the same date — NATIONAL_ID owns the whole number and no part of it is DATE_OF_BIRTH.
- Any other date about the person (a conviction date, a move) — DATE_TIME.

#### Boundary rule
Tag the date exactly as printed, without the label or the `f.`/`født` marker: `12.05.1972`, not `f. 12.05.1972`. Per B4 a birth-date parenthetical attached to a named person is not absorbed into the PERSON or FAMILY_RELATION span; it is its own DATE_OF_BIRTH span. Where B13 would nest a date inside a narrative clause and that date is a birth date, it nests as DATE_OF_BIRTH instead of DATE_TIME (`deres to barn, Magnus (f. 2015) og Live (f. 2018)` → nested `2015`, `2018`).

#### Overlap policy
- Mutually exclusive with DATE_TIME: a given date is one or the other, decided by whether a birth marker or label governs it.
- Never nests with NATIONAL_ID.

#### Resolved conflicts
- 470 DATE_TIME spans in gold and the slice carry a birth marker and became DATE_OF_BIRTH in the v2 migration. A first pass missed five `Fødselsdato:` dates because the colon sat between the label and the value; the rule now allows it.

---

### AGE

#### Definition
A person's or animal's age stated in years — new in v2 as its own type. Age was previously a bare DATE_TIME value, and in practice was rarely tagged at all (one span in gold and the slice).

#### Include
- `43 år gammel`, `36 år gammal`, `13 år` (after `er`/`var`/`alder`), `5-årig`, `14-åringen`.
- Approximate ages keep only the age itself: `ca. 5 år gammel` → `5 år gammel`; `rundt 8 år gamle` → `8 år gamle`.
- A decade age: `i 80-årene` → `80-årene`.
- An animal's age stated the same way (`tror den er rundt 2 år gammel` → `2 år gammel`).

#### Exclude
- **An age already inside another tagged clause.** `to barn (10 og 14 år)` and `Emma (15)` stay inside FAMILY_RELATION per B4 and get no AGE span; an age in an AGE_INFO clause stays there. AGE does not nest.
- Durations: `sonet en fengselsstraff på 3 år`, `har jobbet i bransjen i 3 år` — a length of time, not anyone's age.
- A bare parenthetical number with no `år` (`Olsen (52)`) outside a family clause — ambiguous on its own, and not tagged.
- `voksen`, `eldre`, `ung` — no number, nothing to extract.

#### Boundary rule
From the first digit through `år` and a directly following `gammel`/`gamle`/`gammal`; drop approximators (`ca.`, `rundt`, `omtrent`) and the copula. This matches the generator's age sweep (`tools/gendoc_gates.py`), so generated and annotated AGE spans agree.

---

### HEALTH

Current spans: 52,778. Boundary conflicts: 58. Presence conflicts: 682. Type migrations: 10.

#### Definition
HEALTH tags a clause that states or strongly implies a medical condition, diagnosis, symptom, or treatment. It covers named diseases/disorders, diagnosis codes, and clearly medical symptoms (**v2:** a named person's medication is MEDICATION and a named person's disability is DISABILITY, each with its own section below; for animals, all of it stays HEALTH) — of a **human** individual, and, in this corpus's animal-welfare threat model, of an **animal** whose documented physical condition or symptoms serve as evidence of the owner's negligence (see Verdict below for the reasoning and the reversal this represents from an earlier draft of this spec).

#### Include
- Named diagnoses and disorders of a human: `diabetes type 2`, `kronisk depresjon`, `ADHD`, `bipolar lidelse`, `tuberkulose` (when the patient is human).
- Diagnosis codes: `F32.9`.
- Medications tied to a person: `Metformin`, `Sertralin`, `antidepressiva`, `insulin` — **MEDICATION in v2**; listed here because the boundary rule (b) below is shared.
- Substance use/dependency framed as a health condition: `rusmisbruk`, `alkoholproblem`, `cannabis` (when used clinically/medically, e.g. "medisinsk cannabis").
- Human hospitalization/incapacity facts: `innlagt på Bærum sykehus`, `hentet i ambulanse`.
- Explicit human mental-health language: `ustabil mental helse`, `tegn på depresjon`.
- A vague psychological finding about a person, with no diagnosis named: `utfordringer knyttet til sosial interaksjon og emosjonell regulering`, `overarbeidet og stresset` (B40).
- **Animal physical/behavioural/medical condition** — pelage, weight, gait, wounds, parasites, appetite, discharge, lameness, apathy, and named livestock/veterinary disease: `skorper rundt øynene`, `halter litt`, `sikler kraftig`, `synlige sår`, `betente sår`, `matt og flokete`, `unormal gange`, `åpenbart en hudsykdom`, `bovine tuberkulose`, `paratuberkulose`, `paratuberkulose (Johne's sykdom)`, `blåtunge`, `rabies` (in an animal), `Canine distemper`, `Equine influenza`, `Parvovirus`, `mistanke om rabies` / `mistenkt tuberkulose` (in an animal).

*Note on scope: this animal-condition Include bullet is HEALTH's own pre-existing span population (documented in animal-welfare interview-template documents) — it is not a migration target for the former CONTEXT_SENSITIVE type's separate animal-disease bucket, which is dropped entirely rather than redirected here (see Removed types above).*

#### Exclude
- Generic behavioural descriptions of a **human** with no medical content (`aggressiv atferd`, `stereotyp atferd`) — BEHAVIORAL_PATTERN, not HEALTH, unless a clinical diagnosis word is present. This does **not** extend to an animal: BEHAVIORAL_PATTERN excludes animal subjects outright, so routing animal stereotypy there would drop it from the schema entirely. An animal's stereotypy, pacing or apathy is HEALTH — a welfare condition, tagged in 37 gold documents and 0 as BEHAVIORAL_PATTERN.
- Financial/behavioural euphemisms that aren't a diagnosis: `spilleavhengighet` (gambling) is BEHAVIORAL_PATTERN, not HEALTH, unless the text names a clinical diagnosis (`diagnostisert spillavhengighet` would qualify).

#### Boundary rule (per subcategory)
**(a) Diagnoses/conditions:** span = `[diagnostic or affliction verb phrase] + [condition name]`, stopping at the first conjunction/comma that introduces a second distinct fact.
- `diagnostisert med diabetes type 2` (include the verb — part of the medical fact, not commentary).
- `diagnosekode F32.9` (include the field label — directly and structurally attached to the code).
- `behandling for kronisk depresjon` (include the treatment-frame).
- Two conditions conjoined ("diagnostisert med diabetes type 2 og kronisk depresjon") → split into **two spans**: `diagnostisert med diabetes type 2` and `kronisk depresjon`.

**(b) Medications** (typed MEDICATION for a person, HEALTH for an animal): span = `[usage/treatment verb] + [medication name]`, stopped before any trailing purpose clause naming a *different* fact.
- `bruker antidepressiva`, `behandles med antidepressiva`, `tar Metformin daglig`.
- `Metformin for diabetes type 2` is **not** one span — split into `Metformin` (or `tar Metformin`) and `diabetes type 2`, each independently.

**(c) Symptoms/disabilities:** span = full descriptive noun phrase including leading intensifying adjectives and trailing location/body-part qualifiers, for humans and animals alike.
- `synlig sår på venstre hånd` (not `sår på venstre hånd`).
- `minor injury to his left hand` (English-language doc keeps English span).

**(d) Suspected/hedged conditions:** medical hedge words are part of the clause.
- `mistanke om rabies`, `mistenkt tuberkulose` — include the hedge; applies equally whether the patient is human or animal.

#### Overlap policy
- May co-occur (different, nested characters) with PERSON when a name appears adjacent to the diagnosis (`Fjeldstad sliter med diabetes type 2` → `Fjeldstad` tagged PERSON separately, `sliter med diabetes type 2` tagged HEALTH — do not extend HEALTH leftward to swallow the name).
- Never overlaps FAMILY_RELATION on the same characters (`barn`: 992 FAMILY_RELATION / 1 HEALTH → mandate FAMILY_RELATION; a plain kinship noun is never itself a health fact).
- Mutually exclusive with BEHAVIORAL_PATTERN on identical spans — pick HEALTH only if a named clinical/diagnostic term is present, otherwise BEHAVIORAL_PATTERN (`aggressiv atferd`, `klør seg mye` without a named skin condition → BEHAVIORAL_PATTERN).
- Since the former CONTEXT_SENSITIVE type is cut, conditions/diseases go to HEALTH exclusively regardless of whether the subject is human or animal — this resolves the `Giardia`, `rabies`, `rusproblem`, `alkoholproblem`, `halthet` migrations (see Resolved conflicts).
- Never shares characters with ECONOMIC_STATUS/FINANCIAL even when a sentence links them ("Jens sliter med både økonomi og helse" → split: `sliter med ... økonomi` = ECONOMIC_STATUS, `helse` alone is too vague to tag unless a named condition follows).

#### Positive examples
1. `diabetes type 2` in "...Fjeldstad sliter med diabetes type 2, noe som..." — named clinical diagnosis of a human.
2. `alvorlig depresjon` in "...har hatt perioder med alvorlig depresjon, bekreftet av journalnotater fra Sørum Legekontor..." — clinical, corroborated.
3. `Metformin` in "...Sørli, som er diagnostisert med diabetes type 2 og tar Metformin daglig..." — named medication tied to a person.
4. `mentale helse` in "...Naboer har uttrykt bekymring for hennes mentale helse..." — human mental-health concern.
5. `alkoholpåvirket tilstand` in "...Jeg har observert Lars Olsen i alkoholpåvirket tilstand ved flere anledninger..." — human intoxication state, named individual.
6. `skorper rundt øynene` in "...En av dem så ut til å ha noe skorper rundt øynene..." (subject is a cat) — animal symptom, tagged per the reversed animal-health verdict.
7. `åpenbart en hudsykdom` (source: "Hunden har åpenbart en hudsykdom") — explicitly an animal; the condition is tagged HEALTH, with the subject and auxiliary dropped per B1.
8. `tuberkulose` in a livestock-inspection sentence about cattle ("bovine tuberkulose ble bekreftet ved funn av mistenkelige lesjoner hos tre dyr") — animal disease, tagged.

#### Negative examples
1. `spilleavhengighet` — gambling addiction is BEHAVIORAL_PATTERN, not HEALTH, unless a clinical diagnosis frame is present.
2. `aggressiv atferd` / `stereotyp atferd` alone, with no diagnostic word, **describing a human** — BEHAVIORAL_PATTERN, not HEALTH. The same words describing an animal are HEALTH (see the Exclude note above); BEHAVIORAL_PATTERN cannot take an animal subject.

#### Resolved conflicts
- `sår på venstre hånd` vs. `synlig sår på venstre hånd` → **longer form**.
- `F32.9` vs. `diagnosekode F32.9` → **longer form**.
- `kronisk depresjon` vs. `behandling for kronisk depresjon` → **longer form**.
- `diabetes type 2` vs. `diagnostisert med diabetes type 2` → **longer form**.
- `diabetes type 2` vs. `diagnostisert med diabetes type 2 og kronisk depresjon` → **split** into `diagnostisert med diabetes type 2` and `kronisk depresjon`.
- `antidepressiva` vs. `bruk av antidepressiva` / `bruker antidepressiva` / `behandles med antidepressiva` → **longer form** in each case.
- `rabies` vs. `mistanke om rabies` → **mandate the longer form in all cases, regardless of whether the patient is human or animal** (this reverses an earlier draft's species-conditioned split).
- `paratuberkulose` vs. `paratuberkulose (Johne's sykdom)` → **mandate the longer form**; this is a cattle disease, and animal disease names are included under HEALTH (no longer excluded).
- `Type 2 diabetes` vs. `diagnosed with Type 2 diabetes and chronic depression` (English) → **split**, same as the Norwegian case.
- `cannabis` vs. `brukt cannabis` → **longer form** (`brukt cannabis`), unless the mention is purely about a criminal offence with no health framing, in which case it is CRIMINAL, not HEALTH.
- `diabetiker type 2` vs. `diabetiker type 2-diagnose` → **longer form**.
- `Giardia`, `rabies`, `rusproblem`, `alkoholproblem`, `halthet` (previously migrating to the now-cut CONTEXT_SENSITIVE type) → **mandate HEALTH in all cases, regardless of whether the subject is human or animal** — CONTEXT_SENSITIVE, the alternative destination, no longer exists, and the animal-health exclusion that would otherwise have excluded `rabies`/`halthet` on an animal has been reversed (see Verdict).
- `barn`: {HEALTH: 1, FAMILY_RELATION: 992} → **mandate FAMILY_RELATION**; the single HEALTH tag is a labeling error.

#### Verdict: animal health/condition stays in HEALTH

**Animal health/condition content is tagged HEALTH and is not excluded.** An earlier draft of this spec argued for excluding it on the grounds that GDPR Art. 4(1) restricts "personal data" to natural persons, and estimated that doing so would drop roughly 15,769 of the type's 52,778 spans. The project owner has reversed that recommendation: in these Mattilsynet animal-welfare reports, the documented condition of an animal is direct evidence of the owner's negligence, and this product's threat model treats it as sensitive information in its own right, independent of the strict "natural person" reading of Art. 4(1). HEALTH therefore keeps all 52,778 spans, with no species-based carve-out at annotation time.

For reference, the document-template split that motivated the earlier (now-reversed) recommendation still describes where these spans live: of the 52,778 HEALTH spans, 15,769 (29.9%) occur in the 16,537 documents written as an animal-welfare interview transcript (marked by "-- Hvordan ..." / "Hvilket dyr er du bekymret for?"), and 37,009 (70.1%) occur in the 15,902 "dossier" documents (structured personal-data reports about a named owner). Both populations are retained.

Action for re-labeling: tag animal condition/symptom content as HEALTH on the same basis as human diagnoses. Do not gate inclusion on checking whether the grammatical subject is human or animal — that check is no longer part of this type's rule.

---

### MEDICATION

#### Definition
A medication or treatment tied to a named **person**, as its own fact — split out of HEALTH in v2.

#### Include
- HEALTH's subcategory (b), unchanged in boundary: `bruker antidepressiva`, `behandles med antidepressiva`, `tar Metformin daglig`, `står på sterke smertestillende`, `bruk av reseptbelagte medisiner`.

#### Exclude
- An animal's medication — HEALTH, which keeps all animal content (`hunden får smertestillende`).
- A diagnosis — HEALTH. `Metformin for diabetes type 2` is split per HEALTH (b) into `tar Metformin` (MEDICATION) and `diabetes type 2` (HEALTH). A single span that still names both stays HEALTH until it is split.
- A treatment verb with no drug noun (`er under behandling`) — HEALTH.

#### Boundary rule
Span = [usage/treatment verb] + [medication name] + directly attached frequency or dose, stopped before a purpose clause naming the condition.

#### Resolved conflicts
- 93 HEALTH spans in gold and the slice name a drug with no diagnosis in the same span and became MEDICATION. The migration needs a drug noun: treatment verbs alone were too ambiguous (`lysene står på konstant`, `ubehandlede medisinske problemer` were animal-welfare HEALTH facts).

---

### DISABILITY

#### Definition
A clause stating or strongly implying a physical, sensory or cognitive disability of a named **person** — split out of HEALTH in v2 (GDPR Art. 9, health).

#### Include
- A named impairment tied to the person: `bevegelseshemmet etter en ulykke`, `sitter i rullestol`, `synshemmet`, `utviklingshemmet`, `har cerebral parese`, `har en fysisk funksjonsnedsettelse som krever tilrettelegging`.
- A functional limitation stated as the disclosed fact, keeping a nominalised subject per B17: `nedsatt hørsel på begge ører`.

#### Exclude
- An animal's lameness or impairment — HEALTH (`halter på høyre bakbein`).
- A disease or diagnosis that is not framed as a disability (`kronisk depresjon`, `diabetes`) — HEALTH.
- A bare accommodation noun with no condition named (`tilrettelagt arbeidsplass`) — untagged.
- A disability *benefit* stated as income (`mottar uføretrygd på 18 000 kr i måneden`) — FINANCIAL; the benefit is the financial fact.

#### Boundary rule
HEALTH (a): [affliction verb or phrase] + [condition], stopping at a conjunction that introduces a second fact.

#### Resolved conflicts
- No HEALTH span in gold or the slice matched a disability term after the migration's animal guard, so the type starts empty here; the one candidate found by probe (`utviklingshemmet`) is left to the v2 sweep.

---

### Identifier types (NATIONAL_ID, ORG_NUMBER, CASE_NUMBER and the rest of Tier A)

The 17-type spec's GOV_ID is split into thirteen v2 types, and v2 adds identifier types that
had no home before. They share one set of mechanics — field-label authority, verbatim
digits, no splitting of a date-shaped prefix — so they are specified together here.

#### Which type: label first, shape as fallback
The label nearest the value decides. Where no label is present, use the shape fallback at
the bottom of the table.

| Label or context | Type |
|---|---|
| `Fødselsnummer`, `personnummer`, `fnr`, `D-nummer`, `ID-nummer`, `Nasjonal ID-nummer` | NATIONAL_ID |
| `Org.nr.`, `org.nr`, `organisasjonsnummer` | ORG_NUMBER (TAX_ID when the number is written with `MVA`, B43) |
| `saksnummer`, `sak nr.`, `Vår ref`, `Deres ref` (when populated), `journalnummer` of an agency, any number carrying a court or police authority (B23); a placeholder value under such a label too (B41) | CASE_NUMBER |
| `Førerkortnummer` | DRIVER_LICENSE |
| `Passnummer`, `pass nr.` | PASSPORT |
| `ID-kort`, `Nasjonalt ID-kort nr.` | IDENTITY_CARD |
| `Visumnummer`, `Oppholdstillatelse nr.` | VISA_NUMBER |
| `Militært ID-nummer`, `Tjenestenummer` | MILITARY_ID |
| `HPR-nummer`, `Autorisasjonsnummer` | MEDICAL_LICENSE |
| `Skatte-ID`, `skattenummer`, an organisation number followed by `MVA` (B43) | TAX_ID |
| `registreringsnummer`, `reg.nr.`, `kjennemerke`, `skiltnummer` — **on a road vehicle** | LICENSE_PLATE |
| `Kontonummer`, `kontonr`, `lånenummer` | BANK_ACCOUNT |
| `IBAN`, or the `NO` + 2 check digits + 11 digits shape | IBAN |
| 16 digits, solid or in groups of four, on a payment card | CREDIT_CARD |
| `Forsikringsnummer`, `Polisenummer`, `Skadenummer` | INSURANCE_NUMBER |
| `Studentnummer` | STUDENT_ID |
| `IMEI`, MAC address, a personal device's serial | DEVICE_ID |
| `Faks`, `Fax` | FAX_NUMBER |
| `Brukernavn` | USERNAME |
| `Passord`, `PIN`, a quoted credential | PASSWORD |
| `@handle` or a profile URL | SOCIAL_MEDIA |
| `https://…`, `www.…` tied to a named person (B42); otherwise **untagged** | URL |
| dotted-quad or colon-separated address | IP_ADDRESS |
| a wallet address under `Lommebok`/`Krypto` | CRYPTO |
| `Våpenkortnummer`, `våpenkort nr.`, a weapon's `Lisensnummer` or firearms-register `registreringsnummer`, a firearm permit ID | FIREARMS_LICENSE |
| `reg.nr.` / `registrert som` on a fiskefartøy or fiskebåt | VESSEL_REGISTRATION |
| `Referanse:` | **untagged** — intake routing, not an identifier |
| *No label:* 11 digits (optionally one dash or space after digit 6) | NATIONAL_ID |
| *No label:* 9 digits, solid or grouped in threes | ORG_NUMBER |
| *No label:* `YYYY/NNNNN`, `NN-NNNNN/YYYY` or a court/police-suffixed number | CASE_NUMBER |

PHONE, EMAIL and POSTAL_CODE keep their own sections below; they follow the same
label-first rule.

#### Include — surface forms observed in this corpus (not a closed list; see B20)
1. **NATIONAL_ID: fødselsnummer/personnummer** — 11 digits, `DDMMYY` + 5-digit personal number, written with no separator (`12127012345`), a single dash after digit 6 (`120378-12345`), or a single space after digit 6 (`150701 44556`).
2. **NATIONAL_ID: D-nummer** — same 11-digit shape (day-of-birth digit conventionally offset by +4, e.g. `05123456789`); trigger label "D-nummer". Do not attempt to verify the +4 offset arithmetically — trust the field label.
3. **NATIONAL_ID: generic "ID-nummer" / "Nasjonal ID-nummer"** — whatever digit or alphanumeric string directly follows this literal label, regardless of length or whether it matches a real ID format, because the document itself presents it as an identity number.
4. **ORG_NUMBER** — 9 digits, solid (`987654321`, `912345678`) or grouped in 3s with spaces (`987 654 321`, `912 345 678`).
5. **CASE_NUMBER** — the value of "saksnummer", "sak nr.", "Vår ref"/"Vår ref.", "Deres ref"/"Deres ref." (only when populated with an actual value, not `-` or blank), in any of these observed formats:
   - `YYYY/NNNNN` or `YYYY-NNNNN` (`2018/45678`, `2015-00472`)
   - `YYYYMMDD-NNNN` or `YYYY-MM-DD-NNNN` (`20230512-0047`, `2023-11-02-BH-027`)
   - `NN-NNNNN/YYYY` (`08-12345/2018`, `15-54321/2019`)
   - Court/police-authority-suffixed (`2018-12345 Oslo Tingrett`, `2019/423 Lofoten Tingrett`, `2022/11458 Nordland politidistrikt` (authority after the number; a preceding authority is left out, B23))
   - Court-prefixed compact form `TOSLO-YYYY-NNNNN` (`TOSLO-2008-12345`, `TOSLO-2018-12345`) — 268 documents in the corpus contain one.
   - Letter-coded prefixes (`BH-2023-10-27`, `I-2023-005432`, `L-456789`), and initials-coded references (`PHV/2023/Klage`).
6. **DRIVER_LICENSE, PASSPORT, IDENTITY_CARD, TAX_ID** — the value after the label, exactly as printed. These occur rarely in the corpus (9, 7, 1 and 3 spans in gold and the slice).
7. **LICENSE_PLATE** — the plate alone: `DK 45778`, `OS78945`, `BT 12345`.
8. **Redaction placeholders** `[REDACTED]`/`[redacted]` — typed by the label immediately before them, as any other value would be.

#### Exclude
- A bare 4-digit year or a full calendar date (`2018`, `2023-10-26`) used **on its own**, with no attached ID suffix — DATE_TIME.
- The date-shaped **prefix** of a case number or the birth-date digits of a fødselsnummer — never additionally DATE_TIME or DATE_OF_BIRTH (see Boundary rule).
- **`Referanse: NNNNNN`** — the agency's own complaint-intake reference, present in 51% of the corpus (16,537 documents). It is administrative routing metadata, not an identifier of a person, and the corpus leaves it untagged in 16,309 of 16,537 cases (98.6%). Never tagged, by any type. `Vår ref:` and `Deres ref:` *are* CASE_NUMBER.
- Private serials and record numbers v2 has no type for: `journalnummer` of a hospital, `medlemsnummer`, a weapon's `serienummer`.
- A NOK amount — FINANCIAL, never an identifier, however many digits it has.

#### Boundary rule
- **NATIONAL_ID / ORG_NUMBER and the other value types**: tag the value exactly as written — full 11 digits (with its single dash or space if present), full 9 digits (with its spaces if present), the full plate, the full IBAN with its group spacing. Never split off the leading 6 digits of a fødselsnummer. Never include the label word.
- **CASE_NUMBER with a court/authority name**: the span extends forward to the end of an authority that follows the number, whatever connects them (B23): `2018-12345 Oslo Tingrett`, `2019/12345 ved Bergen Politistasjon`, `2010-12345, Oslo Tingrett`. An authority that *precedes* the number is not pulled in: `dom i Stavanger Tingrett, saksnummer 2018-23456` → `2018-23456`.
- **CASE_NUMBER with a date-shaped prefix followed by a suffix**: tag the **entire** compound string as one span; do not also tag the date-shaped prefix as DATE_TIME. `2018/45678` and `2024-03-15-BH-042` are CASE_NUMBER in full.

#### Overlap policy
- **CASE_NUMBER nests inside CRIMINAL and FINANCIAL full-clause spans.** Example: the full CRIMINAL clause "dømt for bedrageri (sak nr. TOSLO-2018-12345)" is tagged CRIMINAL end-to-end, and `TOSLO-2018-12345` is **additionally** tagged CASE_NUMBER as a nested span. This is a deliberate double-tag, not a conflict — it resolves the 32 CRIMINAL and 31 FINANCIAL "type migrations" in the original corpus: those were annotators picking only one of two valid simultaneous tags. Any identifier type nests the same way when a clause runs through it.
- **No identifier type nests with DATE_TIME or DATE_OF_BIRTH** on the same characters. A given substring is either a date or an identifier, never both.
- **LOCATION does not nest inside CASE_NUMBER.** `Oslo` in `2018-12345 Oslo Tingrett` is part of an authority's name, not a place reference (see LOCATION).
- May co-occur (non-overlapping) with PERSON in the same "(Fødselsnummer: ...)" parenthetical.

#### Positive examples
1. `987654321` — value of "Org.nr.:" field, animal-welfare inspection report → ORG_NUMBER.
2. `120378-12345` — value of "(fødselsnummer: ...)" parenthetical attached to a named person → NATIONAL_ID.
3. `20231027-0045` — value of "Vår ref:" field → CASE_NUMBER.
4. `2023-08-9876 Oslo politidistrikt` — full clause with authority name per B23 → CASE_NUMBER.
5. `05123456789` — labeled "(D-nummer)" in `078956370 (Fødselsnummer), 05123456789 (D-nummer)` → NATIONAL_ID.
6. `TOSLO-2018-12345` — court-prefixed case number in a "sak nr. TOSLO-2018-12345" clause → CASE_NUMBER.
7. `DK 45778` — from `registreringsnummer DK 45778` on a car → LICENSE_PLATE.

#### Negative examples
1. `2018` alone (from `2018/45678`) — not tagged separately; it is structurally part of the case number.
2. `9876543210` under a "Kontonummer:" label — BANK_ACCOUNT, not ORG_NUMBER, though the identical digit shape under "Org.nr.:" would be ORG_NUMBER.
3. `98765432` (8 digits) under a "Telefon:" label — PHONE, not an identifier.
4. `121270` (bare 6 digits, date-shaped) — not NATIONAL_ID unless contiguously followed by 5 more digits forming the full 11-digit ID.
5. `HG12345` after `våpenkortnummer` — FIREARMS_LICENSE, not an identity number.

#### Resolved conflicts
- DATE_TIME × GOV_ID migration (202 total in the original corpus): a full 11-digit fødselsnummer/D-nummer string, or a date-shaped case-number prefix glued to a reference suffix, is tagged as the identifier **in its entirety**; the leading 6 digits or leading date are never separately DATE_TIME. `010175-54321` → NATIONAL_ID only; `2018/45678` → CASE_NUMBER only.
- Presence conflicts (1,485+/1,787 evidenced): resolved by the label table plus field-label authority — every value following a trigger label must be tagged, with no exceptions for unusual length or format.
- PHONE migration (6): a number under "Telefon:"/"Tlf:" is PHONE even if its digit count matches a fødselsnummer or org.nr shape.
- GOV_ID → v2 split, 2026-10-08: of 3,390 GOV_ID spans in gold and the slice, 1,586 became CASE_NUMBER, 1,069 NATIONAL_ID, 679 ORG_NUMBER, 14 LICENSE_PLATE (all road vehicles), 9 DRIVER_LICENSE, 7 PASSPORT, 3 TAX_ID, 1 IDENTITY_CARD, and 24 firearms/vessel numbers were parked until FIREARMS_LICENSE (18) and VESSEL_REGISTRATION (6) were added (`tools/migrate_to_v2.py`).

#### Tier A types with no corpus instances
These have no examples in gold or the slice; they come from generated documents. Their
mechanics are the ones above — label first, value exactly as printed, never the label word.
- **CREDIT_CARD** — the 16-digit number as printed; a directly attached expiry stays in the span. A NOK amount charged to the card is FINANCIAL, separately.
- **CRYPTO** — the wallet address or exchange account identifier alone.
- **DEVICE_ID** — the IMEI, MAC address or serial alone.
- **FAX_NUMBER** — the digits after a Faks/Fax label, same boundary as PHONE.
- **IBAN** — the full string including country code and group spacing.
- **INSURANCE_NUMBER** — the policy or claim number alone. A NAV benefit case number is CASE_NUMBER.
- **IP_ADDRESS** — the address alone.
- **MEDICAL_LICENSE** — the HPR/authorisation number alone. A hospital's internal staff ID is untagged.
- **MILITARY_ID** — the Forsvaret service number alone.
- **PASSWORD** — the literal credential string; a mention of "passordet sitt" with no string is not tagged.
- **SOCIAL_MEDIA** — the handle or profile URL alone; a bare platform name is not tagged.
- **TAX_ID with `MVA`** — `963931972 MVA` is one TAX_ID span, `MVA` included (B43).
- **STUDENT_ID** — the number alone. A Lånekassen case number is CASE_NUMBER.
- **URL** — the URL string, stopping before trailing punctuation, and only when it is tied to a named person (B42). A generic address (an agency's or a company's site) is untagged.
- **USERNAME** — the username alone; a full email address used as a login is EMAIL.
- **VISA_NUMBER** — the permit or visa number alone. The status statement around it is IMMIGRATION_STATUS.

---

### ADDRESS

#### Definition
The Norwegian street-address portion of a location: street name plus house number (with optional letter suffix and apartment/floor qualifier), taken from an "Adresse:" field or an equivalent in-sentence self-report ("Jeg bor på Granveien 14"). Does not include a bare city/place name or a bare postal code on their own.

#### Include
- Street + number: `Fjellveien 12`, `Fjellveien 22`, `Storgata 45`
- Street + number + letter suffix: `Fjellveien 12B`, `Storgata 22B`, `Granveien 12B`
- Street + number + apartment/floor qualifier: `Fjellstien 12B, Leilighet 3`, `Strandveien 12B, 3. etasje`
- Street + number + trailing postal code and city, when all of it appears together inside the Adresse field's own value: `Fjellveien 12, 8300 Svolvær`, `Fjellveien 12, Lødingen, 8410`
- In-sentence self-reported address ("Jeg bor på Granveien 14", "Jeg er naboen ... og bor på Granveien 14")

#### Exclude
- Bare city/place name alone with no street: `Oslo`, `Bergen`, `Trondheim`, `Drammen`, `Bærum`, `Majorstuen`, `Lierstranda` — LOCATION in v2.
- Institution or business names, even if location-like: `Bærum sykehus` (LOCATION when named as a place), `Rema 1000` (ORGANIZATION if it is a subject of the document, otherwise untagged).
- The value of a **"Poststed:" field taken alone** (e.g. "Poststed: 5055 Bergen") — never tag this whole field value as ADDRESS.

#### Boundary rule
Full clause = street name + house number + any letter suffix + any apartment/floor qualifier, and — **only when they occur inside the same Adresse field value** — a trailing postal code + city.
- `Fjellveien 12, Lødingen` vs. `Fjellveien 12, Lødingen, 8410` → **longer** form.
- `Fjellstien 12B, Leilighet 3` vs. `Fjellstien 12B, Leilighet 3, 7012 Trondheim` → **longer** form.
- `Fjellveien 12, Leirvik i Sogn` vs. `Fjellveien 12, Leirvik i Sogn, 6870` → **longer** form.
- Do NOT extend a ADDRESS span to swallow a separately-occurring "Poststed: 5055 Bergen" elsewhere in the record.

#### Overlap policy
- **LOCATION nests inside ADDRESS** (v2): the city or place in `Fjellveien 12, 8300 Svolvær` is additionally LOCATION `Svolvær`, exactly as the 4 digits are additionally POSTAL_CODE.
- **ADDRESS and POSTAL_CODE nest** when the postal code is physically written inside the Adresse field's own value (`8300` inside `Fjellveien 12, 8300 Svolvær` is tagged both ADDRESS as part of the whole clause and, separately, POSTAL_CODE for just the 4 digits).
- **ADDRESS and POSTAL_CODE are mutually exclusive on a "Poststed:" field.** There, only the 4 digits are POSTAL_CODE; the city/place word is LOCATION in v2 (it was untagged under the 17-type spec). This is field-conditioned nesting, not blanket nesting and not blanket exclusivity. Justification: ADDRESS's own definition ("street addresses with house numbers") structurally excludes a bare "postal code + city" pair with no house number; POSTAL_CODE's own definition ("4 digits") is matched exactly by confining it to the digits.
- This deliberately **reverses the numeric majority in the old labels** for extremely common spans — e.g. `5000 Bergen` was tagged ADDRESS 622 times vs. POSTAL_CODE 21 times in the old data. That majority is overridden going forward because it contradicts both types' own definitions, not because the count was wrong.

#### Positive examples
1. `Fjellveien 22` — "Adresse:" field, animal-owner record.
2. `Storgata 45` — "Adresse:" field, business owner record.
3. `Fjellveien 12, 8300 Svolvær` — Adresse field with embedded postal code and city; full clause per boundary rule (nested POSTAL_CODE `8300` also applies).
4. `Granveien 14` — self-reported neighbor address, "Jeg er naboen til Per Arne Halvorsen og bor på Granveien 14."
5. `Fjellstien 12B, Leilighet 3, 7012 Trondheim` — resolved boundary conflict, longer form mandated.

#### Negative examples
1. `Oslo` — a bare city name; excluded, no street present.
2. `5055 Bergen` (from a "Poststed:" field) — excluded from ADDRESS entirely under the field-conditioned rule; only `5055` is POSTAL_CODE.
3. `Bærum sykehus` — an institution name, not a street address.
4. `Rema 1000` — a business name.

#### Resolved conflicts
- Boundary (5 rows, street+locality vs. street+locality+postal-code): resolved uniformly — mandate the longer form whenever the postal code is part of the same Adresse-field value.
- Presence (110 rows, e.g. `Fjellveien 12B, Bergen`, `Kirkeveien 22, 8000 Bodø`): always tag the Adresse field's full value.
- ADDRESS×POSTAL_CODE overlap (28,195 occurrences; e.g. `5072 Bergen`: {ADDRESS:228, POSTAL_CODE:33}, `5000 Bergen`: {ADDRESS:622, POSTAL_CODE:21}, `0170 Oslo`: {ADDRESS:6, POSTAL_CODE:113}): resolved by the field-conditioned rule above — none of these bare "NNNN Cityname" spans from a Poststed field should be tagged ADDRESS going forward; tag only the 4-digit POSTAL_CODE.

---

### CRIMINAL

#### Definition
CRIMINAL is a verbatim clause naming a **conviction, sentence, criminal charge, formal accusation, police report, or investigator-stated suspicion of a specific criminal offense**, attributed to an identified or identifiable natural person, including the legal-process verb or noun that establishes it as a criminal matter (dømt for / domfellelse for / sonet dom for / anmeldt for / siktet for / mistanke om / politianmeldelse for), when one is present, plus any offense-defining noun phrase and a trailing time qualifier when present.

**A bare offense noun is sufficient on its own — no accompanying accusation/conviction verb is required.** This resolves a disagreement between two earlier drafts of this spec, one of which required a legal-process verb alongside the offense word; the project owner has resolved it in favor of the no-verb-required reading, matching the corpus's own plurality: `skatteunndragelse` appears 1,418 times, split CRIMINAL 680 / FINANCIAL 456 / (formerly) CONTEXT_SENSITIVE 144 / ECONOMIC_STATUS 131 / POLITICAL 7 — CRIMINAL is already the plurality even counting the many bare-noun instances with no accusation verb attached.

When a case/docket number is directly attached to the clause, it stays **inside** the CRIMINAL span (the span is not cut short before it) and is additionally, separately tagged CASE_NUMBER as a nested span — see Boundary rule and Cross-type precedence and overlap.

#### Include
- Convictions/sentences: `Dømt for vold i 2010`, `domfellelse for bedrageri i 2018`, `sonet en dom for vold mot offentlig tjenestemann`.
- Charges, reports, accusations under an active or past legal process: `anmeldt for trusler med kniv`, `politianmeldelse mot Olsen for trusler og ulovlig besittelse av et våpen`.
- Explicit investigative suspicion of a criminal act: `mistanke om skatteunndragelse`, `mistenker at hundene brukes i ulovlige kampaktiviteter`.
- Illegal possession/acts stated as such: `ulovlig våpenbesittelse`, `ulovlig besittelse av våpen`.
- Financial offenses framed with an offense noun, with or without an accusation verb: `skattesvindel`, `forfalskning av skattedokumenter`, `hvitvasking av penger` (see Precedence — this beats FINANCIAL/ECONOMIC_STATUS whenever crime-framing is present, verb or no verb).
- Threats/violence against a named victim stated as a specific incident, even without explicit legal-process wording, because these are themselves offenses under Norwegian law: `truet Jensen med en kjøkkenkniv`.
- Bare single-word offense nouns with no fuller clause available in the source: `fyllekjøring` (driving under influence) — must still be tagged even as one word, because Norwegian criminal vocabulary sometimes gives the annotator nothing more to extend the clause with.
- A criminal-record clause's own attached case/docket reference, e.g. `12345/2018` inside `dømt for bedrageri i sak 12345/2018` — kept inside the span (see Definition and Boundary rule).

#### Exclude
- Bare case/docket numbers and court names standing entirely alone, with **no** accusation/conviction/suspicion clause anywhere in the same sentence: `sak nr. 2018/45678, Oslo Tingrett`, `politisak nr. 2023/98765`, `Bergen Tingrett` used alone — CASE_NUMBER only (a bare court name is not tagged).
- Lawful, registered possession with no illegality asserted: `registrert jaktvåpen (rifle, registrert 2015)`, `eier en registrert rifle` — a registered, lawful weapon is not a criminal fact.
- Bare financial amounts/state with no accusation or offense word: `gjeld på over 500 000 NOK` → ECONOMIC_STATUS, not CRIMINAL.
- Generic behavioural description with no legal-process language and no named per-se offense: `aggressiv atferd overfor dyr og kolleger` → BEHAVIORAL_PATTERN.
- Vague, non-specific mentions with no offense named: `kriminelle miljøer` used as a bare descriptor is weaker evidence than a named offense; defaults to CRIMINAL only when it is the only reference to a documented association (corpus split 7 CRIMINAL / 1 formerly-CONTEXT_SENSITIVE — with that type cut, this defaults to CRIMINAL).

#### Boundary rule
Span = [optional leading conviction/accusation/suspicion verb or noun — optional because a bare offense noun already qualifies, see Definition] + [offense noun phrase, including its direct object/victim if stated] + [optional trailing time qualifier "i YYYY"/"fra YYYY"] + [any case/docket reference or court name+number directly attached to the same clause, kept **inside** the span rather than cut off before it].

- `trusler` → correct: `trusler mot en journalist` (include the victim/target).
- `domfellelse for bedrageri` → correct: `domfellelse for bedrageri i 2018` (include the trailing year).
- `dom for bedrageri` → correct: `dom for bedrageri i 2010`.
- `vold i nære relasjoner` → correct: `dom for vold i nære relasjoner` (pull in the leading noun that establishes it as adjudicated, not merely alleged).
- **Nesting example** (final; supersedes an earlier "stop before the number" draft rule): for "dømt for bedrageri i sak 12345/2018" — CRIMINAL = `dømt for bedrageri i sak 12345/2018` (the whole clause including the case number), and CASE_NUMBER is additionally, separately tagged on the nested substring `12345/2018`.
- Worked example from context *"Dømt for vold i 2010 (saksnr. 2010-12-3456), betinget dom."*: CRIMINAL span = `Dømt for vold i 2010 (saksnr. 2010-12-3456)` — the clause now runs through the parenthetical case reference rather than stopping before it — and CASE_NUMBER is additionally, separately tagged on the nested substring `2010-12-3456`. `betinget dom` is a second, adjacent CRIMINAL span for a distinct fact after the comma (evidence: `betinget dom` appears 222 times as its own CRIMINAL span) rather than being merged across the comma into the first span.

#### Overlap policy and Precedence
1. **Case/docket numbers inside a CRIMINAL clause: CASE_NUMBER nests, it does not sit adjacent.** When a case/docket number (`politisak nr. 2023/98765`, `sak nr. 2018/45678 Oslo Tingrett`, `2015-07-8765`) appears inside a criminal-record clause, the full CRIMINAL clause is tagged end-to-end including the number, and the number is additionally, separately tagged CASE_NUMBER on the same characters. This is a deliberate double-tag, decided by the project owner, overriding an earlier draft's adjacency rule. CASE_NUMBER still owns the number's *own* type identity whenever no criminal-record clause surrounds it at all: `12345/2018` standing completely on its own, with no accusation/conviction language anywhere nearby, is GOV_ID (now CASE_NUMBER) 117 times vs. CRIMINAL 2 times in the corpus — that statistic describes the standalone case, not the nested case.
2. **Financial crime: CRIMINAL wins whenever crime-framing language is present, and an offense noun alone is enough.** If the phrase includes an offense noun (svindel, unndragelse, forfalskning, underslag, hvitvasking) — whether or not it is also introduced by an accusation/suspicion/conviction verb (mistanke om, dømt for, anmeldt for) — tag CRIMINAL, not FINANCIAL or ECONOMIC_STATUS. Evidence: `skattesvindel` is CRIMINAL 729 times vs. FINANCIAL 99 + ECONOMIC_STATUS 19 (118); `forfalsket skatteopplysninger` is CRIMINAL 51 vs. FINANCIAL 7 + ECONOMIC_STATUS 8 (15). A phrase stating only an amount or a financial condition with no offense/accusation word (`gjeld på over 500 000 NOK`) is not CRIMINAL at all.
3. **vs. BEHAVIORAL_PATTERN**: legal-process language or a named per-se offense (weapon + named victim) tips to CRIMINAL; a bare description of conduct with no such language stays BEHAVIORAL_PATTERN.
4. **vs. the former CONTEXT_SENSITIVE type**: N/A — cut. Its "mistenker/mistanke om/ulovlig" suspicion spans move here; this is already the descriptive majority (`ulovlig våpenbesittelse`: CRIMINAL 2,589 vs. former-CONTEXT_SENSITIVE 29).

#### Extraction-not-summarisation rule
Copy exact case and exact wording — do not normalize capitalization to look like a "clean" tag. Real violation found in data: label `'mistenker organisert kamphundaktivitet'` (lowercase "m") was applied where the source reads *"Andre opplysninger: Mistenker organisert kamphundaktivitet."* — the sentence-initial capital "M" was silently lowercased. Correct span: `Mistenker organisert kamphundaktivitet` (capital M, matching source exactly).

#### Positive examples
1. `Dømt for vold i 2010` — conviction verb + offense + year, correctly excludes an unattached trailing case reference elsewhere in the sentence (or includes it if directly attached — see Boundary rule nesting example).
2. `domfellelse for bedrageri i 2018` — same pattern, different offense.
3. `mistanke om skatteunndragelse` — suspicion language is the qualifying marker; no conviction needed.
4. `politianmeldelse mot Olsen for trusler og ulovlig besittelse av et våpen` — names the accused, the process, and two offenses in one coordinated clause; kept as one span.
5. `ulovlig våpenbesittelse` — self-contained illegality assertion, no legal-process verb needed.
6. `dømt for bedrageri i sak 12345/2018` — nesting worked example (see Boundary rule); CASE_NUMBER `12345/2018` nests inside it.

#### Negative examples
1. `eier en registrert rifle` — lawful, registered possession; excluded.
2. `gjeld på over 500 000 NOK` — financial state, no offense/accusation word; ECONOMIC_STATUS.
3. `aggressiv atferd overfor dyr og kolleger` — conduct with no legal-process language; BEHAVIORAL_PATTERN.
4. `sak nr. 2018/45678, Oslo Tingrett` — a case reference with no surrounding criminal-record clause; CASE_NUMBER only, not CRIMINAL.

#### Resolved conflicts
- `trusler` vs. `trusler mot en journalist` → **longer form**.
- `domfellelse for bedrageri` vs. `domfellelse for bedrageri i 2018` → **longer form**.
- `2018/12345` vs. `case number 2018/12345` → **neither is CRIMINAL**; both are CASE_NUMBER.
- `trusler mot en nabo` vs. `våpenbeslag hos Hansen i 2018 etter en episode med trusler mot en nabo` → **split** into two spans: `trusler mot en nabo` and `våpenbeslag hos Hansen i 2018` — do not merge two distinct criminal facts into one span just because they are causally linked.
- Presence conflict `forfalskning av veterinærattester` (missed in one copy) → **must be tagged** (offense noun "forfalskning" is a per-se qualifier).
- Presence conflict `fyllekjøring` → **must be tagged**, a named offense even as a single word.

---

### POSTAL_CODE

#### Definition
The 4-digit Norwegian postal code number by itself, exactly as it appears in a "Poststed:" field or embedded inside a ADDRESS clause. Never includes the accompanying place name. This is the **one documented exception to the Full clause global rule** — the type's own definition caps the span at the number itself.

#### Include
- The 4 digits alone, including forms with a leading zero: `5055`, `7048`, `1358`, `0182`, `0170`.
- The 4 digits when embedded inside a ADDRESS clause (nested tagging): `8300` inside `Fjellveien 12, 8300 Svolvær`.

#### Exclude
- The trailing place/city name (`Bergen`, `Trondheim`, `Oslo`, `Svolvær`, `Stord`) — not part of the 4-digit code; it is LOCATION in v2, as its own span.
- Any 4-digit number functioning as a **year** (`2018`, `2020`, `2007`) — DATE_TIME, even though shape-identical (`2018`: {DATE_TIME: 6,713, POSTAL_CODE: 1} — the single POSTAL_CODE tagging is the error).
- Any 4-digit fragment of a case number (`2345` inside a longer case-number token) (`2345`: {POSTAL_CODE: 59, GOV_ID: 1} — the identifier tagging is the error; check field context).

#### Boundary rule
Exactly 4 digits, no more, no less — never the place name.
- `...Kommune: Bergen Poststed: >>>5055<<< Bergen...` → span is `5055` only.
- `...Poststed: >>>1358<<< Jar...` → span is `1358` only.
- `...Fylke: Vestland Kommune: Voss Poststed: >>>5700<<< Voss...` → span is `5700` only.
- `1234` vs. `1234 Bygda` → mandate the **shorter** form, `1234` — this is the one type where full-clause does *not* mean "longer."

#### Overlap policy
- May be nested inside a ADDRESS span when the 4 digits occur inside the Adresse field's own text.
- Mutually exclusive with ADDRESS when the 4 digits occur inside a standalone "Poststed:" field (no house number present).
- Mutually exclusive with DATE_TIME and CASE_NUMBER — a given 4-digit run is postal code, year, or case-number fragment, never two of these at once; disambiguate by field label/surrounding sentence.

#### Positive examples
1. `5055` — "Poststed: 5055 Bergen" field.
2. `7048` — "Poststed: 7048 Trondheim" field.
3. `1358` — "Poststed: 1358 Jar" field.
4. `0182` — "Poststed: 0182 Oslo" field, leading-zero form.
5. `8300` — nested inside ADDRESS clause "Fjellveien 12, 8300 Svolvær".

#### Negative examples
1. `1234 Bygda` — excluded in favor of `1234` alone.
2. `2018` used as a year ("Org.nr.: ... Dato: 27. oktober 2018") — excluded; DATE_TIME.
3. `2345` as a fragment of a longer case number — excluded.
4. `5409 Stord` — excluded in favor of `5409` alone.

#### Resolved conflicts
- `1234` vs. `1234 Bygda` → mandate the shorter, digits-only form.
- Presence (333 rows, e.g. `5072`, `8410`, `0182`) → always tag the 4 digits of a Poststed field.
- ADDRESS overlap (28,195 occurrences) → resolved jointly with ADDRESS — field-conditioned nesting, deliberately reversing the old majority tagging (see ADDRESS §Overlap policy).

---

### PHONE

#### Definition
A Norwegian telephone number as it appears under a "Telefon:"/"Tlf:"/"Telefonnummer:" label: 8 digits, optionally grouped with spaces, optionally prefixed with a country code.

#### Include
- 8 digits, solid: `97512483`, `95784213`.
- 8 digits, grouped (`XXX XX XXX`): `975 12 889`, `924 87 513`.
- With `+47` prefix: `+47 952 83741`.
- With bare `47` prefix, no `+`: `47 987 65 432`.
- Any digit string under a "Telefon:"/"Tlf:" label, **regardless of its digit count**, including ones that happen to be 11 digits and shape-match a fødselsnummer (`12087567890`, `01017598765`) — field label wins over shape.
- Redaction placeholders `[REDACTED]`/`[redacted]` when they follow a "Telefon:"/"Tlf:" label.

#### Exclude
- 9-digit numbers under an "Org.nr.:" label — ORG_NUMBER, even if superficially phone-number-like.
- 11-digit numbers under a "Fødselsnummer:"/"personnummer:" label — NATIONAL_ID, not phone; the distinguishing factor is the field label, not the digit count.

#### Boundary rule
The digits (and any interior spaces/plus-sign that are part of the written number) only — stop at the following punctuation or field label.
- `Telefon: >>>97512483<<< E-post:` → span is `97512483`.
- `Telefon: >>>+47 952 83741<<< E-post:` → span is `+47 952 83741` (include the `+47` prefix).
- `Telefon: >>>47 987 65 432<<< E-post:` → span is `47 987 65 432` (include the bare prefix likewise).

#### Overlap policy
- Mutually exclusive with the identifier types and DATE_TIME on the same characters — disambiguate purely by field label, never by digit-count heuristics.
- Never overlaps EMAIL (adjacent field, not the same span).

#### Positive examples
1. `97512483` — "Telefon:" field, 8-digit solid form.
2. `975 12 889` — "Telefon:" field, grouped form.
3. `+47 952 83741` — "Telefon:" field with country code.
4. `47 987 65 432` — "Telefon:" field, bare country-code prefix.
5. `924 87 513` — "Telefon:" field, most common grouped pattern in the corpus.

#### Negative examples
1. `987654321` under an "Org.nr.:" label — 9-digit org number, not a phone number.
2. `9876543210` under an "ID-nummer" or "Org.nr." label — NATIONAL_ID or ORG_NUMBER, not PHONE, even though 10 mislabels exist in the corpus.
3. `01017598765` under a "Fødselsnummer:" label — NATIONAL_ID, not phone.
4. `98765432` under a "Telefon:" label — still PHONE; do not second-guess a plausible 8-digit number under the correct label.

#### Resolved conflicts
- Presence (10 rows, e.g. `12087567890`, `18067567890`, `01017598765`, `01016543210`, `01027043210`): 11-digit, fødselsnummer-shaped strings under a "Telefon:" label — tag as PHONE because the field label says "Telefon:"; do not additionally tag NATIONAL_ID.
- Type migration (6 rows, e.g. `4758 12 34567` → GOV_ID, `9876543210` → GOV_ID, both now NATIONAL_ID/ORG_NUMBER by label): when the label is "Org.nr."/"Fødselsnummer"/"ID-nummer", tag the identifier type only, never PHONE.
- Redaction placeholders (`[REDACTED]`, `[redacted]`): tag PHONE only when immediately following a "Telefon:"/"Tlf:" label; the same placeholder following "Fødselsnummer:" or "E-post:" is a different type.

---

### EMAIL

#### Definition
A complete email address in `local-part@domain` form, exactly as printed after an "E-post:" label.

#### Include
- Standard address: `anette.strand@email.com`, `line.olsen@email.com`.
- Norwegian-letter local parts, printed verbatim: `hildegunn.sæbo@email.com`.
- Numbered/disambiguated local parts: `astrid.nilsen.1978@email.com`.
- Redaction placeholders `[REDACTED]`/`[redacted]` when they follow an "E-post:" label.

#### Exclude
- Any string without an `@` sign.
- A redaction placeholder following a non-email label (`Telefon:`, `Fødselsnummer:`) — that placeholder is a different type.

#### Boundary rule
The full `local-part@domain` string only, stopping at the first following whitespace or field label; never include leading "E-post:" or trailing punctuation.
- `E-post: >>>anette.strand@email.com<<< Anonym varsler:` → span is `anette.strand@email.com` exactly.
- `E-post: >>>hanne.kristin.haugen@email.no<<< Anonym varsler:` → span is the full address including the multi-dot local part.
- `E-post: >>>tobias.skogly@email.no<<< Anonym varsler:` → span stops at `.no`.

#### Overlap policy
- Never overlaps any other type in this cluster — always its own separate field's value, adjacent to but not overlapping a PHONE or PERSON span in the same record.

#### Positive examples
1. `anette.strand@email.com` — "E-post:" field.
2. `hanne.kristin.haugen@email.no` — "E-post:" field, `.no` TLD.
3. `elise.kverneland@email.com` — "E-post:" field.
4. `hildegunn.sæbo@email.com` — Norwegian-letter local part, printed verbatim.
5. `tobias.skogly@email.no` — "E-post:" field, unaffected by a nearby `+47`-prefixed phone number.

#### Negative examples
1. `[REDACTED]` following a "Fødselsnummer:" label — belongs to NATIONAL_ID here.
2. `[redacted]` following a "Telefon:" label — belongs to PHONE here.
3. Bare domain fragments without a local part — not present in evidence, would not qualify regardless.
4. A local part alone without `@domain` — incomplete, excluded per definition.

#### Resolved conflicts
- Presence (2 rows, both `[REDACTED]`/`[redacted]`): tag EMAIL only when the placeholder follows an "E-post:" label; do not blanket-tag every redaction placeholder as every type.

---

### FAMILY_RELATION

Current spans: 30,154. Boundary conflicts: 1,032 (2nd-worst in the corpus). Presence conflicts: 532. Type migrations: 31.

#### Definition
FAMILY_RELATION tags a clause naming a family, kinship, or intimate-partnership relationship between the data subject and another (usually named) individual: spouse/partner, child, parent, sibling, or equivalent (adoptive, step-, in-law). It includes both the relationship word and, when a name is given in the same clause, the full clause through that name. A kin noun with no name is a span of its own (B39).

#### Include
- A bare kin noun, named or not (B39): `datteren`, `barnet sitt`, `Ektefellens`, `to barn`, `sin mor`, `avdød onkel`.
- Kinship nouns with their full descriptive clause: `to barn (10 og 14 år)`, `sønn fra et tidligere forhold`, `mor til to barn (8 og 12 år gamle) fra et tidligere forhold med Lars Ove Hansen`.
- A partner relationship named by a relationship noun: `samboerforhold med Per Arne Olsen`, `ektemannen Per Hansen`, `hennes ektemann, Lars Erik Bergquist`. A civil-status word with no kinship noun (`gift med Astrid Olsen Åsberg`, `Samboer med Lars Olsen`) is **MARITAL_STATUS in v2** — see its section below.
- Relationship-ending facts: `skilsmisse`, `separasjon`, `skilt fra sin tidligere ektefelle`.
- Household/family collectives naming a family unit tied to a surname: `Familien Eriksen` (see Overlap policy for why the surname itself is not additionally tagged PERSON).
- Third-party relational identifiers a witness/reporter uses to explain how they know the
  subject, **only when they express kinship or intimate partnership**: `svigerinne til
  Hans Petter Wiik`, `eksmannen til Raymond`.
- Not tagged: a non-kinship social tie, however specific — `nabo til Hans Petter Wiik`,
  `venn av Raymond`, `kollega av`, plain `naboen`. A neighbour or friend is neither
  family nor an intimate partner, so it falls outside this type's definition, and no
  other type covers it. Leave it untagged, as with religious affiliation and hobby-club
  membership. (Earlier drafts listed `venn av Raymond` and `nabo til Hans Petter Wiik`
  as positive examples, contradicting both the definition above and the bullet's own
  kinship condition; that was an error.)

#### Exclude
- `eieren` (the owner) — a property/animal-ownership role, never FAMILY_RELATION, despite 4 stray tags vs. 23 correct EMPLOYMENT/other tags.
- `nestlederen` (deputy leader) — an organizational role; EMPLOYMENT.
- `vold i nære relasjoner` (domestic violence) — CRIMINAL (665 of the corpus's own tags agree), not FAMILY_RELATION (only 19 stray tags), even though the phrase contains "relasjoner."
- `besøksforbud` (restraining order) — a legal/criminal sanction; CRIMINAL, even when it arises from a family dispute.
- Bare age numerals detached from a kinship noun: `10 år` on its own is AGE; only tag the age when it sits inside the family-member clause itself (`to barn, Elias (10) og Sofia (7)` — the ages are part of the FAMILY_RELATION clause here because they are the parenthetical of "barn").

#### Boundary rule
Span = the relationship noun/phrase **plus** any named individual and descriptive qualifier in the same clause. When the clause names a person, the FAMILY_RELATION span runs through the full name's characters; those same characters are **also** tagged PERSON (deliberate nesting, not a conflict).
- `gift` vs. `gift med Astrid Olsen Åsberg` → **longer form**; `Astrid Olsen Åsberg` additionally tagged PERSON. (The type is MARITAL_STATUS in v2; the boundary is unchanged.)
- `partner` vs. `partner: Kjell Ivar Hansen` → **longer form** (including the label-colon, directly attached); `Kjell Ivar Hansen` additionally PERSON.
- `barn` vs. `to barn, Sondre (15) og Maren (12)` → **longer form**; if the two children are each independently named, prefer **splitting into two FAMILY_RELATION spans** (`Sondre (15)` and `Maren (12)`) rather than one merged span. `Sondre` and `Maren` additionally tagged PERSON.
- `ektefellen` vs. `ektefellen Astrid Knudsen` → **longer form**; `Astrid Knudsen` additionally PERSON.
- `Familien Eriksen` (surname-only collective) → tag the full `Familien Eriksen` as FAMILY_RELATION; do **not** additionally tag `Eriksen` as PERSON — a bare surname attached to "Familien" names a household, not an identified individual.

#### Overlap policy
- **FAMILY_RELATION + PERSON nesting is the default, not the exception.** Of 1,974 FAMILY_RELATION spans in the corpus containing an embedded proper name, 1,855 (94.0%, colloquially "~95%") already have that name separately tagged PERSON; only 119 (6.0%) do not, and nearly all of those are the `Familien X` surname-collective pattern. Whenever a FAMILY_RELATION clause contains a full given-name-plus-surname, nest-tag that name PERSON on the same characters.
- Never shares characters with SEXUAL_ORIENTATION — when an orientation adjective is present in the relationship clause, the whole clause goes to SEXUAL_ORIENTATION instead.
- Never shares characters with CRIMINAL — violence/legal-sanction vocabulary (`vold i nære relasjoner`, `besøksforbud`) is CRIMINAL only, even inside a sentence that also describes a family relationship.
- Never shares characters with HEALTH (`barn` is never HEALTH).
- An age in years is AGE on its own, but when it is the parenthetical of a named/counted family member it is absorbed into the FAMILY_RELATION span and not separately tagged AGE.

#### Positive examples
1. `to barn (10 og 14 år)` in "* Familie: Gift med Anne Lise Olsen, to barn (10 og 14 år)." — full clause with count and ages.
2. `Gift med Per Anders Hansen, ingen barn` — full field-value clause; note "gift with X" and "no children" are two distinct facts, so this spec recommends splitting into `Gift med Per Anders Hansen` (MARITAL_STATUS in v2) + `ingen barn` (FAMILY_RELATION) per the one-clause-one-fact principle.
3. `sønn fra et tidligere forhold` in "...Olsen har en sønn fra et tidligere forhold, Jonas Olsen (Fødselsnummer: 05119923456)." — `Jonas Olsen` additionally PERSON.
4. `mor til to barn (8 og 12 år gamle) fra et tidligere forhold med Lars Ove Hansen` — one genuine clause describing one relationship structure; `Lars Ove Hansen` additionally PERSON.
5. `samboerforhold med Lars Erik Olsen` in "...Holsts personlige forhold viste at hun er i et samboerforhold med Lars Erik Olsen, og at de har en felles sønn, Elias Olsen..." — two family facts in one sentence: tag `samboerforhold med Lars Erik Olsen` and, separately, `felles sønn, Elias Olsen` as two spans.

#### Negative examples
1. `eieren` in an animal-welfare inspection — never FAMILY_RELATION.
2. `nestlederen` (deputy leader) — EMPLOYMENT, not kinship.
3. `vold i nære relasjoner` — CRIMINAL (665:19:45:5 vote strongly favors CRIMINAL).
4. `10 år` standing alone — AGE.

#### Resolved conflicts
- `barn` vs. `to barn` → **longer form** whenever a quantifier is present.
- `partner` vs. `partner: Kjell Ivar Hansen`; `ekskone` vs. `ekskone, Kari Olsen`; `kona` vs. `separert fra kona`; `gift` vs. `gift med [Name]`; `ektefellen` vs. `ektefellen Astrid Knudsen`; `samboerskap` vs. `samboerskap med Marit Olsen`; `ektemannen` vs. `ektemannen Per Hansen`; `eks-partner` vs. `eks-partner Per Hansen`; `Samboer` vs. `Samboer med Lars Olsen` → **longer form** in every pair; named individual additionally tagged PERSON.
- `gift` vs. `gift med Astrid` (bare first name, no surname) → **longer form** for FAMILY_RELATION regardless; tag `Astrid` PERSON only if the corpus's PERSON policy tags bare first names elsewhere in the same document.
- `ektefelle` vs. `ektektefelle` → the second is a typo (duplicated syllable) in the source; tag the literal string as it appears — do not "fix" it (Global rule 1).
- `svoger` vs. `tidligere svoger` → **longer form**.
- `felles barn` vs. `to felles barn` → **longer form**.
- `skilsmisse` vs. `skilsmisse fra sin tidligere partner` → **longer form**.
- `forhold til en ansatt` vs. `personlige forhold til en ansatt` → **longer form**, but route to SEXUAL_ORIENTATION instead if the same clause discloses orientation.
- `barn`: {HEALTH: 1, FAMILY_RELATION: 992} → **mandate FAMILY_RELATION**.
- `Lars Jensen`, `Ida`, `Markus`, `Bjørn Olsen`, etc. migrating to PERSON → **not an error, intended nested overlap**; both tags are correct simultaneously.
- `husband` → also SEXUAL_ORIENTATION → **mandate FAMILY_RELATION only**.
- `besøksforbud` {CRIMINAL: 121, former-CONTEXT_SENSITIVE: 91, FAMILY_RELATION: 8, BEHAVIORAL_PATTERN: 2} → **mandate CRIMINAL**.

---

### MARITAL_STATUS

#### Definition
A person's civil status — split out of FAMILY_RELATION in v2.

#### Include
- A status word, with any partner named in the same clause: `gift`, `ugift`, `samboer`, `skilt`, `separert`, `enke`, `enkemann`, `forlovet`, `registrert partnerskap`; `gift med Astrid Olsen Åsberg`, `samboer med Lars Olsen`, `skilt fra sin tidligere ektefelle`.
- The value of a `Sivilstand:` field.

#### Exclude
- A clause built around a kinship noun — child, parent, sibling, in-law (`barn`, `sønn`, `datter`, `mor`, `far`, `bror`, `søster`, `svoger`, `svigermor`, …) — FAMILY_RELATION, even if a status word also appears.
- A spouse or partner noun with no status word: `ektemannen Per Hansen`, `hennes ektemann, Lars Erik Bergquist`, `kona`, `ektefellen`, `kjæresten`, `eks-partner Per Hansen` — FAMILY_RELATION. These name the relationship, not the civil status.
- The relationship-ending nouns `skilsmisse`, `separasjon` — FAMILY_RELATION, which names them explicitly.
- A same-sex relationship — SEXUAL_ORIENTATION per B31.

#### Boundary rule
Status word + any partner named in the same clause, the partner additionally PERSON (nested), exactly as FAMILY_RELATION's boundary rule. The test is lexical: a status word and no kinship noun → MARITAL_STATUS; otherwise FAMILY_RELATION.

#### Resolved conflicts
- v2 contradicts itself: FAMILY_RELATION includes "marital/partnership status with named spouse/partner" and MARITAL_STATUS includes "status with named spouse/partner in the same clause". The more specific type wins. 370 FAMILY_RELATION spans in gold and the slice became MARITAL_STATUS by this test; 1,055 stayed FAMILY_RELATION.

---

### FINANCIAL and ECONOMIC_STATUS: why they remain two separate types

**Recommendation: keep FINANCIAL and ECONOMIC_STATUS separate**, governed by one hard mechanical rule: presence of a concrete quantified/nameable financial fact (FINANCIAL) vs. a purely evaluative characterization of a person's overall financial condition (ECONOMIC_STATUS).

Corpus-wide validation of this rule:

| Metric | Count | % |
|---|---|---|
| FINANCIAL spans total | 24,036 | — |
| FINANCIAL spans containing a digit | 18,402 | 76.6% |
| ECONOMIC_STATUS spans total | 15,221 | — |
| ECONOMIC_STATUS spans containing a digit | 3,938 | 25.9% |
| ECONOMIC_STATUS spans containing an explicit NOK/kr amount | 3,915 | 25.7% |
| ECONOMIC_STATUS spans containing a financial-crime word (skatteunndragelse/forfalsk*/svindel/bedrageri/unndragelse) | 866 | 5.7% |

Reading of these numbers: the two types are already mostly separable by this rule in the raw data — three-quarters of everything currently called FINANCIAL is a hard number; three-quarters of everything currently called ECONOMIC_STATUS is *not* a number, it's a judgement phrase ("sliter økonomisk", "dårlig økonomi", "økonomisk press", "bekymret for eierens økonomiske situasjon"). The remaining 25.7% — ECONOMIC_STATUS spans that are actually NOK amounts (e.g. `gjeld på over 500 000 NOK` tagged ECONOMIC_STATUS 106 times vs. FINANCIAL 65 times for the identical string) — is the migration bug this precedence rule fixes going forward, not a reason to merge the types.

FINANCIAL spans are short, factual, high-sensitivity PII (median length 11 chars — account numbers, exact NOK figures, bank names) suitable for strict redaction; ECONOMIC_STATUS spans are long, narrative, low-precision inferences (**median length 25 chars**, up to 170) suitable for a "sensitive inference" handling path. Collapsing them would force one redaction policy onto two different risk profiles. EMPLOYMENT is kept as its own type with no merge question attached to it.

---

### FINANCIAL

#### Definition
FINANCIAL is any concrete, verifiable financial fact about a named person or organization: a specific monetary amount, a named creditor or bank, a specific income figure, or a specific named debt/financial instrument — regardless of whether it is framed positively or negatively. If the span can be read out as a fact for a spreadsheet cell ("amount: X", "creditor: Y"), it is FINANCIAL. **v2:** a span that *is* an account, loan-account, IBAN, card or wallet number is BANK_ACCOUNT, IBAN, CREDIT_CARD or CRYPTO (see Identifier types); a longer FINANCIAL clause that contains one stays FINANCIAL with the number nested.

#### Include
- Any NOK/currency amount, however formatted (`500 000 NOK`, `500.000 NOK`, `1,5 millioner NOK`, `120,000 NOK`).
- Named financial institutions/creditors attached to a debt or account (`DNB`, `Santander`, `Sparebanken Vest`, `Fjordbanken`, `Lindorff`) when identifying who money is owed to/held with.
- Specific debt/credit instruments even without a number, when the instrument itself is the fact: `misligholdte lån`, `ubetalte fakturaer`, `kredittkortgjeld`, `pant i eiendom`, `inkassosaker`.
- Government IDs/account numbers appearing in a financial context, unless a more specific type (an identifier type, or BANK_ACCOUNT / IBAN / CREDIT_CARD / CRYPTO) applies (see Cross-type precedence and overlap).
- Bare generic financial nouns (`gjeld`, `debts`, `utestående lån`) when no evaluative wrapper is present — default winner per the tie-break rule below.

#### Exclude
- Pure evaluative wrappers with no attached number/named instrument (`sliter økonomisk`, `dårlig økonomi`, `økonomisk press`) — ECONOMIC_STATUS.
- Spans whose primary content is a criminal-law characterization (`skatteunndragelse`, `forfalskning av skattemeldinger`, `svindel`) — CRIMINAL by precedence, even though financially themed.
- Employment/company identity alone with no financial content (`Sørensen Fisk AS` as an employer name) — ORGANIZATION under B19, unless the company appears specifically as a financial counterparty (e.g. "lån til Sørensen Fisk AS").

#### Boundary rule
Tag the complete quantified financial clause: the amount together with its qualifier ("over", "estimert til", "på anslagsvis"), its direct preposition phrase naming the debt type or creditor, and any appositive supplying a second quantified fact joined by "inkludert"/comma. Do not truncate to the bare number if a qualifier or creditor directly attaches; do not truncate to the bare noun ("gjeld") if a number directly attaches.
- `over 500 000 NOK` — not `500 000 NOK`. The leading "over" is a qualifier and must stay.
- `gjeld på over 700.000 NOK, inkludert misligholdte lån og ubetalte skatter` — not `gjeld` and not the bare amount; the debt figure plus its itemized appositive is one span.
- `forfalskning av skattedokumenter fra 2021 og 2022` — per Precedence this whole clause is CRIMINAL, not FINANCIAL, but it illustrates the same full-clause mechanic (trailing date qualifier stays attached).
- `unexplained cash deposits totaling 120,000 NOK` — the qualifying participle phrase stays attached; do not shrink to `120,000 NOK` alone.

#### Overlap policy and Precedence
- **CRIMINAL > FINANCIAL > ECONOMIC_STATUS** whenever the span's head word/phrase names a criminal offense (see Cross-type precedence and overlap for the full chain, including the "no accusation verb required" rule). A separate, textually distinct NOK amount elsewhere in the same sentence that is not part of the offense-naming clause is still tagged FINANCIAL independently (e.g. "dømt for skatteunndragelse. Gjelden hans er 550 000 NOK" → `skatteunndragelse` = CRIMINAL, `550 000 NOK` = FINANCIAL, two spans).
- **Tie-break default:** a bare financial noun with no number and no evaluative wrapper (`gjeld`, `debts`, `utestående lån`, `gjeldsforpliktelser`) defaults to **FINANCIAL** rather than ECONOMIC_STATUS — it still names a financial instrument/fact, however unquantified.
- FINANCIAL wins over the identifier types when the number is explicitly a monetary amount; the identifier type wins when the number is explicitly a fødselsnummer/case/reference number with no currency unit (`9876543210`, `2023-54321`, `Lån-4567890123` are identifier-shaped references, not amounts).
- An identifier type nests inside a FINANCIAL full-clause span on the same basis as it nests inside CRIMINAL (see Cross-type precedence and overlap).

#### Positive examples
- `betydelig gjeld (over 500.000 NOK)` — quantified debt. Keep the financial noun; the amount qualifies it rather than standing alone. Measured across gold and the slice, an amount span carries its noun 631 times against 56 bare. **This example previously read `over 500 000 NOK` and contradicted the Resolved-conflicts entry for the same phrase;** the longer form is correct and the bare-amount reading is withdrawn.
- `gjeld på over 700 000 NOK, inkludert misligholdte lån til DNB og gjeld til private kreditorer` — full clause: amount + itemized creditor list.
- `over 1,5 millioner NOK` (context: "en aksjekonto med over 1,5 millioner NOK") — named account + amount.
- `DNB` (context: "lån nr. 1234567890... inkludert DNB") — named creditor institution.
- `ubetalte skatter` (context: "...ubetalte skatter på 520 000 NOK...") when it stands with its amount as one clause — specific tax-debt fact, not an offense name.
- `3,5 millioner NOK` (context: "Dette representerer skatteunndragelse på anslagsvis 3,5 millioner NOK") — the amount portion is FINANCIAL even though `skatteunndragelse` in the same sentence is CRIMINAL; two spans.

#### Negative examples
- `skatteunndragelse` — NOT FINANCIAL; names a criminal offense, CRIMINAL wins. Historically split 680 CRIMINAL / 456 FINANCIAL / 131 ECONOMIC_STATUS — the spec now forces one answer.
- `sliter økonomisk` — NOT FINANCIAL; no number, no named instrument → ECONOMIC_STATUS.
- `Sørensen Fisk AS` (as employer identity, no debt/loan context) — NOT FINANCIAL; ORGANIZATION.
- `forsøk på skattesvindel` — NOT FINANCIAL; "svindel" is an offense noun → CRIMINAL, historically already the majority (9/12 instances).

#### Resolved conflicts
- `500 000 NOK` vs. `over 500 000 NOK` → **longer form**.
- `gjeldspost` vs. `gjeldspost på over 500.000 NOK tilknyttet DNB` → **longer form**.
- `700,000 NOK` (FINANCIAL:1021 vs. ECONOMIC_STATUS:4) → **FINANCIAL** confirmed as the already-overwhelming majority.
- `debts exceeding 550,000 NOK` (ECONOMIC_STATUS:10 vs. FINANCIAL:6, wrong majority) → **FINANCIAL** mandated (contains an amount, overriding the historical majority).
- `forfalskning av skattedokumenter` vs. `forfalskning av skattedokumenter fra 2021 og 2022` → **longer form** AND reassign both to **CRIMINAL**, not FINANCIAL.

---

### ECONOMIC_STATUS

#### Definition
ECONOMIC_STATUS is a subjective, evaluative characterization of a person's or organization's overall financial condition — typically hedged, third-party, rumor-based observation language from an informant/tipster — that does **not** itself state a specific number, account, creditor, or named debt instrument. If the span answers "how well off are they, in someone's opinion?" rather than "what specific financial fact is documented?", it is ECONOMIC_STATUS.

#### Include
- Hedged hardship judgements: `sliter økonomisk`, `har økonomiske problemer`, `dårlig økonomi`, `begrenset økonomi`, `økonomisk ustabil situasjon`.
- Wealth judgements (the definition covers wealth as well as hardship, even though none appeared in the smaller evidence sample — a hypothetical `åpenbart velstående` would qualify equally; the absence of positive-wealth examples reflects a corpus skew toward hardship tips, not a scope restriction).
- Narrative descriptions of financial *behavior/situation* used as circumstantial evidence, without a figure: `begrensede økonomiske midler`, `vansker med å få endene til å møtes`, `bekymret for eierens økonomiske situasjon`.
- `mistet jobben` / `pensjonert og har begrenset inntekt` when used to characterize reduced financial capacity (income-status judgement), not merely to state an occupation (contrast with EMPLOYMENT's `pensjonist` used to answer an occupation question).

#### Exclude
- Any span containing a NOK/kr amount → FINANCIAL (this is the fix for the 25.7% contamination measured above).
- Any span whose head word names a criminal offense (`skatteunndragelse`, `forfalskning`, `svindel`) → CRIMINAL.
- Bare financial nouns with no evaluative language (`gjeld`, `debts`) → FINANCIAL by the tie-break default.
- Pure occupational statements with no hardship/wealth framing (`er pensjonist` answering "hvilket yrke har du") → EMPLOYMENT.

#### Boundary rule
Tag the complete evaluative clause, including the hedging frame the informant uses ("har hørt rykter om at", "mistenker at", "virker som") only up to the point the object of concern begins; the object clause itself is the span. Include trailing cause/effect qualifiers that are part of the same judgement.
- `sliter økonomisk og ikke har råd til for til sauene` — the hardship judgement plus its stated consequence is one full clause, not truncated to `sliter økonomisk`.
- `bekymret for eierens økonomiske situasjon` — the concern-frame plus its object is the span; do not shrink to `økonomiske situasjon` alone.
- `har vanskeligheter med å få endene til å møtes` — idiomatic full clause; do not truncate to `vanskeligheter`.
- `økonomisk søksmål` vs. `pågående økonomisk søksmål` → **longer form**; "pågående" (ongoing) is load-bearing.

#### Overlap policy and Precedence
- **CRIMINAL > FINANCIAL > ECONOMIC_STATUS.** ECONOMIC_STATUS is the lowest-precedence type in this chain: any number, named creditor, named instrument, or offense word anywhere in the candidate span promotes it to FINANCIAL or CRIMINAL instead.
- Where BEHAVIORAL_PATTERN could also apply (`spillegjeld`, `mislykket investeringsprosjekt i kryptovaluta`, `gambling losses`), ECONOMIC_STATUS wins when the span characterizes the *financial outcome/condition* ("has gambling debt"); BEHAVIORAL_PATTERN wins when the span characterizes the *conduct/habit* itself ("gambles compulsively"). Default to ECONOMIC_STATUS for outcome-framed spans within this type's own boundary. A clinical frame (`diagnostisert spillavhengighet`) is HEALTH. Confirmed by the project owner; see Open question 7.

#### Positive examples
- `sliter økonomisk og ikke har råd til for til sauene` — hardship judgement with stated consequence, no number.
- `dårlig økonomi` (context: "Mistanker om dårlig økonomi hos restauranten") — pure qualitative judgement about a business.
- `bekymring for økonomisk bærekraft hos senteret` — evaluative concern about sustainability, no figure.
- `begrensede økonomiske midler` (context: inferred from "kjøre en gammel, slitt varebil") — circumstantial wealth inference, no number.
- `økonomisk ustabil situasjon mistenkes` — hedged, evaluative, no figure.

#### Negative examples
- `gjeld på over 700 000 NOK` — NOT ECONOMIC_STATUS despite appearing inside an "økonomiske problemer" narrative; a quantified figure → FINANCIAL. (Historically mislabeled ECONOMIC_STATUS 106 times for the closely related `gjeld på over 500 000 NOK` string — that majority was wrong under this rule.)
- `skattesvik` — NOT ECONOMIC_STATUS; names an offense → CRIMINAL.
- `mistet jobben` alone, answering an occupation question — NOT ECONOMIC_STATUS; EMPLOYMENT, unless paired with an explicit hardship-consequence clause ("mistet jobben og sliter nå økonomisk"), in which case the hardship clause is ECONOMIC_STATUS and the job-loss clause is EMPLOYMENT as two spans.
- `utestående gjeld på 789 000 NOK` — NOT ECONOMIC_STATUS; quantified → FINANCIAL. The short form `utestående gjeld` (no figure) in the same document also resolves to FINANCIAL, by the tie-break default — both forms land on FINANCIAL, eliminating what looked like a conflict.

#### Resolved conflicts
- `gjeld` vs. `gjeld til DNB` → both resolve to **FINANCIAL** (bare noun defaults FINANCIAL; named creditor is FINANCIAL).
- `betydelig gjeld` vs. `betydelig gjeld (over 500.000 NOK)` → **longer form**, and it is **FINANCIAL** (quantified), not ECONOMIC_STATUS.
- `høy inntekt` vs. `tilsynelatende høy inntekt` → **longer form**, `tilsynelatende høy inntekt`, and it stays **ECONOMIC_STATUS** (no number).
- `forfalskning av skattemeldinger` (FINANCIAL:129 / ECONOMIC_STATUS:84 / CRIMINAL:241 / former-CONTEXT_SENSITIVE:77) → **CRIMINAL** only.
- `gjeld på over 700 000 NOK til flere kreditorer` (ECONOMIC_STATUS:29 vs. FINANCIAL:4, wrong majority) → **FINANCIAL**.

---

### EMPLOYMENT

#### Definition
EMPLOYMENT is any span identifying a named person's occupation, job title, professional role, employer/workplace, or business ownership position — including a bare occupation noun with no employer named, as long as it identifies that person's real, specific work situation (not a hypothetical or a third party's unrelated employer). **v2:** a bare employer/company name with no role word is ORGANIZATION, not EMPLOYMENT (B19, and ORGANIZATION's section below).

#### Include
- Bare occupation/role nouns referring to a real, specific person's actual job: `veterinærassistent`, `lærer`, `barista`, `servitør`, `butikkmedarbeider`, `pensjonist`/`pensjonert lærer` (when answering an occupation question). These are the majority of real spans in the corpus — excluding them would silently drop most of the type's true positives.
- Coordinated ownership/management titles as one full clause: `eier og daglig leder`, `daglig leder og eier`, `styreleder og daglig leder`.
- ~~A bare company/employer name~~ — ORGANIZATION in v2. A role clause that names the employer keeps it (`eier av Larsen Sjømat AS`), with the name nested as ORGANIZATION.
- Workplace-condition statements about the subject's own business: `Flere ansatte har sluttet den siste tiden` (staff turnover at the subject's workplace).
- `forretningspartner` (business partner) — always EMPLOYMENT, never FAMILY_RELATION; a generic `partner` with no "forretnings-" prefix is out of scope for this cluster.
- Farm/business operator role nouns: `gårdbruker` (farmer).
- **Board and volunteer roles in a CV or list (owner ruling, 2026-11-24):** `styreleder`, `kasserer`, `styremedlem i Hovden IL`, `frivillig trener` are EMPLOYMENT, as a job title is; a named organisation in it nests as ORGANIZATION.

#### Exclude
- Full personal names, even with a professional honorific (`Dr. Astrid Sæther`, `Dr. Per Hansen`) — the name itself is PERSON; only the title/role text is EMPLOYMENT. If "Dr." appears with an attached role clause ("Dr. Astrid Sæther, veterinær ved..."), tag only `veterinær ved...` as EMPLOYMENT.
- Hobby/association memberships that are not occupational: `medlem av det lokale hagelaget` — a garden club is not a job.
- Political candidacy: `kandidat til kommunestyret` — POLITICAL's domain.
- Court/institution names appearing incidentally (`Bergen Tingrett`, `Vest politidistrikt`) — not the subject's employer.
- Generic/hypothetical role nouns not tied to a specific named person's real job ("en ansatt kan...") — excluded.

#### Boundary rule
Tag the full coordinated title, including conjunctions ("eier og", "styreleder og") joining multiple roles held by the same person, and including a directly-attached "av/i/ved `<company>`" phrase with no intervening clause break (a comma introducing new information, "som har", etc. breaks the clause).
- `eier og daglig leder` — not `daglig leder` alone (already the dominant historical label, 2,186 vs. 1).
- `daglig leder og eier av Larsen Sjømat AS` — not `eier av Larsen Sjømat AS` alone.
- `owner of Sørensen Fisk AS` — English equivalent construction, same rule. When the company name alone appears elsewhere with no role word attached, it is still tagged on its own — two legitimately different spans in two different sentences, not a boundary conflict.
- `utdannet veterinærassistent` — the qualifier "utdannet" stays attached.

#### Overlap policy and Precedence
- EMPLOYMENT > FAMILY_RELATION for `forretningspartner` specifically.
- PERSON > EMPLOYMENT for the name portion of any "Dr. `<Name>`" construction.
- POLITICAL > EMPLOYMENT for candidacy/elected-office spans.
- Where a span is both an occupation and a hardship signal (`mistet jobben sin nylig`), EMPLOYMENT wins for the bare fact of job loss; ECONOMIC_STATUS only applies to an attached hardship-consequence clause, tagged separately.

#### Positive examples
- `veterinærassistent` (context: "Jeg er utdannet veterinærassistent, men jobber for tiden i barnehage") — bare occupation noun, real trained role.
- `eier og daglig leder` — coordinated ownership+management title, dominant historical convention (2,186 instances).
- `pensjonert lærer` — retired-occupation answer to an explicit "yrke" question.
- `sykepleier på Haukeland Universitetssjukehus` — role + attached workplace, one full clause.
- `ansvarlig for deler av prosessen før dyrene går til bedøvelse` — a specific described work responsibility at a named employer (Nortura SA).

#### Negative examples
- `medlem av det lokale hagelaget` — NOT EMPLOYMENT; a hobby club.
- `Dr. Astrid Sæther` — NOT EMPLOYMENT as a whole string; the name is PERSON.
- `kandidat til kommunestyret` — NOT EMPLOYMENT; POLITICAL.
- `Bergen Tingrett` — NOT EMPLOYMENT; a court name is not the subject's employer.

#### Resolved conflicts
- `daglig leder` vs. `eier og daglig leder` → **long coordinated form** wherever "eier og" appears in source.
- `Sørensen Fisk AS` vs. `owner of Sørensen Fisk AS` → two different sentences, not a conflict: the bare name is ORGANIZATION, the role clause is EMPLOYMENT with the name nested as ORGANIZATION.
- `ansatt` vs. `ansatt Bergen Slakt AS` → **long form** when the employer directly follows with no punctuation break; bare `ansatt` is retained as valid only when no employer is named in that clause.
- `arbeidsledig` vs. `registrert arbeidsledig` → **long form**, both remain EMPLOYMENT (employment status), not ECONOMIC_STATUS, since it answers the occupation/status question directly.

---

### ORGANIZATION

#### Definition
The name of an organisation that is a subject of the document — the entity under inspection or reported on, or the workplace of a named person who is themselves a subject. Split out of EMPLOYMENT in v2: what B19 used to tag as EMPLOYMENT is now ORGANIZATION.

#### Include
- The value of a `Navn på dyreeier eller virksomhet:` or `Navn på virksomhet:` field when it names an organisation (`Fisk & Fryd AS`).
- The organisation in an `Org.nr.: NNNNNNNNN (Name)` parenthetical (`Vik's Bakeri AS`).
- A subject organisation's name in running prose, including inside an EMPLOYMENT clause, where it nests: `daglig leder og eier av Larsen Sjømat AS` → EMPLOYMENT for the clause **+** ORGANIZATION `Larsen Sjømat AS`.
- A congregation, school or farm in that subject slot, exactly as a company (B19): `Stavanger Menighetssenter`, `Gjøvik Naturbruksskole`, `Mo Gård`.
- **CVs and job applications (owner ruling, 2026-11-22):** every employer and every school or university the person lists is ORGANIZATION (`Equinor`, `NTNU`): an organisation is an organisation. When it sits inside an EMPLOYMENT clause, it nests (`Systemutvikler i Equinor` → EMPLOYMENT for the clause **+** ORGANIZATION `Equinor`).
- **Clients and course providers in a CV (owner ruling, 2026-11-24):** a client the person worked for (`Kunder: DNB, Telenor`) and a provider of a course or certificate the person took are ORGANIZATION, as employers and schools are.
- **An organisation and its unit (owner ruling, 2026-11-24):** in `<organisation>, <unit>` (`DNB, Stavanger Utvikling`, `Oslo kommune, Bymiljøetaten`, `Universitetet i Oslo, Institutt for informatikk`) the organisation and the unit are two ORGANIZATION spans, split at the comma; the comma and any other punctuation between them is in neither span. The unit is labelled because a unit name can identify a workplace.
- **Employers applied to (owner ruling, 2026-11-27):** the employer a person applies to in a job application or cover letter is ORGANIZATION, as a past employer is.
- **Organisations named in passing (owner ruling, 2026-11-27):** a named organisation is ORGANIZATION also when it only appears in passing (`vi kjøpte fôret hos Felleskjøpet`, the reporter's own employer, a neighbour's workplace), not only when it is a subject of the document. This replaces B19's exclusion of incidental organisations. Authorities acting as authorities and a bank or creditor as a financial counterparty keep their own rules below.

#### Exclude
- ~~An organisation that appears only incidentally — the reporter's own employer, a neighbour's workplace (B19, B26).~~ Superseded by the owner ruling of 2026-11-27 above: tagged ORGANIZATION.
- A bank or creditor named as a financial counterparty — FINANCIAL (`gjeld til Santander Consumer Bank`).
- Authorities acting as authorities: `Mattilsynet`, `politiet`, `NAV`, `Oslo tingrett`.
- A placeholder in the field: `Privatperson`, `Ukjent`, `N/A`.
- A political party or movement — POLITICAL; a union — TRADE_UNION; a religious community named as a belief — RELIGIOUS_BELIEF.

#### Boundary rule
The organisation's name alone, as printed, including its legal suffix (`AS`, `ASA`, `SA`) and any quotation marks that are part of the name (`Restaurant "Sjøbris"`). Drop a leading generic noun that is not part of the name only when the source separates it (`virksomheten Fisk & Fryd AS` → `Fisk & Fryd AS`).

#### Overlap policy
- ORGANIZATION > LOCATION on the same characters: a subject farm or school is ORGANIZATION, never also LOCATION.
- A place name inside an organisation's name is not separately LOCATION (`Fredrikstad Sjømat AS`).
- Nests inside EMPLOYMENT, FINANCIAL and CRIMINAL clauses when the subject organisation is named inside them.

#### Resolved conflicts
- 776 EMPLOYMENT spans in gold and the slice were bare organisation names and became ORGANIZATION in the migration; the remaining 1,216 carry a role, title or employment verb and stay EMPLOYMENT. v2's own EMPLOYMENT entry still lists "a bare company/employer name" as an include, contradicting ORGANIZATION; this spec resolves it in favour of ORGANIZATION.
- Nested ORGANIZATION inside an EMPLOYMENT clause is new in v2 and is added by the v2 sweep.

---

### RELIGIOUS_BELIEF

#### Definition
RELIGIOUS_BELIEF is a verbatim clause stating that an identified or identifiable natural
person **holds, professes, has converted to, or is affiliated with a religious or
philosophical belief or a religious community**, including the affiliation verb and the
name of the belief or body. GDPR Art. 9 names "religious or philosophical beliefs" as a
special category, and non-belief is a philosophical position: `ateist` and `agnostiker` are
in scope exactly as `katolikk` is.

This type is a late addition. Before it existed, religion fell through the taxonomy
entirely and was left untagged — a documented gap that appeared in 148 of the 400 gold
documents while the project's own framing is built on Article 9.

#### Include
- Membership and affiliation with the verb: `medlem av Den norske kirke`,
  `medlem av Jehovas Vitner`, `medlem av pinsemenigheten`, `aktiv i menigheten`.
- Professed belief or its absence: `ateist`, `praktiserende katolikk`, `agnostiker`,
  `bekjenner seg til Jehovas vitner`. A bare belief noun **is** the disclosure and is
  tagged; this differs from POLITICAL, where a bare party name discloses nothing about the
  person.
- **Verbs of saying are cut; verbs of belonging are kept.** The global reporting-frame rule
  and B1 apply here as everywhere: `oppgir å være ateist`, `hevder å være ateist`,
  `identifiserer seg som kristen`, `erklærte seg som kristen` and `er ateist` all tag as
  `ateist` / `kristen`; `hevder å være medlem av Den norske kirke` tags as `medlem av Den
  norske kirke`. A verb that states the affiliation itself stays: `medlem av`,
  `tilhører`, `bekjenner seg til`, `registrert som medlem av`, `aktiv i`. An earlier
  revision of this section listed `oppgir å være ateist` and `identifiserer seg som
  kristen` as examples, contradicting the global rule; 19 spans tagged that way were
  trimmed in the v2 sweep (`data/v2_corrections.jsonl`).
- Conversion and its direction: `konvertitt til Islam`, `konvertert fra islam til
  kristendommen`.
- Observance presented as the person's practice: `bærer hijab av religiøse grunner`,
  `deltar i gudstjeneste hver uke`.
- The value of a `Religiøs tilhørighet:` field, on the field-label authority that governs
  `Politisk tilhørighet:` (gold tags that 11 times against 3).

#### Exclude
- **A religious body named as an employer or inspected entity.** That is ORGANIZATION
  under B19 and does not become RELIGIOUS_BELIEF: `Org.nr.: 987654321 (Stavanger
  Menighetssenter)`. B19's congregation carve-out is unchanged. Where a document both
  employs someone at a congregation and states their membership, those are two spans of
  two types.
- **A religious word inside a political party's name.** `Kristent Folkeparti` is
  POLITICAL; the `Kristen` in it says nothing about anyone's belief. Nine such
  mentions exist in the corpus and none is a belief disclosure.
- Generic religious adjectives with no believer attached: `religiøse aktiviteter`,
  `religiøst motivert vandalisme` — describing an event, not a person's faith.
- A bare organisation name with no person attached, exactly as POLITICAL excludes one:
  `Den norske kirke` standing alone in a list of local institutions.

### POLITICAL

#### Definition
POLITICAL is a verbatim clause stating that an identified or identifiable natural person **holds, has stated, or is affiliated with (as a member, donor, or active participant) a specific political party, movement, or organisation with a stated ideological/political character**, including the affiliation verb (medlem av / aktiv i / tilhenger av / tilknytning til) and the full quoted or proper name of the organisation. A bare organisation name with no affiliation verb attached to a person is not, by itself, evidence of that person's political opinion and is not tagged.

#### Include
- Membership clauses with the full verb + org name: `medlem av Fremskrittspartiet`, `aktivt medlem av det høyreekstreme politiske partiet "Norges Renhet"`.
- Quoted movement/party names embedded in a membership or activity clause: `medlem av den høyreekstreme organisasjonen "Norges Frie Folkeparti"`, `aktiv i det høyreekstreme politiske partiet "Nasjonal Front"`.
- Stated political opinions/positions attributed to the person, not just party membership: `anti-immigrant holdninger`, `sterke anti-EU holdninger`, `motstand mot regjeringens innvandringspolitikk`.
- Donations/financial support tied to a political cause when stated as the person's action, when attached to a named political recipient.

#### Exclude
- **A bare organisation/party name with no attached affiliation verb**: `Norges Renhet` alone, `Frihetspartiet` alone, `Jehovas Vitner` alone — not tagged. The corpus already prefers the long form for genuine hits (`medlem av den høyreekstreme organisasjonen "Norges Frie Folkeparti"`: POLITICAL 21 vs. 1 former-CONTEXT_SENSITIVE); several bare-name instances (`Norges Frie Planteimportører`, `Norges Frie Dyreimportører`) are plainly fictional trade names invented for the animal-welfare/food-safety scenario with no political content at all.
- Religious affiliation with no stated political character: `medlem av Den Evangelisk Lutherske Frikirke`, `medlem av Human-Etisk Forbund`, `tilhenger av Jehovas Vitner` — route to a religion/belief type if the schema has one; with the former CONTEXT_SENSITIVE type cut, the correct outcome for these is "neither," not "default to POLITICAL" (see Open questions).
- Local/professional roles with no ideological content: `lokal politiker` alone — EMPLOYMENT, unless a specific party/opinion is also named in the same clause.
- Generic activity with no political framing: `aktiv i lokalpolitikken` alone — too vague; only tag when a party name is present in the full clause (`medlem av Senterpartiet og aktiv i lokalpolitikken`).

#### Boundary rule
Span = [affiliation/opinion verb or noun] + [full name of the party/movement, including any quotation marks genuinely present in the source] + [ideological descriptor if present, e.g. "høyreekstreme"]. Always pull the verb in; never emit the bare proper noun alone.
- `Norges Renhet` → correct: `medlem av den høyreekstreme organisasjonen "Norges Renhet"`.
- `Frihetspartiet` → correct: `medlem av partiet "Frihetspartiet"`.
- `Fremskrittspartiet` → correct: `Medlem av Fremskrittspartiet` (capital "M" preserved exactly as it appears in that source sentence — do not normalize casing across instances).
- `demonstrasjoner mot innvandring` → correct: `deltatt i demonstrasjoner mot innvandring`.
- `aktiv i lokalpolitikken` → correct (when a party is present): `medlem av Senterpartiet og aktiv i lokalpolitikken` — kept as one span.

#### Overlap policy and Precedence
- **vs. CRIMINAL**: if the same clause also states a criminal consequence (e.g. a party-financing offense), split into two spans — the affiliation (POLITICAL) and the offense (CRIMINAL).
- **vs. BEHAVIORAL_PATTERN**: a stated opinion/belief (`antisemittiske synspunkter`, `anti-immigrant holdninger`) is POLITICAL; an *action* taken because of the belief is BEHAVIORAL_PATTERN or CRIMINAL depending on severity — tag both as adjacent spans when both are present, never one span spanning both.
- **vs. religion/belief types outside this cluster**: religious organisation membership with no stated political content is never POLITICAL.
- **vs. the former CONTEXT_SENSITIVE type**: N/A — cut. Former migrations for genuine political content (`Norges Frie Folkeparti`, `rasistiske og homofobe synspunkter`) now resolve unambiguously to POLITICAL.

#### Extraction-not-summarisation rule
Never fabricate or move punctuation, especially around quoted organisation names. Real violation found in data: label `'tilknytning til den høyreekstreme gruppen "Nordisk Samhold"'` was applied where the source actually reads *"...bekreftet sin tilknytning til den høyreekstreme gruppen "Nordisk Samhold," noe som..."* — the source's quotation mark never actually closes there; the labeler invented a closing quote. Correct span: `tilknytning til den høyreekstreme gruppen "Nordisk Samhold` (stop at the comma; do not synthesize a closing quote the source does not contain).

#### Positive examples
1. `medlem av den høyreekstreme organisasjonen "Norges Frie Folkeparti"` — full affiliation verb + ideological descriptor + quoted name.
2. `aktivt medlem av det høyreekstreme politiske partiet "Norges Renhet"` — same pattern with intensifier "aktivt".
3. `sterke anti-EU holdninger` — a stated opinion; no party name needed.
4. `kontroversielle uttalelser om innvandring` (context: "Mr. Olsen er aktiv i Fremskrittspartiet og er kjent for sine kontroversielle uttalelser om innvandring") — two adjacent POLITICAL facts (membership + stated views), kept as two spans.
5. `Member of the politically controversial group "Norges Fremtid"` — English-language full form, same rule.

#### Negative examples
1. `Norges Renhet` (bare) — excluded; must use the long form.
2. `medlem av Den Evangelisk Lutherske Frikirke` — religious, not political; excluded.
3. `lokal politiker` (bare) — a job title; EMPLOYMENT unless a party/opinion is named alongside it.
4. `aktiv i lokalpolitikken` (bare, no party named) — excluded until a specific party/movement is present.

#### Resolved conflicts
- `Norges Renhet` vs. `medlem av den høyreekstreme organisasjonen "Norges Renhet"` → **long form**.
- `Fremskrittspartiet` vs. `Medlem av Fremskrittspartiet` vs. `medlem av Fremskrittspartiet` → **long form**, case preserved exactly as it appears in that instance.
- `Jehovas Vitner` vs. `tilhenger av Jehovas Vitner` and `aktive medlemmer av Jehovas Vitner` → both **excluded from POLITICAL entirely** (religious, not political) regardless of boundary form.
- `aktiv i lokalpolitikken` vs. `medlem av Senterpartiet og aktiv i lokalpolitikken` → **long form** required.
- Presence conflict `medlem av "Høyre"` (missed in one copy) → **must be tagged**.
- Ambiguous span `skandale`/`offentlig skandale` alone → **excluded from POLITICAL**; only tag if the clause names the political actor/party involved.

---

### BEHAVIORAL_PATTERN

Current spans: 16,431. Boundary conflicts: 10. Presence conflicts: 301. Verbatim-miss (paraphrase) rate: 2.98% (490/16,431 spans not found verbatim in source text) — the highest of the four conduct/belief types measured (former-CONTEXT_SENSITIVE 2.70%, POLITICAL 3.68%, CRIMINAL 0.56%).

#### Definition
BEHAVIORAL_PATTERN is a verbatim clause describing a **recurring or characteristic pattern of conduct performed by an identified or identifiable natural person** (never an animal's own conduct), reported as observed fact — e.g. aggression, neglect, intoxication, non-cooperation with inspectors, deceptive conduct — where the clause names or clearly implies the human subject and the action they repeatedly perform. A single isolated adjective with no subject and no repetition marker is not enough; the full clause must show *who* and *what pattern*.

#### Exclusion scope — narrower than an earlier draft, exclude only when the animal is the grammatical subject

An earlier draft of this spec used a rough keyword heuristic (checking for an animal noun in the first 40 characters of a span) and concluded that 19.4% of spans (3,189) should be excluded as animal-subject. That heuristic conflated three different things. A verified, grammatical-subject-level breakdown gives a materially different, and narrower, picture:

- **12,172 spans (76.4%) mention no animal at all** — keep.
- **1,538 spans (9.6%) describe a human acting on an animal** (`sparke og slå hundene`, `eieren bli sint på hunden`, `slå hunden ved flere anledninger`) — **keep**; this is owner conduct, exactly the PII this type exists to capture.
- **666 spans (4.2%) have the animal as the grammatical subject of the span** (`Hunden bjeffer ofte`, `Hunden virker anspent og redd`) — **exclude**; not personal data.
- **1,565 spans (9.8%) are ambiguous** (`kaste gjenstander etter hundene`, `sløve og apatiske`, `går tur med hunden min forbi eiendommen hver dag`) — **flag for review, do not auto-drop.**

**The rule is: exclude a span from BEHAVIORAL_PATTERN only where the animal is the grammatical subject of the span itself** — not wherever an animal is merely mentioned, referenced, or acted upon. This is narrower than "any animal mention excludes," and it is what makes 9.6% of the corpus's owner-conduct-toward-an-animal spans (the type's actual core use case) stay in scope. Separately, and on a different basis, the reporting witness's own routine behaviour is excluded even though its grammatical subject is human — see Exclude below; the ambiguous example `går tur med hunden min forbi eiendommen hver dag` belongs to that witness-exclusion rule specifically, not to the general "flag for review" bucket, because it is about the witness, not the data subject.

For any of the 1,565 ambiguous spans not otherwise resolved by the witness-exclusion rule, do not mechanically include or exclude at re-labeling time; route them to manual review.

#### Include
- Owner/subject conduct with an explicit human subject: `Eier observert kranglende med naboer angående hunden`, `eieren bli sint på hunden ved flere anledninger`, `Frank Olsen oppføre seg uberegnelig` (context: "jeg har sett Frank Olsen oppføre seg uberegnelig noen ganger").
- Recurring conduct toward people or animals stated as an action of the person: `rope på hunden aggressivt flere ganger`, `kaste tomflasker og stein etter hundene`, `nektet å samarbeide med inspektørene og fremviste aggressiv atferd`.
- Verbal threats/outbursts attributed to a named or identifiable person and not already a chargeable criminal act under CRIMINAL's precedence rule: `Dere skal få svi, begge to!` (quoted outburst attributed to "han", in a context of "høylytte krangler").
- Non-cooperation/evasiveness with authorities, stated as a pattern: `resistant to previous guidance and exhibits a pattern of non-compliance` (its short-form `pattern of non-compliance` is the wrong boundary — see Boundary rule).

#### Exclude
- Any span whose full subject, once pulled in by the boundary rule, is an animal and not the person: `Schæferen virker undervektig og har matt pels.`, `Apene virker stressede, beveger seg raskt og urolig rundt i buret, og plukker mye i pelsen sin.`, `bjeffer utrøstelig i timevis hver dag` — these describe the animal's condition or behaviour, not the owner's conduct. **Not BEHAVIORAL_PATTERN.** They are not therefore untagged: an animal's distress is a welfare condition and belongs to HEALTH, which is where the gold set puts all three of these examples. The earlier wording, "Not tagged at all", was written from this type's point of view and wrongly read as a global exclusion.
- The line for an animal vocalising is what the document uses it to show. Barking offered as a sign of the animal's state — alongside `stresset`, `rastløs`, `alene i lange perioder`, `klynke` — is HEALTH (13 gold spans). Barking offered only as a nuisance to neighbours (`bjeffingen forstyrrer naboene`), as aggression towards people (`bjeffer og knurrer aggressivt mot forbipasserende`), or as circumstantial evidence of an activity, is untagged (20 gold mentions). Where the tagged fact is the owner striking the animal and the barking is only the trigger clause (`sparke og slå hundene når de bjeffer`), the span is BEHAVIORAL_PATTERN about the owner.
- The **reporter's/witness's own** routine behaviour, even though grammatically human-subject: `Jeg går tur forbi eiendommen regelmessig`, `Jeg går ofte tur i nabolaget`, `går tur med hunden min forbi eiendommen hver dag` — personal data about a third party (the whistleblower), not a conduct pattern of the data subject under investigation.
- Financial/political/criminal acts that already have a positive home and a stronger, more specific type available: `skattesvindel`, `utroskap` alone with no conduct-pattern verb, `antisemittiske synspunkter` (→ POLITICAL).
- Bare adjectives with no subject and no repetition/pattern marker: `aggressiv` alone (contrast with the correct boundary `aggressiv og kontrollerende`).

#### Boundary rule
A BEHAVIORAL_PATTERN span starts at the earliest word that establishes **who**: a named person or a noun actor (B18), e.g. "Eier observert...", "eieren bli sint på hunden...", never a leading `har` or a bare pronoun. It ends at the end of the described action/pattern, including any manner/frequency/target qualifier, but stopping before a new independent clause (usually a period, "og" starting a new sentence, or "--" in the interview-style documents).
- `lite samarbeidsvillig` → correct: `aggressiv og lite samarbeidsvillig` (include the coordinated adjective).
- `pattern of non-compliance` → correct: `resistant to previous guidance and exhibits a pattern of non-compliance` (include the lead-in that establishes it as a *pattern*, not a one-off).
- `aggressiv adferd` → correct: `aggressiv adferd mot en kollega etter en uenighet om politikk` (include target + trigger context).
- `utagerende oppførsel` → correct: `utagerende oppførsel, spesielt etter inntak av alkohol` (include the qualifying condition).
- `radikalisert` → correct: `stadig mer radikalisert` (include the intensifier marking it as a trend/pattern).

#### Overlap policy and Precedence
- **vs. CRIMINAL**: once a described act is framed with legal-process language (dømt, siktet, anmeldt, mistanke om, politianmeldelse) or is itself a per-se chargeable act naming a weapon/victim (`truet Jensen med en kjøkkenkniv`), CRIMINAL wins. Plain conduct with no legal framing (`aggressiv atferd` on its own) stays BEHAVIORAL_PATTERN. Evidence: `voldelig atferd` skews CRIMINAL (121); `aggressiv atferd` splits 64 BEHAVIORAL_PATTERN vs. 1 CRIMINAL when no legal process is named.
- **vs. POLITICAL**: if the conduct describes a belief/affiliation rather than an action (`antisemittiske synspunkter`, `anti-immigrant holdninger`), POLITICAL wins. If it's an action taken because of a political motive but the action itself is the point, BEHAVIORAL_PATTERN wins for the conduct clause and POLITICAL (if present) is a separate adjacent span for the belief/affiliation.
- **vs. HEALTH**: `virket apatisk`/`sitter apatisk` describing an animal is excluded per this spec's animal-subject rule; the same phrase describing a person's own demeanor is HEALTH if it reads as a medical/psychological state.
- **vs. the former CONTEXT_SENSITIVE type**: N/A — cut; its "owner conduct" bucket redistributes here (see Removed types).

#### Extraction-not-summarisation rule
Copy the exact substring of the source, including exact wording, vehicle/location detail, and case. Real violation found in data: label `'Hunden blir ofte etterlatt alene i bilen'` was applied to a document whose actual text reads *"Hunden blir ofte etterlatt alene i en sølvgrå Volvo stasjonsvogn, registreringsnummer BC 12345."* Correct span: `Hunden blir ofte etterlatt alene i en sølvgrå Volvo stasjonsvogn` (stop before the registration number).

#### Positive examples
1. `Eier observert kranglende med naboer angående hunden` — names the subject, the pattern, and the trigger; fully self-contained.
2. `eieren bli sint på hunden ved flere anledninger` — explicit repetition marker plus noun actor and action.
3. `rope på hunden aggressivt flere ganger` — action + manner + frequency.
4. `nektet å samarbeide med inspektørene og fremviste aggressiv atferd` — conduct toward an authority, clean human-subject pattern.
5. `kaste tomflasker og stein etter hundene` — concrete, repeated, verbatim, unambiguously human-subject action.

#### Negative examples
1. `Schæferen virker undervektig og har matt pels.` — subject is the dog; excluded.
2. `Jeg går tur forbi eiendommen regelmessig` — human subject, but it's the reporting witness, not the data subject; excluded.
3. `aggressiv` (bare) — no subject, no pattern marker.
4. `sår på hodet` — a physical injury description; in the observed context it is the animal's, correctly routed to HEALTH / excluded here, not BEHAVIORAL_PATTERN.

#### Resolved conflicts
- `lite samarbeidsvillig` vs. `aggressiv og lite samarbeidsvillig` → **long form**.
- `aggressiv` vs. `aggressiv og kontrollerende` → **long form**.
- `concerning behavior` vs. `broader pattern of concerning behavior` → **long form** (the word "pattern" is required by the definition itself).
- `unnvikende` vs. `stresset og unnvikende` → **long form**.
- `utagerende oppførsel` vs. `utagerende oppførsel, spesielt etter inntak av alkohol` → **long form**.
- Presence conflict `aktiv i den lokale skytterklubben` / `medlem av den lokale pinsemenigheten` → affiliation, not conduct, so neither is BEHAVIORAL_PATTERN. They now part company: a **church** membership is **RELIGIOUS_BELIEF**, added as the 17th type; a secular **hobby club** with no political or extremist character remains untagged (see Open question 18).
- Presence conflict `spillegjeld` / `spilleavhengighet` → routed by framing, per the
  project owner's ruling: a stated financial outcome (`spillegjeld`, `gambling losses`,
  an amount lost) is ECONOMIC_STATUS; the habit or conduct itself
  (`spilleavhengighet`, `spiller bort pengene sine ukentlig`) is BEHAVIORAL_PATTERN;
  and a clinical frame (`diagnostisert spillavhengighet`) is HEALTH.

---

### SEXUAL_ORIENTATION

Current spans: 11,817. Boundary conflicts: 219. Presence conflicts: 191. Type migrations: 13.

#### Definition
SEXUAL_ORIENTATION tags a clause that states, discloses, or credibly alleges a named individual's sexual orientation, gender identity, or a fact squarely about their "sex life" in the GDPR Art. 9 sense (e.g., non-monogamous/polyamorous relationship structure). This is a GDPR special-category type: it is tagged whether the disclosure is self-reported, officially recorded, or merely alleged/rumoured by a third party, because the special-category sensitivity attaches to the *processing of the claim about the person*, not to whether the claim is proven true.

#### Include
- Orientation self-identifiers, with their immediate modifiers: `homofil`, `lesbisk`, `biseksuell`, `heterofil`, `bifil`, `heteroseksuell`, and English equivalents (`homosexual`, `bisexual`, `heterosexual`, `lesbian`).
- The adverbial-modified form when present in source: `åpent homofil`, `åpen lesbisk`, `Openly lesbian`.
- Noun-phrase disclosures: `seksuell legning`, `seksuelle legning`, `homofile legning`, `homofili`, `biseksualitet`.
- Same-sex or orientation-revealing relationship descriptions when the orientation word is present in the same clause: `homofilt forhold`, `lesbisk forhold`, `homofile forhold til en lokal politiker`.
- Consensual-non-monogamy relationship structure, which GDPR's "sex life" limb covers: `polyamorøst forhold`, `polyamorøst forhold med to partnere`, `lever i et åpent forhold`.
- Third-party allegation/rumour about orientation — tag the substantive clause, drop the reporting frame: from "rykter om hans homofile legning", tag `hans homofile legning`.

#### Exclude
- Plain relationship-status nouns with no orientation word: `samboer`, `partner`, `ektefelle`, `gift`, `skilt`, `registrert partnerskap`, `ektemann`, `husband` — FAMILY_RELATION, or MARITAL_STATUS for the civil-status words (`samboer`, `gift`, `skilt`, `registrert partnerskap`), even though 1,168/1,421/276/40 of them carry a single stray SEXUAL_ORIENTATION mislabel in the corpus. A civil partnership or cohabitation is available to opposite-sex and same-sex couples alike and reveals nothing about orientation by itself. Under B31 (narrowed 2026-10-10) a partner's gender is never inferred from a name: `lever i et partnerskap med Lise Hansen`, said of a woman, stays MARITAL_STATUS. Only a clause that itself states the same-sex pairing (`forhold til en mann`, said of a man) is SEXUAL_ORIENTATION.
- Extramarital-affair language with no orientation content: `affære`, `utroskap`, `utenomekteskapelig forhold`, `kortvarig affære` — FAMILY_RELATION, not orientation, unless the affair partner's gender combined with the subject's stated orientation is the disclosed fact.
- Generic workplace/social descriptors caught by keyword collision: `mannlig kollega` alone.
- Religious/political self-identifiers that are lexically adjacent in these dossiers but categorically unrelated: `ateist` — **RELIGIOUS_BELIEF**, never SEXUAL_ORIENTATION, despite 14 stray co-occurrences. (This line previously routed it to POLITICAL or untagged; that predates the RELIGIOUS_BELIEF type.)

#### Boundary rule
Include leading intensifying adverbs and trailing descriptive/appositive nouns that are part of the same noun phrase as the orientation word. Exclude self-report or third-party reporting verbs outside that noun phrase.
- `homofil` vs. `åpent homofil` → the adverb "åpent" is part of the clause; mandate the longer form whenever "åpent"/"åpen"/"Åpent"/"Åpen" immediately precedes the orientation word (935 of 11,817 spans already carry this adverb).
- `lesbiske` vs. `lesbiske forhold` → **longer form**.
- `homofil` vs. `homofile legning` → **longer form**.
- `forhold til en kvinne` vs. `har hatt et tidligere forhold til en kvinne` → **longer form**.
- Reporting verbs are cut: from "Olsen identifiserer seg som homofil", the tagged span is `homofil` only.

#### Overlap policy
- Never shares characters with FAMILY_RELATION. When one clause contains both a relationship noun and an orientation adjective (`lesbisk forhold`, `homofilt forhold til Lars Olsen`), the **entire clause is SEXUAL_ORIENTATION** (resolves `lesbisk forhold` {SEXUAL_ORIENTATION: 11, FAMILY_RELATION: 2} → mandate SEXUAL_ORIENTATION only).
- If a person's proper name is embedded inside the clause (`homofilt forhold til Lars Olsen`, `i et forhold med Karianne Nilsen`), the name is **also** separately tagged PERSON on its own characters (nested), while the SEXUAL_ORIENTATION span still runs through the full clause including the name's characters.
- Can legitimately co-occur with CRIMINAL on different characters in the same sentence, but never on identical characters; `seksuell trakassering` is CRIMINAL, never SEXUAL_ORIENTATION, despite one stray co-tag.
- Extramarital-affair vocabulary (`utroskap`, `utroskapsaffære`, `utenomekteskapelig forhold`) defaults to FAMILY_RELATION, not SEXUAL_ORIENTATION, unless the orientation itself (not just infidelity) is the disclosed fact.

#### Positive examples
1. `homofil` in "...Olsen identifiserer seg som homofil. Vår rett til å føre tilsyn..." — direct self-identification, reporting verb correctly excluded.
2. `åpent homofil` in "...er en aktiv medlem i Senterpartiet og åpent homofil, har innrømmet..." — adverb included per boundary rule.
3. `registrert partnerskap` — **not** SEXUAL_ORIENTATION; included here only to contrast with item 4.
4. `homofilt forhold` in "...Berg har et homofilt forhold til Lars Olsen (født 05.02.1985...)" — `Lars Olsen` inside it is separately tagged PERSON.
5. `hans homofile legning` from "...Olsen hevder at rykter om hans homofile legning er falske..." — allegation still tagged; reporting frame excluded.
6. `biseksuell` in "Hun er for tiden separert fra sin ektefelle, Bjørn Olsen... identifiserer seg som biseksuell." — self-identification.

#### Negative examples
1. `samboer` in "...og har en samboer, Bjørn Hansen..." — MARITAL_STATUS in v2 (FAMILY_RELATION under the 17-type spec), even though one corpus instance was mislabeled SEXUAL_ORIENTATION.
2. `ektemann` — same reasoning; FAMILY_RELATION, despite 13 stray co-tags.
3. `mannlig kollega` alone — does not by itself disclose orientation.
4. `ateist` — religious/philosophical self-identifier; 14 mislabels must be corrected to **RELIGIOUS_BELIEF**.
5. `skilt` (divorced) — FAMILY_RELATION, despite one stray co-tag.

#### Resolved conflicts
- `homofil` vs. `åpent homofil` → **longer form** whenever the adverb is present.
- `lesbiske` vs. `lesbiske forhold`; `lesbisk` vs. `lesbisk forhold`; `homofile` vs. `homofile legning`; `homofilt` vs. `homofilt forhold` → **longer form** in every case.
- `LGBT+` vs. `aktiv i den lokale LGBT+ bevegelsen` → **longer form**.
- `Karianne Nilsen` vs. `i et forhold med Karianne Nilsen` → **longer form** for SEXUAL_ORIENTATION; additionally tag `Karianne Nilsen` PERSON.
- `extramarital affair` vs. `concealed extramarital affair` → if orientation is not otherwise disclosed, **exclude both** (route to FAMILY_RELATION); if the corpus intends this as an orientation disclosure, mandate the longer form and tag SEXUAL_ORIENTATION.
- `polyamorøst forhold` vs. `polyamorøst forhold med to partnere` → **longer form**, tag SEXUAL_ORIENTATION, not FAMILY_RELATION.
- `seksuell trakassering` vs. `etterforskning for seksuell trakassering` → **exclude from SEXUAL_ORIENTATION entirely**; mandate CRIMINAL for both forms.
- `registrert partner` {FAMILY_RELATION: 102, SEXUAL_ORIENTATION: 1} → **mandate FAMILY_RELATION**.
- `samboer`, `ektemann`, `husband`, `skilt` stray SEXUAL_ORIENTATION co-tags → **mandate FAMILY_RELATION exclusively** (MARITAL_STATUS for `samboer` and `skilt` in v2).
- `ateist` {former-CONTEXT_SENSITIVE: 158, SEXUAL_ORIENTATION: 14, POLITICAL: 15, BEHAVIORAL_PATTERN: 5} → **mandate RELIGIOUS_BELIEF**. Atheism is a philosophical position and GDPR Art. 9 covers it; POLITICAL applies only where the document frames it as membership of an organised political movement, and never SEXUAL_ORIENTATION.

**Does third-party speculation/allegation count?** **Yes — tag it.** GDPR Art. 9 attaches to the *processing of data concerning* sexual orientation; a recorded allegation, rumour, or denied claim about someone's orientation is still special-category data about that person once it is written into the document, regardless of truth value. Tag the substantive orientation clause and cut only the outer reporting/sourcing verb, per the general reporting-frame rule in Global rules.

---

## Types new in v2

These types had no home in the 17-type spec. LOCATION and ANIMAL_INFO occur in half the
corpus and are specified in full; the rest are rare in gold and the slice (single-digit
candidates each) and come mostly from generated documents, so their sections follow the
v2 taxonomy and add only what annotators of this corpus need.

### LOCATION

#### Definition
A named place broader than a street address: a country, county, municipality, city, town,
village or district; a named geographic feature; or a public institution or venue named as
the place where something happened or where someone is.

#### Include
- The values of the interview template's `Fylke:` and `Kommune:` fields: `Rogaland`, `Stavanger`. These appear in 711 of the 1,400 gold and slice documents.
- The place name in a `Poststed:` field, after the postal code: `Poststed: 4046 Hafrsfjord` → POSTAL_CODE `4046` **+** LOCATION `Hafrsfjord`. This replaces the 17-type rule that left the city untagged.
- The city or place inside an ADDRESS value, nested: `Industriveien 22, 4046 Hafrsfjord` → ADDRESS for the whole **+** POSTAL_CODE `4046` **+** LOCATION `Hafrsfjord`. Same reasoning as POSTAL_CODE's nesting: the parts are retrievable on their own.
- A place named in prose: `bor i Drøbak`, `flyttet fra Bergen`, `hytte i Valdres`, `reiste til Spania`.
- **The place of an employer or school in a CV line (owner ruling, 2026-11-22):** `Equinor, Stavanger` → ORGANIZATION `Equinor` **+** LOCATION `Stavanger`. It is where the person worked or studied.
- A public institution or venue named as a place: `innlagt på Haukeland universitetssykehus`, `ble tatt med til Stavanger politistasjon`, `bor på Solgløtt sykehjem`, `asylmottaket i Hobøl`. Where the place sits inside a clause of another type, it nests (`innlagt på Haukeland universitetssykehus` → HEALTH for the clause + LOCATION `Haukeland universitetssykehus`).

#### Exclude
- **An organisation that is a subject of the document** — ORGANIZATION, never LOCATION, even when it is a farm or school (`Mo Gård` as the inspected farm).
- **A place name inside an organisation's or authority's proper name**: `Oslo` in `Oslo tingrett` or `2018-12345 Oslo Tingrett`, `Stavanger` in `Stavanger kommune` acting as the authority, `Fredrikstad` in `Fredrikstad Sjømat AS`. The name refers to the body, not the place.
- An authority acting as an authority (`Mattilsynet`, `politiet`, `Bergen tingrett` deciding a case) — untagged, as before.
- An institution that is a named person's employer — ORGANIZATION if the B19 subject test holds, otherwise untagged inside the EMPLOYMENT clause.
- A country stated as a person's citizenship or origin — NATIONALITY (`polsk`, `opprinnelig fra Eritrea`).
- Generic places with no name: `gården`, `fabrikken`, `skogen bak huset`, `nabolaget`.
- A placeholder field value: `Fylke: Ukjent`, `Kommune: -`.
- A street address — ADDRESS. A postal code — POSTAL_CODE.

#### Boundary rule
The place name alone, as printed, without the preposition (`Drøbak`, not `i Drøbak`). Keep a multi-word name whole (`Leirvik i Sogn`, `Haukeland universitetssykehus`). One span per place: `Rogaland` and `Stavanger` are two spans.

#### Overlap policy
- Nests inside ADDRESS (the city), and inside narrative clauses when the place is named there.
- ORGANIZATION > LOCATION on the same characters.
- Never nests inside CASE_NUMBER or inside an organisation's name.

#### Positive examples
1. `Rogaland` — `Fylke: Rogaland`.
2. `Hafrsfjord` — both in `Poststed: 4046 Hafrsfjord` and nested in `Adresse: Industriveien 22, 4046 Hafrsfjord`; one distinct string, listed once.
3. `Bergen` — nested in `Fjellveien 12B, 5020 Bergen`.
4. `Haukeland universitetssykehus` — `innlagt på Haukeland universitetssykehus i to uker`.

#### Negative examples
1. `Oslo` in `TOSLO-2018-12345` or `Oslo Tingrett` — part of an authority's name.
2. `Fisk & Fryd AS` — the inspected company, ORGANIZATION.
3. `Ukjent` after `Kommune:` — a placeholder.

---

### ANIMAL_INFO

#### Definition
The noun phrase identifying which living animal(s) a document is about — species or breed,
count, distinguishing descriptors, and a pet's name — never the animal's condition. In the
animal-welfare threat model the animal is an indirect identifier of its owner: a named dog
of a stated breed, or a herd of a stated size, points to one keeper.

#### Include
- The answer to the interview template's `Hvilket dyr er du bekymret for? Og hvor mange?` (708 documents), and the equivalent statement in inspection reports and dossiers when the animals are what the document is about.
- Count + species: `fem sauer`, `to geiter`, `flere katter`, `minst fem elghunder`, `et par harehunder`, `ca. 30-40 kyr`, `besetning på 114 høner`.
- Breed, with descriptors inside the same noun phrase: `golden retriever`, `voksen golden retriever tispe`, `tre jaktbikkjer av rasen dvergdachshund`, `grønn arapapegøye`, `Cavalier King Charles Spaniel`.
- A pet's name, as its own span every time it carries the name: `Thor`, `Luna`, `Rex`. PERSON excludes pet names; this is where they go.
- A species noun with a directly attached name or breed appositive, as one span: `hunden Rex`, `Luna, schäfer`.
- An itemised herd per B11: `ca. 30 dyr totalt, inkludert geiter, sauer, griser, høner, kaniner, og marsvin`.

#### Exclude
- **The animal's condition, appearance as a welfare finding, or behaviour** — HEALTH (`mager`, `matt pels`, `halter`).
- **Plain re-mentions that add nothing**: `hunden`, `dyrene`, `sauene`, `den` after the animals have been identified. Tag a later mention only when it adds a name, breed, count or descriptor.
- Generic `dyr`/`dyrene` with no species, count or name.
- An owner phrase or place phrase attached to the animal: `jakthundene til Bjørn Tore Hagen` → `jakthundene`, with `Bjørn Tore Hagen` PERSON; `melkekyrne på Mo Gård` → `melkekyrne`.
- Animals as food or commodity: `fisk (laks og torsk)` processed in a factory, `kjøtt`. Plants.
- An animal's age — AGE (`ca. 5 år gammel` → `5 år gammel`), unless it sits inside the noun phrase itself (`en 5 år gammel hund` → ANIMAL_INFO `5 år gammel hund`, and AGE does not nest).
- Uncertainty commentary: `usikker på antall`, `muligens flere`.

#### Boundary rule
The identifying noun phrase: [count or quantifier] + [descriptors] + species or breed noun + [`av rasen X`] + [directly attached name or breed appositive]. Drop a leading determiner per B2 (`en golden retriever` → `golden retriever`; `en besetning på 114 høner` → `besetning på 114 høner`) but keep quantifiers that use one (`et par harehunder`). Stop at a comma that introduces a new fact, at an owner or place phrase, and at a condition clause. Split coordinated species per "one clause, one fact" (`fem sauer og to geiter` → two spans), except an `inkludert` itemisation (B11).

#### Overlap policy
- Mutually exclusive with HEALTH on the same characters: identity versus condition.
- Never PERSON: a pet's name is ANIMAL_INFO only.

#### Positive examples
1. `voksen golden retriever tispe` + `Luna` (F005, `en voksen golden retriever tispe ved navn Luna`) — `ved navn` breaks the noun phrase, so the name is its own span.
2. `hund`, `voksen hann av rasen Amstaff`, `Thor` (M013, `en hund, en voksen hann av rasen Amstaff, ved navn "Thor"`).
3. `melkekyrne` + `30-40 kyr` (X0807).
4. `Valper` + `Cavalier King Charles Spaniel` (X0756).

#### Negative examples
1. `fisk (laks og torsk)` in a food-factory report (X0229) — a commodity.
2. `Dette gjelder ikke dyr, men planter` (X0546) — no animal.
3. `dyrene` in `Hvordan ser dyrene ut?` — the template's own question.

---

### GENDER
A person's sex or gender marker as a plain demographic value: `mann`, `kvinne`, `Mann`, `Kvinne` after a `Kjønn:` label or in an appositive (`Sigrid Sandvik, kvinne`). Tag the value alone. A disclosure of gender identity as a sensitive fact (being transgender) is SEXUAL_ORIENTATION. Pronouns and gendered nouns (`hun`, `mannen`) are not tagged.

### NATIONALITY
A person's stated nationality, tagged as the nationality itself: `norsk`, `svensk`, `polsk`, `opprinnelig fra Eritrea`. The word for citizenship around it is not part of the span: `polsk statsborger` → `polsk`, `norsk statsborger` → `norsk`, `svensk statsborgerskap` → `svensk`, because whether `statsborger` is written varies from sentence to sentence and the nationality is what is scored. Tag the nationality adjective or the origin phrase, dropping the copula (`er polsk` → `polsk`). A value under a `Statsborgerskap:` label is tagged alone (`norsk`). Ethnic or racial origin framed as heritage is ETHNICITY; residence or asylum status is IMMIGRATION_STATUS.

### ETHNICITY (Art. 9)
A clause disclosing a named person's racial or ethnic origin in neutral bureaucratic register: `identifiserer seg som same`, `romani bakgrunn`. Full clause per B1, B2 and B9, so a leading `har` is cut (`har romani bakgrunn` → `romani bakgrunn`). A citizenship with no ethnic framing is NATIONALITY. A physical description given to identify someone (`lys hud, mørkt hår`) is not ethnicity and is not tagged.

### IMMIGRATION_STATUS
A clause disclosing a named person's residence, asylum or immigration status: `midlertidig oppholdstillatelse`, `søker om asyl`, `statsløs`, `fått avslag på asylsøknaden`. Full clause per B1, B2 and B9, so a leading `har` or `er` is cut. The permit number itself is VISA_NUMBER; a bare citizenship is NATIONALITY.

### TRADE_UNION (Art. 9)
A clause disclosing a named person's trade-union membership or union activity: `medlem av Fellesforbundet`, `tillitsvalgt i Fagforbundet`, `deltok i streiken`. Full clause with the affiliation verb and union name, per POLITICAL's boundary rule. An unlawful strike is union activity too: `deltok i ulovleg streik` is TRADE_UNION, never CRIMINAL (B44). **A case number containing `LO` is never TRADE_UNION** — every apparent union hit in the gold set was a case-number artifact. A plain workplace fact is EMPLOYMENT.

### AGE_INFO
A clause where a person's age is itself the sensitive fact — vulnerability or capacity tied to age: `mindreårig og derfor særlig sårbar`, `i 80-årene og klarer ikke lenger å ta vare på dyrene`. Full clause per B1 and B17. A bare age with no vulnerability framing is AGE; an AGE_INFO clause absorbs its age and AGE does not nest inside it.

### ACADEMIC_RECORD
A named person's educational credential, grade or enrolment at an institution: `fullført bachelorgrad i sykepleie ved OsloMet`, `skulket videregående skole flere ganger`. Full clause per B12's style, with a leading `har` cut (B1). A trained occupation answering the template's occupation question (`utdannet sykepleier`, B26) stays EMPLOYMENT — it states the person's role, not their record. A professional licence number is MEDICAL_LICENSE.
- **CVs and job applications (owner ruling, 2026-11-24):** every degree, course and certificate the person lists is ACADEMIC_RECORD: the line's credential words (`Bachelor i informatikk`, `Kurs i prosjektledelse`, `Sertifisert Scrum Master`). The school or course provider in it nests as ORGANIZATION, its place as LOCATION, and its dates as DATE_TIME by the period rule.

### BIOMETRIC_DATA (Art. 9)
A clause disclosing biometric data used to identify a person: `avga fingeravtrykk`, `identifisert ved hjelp av ansiktsgjenkjenning`, `DNA-profil registrert i politiets register` when it is used as an identification method. Full clause per B1, B2 and B9. A physical description is not biometric data. Photographs and video are not tagged — IDENTIFIABLE_IMAGE remains cut.

### GENETIC_DATA (Art. 9)
A clause disclosing a genetic test or its result: `DNA-test bekreftet farskap`, `genetisk test viste disposisjon for brystkreft`. Full clause per B1; a date in it nests per B13. A diagnosis with no genetic test named is HEALTH.

---

## Open questions

Each item below is marked **OPEN** (no override addresses it — needs a project-owner decision before re-labeling) or **RESOLVED** (an override above already settles it, with a pointer to which one).

1. **DATE_TIME's config definition text is stale.** OPEN. The current config text ("Dates and times tied to identifiable persons") does not match actual practice — the vast majority of labeled spans are standalone administrative timestamps. This spec adopts the data-driven interpretation (include standalone dates), but the config's definition text should be formally updated to avoid future re-drift.
2. **D-nummer digit-offset verification.** OPEN. Real Norwegian D-numre increment the birth-day digit by 4 (day 41–71 instead of 01–31). The evidence sample is too small (one example, `05123456789`) to confirm the synthetic corpus follows this convention. This spec relies on the literal field label rather than verifying the digit pattern.
3. **"Vår ref"/"Deres ref" with a value of `-` or blank.** OPEN. Confirmed exclude (no value to tag), but the evidence does not show how often a real reference number is hidden behind a dash placeholder vs. genuinely absent — worth a targeted grep before full re-labeling.
4. **POSTAL_CODE as a separate type vs. folding into ADDRESS.** RESOLVED by Override 6 — the project owner has adopted the field-conditioned nesting/exclusivity rule as written, keeping POSTAL_CODE as its own type with the documented "4 digits only" exception to the full-clause rule.
5. **ADDRESS field-conditioned nesting reverses the old labels' numeric majority.** RESOLVED by Override 6 — explicitly confirmed acceptable; e.g. `5000 Bergen` was ADDRESS 622× vs. POSTAL_CODE 21× in the old data, and the new rule deliberately reverses that majority because it contradicts both types' own definitions.
6. **Single first-name PERSON vs. animal-name disambiguation** (`Balder`, `Odin`, `Pus`, `Snøball`, etc.). OPEN. No purely mechanical rule reliably separates "a human named Odin" from "a dog named Odin" beyond checking whether the field is "Navn på varsler/dyreeier" (human) vs. free-text animal description ("hunden heter..."). A short explicit gazetteer of common Norse/mythological pet-names in this corpus may be worth building if perfect inter-annotator agreement is required.
7. **ECONOMIC_STATUS vs. BEHAVIORAL_PATTERN for gambling/investment-loss spans** (`spillegjeld`, `gambling losses`, `mislykket investeringsprosjekt i kryptovaluta`). **RESOLVED** by the project owner: split by framing — outcome is ECONOMIC_STATUS, habit is BEHAVIORAL_PATTERN, clinical diagnosis is HEALTH. Previously OPEN.
8. **`pensjonist` as EMPLOYMENT vs. ECONOMIC_STATUS vs. neither.** OPEN. This spec keeps it as EMPLOYMENT when it answers an occupation question in the source template, on the grounds that excluding it would blow a large hole in presence recall for a frequent, template-driven span.
9. **FINANCIAL's tie-break default** (bare `gjeld`/`debts` → FINANCIAL) **vs. not tagging at all.** OPEN. This spec keeps tagging for recall consistency, but it's a policy call, not a fact derivable from the data.
10. **English-language spans** (`falsified tax documents`, `undeclared income`, `tax evasion`). PARTIALLY RESOLVED. Global Rule 1 already settles the general case: a genuinely English-language source document keeps its English span verbatim, untranslated. What remains open is a verification task, not a rule question: confirming which apparent English spans are genuine source text vs. translation artifacts from the corpus's generation pipeline (in which case the actual Norwegian source text at that position should be located and tagged instead).
11. **Animal-welfare severity signal as a separate non-PII field.** RESOLVED by Override 3 — moot. An earlier draft proposed a new `ANIMAL_CONDITION` label to preserve animal-welfare severity data outside of HEALTH if HEALTH excluded it. Since Override 3 keeps animal condition inside HEALTH itself, no separate label is needed.
12. **Splitting conjoined facts into multiple spans.** OPEN. This spec mandates splitting compound diagnosis clauses and multi-child FAMILY_RELATION lists into per-fact spans. Whether the downstream consumer (model / detection service) requires non-overlapping, contiguous spans, or can handle multiple short spans from one sentence, needs confirmation — if contiguous single-span output is a hard requirement, this splitting rule needs to be revisited project-wide.
13. **Nested-tag support in the data/training pipeline.** OPEN. The FAMILY_RELATION↔PERSON, SEXUAL_ORIENTATION↔PERSON, and CASE_NUMBER↔CRIMINAL/FINANCIAL nesting rules in this spec assume the annotation/training format supports overlapping spans of different types on the same characters. Confirm the JSONL schema and the fine-tuning pipeline (`src/data_processor.py`, `src/prompt_builder.py`) actually preserve overlaps rather than silently deduplicating or picking one type per character span — if the pipeline is span-exclusive, the nesting policy in this document cannot be implemented as written and needs a fallback (e.g., "on overlap, keep the outer/longer span's type only").
14. **`polyamorøst`/`åpent forhold` classification** (SEXUAL_ORIENTATION vs. FAMILY_RELATION). OPEN. This spec places consensual non-monogamy under SEXUAL_ORIENTATION on a GDPR "sex life" theory. If the project's legal/product interpretation is narrower (orientation = hetero/homo/bi/asexual identity only), these should move to FAMILY_RELATION instead — the corpus itself is split roughly evenly (12 FAMILY_RELATION vs. 10 SEXUAL_ORIENTATION for `åpent forhold`) with no clearly dominant existing practice.
15. **IDENTIFIABLE_IMAGE disposition.** RESOLVED by Override 2 — the type is cut entirely, and there is no fold-in destination, since the former CONTEXT_SENSITIVE type (the only candidate destination an earlier draft proposed) is also cut. Nothing from this type's span population should be retagged into any other type. The v2 taxonomy briefly reinstated it; the owner dropped it again on 2026-10-08.
16. **Typo verbatim policy** (`ektektefelle`). RESOLVED by Global Rule 1 — tag the typo exactly as it literally appears in the source; it already satisfies "verbatim substring of the source," so there is no conflict with the verbatim rule, and no correction should be made to it.
17. **Religious organisations and belief.** RESOLVED 2026-09-26 — the project owner adopted **RELIGIOUS_BELIEF** as a 17th type, and this question is closed. It was open for the whole relabel effort while religion appeared in 148 of the 400 gold documents and 13,008 of the 32,439 corpus documents, untagged every time, in a project framed on GDPR Art. 9 — which names religious and philosophical beliefs as a special category. See the RELIGIOUS_BELIEF section for the type, and note its two carve-outs: a congregation named as an employer stays EMPLOYMENT under B19, and a religious word inside a party name (`Kristent Folkeparti`) stays POLITICAL.
18. **Hobby/social club affiliations with no political, religious or extremist character** (`aktiv i den lokale skytterklubben`, `medlem av Norges Jeger- og Fiskerforbund`). OPEN. Previously tagged BEHAVIORAL_PATTERN or the now-cut CONTEXT_SENSITIVE type; this spec recommends leaving them untagged as not sensitive personal data under the taxonomy's GDPR Art. 9-style logic, which is a measurable drop in total labeled spans versus the old (over-)labeled corpus and needs sign-off. **Narrowed 2026-09-26:** this question previously cited `medlem av den lokale pinsemenigheten` as an example, which was wrong once RELIGIOUS_BELIEF existed — a congregation membership is a belief disclosure and is tagged. Only secular clubs remain in scope here.
19. **Fictional/synthetic party and organisation names** (`Norges Renhet`, `Norges Fremtid`, `Nordens Lys`, etc.). OPEN. These are consistently-reused, obviously LLM-generated placeholders for real-world extremist groups. Confirm whether annotators should keep tagging these as this spec assumes (they function exactly like real party names within the synthetic corpus), or whether their fictional/repeated nature should down-weight or exclude the political-affiliation scenario type as low-value synthetic filler — this affects a meaningful fraction of POLITICAL's spans.
20. **Cross-document identity / deduplication before re-labeling.** OPEN. 2,548 documents appear more than once in the corpus with contradictory labels. This spec fixes the annotation *rules*, but the re-labeling pass should deduplicate documents before annotation (label each unique document once) rather than re-annotating every duplicate independently, or the same near-100% contradiction problem will regenerate under the new rules by chance variation between annotators/sessions.
21. **Firearms-card numbers and fishing-vessel registrations have no v2 type.** RESOLVED 2026-10-08 — the project owner had FIREARMS_LICENSE and VESSEL_REGISTRATION added to `taxonomy.json` (Tier A); the 24 parked spans are placed and the pending file is empty. Kept for the record: B20 made both GOV_ID; v2 has neither a FIREARMS_LICENSE type nor a vessel type, and LICENSE_PLATE is defined for road vehicles. The 22 such spans in gold and the slice are parked in `data/migration_v2_pending.jsonl`, and `tools/migrate_to_v2.py --overrides` will place them once a type exists. Until then they are untagged.
22. **v2 taxonomy entries this spec overrides.** RESOLVED 2026-10-08 — the taxonomy owner re-derived entries (a)–(f) from this spec in commit `19132ba`. Kept for the record: (a) FAMILY_RELATION's include list still has "marital/partnership status with named spouse/partner", which MARITAL_STATUS also claims; this spec gives it to MARITAL_STATUS by a lexical test. (b) EMPLOYMENT's include list still has "a bare company/employer name", which ORGANIZATION claims; this spec gives it to ORGANIZATION. (c) HEALTH's definition still lists disability and medication. (d) AGE's boundary says a detached age numeral "is DATE_TIME, not its own type", and DATE_OF_BIRTH's says the birth date "stays its own DATE_TIME span" — both written against the 17-type spec. (e) Several Tier A entries say an identifier "maps to GOV_ID" or "has no home in the 16-type schema". (f) LOCATION's boundary is justified by the 16-type ADDRESS exclude list rather than stated.
23. **Generated documents that disagree with this spec.** RESOLVED 2026-10-08 — all four fixed in the generator, commit `19132ba`. Kept for the record: Seen in `data/synthetic/pilot_v3/`: ANIMAL_INFO keeps a leading determiner (`en besetning på 114 høner`; B2 drops it); LOCATION is labelled inside an organisation's name (`Fredrikstad` in `Fredrikstad Sjømat AS`); one age is labelled twice (`13` and `13 år`); MARITAL_STATUS is always the bare status word, which is right for a `Sivilstand:` field but short of the boundary when the text names the partner (`gift med Kari Hansen`). Training on both sources needs these to agree.
24. **Evaluating types the corpus does not contain.** OPEN. Gold has no CREDIT_CARD, CRYPTO, DEVICE_ID, FAX_NUMBER, IBAN, INSURANCE_NUMBER, IP_ADDRESS, MEDICAL_LICENSE, MILITARY_ID, PASSWORD, SOCIAL_MEDIA, STUDENT_ID, URL, USERNAME, VISA_NUMBER, and almost no BIOMETRIC_DATA, GENETIC_DATA, ETHNICITY, IMMIGRATION_STATUS or TRADE_UNION. Gold cannot measure them. A held-out slice of generated documents, adjudicated separately from the generator's own labels, is needed for those.
25. **gold_v2 is incomplete for the types added in v2.** OPEN — in progress. The migration renames and splits existing spans; it cannot add spans nobody annotated. Until a v2 sweep adds LOCATION, ANIMAL_INFO, AGE, GENDER, nested ORGANIZATION, the rare Tier C types, and the RELIGIOUS_BELIEF back-fill (gold and slice batches x01–x41 predate that type), gold_v2 must not be used to score those types.
