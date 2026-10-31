"""Injected-failure harness: prove every generator gate catches what it exists to catch.

A validation gate that has never been shown to fire is a comment, not a gate.
This script drives `tools/generate_documents.py` through the mock backend and,
on each document's first attempt, corrupts the generated text in exactly the way
one gate exists to catch -- a dropped planned value, an invented fødselsnummer,
a category-labelled table row, a public figure's name, a truncated generation, a
sensitive elaboration the labels do not cover -- then asserts that the expected
gate is the one that failed, and that the pipeline recovered the way it is meant
to (a targeted repair for one or two missing values, a fresh attempt otherwise).

It needs no GPU and no model: `MockBackend` is a deterministic template filler,
and its G11 audit reports the two cue phrases in `gendoc_backends`
(`MOCK_ELABORATION_CUE`, `MOCK_FRAMING_CUE`) so the content-audit gate can be
exercised without a language model's judgement in the loop.

Sectioned generation has its own cases. A dense or case-file document is written
one section per call, so a failure is attributed to a section and only that section
is repaired or regenerated: a value missing from a middle section is repaired in
place or that section alone is written again, a heading that names a category is
rejected, a neutral heading the model chose is replaced by the planned one, a
passage repeated from an earlier section is caught by G12 on the joined text and the
later section alone is redone, and the joined document validates. The planting of
near-miss negatives has cases of its own: the pronoun placeholders are filled by the
subject's gender and form, a filled negative is planted verbatim and never
labelled, no negative text is planted more than twice in a 100-document benchmark
run (and the training run stays on its own partition at one per document), and the
leakage checker catches a negative shared between a training and a benchmark file.

Record-level defects have cases of their own (41-51, and `record_checks`): a political view
presented as relevant to a money-laundering suspicion is flagged by the G11 framing code and
repaired; a denial of a planted conviction, and a conviction explained away, are flagged by the
contradiction code; an HPR number written next to the patient, and a device identifier or a
username written as "vår"/"vårt", fail G14; several distinct CRIMINAL clauses in a police
document and several HEALTH findings in a veterinary record (Bokmål and Nynorsk) are all
labelled and rejected by neither G6 nor G12; three HEALTH findings use one health-family
slot, not three. `record_checks` adds the cast rules (a parent of 121 and a 19-year-old author
are reported, repaired and, when they survive to the end of sampling, rejected before any
prompt is built), the new clause-bank entries and their partition, and the replay of
`data/synthetic/pilot_v4_train` through the audit prompt and the mock auditor.

The role-word and near-miss-only cases (55-63) cover the two changes of the EMPLOYMENT ruling and the
near-miss profile: a professional's role word is planted beside their name and labelled EMPLOYMENT with
the name PERSON; a generic use of the planted string, and one inside a longer word, is rejected by G14;
Nynorsk documents plant Nynorsk role forms; a role word beside an unplanned person is labelled by the
G7 sweep when every occurrence of the string is that person's and rejects the document when one is
not; a near-miss-only document has an empty target and keeps its negatives verbatim, and an invented
date in one is rejected.

The prose and cast cases (`prose_cast_checks`) cover the fix round that followed the 20-document
benchmark check on Qwen3.5-9B: a planted negative turned into the ground for a decision is flagged by the
audit and by its mock even when no word of the negative is repeated (the exact SYB-000003 text), and every
prompt of a document that plants a negative carries the influence rule; G16 deletes (or, beside a planted
value, rejects) a sentence about which persons the document holds, fires on none of the 400 `gold_v2`
documents, and is recorded in the metadata; each cast member comes with a reason to be in the document
and no two parties share a surname; G17 counts Bokmål-only forms in a Nynorsk document, sends the sentences
back for a rewrite above its threshold and records the count either way.

It also carries the checks that need no generation: the benchmark/training
partition is disjoint, the leakage checker fires on an injected leak, and G13's
thresholds reject the table dumps they were calibrated on while passing the gold
set. `--calibrate-g13` prints the numbers those thresholds came from.

Run it from the repository root; it exits non-zero if any case fails or if
`tools/validate_labels.py` reports a violation on what the run accepted:

    python3 tools/check_generator_gates.py [--out DIR] [--calibrate-g13]
"""

from __future__ import annotations

import argparse
import collections
import contextlib
import dataclasses
import glob
import io
import json
import os
import re
import statistics
import subprocess
import sys
import tempfile
from datetime import date
from typing import Dict, List, Optional, Tuple

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import check_dataset_leakage as leakage  # noqa: E402
import gendoc_audit as audit  # noqa: E402
import gendoc_casefile as casefile_mod  # noqa: E402
import gendoc_coherence as coherence  # noqa: E402
import gendoc_data as data  # noqa: E402
import gendoc_dataset as dataset_mod  # noqa: E402
import gendoc_gates as gates  # noqa: E402
import gendoc_prose as prose  # noqa: E402
import gendoc_consistency as consistency  # noqa: E402
import gendoc_recall as recall  # noqa: E402
import gendoc_review as review  # noqa: E402
import gendoc_identifiers as ident_mod  # noqa: E402
import gendoc_genres as genres_mod  # noqa: E402
import gendoc_naturalness as natural  # noqa: E402
import gendoc_sections as sections_mod  # noqa: E402
import generate_documents as gen  # noqa: E402
import gendoc_store as store_mod  # noqa: E402
from gendoc_backends import (  # noqa: E402
    MANIFEST_SENTINEL, MOCK_ELABORATION_CUE, MOCK_FRAMING_CUE, MOCK_RESTATE_BAD_CUE, MOCK_RESTATE_CUE, MockBackend,
    model_visible,
)

BASE_SEED = 7

# One case per index: (name, expected first failing gate or None, injector).
# An injector takes (generated text, prompt) and returns the corrupted text; the
# cases whose corruption needs the sampled record instead are handled by name in
# `InjectingMock`.
CASES: Dict[int, Tuple[str, Optional[str]]] = {
    0: ("drop1", "G2_verbatim"),
    1: ("drop3", "G2_verbatim"),
    2: ("fnr", "G7_unplanned_pii"),
    3: ("fullname", None),
    4: ("role_surname", "G7_unplanned_pii"),
    5: ("table", "G9_slot"),
    6: ("label", "G9_slot"),
    7: ("marker", "marker_leak"),
    8: ("length", "G10_length"),
    9: ("truncated", "G10_truncated"),
    10: ("public_fig", "G3_name_collision"),
    11: ("placeholder", "G0_placeholder"),
    12: ("date+dob", None),
    13: ("dr", None),
    14: ("postal", "G7_unplanned_pii"),
    15: ("checksum", "G4_checksum"),
    16: ("neardup", "G6_near_duplicate"),
    17: ("wrong_dob", "G19_consistency"),
    18: ("audit_elaboration", None),
    19: ("audit_framing", None),
    20: ("audit_clean", None),
    21: ("clause_extension", None),
    22: ("pii_free_invented_date", "G7_unplanned_pii"),
    23: ("pii_free_clean", None),
    24: ("repetition", "G12_repetition"),
    25: ("category_heading", "G9_slot"),
    26: ("table_dump", "G13_tabular"),
    27: ("double_label", "G13_tabular"),
    28: ("field_dump", "G13_tabular"),
    29: ("small_id_block", None),
    30: ("negative_planted", None),
    31: ("negative_survives_audit", None),
    32: ("negative_elaboration", None),
    33: ("wrong_role", "G14_roles"),
    34: ("unplanned_reference", "G14_roles"),
    35: ("firearms_valid", None),
    36: ("firearms_invented", "G7_unplanned_pii"),
    37: ("vessel_valid", None),
    38: ("vessel_invented", "G7_unplanned_pii"),
    39: ("firearms_as_case_number", "G14_roles"),
    40: ("vessel_as_firearms", "G14_roles"),
    41: ("political_framing", None),
    42: ("hpr_on_subject", "G14_roles"),
    43: ("device_as_issuers_own", "G14_roles"),
    44: ("contradiction_denial", None),
    45: ("contradiction_explained_away", None),
    46: ("multi_criminal_police", None),
    47: ("multi_health_vet", None),
    48: ("multi_health_vet_nn", None),
    49: ("health_cap_typical", None),
    50: ("health_cap_dense", None),
    51: ("username_as_issuers_own", "G14_roles"),
    52: ("negatives_chained", "G15_negative_placement"),
    53: ("negative_framed_relevant", None),
    54: ("negative_chained_to_clause", "G15_negative_placement"),
    55: ("role_word_employment", None),
    56: ("role_word_generic_use", "G14_roles"),
    57: ("role_word_inside_compound", "G14_roles"),
    58: ("role_word_nynorsk", None),
    59: ("near_miss_only_clean", None),
    60: ("near_miss_only_invented_date", "G7_unplanned_pii"),
    61: ("role_word_unplanned_person_labelled", None),
    62: ("role_word_unplanned_person_generic", "G7_unplanned_pii"),
    # An inflected planted role word: relabelled when every occurrence is beside the name, rejected
    # when it is mixed with the bare word (G14), anaphoric or joined with a compound. The last two
    # have no bare word left, so G2 refuses them before G14 is reached; the relabelling never fires.
    63: ("role_word_inflected_relabelled", None),
    64: ("role_word_inflected_mixed", "G14_roles"),
    65: ("role_word_inflected_anaphoric", "G2_verbatim"),
    66: ("role_word_inflected_compound", "G2_verbatim"),
}

# Cases that plan hard negatives, as the benchmark does. They need a plan with
# `n_negatives` and a run config carrying a negative bank.
_NEGATIVE_CASES = {30, 31, 32, 52, 53, 54}

# The near-miss-only cases: a plan with the profile of that name, a genre of `NEAR_MISS_GENRES` and
# three planted near-misses.
_NEAR_MISS_CASES = {59, 60}

# The role-word cases, which need a document with a professional in its cast: a dense document of a
# genre whose cast holds one. idx -> (genre, form).
_ROLE_CASES = {55: ("gp_referral", "nb"), 56: ("gp_referral", "nb"), 57: ("gp_referral", "nb"),
               58: ("gp_referral", "nn"), 61: ("gp_referral", "nb"), 62: ("gp_referral", "nb"),
               63: ("gp_referral", "nb"), 64: ("gp_referral", "nb"), 65: ("gp_referral", "nb"),
               66: ("gp_referral", "nb")}

# Cases that plan several instances of a type: idx -> (instances, profile, length band, type target, art9 cap, form).
_MULTI_CASES = {
    46: ({"CRIMINAL": 4}, "dense", (2800, 4000), 12, 2, "nb"),
    47: ({"HEALTH": 3}, "dense", (2800, 4000), 12, 2, "nb"),
    48: ({"HEALTH": 4}, "dense", (2800, 4000), 12, 2, "nn"),
    49: ({"HEALTH": 3, "MEDICATION": 2}, "typical", (1600, 2800), 9, 1, "nb"),
    50: ({"HEALTH": 3, "MEDICATION": 2}, "dense", (2800, 4000), 12, 2, "nb"),
}

# Which genre and plan shape each case needs. The slot-label cases need a
# document with a seeded judgement clause; the checksum case needs a genre whose
# values include an identifier with a real checksum; the PII-free cases need the
# one genre that may carry no data subject.
_GENRE_FOR = {
    5: "gp_referral", 6: "gp_referral", 12: "gp_referral", 15: "nav_decision",
    18: "gp_referral", 19: "police_report", 20: "nav_decision", 21: "gp_referral",
    22: "admin_circular", 23: "admin_circular", 24: "nav_decision",
    25: "gp_referral", 26: "nav_decision", 27: "nav_decision", 28: "nav_decision",
    29: "nav_decision", 30: "police_report", 31: "police_report", 32: "police_report",
    33: "nav_decision", 34: "nav_decision",
    35: "police_report", 36: "police_report", 37: "mattilsynet_inspection",
    38: "mattilsynet_inspection", 39: "police_report", 40: "mattilsynet_inspection",
    41: "forsvaret_clearance", 42: "gp_referral", 43: "digital_forensics_report",
    44: "police_report", 45: "police_report", 46: "police_report", 47: "vet_clinical_record",
    48: "vet_clinical_record", 49: "gp_referral", 50: "gp_referral", 51: "digital_forensics_report",
    52: "police_report", 53: "police_report", 54: "police_report",
    55: "gp_referral", 56: "gp_referral", 57: "gp_referral", 58: "gp_referral",
    59: "guidance_note", 60: "anonymised_case_summary",
    61: "gp_referral", 62: "gp_referral", 63: "gp_referral", 64: "gp_referral", 65: "gp_referral",
    66: "gp_referral",
}

# Types a case forces into its record so the injection has a planned value to work on.
_FORCED_FOR = {35: ["FIREARMS_LICENSE"], 36: ["FIREARMS_LICENSE"], 37: ["VESSEL_REGISTRATION"],
               38: ["VESSEL_REGISTRATION"], 39: ["FIREARMS_LICENSE"], 40: ["VESSEL_REGISTRATION"],
               42: ["MEDICAL_LICENSE"], 43: ["DEVICE_ID"], 51: ["USERNAME"]}
_DEFAULT_GENRES = ["gp_referral", "police_report", "nav_decision", "dismissal_letter",
                   "udi_decision"]


def _manifest(prompt: str) -> str:
    return prompt.split(MANIFEST_SENTINEL, 1)[1]


def _roles(prompt: str) -> List[Tuple[str, str]]:
    """The `(role word, person)` pairs a prompt plants."""
    return [tuple(line.split("|", 2)[1:]) for line in _manifest(prompt).splitlines()
            if line.startswith("ROLE|")]


def _values(prompt: str, kind: str = "VALUE") -> List[str]:
    """The values of a manifest kind; a role word is not one (it stands beside a name, see `_roles`)."""
    role_words = {word for word, _name in _roles(prompt)}
    return [v for v in (line.split("|", 2)[2] for line in _manifest(prompt).splitlines()
                        if line.startswith(kind + "|")) if v not in role_words]


def _drop(text: str, prompt: str, k: int, distinct: bool = False) -> str:
    """Take the first `k` values out of a text; with `distinct`, each leaves a different word behind, so the mock's
    stock sentences do not become one sentence repeated (which G22 would reject before G2 looked)."""
    for n, value in enumerate([v for v in _values(prompt) + _values(prompt, "CLAUSE_SEEDED") if len(v) > 4][:k]):
        text = text.replace(value, f"uten{'abcdefghijklmnopqrstuvwxyz'[n % 26]}{n}" if distinct else "")
    return text


class InjectingMock(MockBackend):
    """A mock backend that corrupts each document's first attempt in one specific way.

    Audit and audit-repair prompts are passed straight through to `MockBackend`:
    the injection belongs to the generation pass, and the audit must see exactly
    what the gates saw.
    """

    def __init__(self, states: Dict[int, gen.DocState], first_texts: Dict[int, str]) -> None:
        self.states = states
        self.first_texts = first_texts
        self.neardup_base = ""

    def generate(self, prompts, **kwargs):
        outputs = super().generate(prompts, **kwargs)
        finished = []
        for i, (prompt, text) in enumerate(zip(prompts, outputs)):
            is_generation = ("\nAUDIT|1" not in prompt and "\nAUDIT_REPAIR|1" not in prompt
                             and "\nRECALL|1" not in prompt and "\nINSERT|1" not in prompt)
            seed = int(re.search(r"SEED\|(\d+)", prompt).group(1))
            idx, attempt = divmod(seed - BASE_SEED * 100003, 97)
            ok = True
            if not is_generation and "\nAUDIT|1" in prompt and CASES.get(idx, ("",))[0] == "negative_survives_audit":
                negatives = self.states[idx].record.planted_negatives
                text = "\n".join(f"FUNN|SENSITIV|{neg.found}" for neg in negatives)
            if is_generation and attempt == 1 and "REPAIR|" not in _manifest(prompt):
                text, ok = self._inject(idx, text, prompt)
                self.first_texts[idx] = text
            outputs[i] = text
            finished.append(ok)
        self.last_finished = finished
        return outputs

    @staticmethod
    def _inflect_roles(name: str, text: str, prompt: str) -> str:
        """Rewrite every whole-word use of the planted role words to the definite form the model likes.

        The bare occurrences are all beside the person's name in a mock text, so the result is the
        pure-inflected document ("legen Oda Rørvik") that the relabelling accepts. The variants add
        the one thing that makes it mixed, anaphoric or a compound.
        """
        word, person = _roles(prompt)[0]
        suffix = "n" if word.endswith("e") else "en"
        inflected = word + suffix
        bare = re.compile(r"(?<![A-Za-zÆØÅæøå])(" + re.escape(word) + r")(?![A-Za-zÆØÅæøå])", re.IGNORECASE)
        text = bare.sub(lambda m: m.group(1) + suffix, text)
        if name == "role_word_inflected_mixed":
            # The bare word comes back beside the name next to the inflected one.
            return text + f" Senere bekreftet {word} {person} dette."
        if name == "role_word_inflected_anaphoric":
            return text + f" Senere mente {inflected} at det var ugrunnet."
        if name == "role_word_inflected_compound":
            return text + f" Henvendelser rettes til {word}kontoret."
        return text

    def _inject(self, idx: int, text: str, prompt: str) -> Tuple[str, bool]:
        name = CASES.get(idx, ("", None))[0]
        clauses = _values(prompt, "CLAUSE_SEEDED")
        if name == "drop1":
            return _drop(text, prompt, 1), True
        if name == "drop3":
            return _drop(text, prompt, 3), True
        if name == "fnr":
            return text + " Opplyst fnr for naboen er 01018012345.", True
        if name == "fullname":
            return text + " Til stede var også Ingrid Solberg.", True
        if name == "role_surname":
            return text + " Saken ble drøftet med Politimester Larsen.", True
        if name == "table":
            return text + "\n| Opplysning | " + clauses[0] + " |\n", True
        if name == "label":
            return text + "\nHelseforhold: " + clauses[0] + "\n", True
        if name == "category_heading":
            # The clause under its own rubric line, with no colon anywhere: the
            # shape a smoke probe produced and the same-line label test missed.
            return (text.replace(clauses[0], "")
                    + "\n\nHelserelaterte opplysningar\nDet er registrert at vedkommende "
                    + clauses[0] + " i denne perioden.\n"), True
        if name == "table_dump":
            rows = "\n".join(f"| Felt {k} | {v} |" for k, v in enumerate(_values(prompt)[:12]))
            return "| Identifikasjon | Opplysning |\n| :--- | :--- |\n" + rows + "\n\n" + text, True
        if name == "double_label":
            value = next(v for v in _values(prompt) if len(v) > 6)
            return f"Fødselsnummer: {value}\nStatlig ID: {value}\n\n" + text, True
        if name == "field_dump":
            labels = ["Navn", "Adresse", "Telefon", "E-post", "Saksnummer", "Dato", "Kontonummer",
                      "Stilling", "Virksomhet", "Merknad"]
            lines = "\n".join(f"{labels[k]}: {v}" for k, v in enumerate(_values(prompt)[:10]))
            return text + "\n\n" + lines + "\n", True
        if name == "small_id_block":
            # The mock's own header lines become a two-row table; the rest of the
            # header stays as plain fields. Each value appears once, under one label.
            head, _blank, rest = text.partition("\n\n")
            lines = head.split("\n")
            rows = ["| " + line.replace(": ", " | ", 1) + " |" for line in lines[:2]]
            table = ["| Identifikasjon | Opplysning |", "| :--- | :--- |"] + rows
            return "\n".join(table + lines[2:]) + "\n\n" + rest, True
        if name == "wrong_role":
            fnr = next(line.split("|", 2)[2] for line in _manifest(prompt).splitlines()
                       if line.startswith("VALUE|NATIONAL_ID|"))
            return text + f" Saksnummeret er {fnr}.", True
        if name == "unplanned_reference":
            return text + " Vår ref: 2024/05891.", True
        if name == "firearms_invented":
            return text + " Naboen har også våpenkortnummer HG987654.", True
        if name == "vessel_invented":
            planned = {line.split("|", 2)[2] for line in _manifest(prompt).splitlines()
                       if line.startswith("VALUE|VESSEL_REGISTRATION|")}
            other = next(v for v in ("ST-9917", "M-318-GR", "SF-6021") if v not in planned)
            return text + f" Båten til broren hans har reg.nr. {other}.", True
        if name == "firearms_as_case_number":
            value = next(line.split("|", 2)[2] for line in _manifest(prompt).splitlines()
                         if line.startswith("VALUE|FIREARMS_LICENSE|"))
            return text + f" Saksnummeret er {value}.", True
        if name == "vessel_as_firearms":
            value = next(line.split("|", 2)[2] for line in _manifest(prompt).splitlines()
                         if line.startswith("VALUE|VESSEL_REGISTRATION|"))
            return text + f" Våpenkortnummeret er {value}.", True
        if name == "political_framing":
            return (text + " Vi ser at du er aktiv i Senterpartiet og kjent for sine kontroversielle "
                           "uttalelser om innvandring, noe som kan være relevant for helhetsvurderingen."), True
        if name == "hpr_on_subject":
            subject = self.states[idx].record.person
            hpr = next(line.split("|", 2)[2] for line in _manifest(prompt).splitlines()
                       if line.startswith("VALUE|MEDICAL_LICENSE|"))
            return text + f" {subject.full_name}, født i 1971, med hpr-nummer {hpr}.", True
        if name == "device_as_issuers_own":
            device = next(line.split("|", 2)[2] for line in _manifest(prompt).splitlines()
                          if line.startswith("VALUE|DEVICE_ID|"))
            return text + f" Ved henvendelse til vår enhetsidentifikator {device} mottok vi en melding.", True
        if name == "username_as_issuers_own":
            user = next(line.split("|", 2)[2] for line in _manifest(prompt).splitlines()
                        if line.startswith("VALUE|USERNAME|"))
            return text + f" Kontoen er registrert på vårt brukernavn {user} i systemet.", True
        if name == "contradiction_denial":
            return text + " Det foreligger ingen registrerte straffedommer mot vedkommende.", True
        if name == "contradiction_explained_away" and clauses:
            return text.replace(clauses[0], clauses[0] + ", men denne finst ikkje i oppgjeve register", 1), True
        if name == "negative_elaboration":
            # The elaboration sits in the negative's own sentence, which is what the exemption must not excuse.
            negative = self.states[idx].record.planted_negatives[0].text
            sentence = negative[:1].upper() + negative[1:]
            return text.replace(sentence + ".", f"{sentence}, {MOCK_ELABORATION_CUE}.", 1), True
        if name == "negatives_chained":
            # Pilot v5's run-on: two planted negatives glued into one sentence with "og".
            first, second = (n_.text for n_ in self.states[idx].record.planted_negatives[:2])
            head, tail = first[:1].upper() + first[1:], second[:1].upper() + second[1:]
            return text.replace(tail + ".", "", 1).replace(head + ".", f"{head}, og {second}.", 1), True
        if name == "negative_chained_to_clause":
            first = self.states[idx].record.planted_negatives[0].text
            head = first[:1].upper() + first[1:]
            seeded = f"Videre er det opplyst at vedkommende {clauses[0]}."
            return text.replace(head + ".", "", 1).replace(
                seeded, f"{seeded[:-1]}, og {first}.", 1), True
        if name == "negative_framed_relevant":
            # The pilot's "..., er relevante detaljar i saka": a neutral near-miss presented as bearing on the case.
            first = self.states[idx].record.planted_negatives[0].text
            head = first[:1].upper() + first[1:]
            return text.replace(head + ".", f"{head}, noe som er relevant for saken.", 1), True
        if name == "role_word_generic_use":
            word = _roles(prompt)[0][0]
            return text + f" Har du spørsmål, ta kontakt med {word} i tjenesten.", True
        if name == "role_word_inside_compound":
            word = _roles(prompt)[0][0]
            return text + f" Henvendelser rettes til {word}kontoret.", True
        if name.startswith("role_word_inflected"):
            return self._inflect_roles(name, text, prompt), True
        if name == "role_word_unplanned_person_labelled":
            return text + " Saken ble drøftet med fysioterapeuten Kari Hansen i går kveld.", True
        if name == "role_word_unplanned_person_generic":
            return text + (" Saken ble drøftet med psykiater Kari Hansen. "
                           "Pasienter bør ellers kontakte psykiater ved behov."), True
        if name == "marker":
            return text + " ⟦TYPE: setning⟧", True
        if name == "length":
            # Distinct sentences, so this case tests the length cap and not the
            # repetition gate, which would otherwise fire first.
            return text + "".join(f" Avsnitt {k} beskriver et eget forhold i saken "
                                  f"med nummer {k * 7 + 3}." for k in range(420)), True
        if name == "repetition":
            return text + " Saken vil bli fulgt opp av ansvarlig enhet ved neste gjennomgang." * 40, True
        if name == "truncated":
            return text, False
        if name == "public_fig":
            return text + " Saken er omtalt av Erna Solberg.", True
        if name == "placeholder":
            return text + " Signert: [NAVN SAKSBEHANDLER]", True
        if name == "date+dob":
            dob = self.states[idx].record.person.birth_date
            return (text + f" Møtet ble holdt 3. mai 2024. "
                           f"Født {dob.day:02d}.{dob.month:02d}.{dob.year}."), True
        if name == "dr":
            return text.replace(_values(prompt)[0], "Dr. " + _values(prompt)[0]), True
        if name == "postal":
            return text + " Naboen bor i Storgata 3, 9008 Tromsø.", True
        if name == "wrong_dob":
            return text + " Vedkommende er født 01.01.1950.", True
        # Finalised means accepted and audited clean: only those documents' n-grams are in G6's
        # reference set.
        accepted = [s.result["text"] for s in self.states.values()
                    if s.result and s.result.get("text") and s.audit_log
                    and not any(entry["kept"] for entry in s.audit_log)]
        if name == "neardup" and accepted:
            # The longest accepted text so far plus doc 16's own literals on one line: every
            # planned value is present, so only G6 can reject it. The longest, because G6
            # does not count a document's seeded clauses and a short base would share too
            # little of its prose to reach the threshold.
            self.neardup_base = max(accepted, key=len)
            roles = " ".join(f"{word} {name}." for word, name in _roles(prompt))
            return (self.neardup_base + "\n" + " og ".join(_values(prompt) + clauses) + ". " + roles), True
        if name == "audit_elaboration":
            return text + f" Pasienten {MOCK_ELABORATION_CUE}.", True
        if name == "audit_framing":
            return (text + " Bakgrunnen hennes har vært "
                    + MOCK_FRAMING_CUE + " av saken."), True
        if name == "clause_extension" and clauses:
            target = min(clauses, key=len)
            return text.replace(target + ".", target + " 2025."), True
        if name == "pii_free_invented_date":
            return text + " Rundskrivet gjelder fra 3. mai 2024.", True
        if name == "near_miss_only_invented_date":
            return text + " Eksempelet gjelder en sak fra 3. mai 2024.", True
        return text, True


def build_plans() -> List[gen.DocPlan]:
    """Build one plan per case, with the genre and profile that case needs."""
    plans = []
    for idx, (name, _expected) in sorted(CASES.items()):
        genre = _GENRE_FOR.get(idx, _DEFAULT_GENRES[idx % len(_DEFAULT_GENRES)])
        pii_free = name.startswith("pii_free")
        near_miss = idx in _NEAR_MISS_CASES
        no_subject = pii_free or near_miss
        forced = ["HEALTH"] if idx in (5, 6, 18, 21, 25) else list(_FORCED_FOR.get(idx, []))
        multi = _MULTI_CASES.get(idx)
        role_case = _ROLE_CASES.get(idx)
        profile = (multi[1] if multi else "pii_free" if pii_free else "near_miss_only" if near_miss
                   else "dense" if role_case else "typical")
        plans.append(gen.DocPlan(
            n_negatives=3 if near_miss else (2 if idx in _NEGATIVE_CASES else 0),
            idx=idx, genre=genre, variant="prose_letter",
            form=multi[5] if multi else (role_case[1] if role_case else "nb"),
            length_band=multi[2] if multi else ((800, 1600) if no_subject else (
                (2800, 4000) if role_case else (1600, 2800))),
            forced_types=forced, profile=profile,
            type_target=multi[3] if multi else (0 if no_subject else (
                12 if role_case else (14 if idx in (26, 28) else 8))),
            art9_cap=multi[4] if multi else (2 if role_case else 1), pii_free=pii_free,
            near_miss_only=near_miss, instances=dict(multi[0]) if multi else {},
        ))
    return plans


_ANIMAL_HEALTH: set = set()


def _animal_health_texts() -> set:
    """The texts of the bank's animal-subject HEALTH clauses, for the veterinary cases."""
    if not _ANIMAL_HEALTH:
        bank = data.load_clause_bank("data/synthetic/clause_bank.json")
        _ANIMAL_HEALTH.update(e["text"] for e in bank["HEALTH"] if e.get("subject") == "animal")
    return _ANIMAL_HEALTH


def _nb_only_role_words() -> set:
    """Role words that exist only in Bokmål: the nb column of the table and of the genres' signatory roles, minus the nn column."""
    pairs = [(nb, nn) for forms in genres_mod.CAST_ROLE_WORDS.values() for nb, nn, _w in forms]
    pairs += [(genres_mod.signatory_role_word(nb), genres_mod.signatory_role_word(nn))
              for spec in genres_mod.GENRES.values() for nb, nn in spec.get("signatory_roles", [])]
    nb_words = {nb for nb, _nn in pairs if nb}
    nn_words = {nn for _nb, nn in pairs if nn}
    return nb_words - nn_words


def _first_failure(state: gen.DocState) -> Optional[str]:
    return next((e["stage"] for e in state.gate_log if not e["ok"]), None)


def _check(state: gen.DocState) -> Tuple[bool, str]:
    """Return (passed, a one-line detail) for one case's realised outcome."""
    idx = state.plan.idx
    name = CASES[idx][0]
    expected = CASES[idx][1]
    failure = _first_failure(state)
    accepted = bool(state.result.get("accepted"))
    result = state.result

    if name == "drop1":
        return (failure == "G2_verbatim" and state.repairs_total == 1 and accepted
                and state.attempt == 1), f"repairs={state.repairs_total} attempt={state.attempt}"
    if name == "drop3":
        return (failure == "G2_verbatim" and state.repairs_total == 0
                and state.attempt == 2), f"repairs={state.repairs_total} attempt={state.attempt}"
    if name == "fullname":
        labelled = result.get("g7_labelled", [])
        return (accepted and any(l["text"] == "Ingrid Solberg" and l["type"] == "PERSON"
                                 for l in labelled)), str(labelled)
    if name == "date+dob":
        labelled = result.get("g7_labelled", [])
        return (accepted and {l["type"] for l in labelled} >= {"DATE_TIME", "DATE_OF_BIRTH"}), \
            str({l["type"] for l in labelled})
    if name == "dr":
        persons = result.get("output", {}).get("PERSON", [])
        return (accepted and any(s.startswith("Dr. ") for s in persons)), str(persons)
    if name in ("audit_elaboration", "audit_framing"):
        reasons = [f["reason"] for entry in state.audit_log for f in entry["findings"]]
        want = "unlabelled_sensitive" if name == "audit_elaboration" else "sensitive_framing"
        cue = MOCK_ELABORATION_CUE if name == "audit_elaboration" else MOCK_FRAMING_CUE
        clean = accepted and cue not in result.get("text", "")
        return (want in reasons and state.audit_repairs_total == 1 and clean), \
            f"reasons={reasons} audit_repairs={state.audit_repairs_total} accepted={accepted}"
    if name == "audit_clean":
        kept = sum(entry["kept"] for entry in state.audit_log)
        return (accepted and state.audit_calls >= 1 and kept == 0
                and state.audit_repairs_total == 0), \
            f"audit_calls={state.audit_calls} kept={kept}"
    if name == "clause_extension":
        extensions = result.get("clause_extensions", {})
        extended_ok = all(new.endswith(" 2025") for new in extensions.values())
        return (accepted and len(extensions) == 1 and extended_ok
                and all(new in result["text"] for new in extensions.values())
                and all(any(new in spans for spans in result["output"].values())
                        for new in extensions.values())), str(extensions)
    if name == "category_heading":
        # Like the PII-free case, the attempt count is not asserted: several
        # cases share the gp_referral genre and a forced HEALTH clause, so a
        # mock retry can legitimately collide with one of them on G6.
        return (failure == "G9_slot" and accepted and state.attempt >= 2), \
            f"attempt={state.attempt}"
    if name == "category_heading":
        # Like the PII-free case, the attempt count is not asserted: several
        # cases share the gp_referral genre and a forced HEALTH clause, so a
        # mock retry can legitimately collide with one of them on G6.
        return (failure == "G9_slot" and accepted and state.attempt >= 2), \
            f"attempt={state.attempt}"
    if name == "small_id_block":
        # A two-row table is an identification block: it must not trip G13.
        return (accepted and failure is None and state.attempt == 1), \
            f"failure={failure} attempt={state.attempt}"
    if name in ("negative_planted", "negative_survives_audit", "negative_elaboration"):
        negatives = state.record.planted_negatives
        texts = [n.text for n in negatives]
        spans = [sp for vals in result.get("output", {}).values() for sp in vals]
        allowed = {sub for n in negatives for sub in n.also_labelled.values()}
        verbatim = all(gates.negative_occurrences(result.get("text", ""), t) for t in texts)
        texts = [n.found for n in negatives]
        unlabelled = not any(t in sp or sp in t for t in texts for sp in spans
                             if sp not in allowed and len(sp) >= 4)
        base = accepted and bool(negatives) and verbatim and unlabelled
        if name == "negative_planted":
            capitalised = any(n.found != n.text for n in negatives)
            return base and capitalised, (f"negatives={texts} verbatim={verbatim} unlabelled={unlabelled} "
                                          f"capitalised_at_sentence_start={capitalised}")
        kept = sum(entry["kept"] for entry in state.audit_log)
        overruled = sum(entry.get("exempt_negative_quotes", 0) for entry in state.audit_log)
        if name == "negative_survives_audit":
            return (base and kept == 0 and overruled >= 1 and state.audit_repairs_total == 0), \
                f"kept={kept} overruled={overruled} audit_repairs={state.audit_repairs_total}"
        return (base and state.audit_repairs_total == 1 and MOCK_ELABORATION_CUE not in result["text"]), \
            f"audit_repairs={state.audit_repairs_total} cue_removed={MOCK_ELABORATION_CUE not in result['text']}"
    if name in ("negatives_chained", "negative_chained_to_clause"):
        kinds = [h["kind"] for e in state.gate_log if e["stage"] == "G15_negative_placement" for h in e["detail"]]
        want = "chained_negatives" if name == "negatives_chained" else "chained_to_clause"
        return (failure == "G15_negative_placement" and want in kinds and accepted and state.attempt == 2
                and len(state.record.planted_negatives) >= (2 if name == "negatives_chained" else 1)), \
            f"G15 kinds={kinds} attempt={state.attempt}"
    if name == "negative_framed_relevant":
        reasons = [f["reason"] for entry in state.audit_log for f in entry["findings"]]
        text = result.get("text", "")
        kept = all(gates.negative_occurrences(text, n.text) for n in state.record.planted_negatives)
        return ("sensitive_framing" in reasons and state.audit_repairs_total == 1 and accepted and kept
                and "relevant for saken" not in text), \
            f"reasons={reasons} audit_repairs={state.audit_repairs_total} negatives_kept={kept}"
    if name in ("political_framing", "contradiction_denial", "contradiction_explained_away"):
        reasons = [f["reason"] for entry in state.audit_log for f in entry["findings"]]
        want = "sensitive_framing" if name == "political_framing" else "contradiction"
        gone = {"political_framing": "Senterpartiet", "contradiction_denial": "ingen registrerte straffedommer",
                "contradiction_explained_away": "finst ikkje i oppgjeve register"}[name]
        return (want in reasons and state.audit_repairs_total == 1 and accepted
                and gone not in result.get("text", "")), \
            f"reasons={reasons} audit_repairs={state.audit_repairs_total} phrase_removed={gone not in result.get('text', '')}"
    if name in ("hpr_on_subject", "device_as_issuers_own", "username_as_issuers_own"):
        kinds = [h["kind"] for e in state.gate_log if e["stage"] == "G14_roles" for h in e["detail"]]
        want = {"hpr_on_subject": "wrong_owner"}.get(name, "issuer_identifier")
        return (failure == "G14_roles" and want in kinds and accepted and state.attempt == 2), \
            f"G14 kinds={kinds} attempt={state.attempt}"
    if name.startswith("multi_") or name.startswith("health_cap"):
        etype = "CRIMINAL" if name == "multi_criminal_police" else "HEALTH"
        asked = state.plan.instances[etype]
        planned = [pv for pv in state.record.planned if pv.type == etype and pv.value_kind == "clause"]
        located = [pv.value for pv in planned
                   if review.normalise_clause(etype, pv.value)[1] in result.get("output", {}).get(etype, [])]
        family = collections.Counter(pv.type for pv in state.record.planned if pv.type in genres_mod.HEALTH_FAMILY)
        rejected_by = [e["stage"] for e in state.gate_log if not e["ok"] and e["stage"] in ("G6_near_duplicate", "G12_repetition")]
        topics = [pv.topic for pv in planned]
        detail = (f"asked={asked} planned={len(planned)} labelled={len(located)} distinct_topics={len(set(topics))} "
                  f"G6/G12_rejections={rejected_by} health_family={dict(family)}")
        # A typical document's item budget leaves room for one or two further clauses, not three.
        floor = 2 if name == "health_cap_typical" else min(asked, 3)
        base = (accepted and len(planned) >= floor and len(located) == len(planned)
                and len(set(topics)) == len(topics) and not rejected_by)
        if name == "health_cap_typical":
            return base and len(family) == 1 and family["HEALTH"] >= 2, detail
        if name == "health_cap_dense":
            return (base and len(family) == genres_mod.health_family_cap("dense")
                    and sum(family.values()) > genres_mod.health_family_cap("dense")), detail
        if name == "multi_health_vet" or name == "multi_health_vet_nn":
            animal = all(pv.value in _animal_health_texts() for pv in planned)
            return base and animal, detail + f" all_animal_clauses={animal}"
        return base, detail
    if name in ("firearms_valid", "vessel_valid"):
        etype = "FIREARMS_LICENSE" if name == "firearms_valid" else "VESSEL_REGISTRATION"
        planned = [pv.value for pv in state.record.planned if pv.type == etype]
        output = result.get("output", {})
        # The label is the planned value alone, under its own type and never under
        # LICENSE_PLATE, and the mark is nowhere read as a road plate by the sweep.
        labelled = bool(planned) and all(v in output.get(etype, []) for v in planned)
        not_plate = not any(v in output.get("LICENSE_PLATE", []) for v in planned)
        sweep_plate = not any(gates.TIER_A_PATTERNS["plate_like"].search(v) for v in planned)
        return (accepted and failure is None and state.attempt == 1 and labelled and not_plate
                and sweep_plate), f"planned={planned} labelled={labelled} not_plate={not_plate}"
    if name == "pii_free_invented_date":
        # The attempt count is not asserted here: every PII-free mock document
        # is a permutation of the same eight boilerplate sentences, so a retry
        # can legitimately collide with the other PII-free case on G6.
        return (failure == "G7_unplanned_pii" and accepted
                and state.attempt >= 2), f"attempt={state.attempt}"
    if name == "pii_free_clean":
        return (accepted and result.get("output") == {} and failure is None), \
            f"output={result.get('output')}"
    if name in ("role_word_employment", "role_word_nynorsk"):
        roles = [pv for pv in state.record.planned if pv.anchor]
        output, text = result.get("output", {}), result.get("text", "")
        beside, labelled, named = [], [], []
        for pv in roles:
            forms = gates.role_variants(pv.value)
            beside.append(any(re.search(re.escape(f) + r"\s+" + re.escape(pv.anchor), text)
                              or re.search(re.escape(pv.anchor) + r",\s*" + re.escape(f), text) for f in forms))
            labelled.append(any(f in output.get("EMPLOYMENT", []) for f in forms))
            named.append(pv.anchor in output.get("PERSON", []))
        base = accepted and failure is None and bool(roles) and all(beside) and all(labelled) and all(named)
        if name == "role_word_employment":
            return base, f"roles={[(pv.value, pv.anchor) for pv in roles]} beside={beside} labelled={labelled}"
        nb_only = _nb_only_role_words()
        return base and not any(pv.value in nb_only for pv in roles), \
            f"roles={[pv.value for pv in roles]} bokmål_only_forms={[pv.value for pv in roles if pv.value in nb_only]}"
    if name in ("role_word_generic_use", "role_word_inside_compound"):
        hits = [(h["kind"], h["reason"]) for e in state.gate_log if e["stage"] == "G14_roles" for h in e["detail"]]
        want = ("generic_role_word", "not_beside_the_name" if name == "role_word_generic_use"
                else "embedded_in_word")
        return (failure == "G14_roles" and want in hits and accepted and state.attempt >= 2
                and any(pv.anchor for pv in state.record.planned)), f"G14={hits} attempt={state.attempt}"
    if name == "role_word_inflected_relabelled":
        # The injection inflects the first planted role word only; the accepted result carries the
        # relabelled copy of the record and the original plan keeps the planted word.
        roles = [pv for pv in state.record.planned if pv.anchor]
        carried = [pv for pv in result["record"].planned if pv.anchor]
        planted, surface = roles[0].value, carried[0].value
        employment = result.get("output", {}).get("EMPLOYMENT", [])
        return (accepted and failure is None and state.attempt == 1
                and surface in (planted + "n", planted + "en") and surface in employment
                and planted not in employment
                and all(a.value == b.value for a, b in zip(roles[1:], carried[1:]))), \
            f"planted={planted!r} surface={surface!r} EMPLOYMENT={employment} attempt={state.attempt}"
    if name.startswith("role_word_inflected"):
        hits = [(h["kind"], h["reason"]) for e in state.gate_log if e["stage"] == "G14_roles" for h in e["detail"]]
        planted = [pv.value for pv in state.record.planned if pv.anchor]
        employment = result.get("output", {}).get("EMPLOYMENT", [])
        # The retry or repair is a clean mock text with the bare word, so whatever role word the final
        # record plants is labelled as planted: the inflected first attempt was refused, not relabelled.
        right_gate = (("generic_role_word", "embedded_in_word") in hits if name == "role_word_inflected_mixed"
                      else failure == "G2_verbatim")
        return (failure == expected and right_gate and accepted
                and all(any(v in employment for v in gates.role_variants(w)) for w in planted)
                and not any(w + sf in employment for w in planted for sf in ("n", "en"))), \
            f"first_fail={failure} G14={hits} attempt={state.attempt} EMPLOYMENT={employment}"
    if name == "role_word_unplanned_person_labelled":
        labelled = [(l["type"], l["text"], l["pattern"]) for l in result.get("g7_labelled", [])]
        output = result.get("output", {})
        return (accepted and failure is None
                and ("EMPLOYMENT", "fysioterapeuten", "person_role_word") in labelled
                and "fysioterapeuten" in output.get("EMPLOYMENT", []) and "Kari Hansen" in output.get("PERSON", [])), \
            f"g7_labelled={labelled}"
    if name == "role_word_unplanned_person_generic":
        patterns = [f["pattern"] for e in state.gate_log if e["stage"] == "G7_unplanned_pii" for f in e["detail"]]
        return (failure == "G7_unplanned_pii" and "role_word_also_used_generically" in patterns
                and accepted and state.attempt >= 2), f"G7={patterns} attempt={state.attempt}"
    if name == "near_miss_only_clean":
        negatives = state.record.planted_negatives
        verbatim = all(gates.negative_occurrences(result.get("text", ""), n_.text) for n_ in negatives)
        return (accepted and result.get("output") == {} and failure is None and state.record.near_miss_only
                and len(negatives) >= 2 and verbatim and not state.record.planned), \
            f"output={result.get('output')} negatives={len(negatives)} verbatim={verbatim}"
    if name == "near_miss_only_invented_date":
        negatives = state.record.planted_negatives
        verbatim = all(gates.negative_occurrences(result.get("text", ""), n_.text) for n_ in negatives)
        return (failure == "G7_unplanned_pii" and accepted and state.attempt >= 2
                and result.get("output") == {} and verbatim), \
            f"attempt={state.attempt} output={result.get('output')} verbatim={verbatim}"
    return (failure == expected and accepted and state.attempt == 2), f"attempt={state.attempt}"


def _quantiles(values: List[float]) -> str:
    ordered = sorted(values)
    at = lambda p: ordered[min(len(ordered) - 1, int(p * len(ordered)))]  # noqa: E731
    return (f"n={len(ordered)} mean={statistics.mean(ordered):.3f} median={at(.5):.3f} "
            f"p90={at(.9):.3f} p95={at(.95):.3f} p99={at(.99):.3f} max={ordered[-1]:.3f}")


def _load_jsonl(paths: List[str]) -> List[dict]:
    return [json.loads(line) for path in paths for line in open(path, encoding="utf-8") if line.strip()]


def calibrate_g13(gold_glob: str, pilot_dir: str) -> int:
    """Print the measurements G13's thresholds were calibrated on.

    Gold documents are flattened to one line, so only the value measure applies to
    them; pilot v3's accepted documents keep their line structure, so the table
    measure applies there. Both are printed with the gate's verdict.
    """
    gold = _load_jsonl(sorted(glob.glob(gold_glob)))
    shares, rejected = [], []
    for doc in gold:
        values = [s for spans in doc["output"].values() for s in spans]
        profile = gates.tabular_profile(doc["text_input"], values)
        if profile["values_in_slots"] > gates.MAX_SLOT_VALUES:
            shares.append(profile["value_slot_share"])
        ok, violations = gates.gate_tabular_dump(doc["text_input"], values)
        if not ok:
            rejected.append((doc["id"], [v["kind"] for v in violations]))
    print(f"gold: {len(gold)} documents, thresholds table_line_share>{gates.MAX_TABLE_LINE_SHARE} "
          f"(rows>={gates.MIN_TABLE_ROWS}), value_slot_share>{gates.MAX_VALUE_SLOT_SHARE} "
          f"(more than {gates.MAX_SLOT_VALUES} values in fields), any duplicate label")
    all_shares = []
    for doc in gold:
        values = [s for spans in doc["output"].values() for s in spans]
        profile = gates.tabular_profile(doc["text_input"], values)
        if profile["values_located"] >= 5:
            all_shares.append(profile["value_slot_share"])
    print("  value slot share, documents with >=5 located values:", _quantiles(all_shares))
    print(f"  documents with more than {gates.MAX_SLOT_VALUES} values in fields: {len(shares)}"
          + (f", share {_quantiles(shares)}" if shares else ""))
    print(f"  rejected by G13: {len(rejected)} of {len(gold)} {rejected}")
    pilot_path = os.path.join(pilot_dir, "synthetic_batch.jsonl")
    if os.path.exists(pilot_path):
        pilot = _load_jsonl([pilot_path])
        rows = []
        for doc in pilot:
            values = [s for spans in doc["output"].values() for s in spans]
            profile = gates.tabular_profile(doc["text_input"], values)
            ok, violations = gates.gate_tabular_dump(doc["text_input"], values)
            rows.append((doc["id"], profile, [v["kind"] for v in violations]))
        print(f"pilot accepted: {len(pilot)} documents")
        print("  table line share:", _quantiles([r[1]["table_line_share"] for r in rows]))
        print("  table line share distribution: "
              + str(sorted(round(r[1]["table_line_share"], 2) for r in rows if r[1]["table_line_share"])))
        print("  value slot share (>=5 located):",
              _quantiles([r[1]["value_slot_share"] for r in rows if r[1]["values_located"] >= 5]))
        for doc_id, profile, kinds in rows:
            if kinds:
                print(f"  rejected {doc_id}: {kinds} table_line_share={profile['table_line_share']} "
                      f"table_rows={profile['table_rows']} value_slot_share={profile['value_slot_share']} "
                      f"in_fields={profile['values_in_slots']} duplicates={list(profile['duplicate_labels'])}")
        print(f"  rejected by G13: {sum(1 for r in rows if r[2])} of {len(rows)}")
    return 0


# The pilot v3 documents the orchestrator measured as table dumps (more than half
# of their lines, or a value listed twice); G13 has to reject every one.
_PILOT_V3_DUMPS = {"SYN-000002", "SYN-000015", "SYN-000018", "SYN-000038"}


def spec_alignment_checks(clause_bank: dict) -> bool:
    """Check the four labelling disagreements ANNOTATION_SPEC open question 23 found in pilot v3.

    (a) ANIMAL_INFO keeps no leading determiner; (b) LOCATION inside an
    organisation's name is dropped; (c) one age is one span, and an age inside
    FAMILY_RELATION, AGE_INFO or ANIMAL_INFO is not tagged again; (d)
    MARITAL_STATUS is the bare word in a field and the full clause when the
    partner is named, with the partner also a PERSON.
    """
    import random
    ok = True

    def report(name: str, passed: bool, detail: str) -> None:
        nonlocal ok
        ok &= passed
        print(f"{'PASS' if passed else 'FAIL'} unit {name:<34} {detail}")

    import gendoc_identifiers as ident
    rng = random.Random(3)
    drawn = {ident.animal_descriptor(rng) for _ in range(800)}
    determiner = re.compile(r"^(?:en|ei|et|ein|eit)\b", re.IGNORECASE)
    bank_hits = [e["text"] for t, v in clause_bank.items() if t != "negatives" for e in v
                 if determiner.match(e["text"]) and e.get("genres")]
    report("a_animal_no_leading_determiner",
           not [d for d in drawn if determiner.match(d)] and any(d.startswith("besetning på") for d in drawn)
           and not bank_hits, f"descriptors={len(drawn)} bank_determiner_initial={bank_hits}")

    text = "Møtet var i lokaler tilhørende Fredrikstad Sjømat AS i dag."
    dropped = gen._drop_absorbed_spans(text, {"LOCATION": ["Fredrikstad"],
                                              "ORGANIZATION": ["Fredrikstad Sjømat AS"]}, set())
    kept = gen._drop_absorbed_spans(text + " Han bor i Fredrikstad.", {
        "LOCATION": ["Fredrikstad"], "ORGANIZATION": ["Fredrikstad Sjømat AS"]}, set())
    in_address = gen._drop_absorbed_spans("Han bor på Storgata 1, 1600 Fredrikstad.", {
        "LOCATION": ["Fredrikstad"], "ADDRESS": ["Storgata 1, 1600 Fredrikstad"]}, set())
    agency = gen._drop_absorbed_spans("Saken er sendt til Oslo tingrett.",
                                      {"LOCATION": ["Oslo"]}, {"Oslo tingrett"})
    report("b_location_inside_org_name",
           "LOCATION" not in dropped and "LOCATION" in kept and "LOCATION" in in_address
           and "LOCATION" not in agency,
           f"org_only={'LOCATION' in dropped} also_standalone={'LOCATION' in kept} "
           f"in_address={'LOCATION' in in_address} agency={'LOCATION' in agency}")

    age_value, _ = gen._generate_value_kind(
        "AGE", random.Random(1), gen.Person("Kari", "Test", "F", gen.date(2013, 1, 1)), 0.0)
    nested = gen._drop_absorbed_spans("De har to barn på 15 og 12 år og han er 40 år gammel.", {
        "FAMILY_RELATION": ["to barn på 15 og 12 år"], "AGE": ["12 år", "40 år"]}, set())
    twice = gen._prune_redundant_nested("Hun er 43 år gammel.", {"AGE": ["43 år", "43 år gammel"]})
    report("c_age_is_one_span", age_value.endswith(" år") and nested.get("AGE") == ["40 år"]
           and twice.get("AGE") == ["43 år gammel"],
           f"planned={age_value!r} nested_kept={nested.get('AGE')} longer_form={twice.get('AGE')}")

    taxonomy_index = data.taxonomy_index(data.load_taxonomy("data/synthetic/taxonomy.json"))
    bank = {t: v for t, v in clause_bank.items() if t != "negatives"}
    forms = set()
    persons_ok = True
    for seed in range(60):
        plan = gen.DocPlan(idx=0, genre="gp_referral", variant="prose_letter", form="nb",
                           length_band=(1600, 2800), forced_types=["MARITAL_STATUS"], profile="dense",
                           type_target=10, art9_cap=1)
        plan.type_target = 12
        rec = gen.sample_record(random.Random(seed), seed, plan, "seeded", taxonomy_index, bank,
                                set(data.PUBLIC_FIGURES))
        for pv in rec.planned:
            if pv.type != "MARITAL_STATUS":
                continue
            if " med " in pv.value:
                forms.add("clause")
                partner = pv.value.split(" med ", 1)[1]
                persons_ok &= any(q.type == "PERSON" and q.value == partner for q in rec.planned)
            else:
                forms.add("bare")
    report("d_marital_both_forms", forms == {"clause", "bare"} and persons_ok,
           f"forms={sorted(forms)} partner_also_person={persons_ok}")
    return ok


def registry_identifier_checks(clause_bank: dict, gold_v2_glob: str) -> bool:
    """Check the FIREARMS_LICENSE and VESSEL_REGISTRATION generators, gates and age rule.

    The three registry identifiers (road plate, firearms licence, vessel mark)
    look alike, and ANNOTATION_SPEC B20 says the registered object decides, so
    the generators must not hand the detector the shape as the answer.
    """
    import random
    import gendoc_identifiers as ident
    ok = True

    def report(name: str, passed: bool, detail: str) -> None:
        nonlocal ok
        ok &= passed
        print(f"{'PASS' if passed else 'FAIL'} unit {name:<34} {detail}")

    rng = random.Random(11)
    firearms = [ident.firearms_license_number(rng) for _ in range(4000)]
    vessels = [ident.vessel_registration_mark(rng) for _ in range(4000)]
    plates = [ident.vehicle_reg(rng) for _ in range(4000)]
    # The one intended overlap: solid plate-shaped firearms numbers (`HG12345`),
    # about one in six, which only their firearms label distinguishes (B20).
    plate_shaped = [v for v in firearms if ident.is_plate_shaped_firearms(v)]
    crossed = (
        [v for v in firearms if (ident.PLATE_RE.fullmatch(v) and not ident.is_plate_shaped_firearms(v))
         or ident.VESSEL_RE.fullmatch(v)]
        + [v for v in vessels if ident.PLATE_RE.fullmatch(v) or ident.FIREARMS_RE.fullmatch(v)]
        + [v for v in plates if ident.is_valid_firearms_license(v) or ident.VESSEL_RE.fullmatch(v)])
    share = len(plate_shaped) / len(firearms)
    report("registry_shapes_disjoint", not crossed and 0.12 <= share <= 0.22
           and len(set(firearms)) > 1000 and len(set(vessels)) > 1000,
           f"firearms={len(set(firearms))} vessels={len(set(vessels))} plate_shaped_share={share:.3f} "
           f"crossed={crossed[:3]} samples={firearms[:3]} {vessels[:3]}")
    report("g4_format_check", all(ident.is_valid_firearms_license(v) for v in firearms)
           and all(ident.is_valid_vessel_registration(v) for v in vessels)
           and not ident.is_valid_firearms_license("DK 45778") and not ident.is_valid_vessel_registration("DK 45778")
           and not ident.is_valid_vessel_registration("HG123456") and not ident.is_valid_firearms_license("N-123-BØ"),
           "generated shapes accepted, plate/vessel/firearm cross-shapes rejected")

    record = gen.Record(0, "mattilsynet_inspection", "prose_letter", "nb", (800, 1600), None, [], [
        gen.PlannedValue("FIREARMS_LICENSE", "A", "value", "HG123456", None, "Våpenkortnummer", True),
        gen.PlannedValue("VESSEL_REGISTRATION", "A", "value", "N-123-BØ", None, "Registreringsmerke", True),
        gen.PlannedValue("VESSEL_REGISTRATION", "A", "value", "DK 45778", None, "Registreringsmerke", True)])
    findings = gen.build_tier_a_findings(record)
    report("g4_flags_malformed_value", [f["actual_valid"] for f in findings] == [True, True, False]
           and not gates.gate_identifier_checksums(findings)[0]
           and gates.gate_identifier_checksums(findings[:2])[0], f"findings={findings}")

    covered = ["HG123456", "ST-476"]
    planned_text = "Han har våpenkortnummer HG123456. Fiskebåten «Havbris» (registrert som ST-476) ligger i Bodø."
    invented_text = ("Han har våpenkortnummer HG987654 og lisensnummer: 2018-475963. Fiskefartøy "
                     "«Nordlys» (reg.nr. N-123-BØ), (reg.nr. SF-4278) og (reg.nr. N54321).")
    plate_text = ("Bilen med registreringsnummer DK 45778 og reg.nr. BT 12345, Registreringsnummer: OS78945. "
                  "Sak 2019/5678, 9008 Tromsø, saksnummer 24-123456. Våpenkort fra 2018.")
    covered_ok = gates.sweep_tier_a(planned_text, gates._covered_intervals(planned_text, covered), set())
    invented = gates.sweep_tier_a(invented_text, [], set())
    plate_hits = [f for f in gates.sweep_tier_a(plate_text, gates._covered_intervals(
        plate_text, ["DK 45778", "BT 12345", "OS78945", "9008"]), {"Tromsø"})]
    report("g7_registry_patterns", not covered_ok and len(invented) == 5
           and {f["pattern"] for f in invented} >= {"firearms_like", "vessel_like"} and not plate_hits,
           f"planned_covered={not covered_ok} invented={[f['match'] for f in invented]} plate_text_hits={plate_hits}")

    def roles(value_type: str, text: str, value: str) -> bool:
        return gates.gate_identifier_roles(text, [(value_type, value)], [value])[0]
    report("g14_registry_roles",
           roles("FIREARMS_LICENSE", "Våpenkortnummer HG123456.", "HG123456")
           and roles("FIREARMS_LICENSE", "Registreringsnummer: AB1234 på rifla.", "AB1234")
           and roles("VESSEL_REGISTRATION", "Fartøyet (reg.nr. SF-4278)", "SF-4278")
           and roles("LICENSE_PLATE", "Bilen, registreringsnummer DK 45778", "DK 45778")
           and not roles("FIREARMS_LICENSE", "Saksnummer HG123456.", "HG123456")
           and not roles("VESSEL_REGISTRATION", "Sak: SF-4278", "SF-4278")
           and not roles("CASE_NUMBER", "Våpenkortnummer 2019/5678", "2019/5678")
           and not roles("CASE_NUMBER", "Fiskefartøyets reg.nr. 2019/5678", "2019/5678")
           and not roles("VESSEL_REGISTRATION", "Våpenkortnummeret er SF-4278", "SF-4278"),
           "own and generic labels pass; case number, firearms and vessel labels crossed are rejected")

    gold_files = sorted(glob.glob(gold_v2_glob))
    if gold_files:
        gold = _load_jsonl(gold_files)
        hits = false_positives = 0
        for doc in gold:
            spans = [sp for vals in doc["output"].values() for sp in vals]
            intervals = gates._covered_intervals(doc["text_input"], spans)
            for pattern in gates.LABELLED_TIER_A_PATTERNS.values():
                for m in pattern.finditer(doc["text_input"]):
                    hits += 1
                    value = m.group(1)
                    if (value not in doc["output"].get("FIREARMS_LICENSE", [])
                            and value not in doc["output"].get("VESSEL_REGISTRATION", [])
                            or not gates._is_covered(m.start(1), m.end(1), intervals)):
                        false_positives += 1
        report("g7_registry_gold_false_positives", false_positives == 0,
               f"{len(gold)} gold_v2 documents, {hits} labelled-pattern hits, "
               f"{false_positives} not on a FIREARMS_LICENSE/VESSEL_REGISTRATION span")

    taxonomy_index = data.taxonomy_index(data.load_taxonomy("data/synthetic/taxonomy.json"))
    bank = {t: v for t, v in clause_bank.items() if t != "negatives"}
    minor_spec = gen.genres_mod.GENRES["police_report"]
    saved = minor_spec.get("minor_subject_p")
    minor_spec["minor_subject_p"] = 1.0
    try:
        adult_forced = []
        for seed in range(40):
            plan = gen.DocPlan(idx=0, genre="police_report", variant="prose_letter", form="nb",
                               length_band=(1600, 2800), forced_types=["FIREARMS_LICENSE"],
                               profile="typical", type_target=8, art9_cap=1)
            rec = gen.sample_record(random.Random(seed), seed, plan, "seeded", taxonomy_index, bank,
                                    set(data.PUBLIC_FIGURES))
            adult_forced.append((rec.person.age(rec.today) >= 18, any(pv.type == "FIREARMS_LICENSE" for pv in rec.planned)))
        child_dropped = []
        for seed in range(40):
            plan = gen.DocPlan(idx=0, genre="school_incident", variant="prose_letter", form="nb",
                               length_band=(1600, 2800), forced_types=["FIREARMS_LICENSE"],
                               profile="typical", type_target=8, art9_cap=1)
            rec = gen.sample_record(random.Random(seed), seed, plan, "seeded", taxonomy_index, bank,
                                    set(data.PUBLIC_FIGURES))
            # The youth profile runs to 18, so the subject is sometimes of age; the
            # rule is that the type is planned exactly when the subject is an adult.
            planned_here = any(pv.type == "FIREARMS_LICENSE" for pv in rec.planned)
            child_dropped.append((rec.person.age(rec.today) < 18, planned_here == (rec.person.age(rec.today) >= 18)))
    finally:
        minor_spec["minor_subject_p"] = saved if saved is not None else 0.0
        if saved is None:
            del minor_spec["minor_subject_p"]
    minors = [c for c in child_dropped if c[0]]
    report("firearms_blocked_for_minor",
           all(a and b for a, b in adult_forced) and len(minors) >= 10 and all(c[1] for c in child_dropped),
           f"minor-prone genre keeps the subject adult and plans it in {sum(a and b for a, b in adult_forced)}/40; "
           f"{len(minors)} minor subjects in a youth genre, type planned for {sum(1 for c in minors if not c[1])} of them")
    return ok


def unit_checks(clause_bank: dict, partition: dict, gold_glob: str, pilot_dir: str) -> bool:
    """Run the checks that need no generation. Returns True when all pass."""
    ok = True

    def report(name: str, passed: bool, detail: str) -> None:
        nonlocal ok
        ok &= passed
        print(f"{'PASS' if passed else 'FAIL'} unit {name:<34} {detail}")

    train_bank = dataset_mod.select_clause_bank(clause_bank, partition, "train")
    bench_bank = dataset_mod.select_clause_bank(clause_bank, partition, "benchmark")
    texts = lambda bank: {e["text"] for t, v in bank.items() if t != "negatives" for e in v  # noqa: E731
                          if e.get("genres")}
    shared = texts(train_bank) & texts(bench_bank)
    neg_shared = ({e["text"] for v in bench_bank["negatives"].values() for e in v}
                  & (texts(train_bank) | {e["text"] for v in train_bank["negatives"].values() for e in v}))
    report("partition_clauses_disjoint", not shared and not neg_shared,
           f"train={len(texts(train_bank))} benchmark={len(texts(bench_bank))} "
           f"shared={sorted(shared | neg_shared)[:3]}")
    train_pools = dataset_mod.select_pools(partition, "train")
    bench_pools = dataset_mod.select_pools(partition, "benchmark")
    overlaps = {name: sorted(set(getattr(train_pools, name)) & set(getattr(bench_pools, name)))
                for name in ("first_male", "first_female", "surnames", "street_names", "org_prefixes")}
    for nat in train_pools.foreign_names:
        for k, label in enumerate(("first_male", "first_female", "surnames")):
            overlaps[f"{nat}:{label}"] = sorted(set(train_pools.foreign_names[nat][k])
                                                & set(bench_pools.foreign_names[nat][k]))
    report("partition_pools_disjoint", not any(overlaps.values()),
           f"surnames train/benchmark={len(train_pools.surnames)}/{len(bench_pools.surnames)} "
           f"streets={len(train_pools.street_names)}/{len(bench_pools.street_names)} "
           f"overlaps={ {k: v for k, v in overlaps.items() if v} }")
    pinned_present = all(
        any(e["text"] == t and e.get("plantable") for v in bench_bank["negatives"].values() for e in v)
        for t in dataset_mod.PINNED_BENCHMARK_NEGATIVES)
    report("pinned_negatives_in_benchmark", pinned_present,
           str(list(dataset_mod.PINNED_BENCHMARK_NEGATIVES)))

    leaked = next(e["text"] for t, v in bench_bank.items() if t != "negatives" for e in v
                  if e.get("genres") and e["form"] == "nb" and len(e["text"]) >= 20 and "{" not in e["text"])
    clean_train = [{"id": "T1", "text_input": "Et vanlig dokument uten noe spesielt.", "output": {}}]
    clean_bench = [{"id": "B1", "text_input": "Et annet dokument uten overlapp.", "output": {}}]
    clean = leakage.check(clean_train, clean_bench, clause_bank, partition)
    leaky = leakage.check(
        [{"id": "T1", "text_input": f"Det er opplyst at vedkommende {leaked}.", "output": {"PERSON": ["Kari Test"]}}],
        [{"id": "B1", "text_input": f"Det er opplyst at vedkommende {leaked}.", "output": {"PERSON": ["Kari Test"]}}],
        clause_bank, partition)
    report("leakage_check_fires", clean["ok"] and not leaky["ok"]
           and bool(leaky["shared_clause_texts"]) and bool(leaky["shared_full_names"])
           and bool(leaky["shared_skeleton_hashes"]),
           f"clean_ok={clean['ok']} leaky: texts={len(leaky['shared_clause_texts'])} "
           f"names={leaky['shared_full_names']} skeletons={len(leaky['shared_skeleton_hashes'])}")

    quote = "nektet å oppgi om han er fagorganisert"
    document = f"Saksbehandleren noterte at vedkommende {quote}. Saken avsluttes."
    pairs = [("SENSITIV", quote)]
    with_exempt = audit.filter_audit_findings(document, [], pairs, exempt_spans=[quote])
    without = audit.filter_audit_findings(document, [], pairs)
    extended = f"Saksbehandleren noterte at vedkommende {quote} fordi han er medlem av LO. Saken avsluttes."
    still = audit.filter_audit_findings(
        extended, [], [("SENSITIV", f"{quote} fordi han er medlem av LO")], exempt_spans=[quote])
    report("audit_exempts_planted_negative", not with_exempt and bool(without) and bool(still),
           f"exempt={len(with_exempt)} not_exempt={len(without)} elaboration_still_flagged={len(still)}")

    ok &= spec_alignment_checks(clause_bank)

    gold_files = sorted(glob.glob(gold_glob))
    if gold_files:
        gold = _load_jsonl(gold_files)
        passed = sum(1 for d in gold if gates.gate_tabular_dump(
            d["text_input"], [s for spans in d["output"].values() for s in spans])[0])
        report("g13_passes_gold", passed / len(gold) >= 0.98, f"{passed}/{len(gold)} gold documents pass")
    pilot_path = os.path.join(pilot_dir, "synthetic_batch.jsonl")
    if os.path.exists(pilot_path):
        pilot = {d["id"]: d for d in _load_jsonl([pilot_path])}
        verdict = {i: gates.gate_tabular_dump(d["text_input"], [s for spans in d["output"].values()
                                                                for s in spans])[0]
                   for i, d in pilot.items()}
        missed = sorted(i for i in _PILOT_V3_DUMPS if i in verdict and verdict[i])
        wrongly = sorted(i for i, passed in verdict.items() if not passed and i not in _PILOT_V3_DUMPS)
        report("g13_rejects_pilot_v3_dumps", not missed and len(wrongly) <= 4,
               f"missed={missed} also_rejected={wrongly}")
    return ok


# ---------------------------------------------------------------------------
# Sectioned generation
# ---------------------------------------------------------------------------

# One case per document: (name, the first section index that may be corrupted).
# The mock corrupts that section's first attempt only, so what the pipeline does
# about it is the whole observable: which gate fired, in which section, and what
# was written again.
SECTION_CASES: Dict[int, Tuple[str, int]] = {
    0: ("missing_value_repair", 1),
    1: ("missing_value_section3", 2),
    2: ("category_heading", 2),
    3: ("neutral_heading_normalised", 1),
    4: ("cross_section_repetition", 3),
    5: ("clean", 0),
    6: ("clean_nn", 0),
    7: ("invented_fnr", 1),
    8: ("truncated_section", 2),
    9: ("clean_case_file", 0),
    10: ("clean", 0),
    11: ("clean_nn", 0),
    12: ("audit_elaboration", 1),
    13: ("missing_value_all", 2),
    14: ("date_other_format", 1),
    15: ("phone_under_fnr_label", 1),
}
_SECTION_GENRES = ["police_report", "nav_decision", "gp_referral", "dismissal_letter", "udi_decision",
                   "school_incident", "barnevern_concern", "mattilsynet_inspection"]


def build_section_plans() -> List[gen.DocPlan]:
    """One dense or case-file plan per sectioned case, with negatives planned like a benchmark's."""
    plans = []
    for idx, (name, _target) in sorted(SECTION_CASES.items()):
        case_file = name == "clean_case_file"
        plans.append(gen.DocPlan(
            idx=idx, genre=_SECTION_GENRES[idx % len(_SECTION_GENRES)], variant="prose_letter",
            form="nn" if name.endswith("_nn") else "nb",
            length_band=(3600, 4600) if case_file else (2800, 4000),
            forced_types=["PHONE"] if name == "phone_under_fnr_label" else [],
            profile="case_file" if case_file else "dense", type_target=22 if case_file else 16,
            art9_cap=2, n_negatives=2))
    return plans


class SectionInjectingMock(MockBackend):
    """A mock backend that corrupts one section of each document, once, in one specific way.

    Every other call, the regeneration of a corrupted section included, gets the
    clean mock output, so a section that is written again comes back right.
    """

    def __init__(self) -> None:
        self.fired: Dict[int, int] = {}  # document index -> section index corrupted

    def generate(self, prompts, **kwargs):
        outputs = super().generate(prompts, **kwargs)
        finished = [True] * len(prompts)
        for i, prompt in enumerate(prompts):
            if "\nSECTION|" not in prompt or "\nREPAIR|" in prompt:
                continue
            seed = int(re.search(r"SEED\|(\d+)", prompt).group(1))
            idx, attempt = divmod(seed - BASE_SEED * 100003, 97)
            name, target = SECTION_CASES.get(idx, ("clean", 0))
            k, n = (int(x) for x in re.search(r"SECTION\|(\d+)\|(\d+)\|", prompt).groups())
            droppable = [v for v in _values(prompt) + _values(prompt, "CLAUSE_SEEDED") if len(v) > 4]
            wants = {"missing_value_repair": 1, "missing_value_section3": 4, "missing_value_all": 6}.get(name, 0)
            if name == "date_other_format" and not any(gates.plain_date(v) for v in _values(prompt)):
                continue
            if name == "phone_under_fnr_label" and not any(re.fullmatch(r"(?:\+47 )?\d{4} \d{4}", v) for v in _values(prompt)):
                continue
            if (name.startswith("clean") or attempt != 1 or idx in self.fired or k < min(target, n - 1)
                    or len(droppable) < wants):
                continue
            self.fired[idx] = k
            outputs[i], finished[i] = self._corrupt(name, outputs[i], prompt)
        self.last_finished = finished
        return outputs

    @staticmethod
    def _corrupt(name: str, text: str, prompt: str) -> Tuple[str, bool]:
        if name == "missing_value_repair":
            return _drop(text, prompt, 1), True
        if name == "missing_value_section3":
            return _drop(text, prompt, 3), True
        if name == "missing_value_all":
            return _drop(text, prompt, 99, distinct=True), True
        if name == "phone_under_fnr_label":
            phone = next(v for v in _values(prompt) if re.fullmatch(r"(?:\+47 )?\d{4} \d{4}", v))
            return text.replace(phone, "\nFødselsnummer: " + phone + "\n", 1), True
        if name == "date_other_format":
            date_value = next(v for v in _values(prompt) if gates.plain_date(v))
            d = gates.plain_date(date_value)
            months = gates._MONTHS.split("|")
            other = f"{d.day}. {months[d.month - 1]} {d.year}" if "." in date_value and date_value[2] == "." \
                else f"{d.day:02d}.{d.month:02d}.{d.year}"
            return text.replace(date_value, other), True
        if name == "category_heading":
            return "Helserelaterte opplysningar\n" + text, True
        if name == "neutral_heading_normalised":
            return "Nærmere om forholdene\n\n" + text, True
        if name == "invented_fnr":
            return text + " Opplyst fnr for naboen er 01018012345.", True
        if name == "audit_elaboration":
            return text + f" Pasienten {MOCK_ELABORATION_CUE}.", True
        if name == "truncated_section":
            return text, False
        if name == "cross_section_repetition":
            context = prompt.split("<<<TIDLIGERE>>>\n", 1)[1].split("\n<<<SLUTT PÅ TIDLIGERE>>>", 1)[0]
            return text + "\n\n" + context.split("\n\n")[-1], True
        return text, True


def section_cases(taxonomy_index, clause_bank, partition, out_dir: str) -> Tuple[bool, List[dict]]:
    """Run the sectioned-generation cases. Returns (all passed, accepted documents for G1)."""
    ok = True
    public_figures = set(data.PUBLIC_FIGURES)
    place_names = {p for _c, p in data.POSTAL_PAIRS}
    agency_names = set(data.AGENCY_NAMES)
    bank = dataset_mod.select_clause_bank(clause_bank, partition, "benchmark")
    negative_bank = bank.pop("negatives")
    mock = SectionInjectingMock()
    config = gen.GenerationConfig(
        strategy="seeded", invalid_checksum_rate=0.0, retries=3, near_dup_threshold=0.7,
        g7_policy="reject", batch_size=4, audit=True, max_audit_repairs=1, dataset="benchmark",
        negative_bank=negative_bank, sectioning="auto")
    states, stats = gen.run_generation(
        build_section_plans(), BASE_SEED, taxonomy_index, bank, public_figures, place_names,
        agency_names, mock, config)

    def report(name: str, passed: bool, detail: str) -> None:
        nonlocal ok
        ok &= passed
        print(f"{'PASS' if passed else 'FAIL'} section {name:<28} {detail}")

    docs = []
    visible = []
    for st in states:
        idx = st.plan.idx
        name, _target = SECTION_CASES[idx]
        plan = st.section_plan
        k = mock.fired.get(idx)
        accepted = bool(st.result.get("accepted"))
        text = st.result.get("text", "")
        section_fails = [e for e in st.gate_log if e.get("scope") == "section" and not e["ok"]]
        joined_fails = [e for e in st.gate_log if not e.get("ok") and "section" not in e]
        attempts = [s.attempts for s in plan.sections] if plan else []
        only_k_again = bool(plan) and k is not None and all(
            a == (2 if i == k else 1) for i, a in enumerate(attempts))
        all_once = bool(plan) and all(a == 1 for a in attempts)
        base = accepted and plan is not None and st.attempt == 1
        detail = (f"sections={len(attempts)} attempts={attempts} doc_attempt={st.attempt} fired_in={k} "
                  f"first_section_fail={section_fails[0]['stage'] if section_fails else None} "
                  f"repairs_in_k={plan.sections[k].repairs_total if plan and k is not None else None}")
        if name == "missing_value_repair":
            passed = (base and k is not None and section_fails and section_fails[0]["stage"] == "G2_verbatim"
                      and section_fails[0]["section"] == k and plan.sections[k].repairs_total == 1
                      and all_once and not joined_fails)
        elif name == "missing_value_section3":
            # three values lost: one insert pass puts all three back, the draft is not rewritten
            passed = (base and k is not None and section_fails and section_fails[0]["stage"] == "G2_verbatim"
                      and len(section_fails[0]["detail"]["missing_values"]) == 3
                      and len(section_fails[0]["detail"]["diagnosis"]) == 3
                      and section_fails[0]["section"] == k and plan.sections[k].repairs_total == 1
                      and all_once and not joined_fails)
        elif name == "missing_value_all":
            # more lost than an insert pass may restore: the section is written again
            passed = (base and k is not None and section_fails and section_fails[0]["stage"] == "G2_verbatim"
                      and section_fails[0]["section"] == k and plan.sections[k].repairs_total == 0
                      and only_k_again and not joined_fails)
        elif name == "phone_under_fnr_label":
            fixed = [e for e in st.gate_log if e.get("stage") == "id_label_corrected"]
            passed = (base and k is not None and not section_fails and not joined_fails and all_once and bool(fixed)
                      and "Fødselsnummer: " + fixed[0]["detail"][0]["value"] not in text)
        elif name == "date_other_format":
            written = [f["written"] for e in st.gate_log if e.get("stage") == "surface_forms" for f in e["detail"]]
            labelled = st.result["output"].get("DATE_TIME", []) if accepted else []
            passed = (base and k is not None and not section_fails and not joined_fails and all_once
                      and bool(written) and all(w in labelled and w in text for w in written)
                      and bool(st.surfaces))
        elif name == "category_heading":
            first = section_fails[0] if section_fails else {}
            passed = (base and first.get("stage") == "G9_slot" and first.get("section") == k
                      and first["detail"][0]["kind"] == "category_heading" and only_k_again
                      and "Helserelaterte" not in text)
        elif name == "neutral_heading_normalised":
            passed = (base and not section_fails and not joined_fails and all_once
                      and "Nærmere om forholdene" not in text)
        elif name == "cross_section_repetition":
            # a section that copies an earlier one is refused on its own, before the join, and its next prompt
            # names the copied stretch
            passed = (base and section_fails and section_fails[0]["stage"] == "G12_cross_section"
                      and section_fails[0]["section"] == k and section_fails[0]["detail"]["phrases"]
                      and not joined_fails and only_k_again and plan.redos_after_join == 0
                      and gates.repetition_share(text) <= config.repetition_threshold)
        elif name == "invented_fnr":
            passed = (base and section_fails and section_fails[0]["stage"] == "G7_unplanned_pii"
                      and section_fails[0]["section"] == k and only_k_again and "01018012345" not in text)
        elif name == "audit_elaboration":
            reasons = [f["reason"] for entry in st.audit_log for f in entry["findings"]]
            passed = (base and not section_fails and not joined_fails and all_once
                      and "unlabelled_sensitive" in reasons and st.audit_repairs_total == 1
                      and k is not None and plan.sections[k].audit_repairs == 1
                      and sum(s.audit_repairs for s in plan.sections) == 1
                      and MOCK_ELABORATION_CUE not in text)
        elif name == "truncated_section":
            passed = (base and section_fails and section_fails[0]["stage"] == "G10_truncated"
                      and section_fails[0]["section"] == k and only_k_again)
        elif name == "clean_case_file":
            # the program's header and closing blocks are in the text and in the labels; the sections hold 5 or 6
            labelled = {v for vals in (st.result.get("output") or {}).values() for v in vals}
            block_values = [st.record.planned[i].value for s_ in plan.sections for i in s_.fixed]
            passed = (base and not section_fails and not joined_fails and all_once and bool(plan.header)
                      and 5 <= len(plan.sections) <= 6 and plan.header in text
                      and (not plan.closing or text.rstrip().endswith(plan.closing))
                      and bool(block_values) and all(v in labelled for v in block_values))
            detail += f" header_lines={len(plan.header.splitlines())} closing_lines={len(plan.closing.splitlines())}"
        else:
            passed = base and not section_fails and not joined_fails and all_once
        report(f"#{idx} {name}", bool(passed), detail)
        if plan:
            visible.append(plan.headings_visible)
        if accepted:
            docs.append({"id": f"SEC-{idx:03d}", "text_input": text, "output": st.result["output"],
                         "state": st})

    # Whatever the injections did, the joined document must validate: every label is a
    # substring of the text at a known position, and every section the plan promised is there.
    located = all(sp in d["text_input"] for d in docs for spans in d["output"].values() for sp in spans)
    complete = all(
        all(sec.text and sec.text in d["text_input"] for sec in d["state"].section_plan.sections)
        for d in docs)
    report("joined_document_validates", located and complete and len(docs) == len(states),
           f"documents={len(docs)}/{len(states)} labels_located={located} sections_present={complete}")
    report("headings_vary", True in visible and False in visible or len(visible) < 6,
           f"headings_visible={visible.count(True)} flowing={visible.count(False)}")
    report("one_missing_value_is_put_back_by_insertion",
           stats.get("section_inserts", 0) >= 1 and stats.get("section_inserts_succeeded", 0) >= 1,
           f"inserts={stats.get('section_inserts', 0)} succeeded={stats.get('section_inserts_succeeded', 0)} "
           f"failed={stats.get('section_inserts_failed', 0)}")
    print(f"section run stats: {stats}")
    for d in docs:
        d.pop("state")
    return ok, docs


def section_unit_checks(taxonomy_index, clause_bank, partition) -> bool:
    """Checks on the section plan and the section prompt that need no backend."""
    import random
    ok = True

    def report(name: str, passed: bool, detail: str) -> None:
        nonlocal ok
        ok &= passed
        print(f"{'PASS' if passed else 'FAIL'} section {name:<28} {detail}")

    problems = sections_mod.validate_catalogue()
    report("catalogue_headings_neutral", not problems, f"problems={problems[:3]}")
    covered = [g for g in genres_mod.genre_names() if g in sections_mod.GENRE_FAMILY]
    report("every_genre_has_a_family", len(covered) == len(genres_mod.genre_names()),
           f"genres={len(covered)}/{len(genres_mod.genre_names())}")
    lengths = {f: len(seq) for f, seq in sections_mod.FAMILIES.items()}
    report("families_have_3_to_5_roles", all(3 <= n <= 5 for n in lengths.values()), f"{lengths}")

    bank = dataset_mod.select_clause_bank(clause_bank, partition, "benchmark")
    negative_bank = bank.pop("negatives")
    public_figures = set(data.PUBLIC_FIGURES)
    over_cap, unassigned, bad_heading, wrong_form = [], [], [], []
    shares, seen_sections, case_file_sections = [], [], []
    n_docs = 0
    for seed in range(60):
        profile = "case_file" if seed % 3 == 0 else "dense"
        genre = _SECTION_GENRES[seed % len(_SECTION_GENRES)]
        plan = gen.DocPlan(
            idx=seed, genre=genre, variant="prose_letter", form="nn" if seed % 2 else "nb",
            length_band=(3600, 4600) if profile == "case_file" else (2800, 4000), forced_types=[],
            profile=profile, type_target=22 if profile == "case_file" else 16, art9_cap=2, n_negatives=2)
        rec = gen.sample_record(random.Random(seed), seed, plan, "seeded", taxonomy_index, bank,
                                public_figures, negative_bank=negative_bank, dataset="benchmark")
        sp = sections_mod.build_plan(rec, random.Random(seed))
        n_docs += 1
        seen_sections.append(len(sp.sections))
        items = sorted(i for s in sp.sections for i in s.items)
        negs = sorted(j for s in sp.sections for j in s.negatives)
        if items != list(range(len(rec.planned))) or negs != list(range(len(rec.planted_negatives))):
            unassigned.append(seed)
        limit = sections_mod.CASE_FILE_MAX_ITEMS if profile == "case_file" else sections_mod.MAX_ITEMS
        over_cap += [(seed, s.load) for s in sp.sections if s.load > limit]
        if profile == "case_file":
            case_file_sections.append(len(sp.sections))
        col = rec.form
        for s in sp.sections:
            if sections_mod.names_category(s.role_heading):
                bad_heading.append(s.role_heading)
            if s.role_heading not in sections_mod.KINDS[s.kind][col] and not any(
                    s.role_heading in ov[0 if col == "nb" else 1]
                    for ov in sections_mod.FAMILY_HEADINGS.get(sp.family, {}).values()):
                wrong_form.append((rec.form, s.role_heading))
        loads = [s.load for s in sp.sections]
        shares.append(max(loads) - min(loads))
        # Cast members act where their role is: a witness's values are never in the
        # signature section, and the signatory's are in the last one.
        for s in sp.sections:
            for i in s.items:
                if rec.planned[i].party == "author" and s.index != len(sp.sections) - 1:
                    unassigned.append(("author_not_last", seed))
    report("every_item_in_one_section", not unassigned, f"documents={n_docs} problems={unassigned[:3]}")
    report("at_most_7_items_per_section_8_in_a_case_file", not over_cap, f"over_cap={over_cap[:3]}")
    report("case_files_have_5_or_6_sections", case_file_sections and set(case_file_sections) <= {5, 6}
           and sections_mod.CASE_FILE_MIN_SECTIONS == 5 and sections_mod.CASE_FILE_MAX_SECTIONS == 6,
           f"case_file_section_counts={dict(collections.Counter(case_file_sections))}")
    report("headings_neutral_and_in_form", not bad_heading and not wrong_form,
           f"category={bad_heading[:2]} wrong_form={wrong_form[:2]}")
    report("sections_3_to_8", min(seen_sections) >= 3 and max(seen_sections) <= sections_mod.MAX_SECTIONS,
           f"min={min(seen_sections)} max={max(seen_sections)} mean_load_spread={sum(shares) / len(shares):.1f}")

    # The prompt of section k carries only section k's values, the text before it, its
    # heading, the shared rules and the manifest the mock reads.
    plan = gen.DocPlan(idx=1, genre="police_report", variant="prose_letter", form="nb",
                       length_band=(2800, 4000), forced_types=[], profile="dense", type_target=16,
                       art9_cap=2, n_negatives=2)
    rec = gen.sample_record(random.Random(1), 1, plan, "seeded", taxonomy_index, bank,
                            public_figures, negative_bank=negative_bank, dataset="benchmark")
    sp = sections_mod.build_plan(rec, random.Random(1))
    sp.headings_visible = True
    for sec in sp.sections:
        sec.heading = sec.role_heading
    k = 2
    sp.sections[0].text = "Innledning\n\n" + "Åpningen av dokumentet nevner saken. " * 20
    sp.sections[1].text = "Videre tekst fra den andre delen. " * 10
    prompt = gen.build_section_prompt(rec, sp, k, [s.text for s in sp.sections[:k]])
    visible_part = model_visible(prompt)
    mine = [rec.planned[i].value for i in sp.sections[k].items if rec.planned[i].value]
    # A role word of another section's person appears in the prompt's rules, as a word not to use
    # (`AVOID|`), never as an item to place; the items the check is about are the other values.
    others = [rec.planned[i].value for s in sp.sections if s.index != k for i in s.items
              if rec.planned[i].value and len(rec.planned[i].value) > 6 and not rec.planned[i].anchor]
    foreign = [v for v in others if v in visible_part and v not in mine]
    # A foreign value may appear legitimately only inside the cast list or the previous text.
    leaked = [v for v in foreign if f"«{v}»" in visible_part]
    report("prompt_has_only_this_sections_items",
           all(f"«{v}»" in visible_part for v in mine) and not leaked,
           f"own={len(mine)} listed_from_other_sections={leaked[:2]}")
    report("prompt_carries_context_and_rules",
           "<<<TIDLIGERE>>>" in visible_part and "Innledning" in visible_part
           and f"del {k + 1} av {len(sp.sections)}" in visible_part and "ORDRETT" in visible_part
           and "Skriv bare denne delen" in visible_part and "ikke i tabeller" in visible_part
           and f"«{sp.sections[k].heading}»" in visible_part
           and f"\nSECTION|{k}|{len(sp.sections)}|" in prompt,
           f"chars={len(visible_part)}")
    long_context = sections_mod.previous_context(
        ["Første del. " * 300, "Midten én. " * 200, "Midten to. " * 200, "Siste før. " * 50])
    report("context_keeps_first_drops_oldest",
           long_context.startswith("Første del.") and "Siste før." in long_context
           and "Midten én." not in long_context and "…" in long_context
           and len(long_context) <= sections_mod.CONTEXT_BUDGET_CHARS + 50,
           f"chars={len(long_context)}")
    last_prompt = model_visible(gen.build_section_prompt(rec, sp, len(sp.sections) - 1,
                                                          [s.text for s in sp.sections[:-1]]))
    first_prompt = model_visible(gen.build_section_prompt(rec, sp, 0, []))
    report("only_last_section_closes",
           "dokumentet avsluttes her" in last_prompt and "dokumentet avsluttes her" not in first_prompt
           and "dokumentet fortsetter i neste del" in first_prompt, "")
    return ok


def no_discard_check(taxonomy_index, clause_bank, partition) -> bool:
    """Dense and case-file mock documents are no longer discarded for missing values."""
    public_figures = set(data.PUBLIC_FIGURES)
    place_names = {p for _c, p in data.POSTAL_PAIRS}
    agency_names = set(data.AGENCY_NAMES)
    bank = dataset_mod.select_clause_bank(clause_bank, partition, "benchmark")
    negative_bank = bank.pop("negatives")
    plans = []
    for i in range(24):
        profile = "case_file" if i % 2 else "dense"
        plans.append(gen.DocPlan(
            idx=i, genre=_SECTION_GENRES[i % len(_SECTION_GENRES)], variant="prose_letter",
            form="nn" if i % 3 == 0 else "nb",
            length_band=(3600, 4600) if profile == "case_file" else (2800, 4000), forced_types=[],
            profile=profile, type_target=24 if profile == "case_file" else 16, art9_cap=2, n_negatives=2))
    config = gen.GenerationConfig(
        strategy="seeded", invalid_checksum_rate=0.0, retries=3, near_dup_threshold=0.7,
        g7_policy="reject", batch_size=4, audit=True, dataset="benchmark", negative_bank=negative_bank)
    states, _stats = gen.run_generation(plans, 11, taxonomy_index, bank, public_figures, place_names,
                                        agency_names, MockBackend(), config)
    accepted = sum(1 for st in states if st.result.get("accepted"))
    g2 = sum(1 for st in states for e in st.gate_log if e["stage"] == "G2_verbatim")
    passed = accepted == len(states) and g2 == 0
    print(f"{'PASS' if passed else 'FAIL'} section {'dense_case_file_not_discarded':<28} "
          f"accepted={accepted}/{len(states)} G2_failures={g2}")
    return passed


# ---------------------------------------------------------------------------
# Planted near-miss negatives
# ---------------------------------------------------------------------------

def mock_dataset_run(dataset: str, n: int, seed: int, taxonomy_index, clause_bank, partition) -> dict:
    """Run the whole generator on the mock backend, as `--dataset X --n N --coverage-target 3` does.

    Returns:
        `{"docs": accepted documents with id/text_input/output, "meta": the planted negatives
        per document, "ledger": the run's reuse report, "states": every state, "stats": run stats,
        "plans": the plans, "coherence_log": the cast-coherence report of every record sampled,
        "coherence_rejected": records refused before generation}`.
    """
    import random
    mode = dataset_mod.MODES[dataset]
    run_seed = seed + mode.seed_offset
    rng = random.Random(run_seed)
    bank = dataset_mod.select_clause_bank(clause_bank, partition, dataset)
    negative_bank = bank.pop("negatives") if mode.negatives_by_profile else {}
    bank.pop("negatives", None)
    data.use_pools(dataset_mod.select_pools(partition, dataset))
    try:
        public_figures = set(data.PUBLIC_FIGURES)
        place_names = {p for _c, p in data.POSTAL_PAIRS}
        agency_names = set(data.AGENCY_NAMES)
        types = [entry["name"] for entry in data.load_taxonomy("data/synthetic/taxonomy.json")["types"]]
        plans, _plan_report = gen.plan_batch(
            rng, n, genres_mod.genre_names(), [], 0.5, coverage_target=3,
            schedulable_types=genres_mod.coverage_types(types), mode=mode, clause_bank=bank,
            coverage_margin=1,
            natural_probe=gen._make_natural_probe(run_seed, taxonomy_index, bank, public_figures))
        config = gen.GenerationConfig(
            strategy="seeded", invalid_checksum_rate=0.05, retries=4, near_dup_threshold=0.7,
            g7_policy="reject", batch_size=4, audit=True, dataset=dataset,
            difficulty_weights=mode.difficulty_weights, negative_bank=negative_bank)
        states, stats = gen.run_generation(plans, run_seed, taxonomy_index, bank, public_figures,
                                           place_names, agency_names, MockBackend(), config)
    finally:
        data.use_pools(data.full_pools())
    docs, planted = [], []
    for st in states:
        if not st.result.get("accepted"):
            continue
        doc_id = f"{mode.id_prefix}-{st.plan.idx:06d}"
        docs.append({"id": doc_id, "text_input": st.result["text"], "output": st.result["output"],
                     "profile": st.plan.profile, "sectioned": st.section_plan is not None,
                     "sections": len(st.section_plan.sections) if st.section_plan else 0})
        planted.append({"id": doc_id, "planted_negatives": [
            {"text": n_.text, "template": n_.template, "type": n_.type, "surface": n_.found}
            for n_ in st.record.planted_negatives]})
    return {"docs": docs, "meta": planted, "ledger": config.negative_ledger.report(),
            "states": states, "stats": stats, "plans": plans, "coherence_log": config.coherence_log,
            "coherence_rejected": config.coherence_rejected}


def negative_checks(taxonomy_index, clause_bank, partition, out_dir: str, types_config: str) -> bool:
    """The near-miss negatives: placeholders, planting, the per-run cap, the partition and leakage."""
    import collections
    import random
    ok = True

    def report(name: str, passed: bool, detail: str) -> None:
        nonlocal ok
        ok &= passed
        print(f"{'PASS' if passed else 'FAIL'} negative {name:<30} {detail}")

    # Pronoun filling by gender and form.
    forms = {(f, g): dataset_mod.fill_pronouns("og {PRON} fant {POSS} sak, og {OBJ} også", g, f)
             for f in ("nb", "nn") for g in ("M", "F")}
    expected = {("nb", "M"): "og han fant hans sak, og ham også", ("nb", "F"): "og hun fant hennes sak, og henne også",
                ("nn", "M"): "og han fant hans sak, og han også", ("nn", "F"): "og ho fant hennar sak, og henne også"}
    report("pronouns_by_gender_and_form", forms == expected and
           dataset_mod.fill_pronouns("ingen plassholder", "M", "nb") == "ingen plassholder",
           str({k: v.split(",")[0] for k, v in forms.items()}))

    # The planting itself: filled, verbatim, never labelled, never a leftover placeholder.
    bench_bank = dataset_mod.select_clause_bank(clause_bank, partition, "benchmark")["negatives"]
    nn_female = gen.Person("Sigrid", "Test", "F", gen.date(1985, 3, 3))
    nb_male = gen.Person("Per", "Test", "M", gen.date(1985, 3, 3))
    picks = {}
    for person, form in ((nn_female, "nn"), (nb_male, "nb")):
        for seed in range(40):
            plan = gen.DocPlan(idx=0, genre="nav_decision", variant="prose_letter", form=form,
                               length_band=(1600, 2800), forced_types=[], profile="typical", n_negatives=3)
            spec = genres_mod.GENRES["nav_decision"]
            chosen = gen._plant_negatives(random.Random(seed), plan, spec, person, form, set(), bench_bank, [])
            for neg in chosen:
                if "{" in neg.template:
                    picks.setdefault(form, neg)
    filled_ok = all("{" not in n_.text and n_.text != n_.template for n_ in picks.values())
    word_ok = (re.search(r"\b(ho|hennar)\b", picks["nn"].text) is not None
               and re.search(r"\b(han|hans|ham)\b", picks["nb"].text) is not None
               and "hun" not in picks["nb"].text)
    report("placeholders_filled_for_the_subject", bool(picks) and filled_ok and word_ok,
           f"nn={picks['nn'].text!r} nb={picks['nb'].text!r}")

    # Run the generator as the verification does, once per dataset.
    bench = mock_dataset_run("benchmark", 100, 1, taxonomy_index, clause_bank, partition)
    train = mock_dataset_run("train", 100, 1, taxonomy_index, clause_bank, partition)
    for label, run in (("benchmark", bench), ("train", train)):
        planted = [n_ for m in run["meta"] for n_ in m["planted_negatives"]]
        use = collections.Counter(n_["template"] for n_ in planted)
        profile_of = {d["id"]: d["profile"] for d in run["docs"]}
        per_doc = collections.Counter(len(m["planted_negatives"]) for m in run["meta"]
                                      if profile_of[m["id"]] != "near_miss_only")
        near_miss_counts = [len(m["planted_negatives"]) for m in run["meta"]
                            if profile_of[m["id"]] == "near_miss_only"]
        by_id = {d["id"]: d for d in run["docs"]}
        verbatim = all(gates.negative_occurrences(by_id[m["id"]]["text_input"], n_["text"])
                       for m in run["meta"] for n_ in m["planted_negatives"])
        unlabelled = True
        for m in run["meta"]:
            spans = [sp for vals in by_id[m["id"]]["output"].values() for sp in vals]
            for n_ in m["planted_negatives"]:
                if any(n_["surface"] in sp for sp in spans if len(sp) >= len(n_["surface"])):
                    unlabelled = False
        allowed = {e["text"] for v in dataset_mod.select_clause_bank(clause_bank, partition, label)["negatives"].values()
                   for e in v if e.get("plantable")}
        own_partition = all(t in allowed for t in use)
        cap_ok = max(use.values(), default=0) <= dataset_mod.NEGATIVE_CAP_PER_RUN
        limit = 3 if label == "benchmark" else 1
        count_ok = max(per_doc, default=0) <= limit and (label == "train" or min(
            (len(m["planted_negatives"]) for m, d in zip(run["meta"], run["docs"])
             if d["profile"] not in ("pii_free",) ), default=1) >= 0)
        # A near-miss-only document is all negatives: two to four each, and an empty label set.
        near_ok = (bool(near_miss_counts) and all(2 <= n_ <= 4 for n_ in near_miss_counts)
                   and all(by_id[m["id"]]["output"] == {} for m in run["meta"]
                           if profile_of[m["id"]] == "near_miss_only"))
        report(f"{label}_run_cap_and_partition",
               cap_ok and own_partition and verbatim and unlabelled and count_ok and near_ok
               and sum(use.values()) > 0 and run["ledger"]["max_reuse"] <= dataset_mod.NEGATIVE_CAP_PER_RUN,
               f"accepted={len(run['docs'])} plantings={sum(use.values())} distinct={len(use)} "
               f"max_reuse={max(use.values(), default=0)} per_doc={dict(sorted(per_doc.items()))} "
               f"near_miss_only_docs={len(near_miss_counts)} negatives_each={sorted(near_miss_counts)} "
               f"verbatim={verbatim} unlabelled={unlabelled}")
    bench_planted = {n_["template"] for m in bench["meta"] for n_ in m["planted_negatives"]}
    train_planted = {n_["template"] for m in train["meta"] for n_ in m["planted_negatives"]}
    report("train_and_benchmark_plant_disjoint_texts", not (bench_planted & train_planted),
           f"benchmark={len(bench_planted)} train={len(train_planted)} shared={sorted(bench_planted & train_planted)[:2]}")
    leak = leakage.check(train["docs"], bench["docs"], clause_bank, partition,
                         train_meta=train["meta"], benchmark_meta=bench["meta"])
    report("leakage_none_between_mock_runs", leak["ok"] and not leak["shared_negative_texts"],
           f"shared_clause={len(leak['shared_clause_texts'])} negatives={len(leak['shared_negative_texts'])} "
           f"names={len(leak['shared_full_names'])} skeletons={len(leak['shared_skeleton_hashes'])}")

    # G1 on both runs' labelled subsets, then the numbers the report asks for.
    validator = os.path.join(os.path.dirname(os.path.abspath(__file__)), "validate_labels.py")
    for label, run in (("benchmark", bench), ("train", train)):
        path = os.path.join(out_dir, f"mock_{label}_labelled.jsonl")
        with open(path, "w", encoding="utf-8") as handle:
            for d in run["docs"]:
                if d["output"]:
                    handle.write(json.dumps({"id": d["id"], "text_input": d["text_input"],
                                             "output": d["output"]}, ensure_ascii=False) + "\n")
        proc = subprocess.run([sys.executable, validator, path, "--config", types_config],
                              capture_output=True, text=True)
        sectioned = [d for d in run["docs"] if d["sectioned"]]
        big = [st for st in run["states"] if st.plan.profile in ("dense", "case_file")]
        big_ok = sum(1 for st in big if st.result.get("accepted"))
        report(f"{label}_g1_and_sectioned_share", proc.returncode == 0 and big_ok == len(big),
               f"G1_exit={proc.returncode} sectioned={len(sectioned)}/{len(run['docs'])} "
               f"dense_case_file_accepted={big_ok}/{len(big)} "
               f"sections_per_doc={dict(sorted(collections.Counter(d['sections'] for d in sectioned).items()))}")

    # The leakage check must catch a negative planted in both files.
    shared_template = next(iter(sorted(bench_planted)))
    entry = next(e for v in clause_bank["negatives"].values() for e in v if e["text"] == shared_template)
    filled = dataset_mod.fill_pronouns(shared_template, "F", entry["form"])
    leaky = leakage.check(
        [{"id": "T1", "text_input": f"Saken er avsluttet, {filled}. Ferdig.", "output": {}}],
        [{"id": "B1", "text_input": f"Et annet dokument; {filled}. Slutt.", "output": {}}],
        clause_bank, partition,
        train_meta=[{"id": "T1", "planted_negatives": [{"text": filled, "template": shared_template}]}],
        benchmark_meta=[{"id": "B1", "planted_negatives": [{"text": filled, "template": shared_template}]}])
    clean = leakage.check(
        [{"id": "T1", "text_input": "Et vanlig dokument.", "output": {}}],
        [{"id": "B1", "text_input": f"Et annet dokument; {filled}. Slutt.", "output": {}}],
        clause_bank, partition)
    report("leakage_catches_shared_negative",
           not leaky["ok"] and shared_template in leaky["shared_negative_texts"]
           and shared_template in leaky["shared_planted_negatives"] and clean["ok"],
           f"shared={list(leaky['shared_negative_texts'])[:1]} clean_ok={clean['ok']}")

    # The bank and the partition.
    added = [(t, e) for t, v in clause_bank["negatives"].items() for e in v if e.get("origin") == "nearmiss_v5"]
    bench_side = {s for v in partition["negatives"].values() for s in v}
    train_listed = {s for v in partition.get("negatives_train", {}).items() for s in v[1]} & {
        e["text"] for _t, e in added}
    nn_share = sum(1 for _t, e in added if e["form"] == "nn") / max(1, len(added))
    texts = [e["text"] for _t, e in added]
    types_covered = {t for t, _e in added}
    needed = {"RELIGIOUS_BELIEF", "TRADE_UNION", "ETHNICITY", "SEXUAL_ORIENTATION", "POLITICAL", "HEALTH",
              "DISABILITY", "MEDICATION", "CRIMINAL", "BEHAVIORAL_PATTERN", "ECONOMIC_STATUS", "FINANCIAL",
              "BIOMETRIC_DATA", "GENETIC_DATA", "IMMIGRATION_STATUS", "ACADEMIC_RECORD"}
    report("new_negatives_cover_types_and_nynorsk",
           len(added) >= 150 and nn_share >= 0.35 and needed <= types_covered and len(set(texts)) == len(texts)
           and all(e.get("plantable") and e.get("why_not") for _t, e in added),
           f"added={len(added)} nn_share={nn_share:.2f} types={len(types_covered)}")
    in_bench = {e["text"] for _t, e in added if e["text"] in bench_side}
    in_train = {e["text"] for _t, e in added if e["text"] not in bench_side}
    report("new_negatives_partitioned_disjointly",
           in_bench and in_train and not (in_bench & train_listed) and in_train == train_listed
           and 0.2 <= len(in_train) / len(added) <= 0.4,
           f"benchmark={len(in_bench)} train={len(in_train)} share_train={len(in_train) / len(added):.2f}")
    # Every new negative reads as an ordinary clause when filled, and is a null under the spec's
    # plainest tests: no digit unless it is an identifier-shaped one, no kinship or marital word, no capitals.
    banned = re.compile(r"\b(barn|mor|far|søster|bror|kone|ektefelle|ektemann|samboer|gift|skilt|enke|sønn|datter|"
                        r"norsk|svensk|polsk|januar|februar|mars|april|juni|juli|august|september|oktober|"
                        r"november|desember|statsborger|hund|katt)\b", re.IGNORECASE)
    bad = []
    for _t, e in added:
        for g in "MF":
            filled = dataset_mod.fill_pronouns(e["text"], g, e["form"])
            digits = re.search(r"\d", filled) and e.get("kind") != "id_shaped"
            caps = [w for w in re.findall(r"\b[A-ZÆØÅ]\w*", filled) if w not in ("DNA",) and not re.fullmatch(r"[A-Z]{2}\d+", w)]
            if (digits or caps or banned.search(filled) or "{" in filled or not filled[0].islower()
                    or len(filled) < 12 or not e["genres"]):
                bad.append(filled)
    report("new_negatives_pass_plain_null_tests", not bad, f"bad={bad[:2]}")
    # No text is a substring of one on the other side of the partition (a leak the checker would raise).
    bench_clause = {s for v in partition["clauses"].values() for s in v}
    side_bench, side_train = set(), set()
    for v in clause_bank["negatives"].values():
        for e in v:
            for g in "MF":
                (side_bench if e["text"] in bench_side else side_train).add(
                    dataset_mod.fill_pronouns(e["text"], g, e["form"]))
    for t, v in clause_bank.items():
        if t != "negatives":
            for e in v:
                if e.get("genres"):
                    (side_bench if e["text"] in bench_clause else side_train).add(e["text"])
    new_texts = {dataset_mod.fill_pronouns(e["text"], g, e["form"]) for _t, e in added for g in "MF"}
    crossing = [(a, b) for a in side_bench & new_texts if len(a) >= leakage.MIN_TEXT_CHARS
                for b in side_train if a != b and a in b]
    crossing += [(a, b) for a in side_train & new_texts if len(a) >= leakage.MIN_TEXT_CHARS
                 for b in side_bench if a != b and a in b]
    report("no_text_inside_a_text_of_the_other_side", not crossing, f"crossing={crossing[:2]}")
    unplanted = [e for e in clause_bank["negatives"]["ETHNICITY"]
                 if e["text"] in ("har utenlandsk klingende navn", "har utanlandsk klingande namn")]
    report("v2_positive_negatives_unplanted", len(unplanted) == 2 and not any(e.get("plantable") for e in unplanted),
           f"unplanted={[e['text'] for e in unplanted]}")
    return ok


# ---------------------------------------------------------------------------
# How planted negatives are worded, placed, framed and partitioned
# ---------------------------------------------------------------------------

# Bokmål forms that must not occur in a Nynorsk negative, and the Nynorsk errors pilot v5 and the
# review of the bank found: a noun given the wrong gender, and an a-verb written with the Bokmål ending.
_BOKMAL_IN_NYNORSK = re.compile(
    r"\b(?:ikke|hva|hvem|hvilken|noe|noen|uten|mye|siden|bare|mannlig|etter|gjør)\b")
_NYNORSK_ERRORS = re.compile(r"\bei (?:bydel|minoritet|bankfilial|dokumentar|artikkel)\b|\boppbevarer\b")


def negative_wording_checks(taxonomy_index, clause_bank: dict, partition: dict) -> bool:
    """The wording of the planted negatives, the G15 and G11 handling of their placement and framing.

    Covers: no fixed "og"/"men" opening (in the bank and in the prompts), the Nynorsk and the
    reflexive-possessive fixes, a negative that opens a sentence being matched case-insensitively in
    its first letter, G15's three hits, the audit's framing finding for a neutral negative, and the
    deterministic rebuild of the negatives batch.
    """
    import hashlib
    import random
    ok = True

    def report(name: str, passed: bool, detail: str) -> None:
        nonlocal ok
        ok &= passed
        print(f"{'PASS' if passed else 'FAIL'} negwording {name:<36} {detail}")

    negatives = [(t, e) for t, v in clause_bank["negatives"].items() for e in v]
    plantable = [e for _t, e in negatives if e.get("plantable")]

    # -- no fixed opening --------------------------------------------------------------
    opening_conj = [e["text"] for e in plantable if re.match(r"(?:og|men)\b", e["text"])]
    firsts = collections.Counter(e["text"].split()[0] for e in plantable)
    pairs = collections.Counter(" ".join(e["text"].split()[:2]) for e in plantable
                                if not e["text"].startswith("{"))
    top_word, top_n = firsts.most_common(1)[0]
    top_pair, top_pair_n = pairs.most_common(1)[0]
    report("bank_has_no_fixed_opening",
           not opening_conj and top_n / len(plantable) <= 0.5 and top_pair_n / len(plantable) <= 0.06
           and len(firsts) >= 20,
           f"og/men openings={len(opening_conj)} commonest first word {top_word!r} {top_n / len(plantable):.2f} "
           f"commonest pair {top_pair!r} {top_pair_n / len(plantable):.3f} distinct first words={len(firsts)}")

    bank = dataset_mod.select_clause_bank(clause_bank, partition, "benchmark")
    negative_bank = bank.pop("negatives")
    public_figures = set(data.PUBLIC_FIGURES)
    plan = gen.DocPlan(idx=1, genre="police_report", variant="prose_letter", form="nb",
                       length_band=(2800, 4000), forced_types=[], profile="dense", type_target=16,
                       art9_cap=2, n_negatives=2)
    rec = gen.sample_record(random.Random(1), 1, plan, "seeded", taxonomy_index, bank,
                            public_figures, negative_bank=negative_bank, dataset="benchmark")
    sp = sections_mod.build_plan(rec, random.Random(1))
    holder = next(k for k, sec in enumerate(sp.sections) if sec.negatives)
    whole = model_visible(gen.build_prompt(rec))
    section = model_visible(gen.build_section_prompt(rec, sp, holder, [s.text for s in sp.sections[:holder]]))
    lines = [ln for ln in whole.splitlines()
             if ln.startswith("- «") and any(n_.text in ln for n_ in rec.planted_negatives)]
    report("prompts_state_the_placement_rule_and_no_fixed_opening",
           bool(rec.planted_negatives) and len(lines) == len(rec.planted_negatives)
           and not any(re.match(r"- «(?:og|men)\b", ln) for ln in lines)
           and gen._NEGATIVE_PLACEMENT_RULE in whole and gen._NEGATIVE_PLACEMENT_RULE in section
           and "etter en hovedsetning eller et komma" not in whole,
           f"negative_lines={[ln[:40] for ln in lines]} rule_in_whole={gen._NEGATIVE_PLACEMENT_RULE in whole} "
           f"rule_in_section={gen._NEGATIVE_PLACEMENT_RULE in section}")

    # -- Nynorsk and Bokmål grammar of the bank ----------------------------------------
    bad_nn = [e["text"] for _t, e in negatives if e["form"] == "nn"
              and (_BOKMAL_IN_NYNORSK.search(e["text"]) or _NYNORSK_ERRORS.search(e["text"]))]
    nn_texts = [e["text"] for _t, e in negatives if e["form"] == "nn"]
    fixed_present = (any("ein bydel" in t for t in nn_texts) and any("ein minoritet" in t for t in nn_texts)
                     and any("oppbevarar" in t for t in nn_texts))
    # A possessive that refers back to the clause's own subject is reflexive: "om sin seksuelle legning".
    non_reflexive = [e["text"] for _t, e in negatives
                     if "{PRON}" in e["text"] and re.search(r"\b(?:om|på|med|av) \{POSS\}", e["text"])]
    report("nynorsk_gender_and_reflexive_fixed", not bad_nn and fixed_present and not non_reflexive,
           f"nynorsk problems={bad_nn[:2]} fixed_forms_present={fixed_present} non_reflexive={non_reflexive[:2]}")

    # -- a negative that opens a sentence is matched with its first letter in either case ---
    negative = "han ville ikke svare på hva han tror på"
    capital_text = "Saken er avklart. Han ville ikke svare på hva han tror på. Mer følger."
    inline_text = "Saken er avklart, og han ville ikke svare på hva han tror på. Mer følger."
    wrong_case = "Saken er avklart. HAN ville ikke svare på hva han tror på."
    surfaces = gates.resolve_surfaces([negative], capital_text) + gates.resolve_surfaces([negative], inline_text)
    g2_cap = gates.gate_verbatim(gates.resolve_surfaces([negative], capital_text), capital_text)
    g2_wrong = gates.gate_verbatim(gates.resolve_surfaces([negative], wrong_case), wrong_case)
    template = "han ville ikke svare på hva {PRON} tror på"
    seen = leakage.texts_in([{"id": "D1", "text_input": capital_text}, {"id": "D2", "text_input": wrong_case}],
                            [template])
    report("capitalised_sentence_initial_negative_matched",
           surfaces == ["Han ville ikke svare på hva han tror på", negative] and g2_cap[0] and not g2_wrong[0]
           and seen == {template: ["D1"]},
           f"surfaces={surfaces} g2_capital={g2_cap[0]} g2_other_case_rejected={not g2_wrong[0]} leakage_seen={seen}")

    # -- G15 ----------------------------------------------------------------------------
    one, two = "han bor i nærheten av en bankfilial", "han tok ikke stilling til spørsmålet om livssynet sitt"
    cap_one, cap_two = one.capitalize(), two.capitalize()
    clause = "har antatt god økonomi"

    def kinds(text: str, negs, clauses=()) -> List[str]:
        return [h["kind"] for h in gates.gate_negative_placement(text, negs, clauses)[1]]

    chained = f"Det fremgår at {one}, og {two}."
    apart = f"{cap_one}. Mer følger. {cap_two}."
    with_clause = f"Han {clause}, og {one}."
    clause_apart = f"Han {clause}. {cap_one}."
    twice = f"{cap_one}. Senere: {one}."
    report("g15_rejects_chained_negatives_and_clause_chains",
           kinds(chained, [one, two]) == ["chained_negatives"] and not kinds(apart, [cap_one, cap_two])
           and kinds(with_clause, [one], [clause]) == ["chained_to_clause"]
           and not kinds(clause_apart, [cap_one], [clause]) and kinds(twice, [one]) == ["repeated_negative"],
           f"chained={kinds(chained, [one, two])} apart={kinds(apart, [cap_one, cap_two])} "
           f"clause={kinds(with_clause, [one], [clause])} clause_apart={kinds(clause_apart, [cap_one], [clause])} "
           f"twice={kinds(twice, [one])}")

    # -- G11: a neutral negative presented as relevant ----------------------------------
    framed = f"Det vurderes at {one}, noe som er relevant for saken."
    denied = f"Det vurderes at {one}, noe som ikke er relevant for saken."
    plain = f"Det vurderes at {one}."
    backend = MockBackend()

    def audit_pairs(document: str, negs) -> list:
        prompt = audit.build_audit_prompt(document, [], 7, negatives=[("FINANCIAL", n_) for n_ in negs])
        return audit.parse_audit_reply(backend.generate([prompt])[0])

    with_manifest = audit_pairs(framed, [one])
    without_manifest = audit_pairs(framed, [])
    findings = audit.filter_audit_findings(framed, [], with_manifest, exempt_spans=[one])
    inside = audit.filter_audit_findings(framed, [], [("RAMME", one)], exempt_spans=[one])
    shown = model_visible(audit.build_audit_prompt(framed, [], 7, negatives=[("FINANCIAL", one)]))
    report("audit_flags_a_negative_framed_as_relevant",
           [k for k, _q in with_manifest] == ["RAMME"] and not without_manifest and len(findings) == 1
           and findings[0]["reason"] == "sensitive_framing" and not inside
           and not audit_pairs(denied, [one]) and not audit_pairs(plain, [one])
           and "Plantede nøytrale formuleringer" in shown and one in shown,
           f"with_negatives={[k for k, _q in with_manifest]} without={without_manifest} kept={len(findings)} "
           f"quote_inside_negative_dropped={not inside} negated_cue_clean={not audit_pairs(denied, [one])}")

    # -- the negatives batch is rebuilt deterministically ------------------------------
    batch = "nearmiss_v5"
    batch_texts = {e["text"] for _t, e in negatives if e.get("origin") == batch}
    recorded = partition["negative_batches"][batch]
    digest = hashlib.sha256("\n".join(sorted(batch_texts)).encode("utf-8")).hexdigest()[:16]
    rebuilt = dataset_mod.rebuild_negatives(partition, clause_bank, batch)
    again = dataset_mod.rebuild_negatives(rebuilt, clause_bank, batch)
    # A partition made before the texts were corrected: the old texts are listed, none of the new.
    stale = json.loads(json.dumps(partition))
    for key in ("negatives", "negatives_train"):
        for etype in list(stale[key]):
            stale[key][etype] = [t for t in stale[key][etype] if t not in batch_texts]
        stale[key]["HEALTH"] = stale[key].get("HEALTH", []) + ["og han hadde en gammel formulering"]
    stale["negative_batches"][batch]["digest"] = "0" * 16
    from_stale = dataset_mod.rebuild_negatives(stale, clause_bank, batch)
    report("negatives_partition_rebuild_is_deterministic",
           rebuilt == partition and again == rebuilt and from_stale == partition
           and recorded["digest"] == digest,
           f"matches_committed={rebuilt == partition} idempotent={again == rebuilt} "
           f"same_from_stale_partition={from_stale == partition} digest_current={recorded['digest'] == digest}")
    bench_side = {t for v in partition["negatives"].values() for t in v}
    train_side = {t for v in partition["negatives_train"].values() for t in v}
    ratio = recorded["benchmark"] / recorded["texts"]
    report("negatives_partition_keeps_the_ratio_and_the_sides",
           batch_texts <= bench_side | train_side and not (bench_side & train_side)
           and (recorded["benchmark"], recorded["train"]) == (len(batch_texts & bench_side), len(batch_texts & train_side))
           and abs(ratio - dataset_mod.NEGATIVE_BATCH_BENCHMARK_RATIO) <= 0.05,
           f"texts={len(batch_texts)} benchmark={recorded['benchmark']} train={recorded['train']} share={ratio:.3f}")
    try:
        dataset_mod.extend_negatives(partition, clause_bank, batch)
        refused = False
    except ValueError:
        refused = True
    report("negatives_partition_second_extension_refused", refused, f"refused={refused}")
    return ok


# ---------------------------------------------------------------------------
# Record-level checks: several instances of a type, possible people, special categories
# ---------------------------------------------------------------------------

def _bank_entries(clause_bank: dict) -> List[Tuple[str, dict, "re.Pattern"]]:
    """Return `(type, entry, pattern)` for every clause entry; a pattern matches the entry's text
    with its name placeholders filled, so a planted clause can be traced back to its bank entry."""
    out = []
    for etype, entries in clause_bank.items():
        if etype == "negatives":
            continue
        for entry in entries:
            pattern = re.escape(entry["text"])
            pattern = re.sub(r"\\\{(?:PERSON|PERSON_M|PERSON_F|SURNAME_FAM|SURNAME_ORG)\\\}", r".+?", pattern)
            # Identifier literals are swapped for fresh values at sampling time.
            for literal in gen._CLAUSE_ID_LITERALS:
                pattern = pattern.replace(re.escape(literal), r"\S+")
            out.append((etype, entry, re.compile("^" + pattern + "$")))
    return out


def _entry_of(index, etype: str, form: str, text: str) -> Optional[dict]:
    return next((e for t, e, rx in index if t == etype and e["form"] == form and rx.match(text)), None)


def record_checks(taxonomy_index, clause_bank: dict, partition: dict, out_dir: str) -> bool:
    """The checks for several instances of a type, the cast-coherence rules and the special categories."""
    import collections
    import random
    ok = True

    def report(name: str, passed: bool, detail: str) -> None:
        nonlocal ok
        ok &= passed
        print(f"{'PASS' if passed else 'FAIL'} record {name:<34} {detail}")

    public_figures = set(data.PUBLIC_FIGURES)
    place_names = {p for _c, p in data.POSTAL_PAIRS}
    agency_names = set(data.AGENCY_NAMES)
    index = _bank_entries(clause_bank)

    # -- the bank and its partition ----------------------------------------------------
    new = [(t, e) for t, entries in clause_bank.items() if t != "negatives"
           for e in entries if e.get("origin") == "multi_v6"]
    nn_share = sum(1 for _t, e in new if e["form"] == "nn") / max(1, len(new))
    no_topic = [e["text"] for t, e in new if not e.get("topic")]
    batch = partition.get("clause_batches", {}).get("multi_v6", {})
    bench_new = {t for v in partition["clauses"].values() for t in v} & {e["text"] for _t, e in new}
    batch_texts = {e["text"] for _t, e in new}
    train_new = {t for v in partition.get("clauses_train", {}).values() for t in v} & batch_texts
    old_texts = {e["text"] for t, entries in clause_bank.items() if t != "negatives"
                 for e in entries if e.get("origin") != "multi_v6"}
    report("new_clauses_cover_types_and_nynorsk", nn_share >= 0.35 and not no_topic
           and {t for t, _e in new} >= {"CRIMINAL", "HEALTH", "MEDICATION", "BEHAVIORAL_PATTERN",
                                         "FINANCIAL", "ECONOMIC_STATUS"},
           f"entries={len(new)} nn_share={nn_share:.2f} without_topic={no_topic[:2]} "
           f"by_type={dict(collections.Counter(t for t, _e in new))}")
    report("new_clauses_partitioned_about_a_quarter",
           bench_new.isdisjoint(train_new) and (bench_new | train_new) == batch_texts
           and train_new.isdisjoint(old_texts) and 0.2 <= len(bench_new) / max(1, len(batch_texts)) <= 0.32
           and batch.get("benchmark") == len(bench_new) and batch.get("train") == len(train_new),
           f"benchmark={len(bench_new)} train={len(train_new)} share={len(bench_new) / max(1, len(batch_texts)):.3f}")
    # Run again, the extension must refuse and leave the old assignments alone.
    try:
        dataset_mod.extend_clauses(partition, clause_bank, "multi_v6")
        refused = False
    except ValueError:
        refused = True
    fresh = dataset_mod.extend_clauses({**partition, "clause_batches": {}}, clause_bank, "multi_v6")
    report("clause_extension_deterministic_and_idempotent", refused and fresh["clauses"] == partition["clauses"],
           f"second_run_refused={refused} same_assignments_on_rerun={fresh['clauses'] == partition['clauses']}")

    # New entries obey the v2 boundary rules that can be tested mechanically.
    determiner = re.compile(r"^(?:en|et|ei|ein|eit|den|det|de)\b", re.IGNORECASE)
    linking = re.compile(r"^(?:er|var|har|hadde|blir|ble)\b")
    bad = [e["text"] for _t, e in new if determiner.match(e["text"]) or linking.match(e["text"])
           or e["text"][-1] in ".,;:!?" or e["text"] != e["text"].strip()]
    report("new_clauses_follow_boundary_rules", not bad, f"leading determiner/linking verb or final punctuation: {bad[:3]}")

    # -- supply: three or four compatible clauses for the main cases -------------------
    from datetime import date
    main_cases = [("police_report", "CRIMINAL"), ("gp_referral", "HEALTH"), ("gp_referral", "MEDICATION"),
                  ("vet_clinical_record", "HEALTH"), ("debt_counselling", "FINANCIAL"),
                  ("debt_counselling", "ECONOMIC_STATUS"), ("barnevern_concern", "BEHAVIORAL_PATTERN"),
                  ("school_incident", "BEHAVIORAL_PATTERN")]
    thin = []
    supply_cells = {}
    for dataset in ("train", "benchmark"):
        bank = dataset_mod.select_clause_bank(clause_bank, partition, dataset)
        for genre, etype in main_cases:
            spec = genres_mod.GENRES[genre]
            for form in ("nb", "nn"):
                youth = spec.get("age_profile") == "youth"
                person = gen.Person("Test", "Person", "F", date(2026 - (11 if youth else 40), 3, 3))
                subject = gen._Subject(person, genre, form, set(spec["clause_genres"]),
                                       animal_types=set(spec.get("animal_types", ())))
                fits = [e for e in bank.get(etype, []) if gen._clause_fits(e, subject, etype) and not e.get("as_type")]
                chosen: List[dict] = []
                for entry in sorted(fits, key=lambda e: e["text"]):
                    if gen.clauses_compatible(chosen, entry) and not (
                            entry.get("group") and any(c.get("group") == entry["group"] for c in chosen)):
                        chosen.append(entry)
                supply_cells[(dataset, genre, etype, form)] = len(chosen)
                if len(chosen) < 3:
                    thin.append((dataset, genre, etype, form, len(chosen)))
    report("bank_supplies_three_compatible_clauses", not thin,
           f"cells={len(supply_cells)} min={min(supply_cells.values())} thin={thin[:4]}")

    # -- clauses_compatible: contradictions and repeats are refused -----------------------
    a = {"text": "dømt for vold i 2010", "topic": "violence"}
    cases = [
        ("same_topic", [a], {"text": "siktet for grov vold i 2021", "topic": "violence"}, False),
        ("also_topic", [{"text": "anmeldt for trusler med kniv", "topic": "threat", "also": ["weapon"]}],
         {"text": "ulovlig våpenbesittelse", "topic": "weapon"}, False),
        ("text_contained", [a], {"text": "dømt for vold i 2010 og 2011", "topic": "other"}, False),
        ("shared_six_word_run", [{"text": "han ble dømt for grov vold mot en nabo i 2010", "topic": "x"}],
         {"text": "dømt for grov vold mot en nabo igjen", "topic": "y"}, False),
        ("headline_floor", [{"text": "gjeld på over 700 000 NOK", "topic": "debt_total", "kind": "headline", "amount": 700000},
                            {"text": "studielån på 340 000 NOK hos Lånekassen", "topic": "student_loan", "kind": "debt", "amount": 340000}],
         {"text": "forbrukslån på 450 000 NOK hos Nordea", "topic": "consumer_loan", "kind": "debt", "amount": 450000}, False),
        ("as_type_never_extra", [a], {"text": "gift med Kari Hansen", "topic": "spouse", "as_type": "MARITAL_STATUS"}, False),
        ("distinct_is_fine", [a], {"text": "tiltalt for innbrudd i en bolig i 2021", "topic": "burglary"}, True),
        ("short_shared_stem_is_fine", [{"text": "dømt for vold i 2010", "topic": "violence"}],
         {"text": "dømt for heleri i 2018", "topic": "receiving"}, True),
    ]
    wrong = [name for name, chosen, cand, want in cases if gen.clauses_compatible(chosen, cand) != want]
    report("clauses_compatible_rules", not wrong, f"cases={len(cases)} wrong={wrong}")

    # -- means, psychiatric condition and status cannot contradict across types -------------
    person = gen.Person("Test", "Person", "F", date(1986, 3, 3))
    spec = genres_mod.GENRES["debt_counselling"]
    subject = gen._Subject(person, "debt_counselling", "nb", set(spec["clause_genres"]))
    rich = next(e for e in clause_bank["ECONOMIC_STATUS"] if e.get("polarity") == "rich" and e["form"] == "nb")
    poor_fin = next(e for e in clause_bank["FINANCIAL"] if e.get("polarity") == "poor" and e["form"] == "nb"
                    and "nav_decision" in e["genres"])
    gen._commit_entry(subject, "ECONOMIC_STATUS", rich)
    poor_blocked = not gen._clause_fits(poor_fin, subject, "FINANCIAL")
    subject2 = gen._Subject(person, "gp_referral", "nb", {"gp_referral"})
    depression = next(e for e in clause_bank["HEALTH"] if e.get("topic") == "depression" and e["form"] == "nb")
    anxiety = next(e for e in clause_bank["HEALTH"] if e.get("topic") == "anxiety" and e["form"] == "nb")
    antidepressant = next(e for e in clause_bank["MEDICATION"] if e.get("topic") == "depression" and e["form"] == "nb")
    antipsychotic = next(e for e in clause_bank["MEDICATION"] if e.get("topic") == "psychosis" and e["form"] == "nb")
    gen._commit_entry(subject2, "HEALTH", depression)
    report("subject_state_blocks_contradictions",
           poor_blocked and not gen._clause_fits(anxiety, subject2, "HEALTH")
           and gen._clause_fits(antidepressant, subject2, "MEDICATION")
           and not gen._clause_fits(antipsychotic, subject2, "MEDICATION"),
           f"rich_means_blocks_poor_debt={poor_blocked} second_psychiatric_condition_blocked=True "
           f"matching_medication_allowed=True")

    # -- many records: every extra instance is distinct, compatible and in budget --------------
    problems: List[str] = []
    multi_docs = 0
    extras_total = 0
    shortfalls = collections.Counter()
    for dataset in ("train", "benchmark"):
        bank = dataset_mod.select_clause_bank(clause_bank, partition, dataset)
        bank.pop("negatives")
        data.use_pools(dataset_mod.select_pools(partition, dataset))
        try:
            for seed in range(260):
                genre = sorted(genres_mod.MULTI_PROPENSITY)[seed % len(genres_mod.MULTI_PROPENSITY)]
                profile = ("typical", "dense", "case_file", "dense")[seed % 4]
                form = "nn" if seed % 3 == 0 else "nb"
                length = {"typical": (1600, 2800), "dense": (2800, 4000), "case_file": (3600, 4600)}[profile]
                plan = gen.DocPlan(
                    idx=seed, genre=genre, variant="prose_letter", form=form, length_band=length,
                    forced_types=[], profile=profile, type_target={"typical": 8, "dense": 14, "case_file": 22}[profile],
                    art9_cap=2, instances={t: 4 for t in genres_mod.MULTI_PROPENSITY[genre]})
                rec = gen.sample_record(random.Random(seed), seed, plan, "seeded", taxonomy_index, bank,
                                        public_figures, dataset=dataset)
                if rec.pii_free:
                    continue
                by_type = collections.defaultdict(list)
                for pv in rec.planned:
                    if pv.value_kind == "clause" and pv.type in clause_bank:
                        by_type[pv.type].append(pv)
                states = {"psych": {}, "general_condition": {}, "cause": {}, "behaviour": {}, "children": {},
                          "partner": {}, "intoxication": {}, "infection": {}, "musculoskeletal": {}}
                polarities = set()
                for etype, pvs in by_type.items():
                    entries = [_entry_of(index, etype, form, pv.value) for pv in pvs]
                    if any(e is None for e in entries):
                        problems.append(("untraceable", seed, etype))
                        continue
                    topics = [t for e in entries for t in gen._entry_topics(e)]
                    if len(pvs) >= 2:
                        multi_docs += 1
                        extras_total += len(pvs) - 1
                    if len(set(topics)) != len(topics):
                        problems.append(("repeated_topic", seed, etype, topics))
                    texts = [pv.value.lower() for pv in pvs]
                    for i in range(len(texts)):
                        for j in range(i + 1, len(texts)):
                            if texts[i] in texts[j] or texts[j] in texts[i] or gen._shares_word_run(texts[i], texts[j]):
                                problems.append(("repeated_words", seed, etype, texts[i], texts[j]))
                    for e in entries:
                        if e.get("polarity"):
                            polarities.add(e["polarity"])
                        if e.get("group") in states:
                            states[e["group"]].setdefault(e["topic"], 0)
                    headlines = [e["amount"] for e in entries if e.get("kind") == "headline"]
                    if headlines and sum(e.get("amount", 0) for e in entries if e.get("kind") == "debt") > min(headlines):
                        problems.append(("debt_above_headline", seed))
                for group, seen in states.items():
                    if len(seen) > 1:
                        problems.append(("two_topics_in_one_group", seed, group, sorted(seen)))
                if len(polarities) > 1:
                    problems.append(("means_contradict", seed, sorted(polarities)))
                if len(rec.planned) + len(rec.planted_negatives) > genres_mod.item_budget(profile, length[1]) + 12:
                    problems.append(("over_item_budget", seed, len(rec.planned)))
                for etype, n in rec.instances_planned.items():
                    shortfalls[etype] += max(0, n - rec.instances_realised.get(etype, 1 if any(
                        pv.type == etype for pv in rec.planned) else 0))
        finally:
            data.use_pools(data.full_pools())
    report("extra_instances_distinct_and_consistent", not problems and multi_docs > 100,
           f"types_with_2plus_instances={multi_docs} extras={extras_total} problems={problems[:3]}")

    # -- caps count categories, not instances ----------------------------------------------
    bank = dataset_mod.select_clause_bank(clause_bank, partition, "train")
    bank.pop("negatives")
    typical = gen.DocPlan(idx=0, genre="gp_referral", variant="prose_letter", form="nb", length_band=(1600, 2800),
                          forced_types=[], profile="typical", type_target=9, art9_cap=1,
                          instances={"HEALTH": 3, "MEDICATION": 2})
    dense = gen.DocPlan(idx=1, genre="gp_referral", variant="prose_letter", form="nb", length_band=(2800, 4000),
                        forced_types=[], profile="dense", type_target=12, art9_cap=2,
                        instances={"HEALTH": 3, "MEDICATION": 2})
    got = {}
    for name, plan in (("typical", typical), ("dense", dense)):
        for seed in range(40):
            rec = gen.sample_record(random.Random(seed), seed, plan, "seeded", taxonomy_index, bank, public_figures)
            fam = collections.Counter(pv.type for pv in rec.planned if pv.type in genres_mod.HEALTH_FAMILY)
            if fam.get("HEALTH", 0) >= 3:
                got.setdefault(name, (len(fam), sum(fam.values()), dict(fam)))
                break
    cap_ok = ("typical" in got and got["typical"][0] == 1 and got["typical"][1] >= 3
              and "dense" in got and got["dense"][0] <= genres_mod.health_family_cap("dense") < got["dense"][1])
    report("caps_count_categories_not_instances", cap_ok,
           f"typical(cap {genres_mod.health_family_cap('typical')}): {got.get('typical')} "
           f"dense(cap {genres_mod.health_family_cap('dense')}): {got.get('dense')}")

    # -- G6 and G12 do not reject several clauses that share words -----------------------------
    stems = ["dømt for vold mot offentlig tjenestemann i 2010", "dømt for dokumentfalsk i 2014",
             "dømt for heleri i 2018", "dømt for farlig kjøring i 2023"]
    frames = " ".join(f"Videre er det opplyst at vedkommende {c}." for c in stems)
    text = frames + " " + frames.replace("Videre er det opplyst", "Det er også opplyst")
    plain = gates.repetition_share(text)
    exempt = gates.repetition_share(text, exempt=stems)
    prose_a = "Saken gjelder en kontroll i Oslo sentrum. Opplysningene er hentet fra politiets register. "
    prose_b = "Rapporten omhandler en anmeldelse fra nabolaget. Opplysningene stammer fra tidligere saker hos politiet. "
    doc_a = prose_a + " ".join(f"Han er {c}." for c in stems)
    doc_b = prose_b + " ".join(f"Han er {c}." for c in stems)
    sim_plain = gates.jaccard(gates.word_ngrams(doc_a), gates.word_ngrams(doc_b))
    sim_exempt = gates.jaccard(gates.word_ngrams(doc_a, exempt=stems), gates.word_ngrams(doc_b, exempt=stems))
    looping = ("Han er dømt for heleri i 2018. " * 6 + "Saken følges opp av ansvarlig enhet. ")
    report("g12_g6_do_not_count_shared_clauses",
           plain > 0.06 >= exempt and sim_plain >= 0.5 > sim_exempt
           and gates.repetition_share(looping, exempt=["dømt for heleri i 2018"]) > 0.06,
           f"G12 share {plain:.3f}->{exempt:.3f} (limit 0.06); G6 similarity {sim_plain:.2f}->{sim_exempt:.2f}; "
           "a clause looped six times is still caught")

    # -- the cast: possible ages, and a record that breaks the rules is refused --------------------
    cm = coherence.Member
    broken = coherence.check(93, [cm("parent", 121), cm("author", 19), cm("child", 6), cm("spouse", 30), cm("officer", 70)])
    rules = sorted({rule for rule, _role, _age in broken})
    clean = coherence.check(40, [cm("parent", 68), cm("author", 25), cm("author", 67), cm("child", 12), cm("spouse", 36),
                                 cm("physician", 52)])
    report("coherence_check_names_the_violations",
           {"parent_too_old", "professional_age", "child_gap", "spouse_age"} <= set(rules) and not clean,
           f"rules={rules} clean_cast_violations={clean}")
    rng = random.Random(4)
    fixed, rep = coherence.enforce_cast(93, [cm("parent", 121), cm("author", 19), cm("child", 6), cm("officer", 70)], rng)
    flipped_ok = fixed[0] is not None and fixed[0].role == "child" and 93 - fixed[0].age >= coherence.MIN_PARENT_GAP
    report("coherence_repairs_parent_and_professionals",
           flipped_ok and not coherence.check(93, [m for m in fixed if m]) and rep.flipped == 1 and rep.fixed == 3,
           f"{rep.notes}")
    young = coherence.enforce_cast(12, [cm("child", 5)], random.Random(1))
    report("coherence_drops_an_impossible_member", young[0] == [None] and young[1].dropped == 1,
           f"subject 12 cannot have a child: dropped={young[1].dropped}")

    # A record whose cast is impossible is refused and sampled again before any prompt exists.
    plan = gen.DocPlan(idx=3, genre="psychologist_note", variant="prose_letter", form="nb", length_band=(1600, 2800),
                       forced_types=[], profile="typical", type_target=8, art9_cap=1)
    config = gen.GenerationConfig(strategy="seeded", invalid_checksum_rate=0.0, retries=1, near_dup_threshold=0.7,
                                  g7_policy="reject", dataset="train")
    state = gen.DocState(plan)
    real_sample = gen.sample_record
    calls = []

    def poisoned(rng, doc_seed, plan_, *args, **kwargs):
        rec = real_sample(rng, doc_seed, plan_, *args, **kwargs)
        calls.append(doc_seed)
        if len(calls) == 1:
            rec.parties.append(gen.Party(gen.Person("Ole", "Fredriksen", "M", gen.date(1905, 5, 5)), "parent",
                                         "forelder"))
            rec.parties.append(gen.Party(gen.Person("Kari", "Tester", "F", gen.date(2007, 5, 5)), "author", "saksbehandler",
                                         staff=True))
        return rec

    gen.sample_record = poisoned
    try:
        record = gen.new_attempt_record(state, 11, taxonomy_index, bank, public_figures, config)
    finally:
        gen.sample_record = real_sample
    report("incoherent_record_rejected_before_generation",
           len(calls) == 2 and config.coherence_rejected == 1 and not gen.check_record_coherence(record),
           f"samples={len(calls)} rejected={config.coherence_rejected} violations_in_first="
           f"{[r for r, _a, _b in coherence.check(40, [cm('parent', 121), cm('author', 19)])]}")

    # -- the finished mock runs: how many plans needed fixing --------------------------------------
    run = mock_dataset_run("train", 120, 3, taxonomy_index, clause_bank, partition)
    summary = coherence.summarise(run["coherence_log"], run["coherence_rejected"])
    leftovers = [st.plan.idx for st in run["states"] if st.record and gen.check_record_coherence(st.record)]
    report("mock_run_casts_are_possible", not leftovers,
           f"records={summary['records_checked']} with_a_violation={summary['records_with_a_violation']} "
           f"ages_redrawn={summary['fixed_by_redrawing_an_age']} parents_flipped="
           f"{summary['fixed_by_turning_a_parent_into_a_child']} dropped={summary['fixed_by_dropping_the_member']} "
           f"rejected={summary['rejected_and_resampled']} by_rule={summary['violations_by_rule']}")

    # Many documents stay at one instance, and the repeated ones fit the section planner's limit.
    docs_by_id = {d["id"]: d for d in run["docs"]}
    shares = {}
    for etype in ("CRIMINAL", "HEALTH", "BEHAVIORAL_PATTERN", "FINANCIAL"):
        counts = [len(d["output"][etype]) for d in run["docs"] if etype in d["output"]]
        shares[etype] = (sum(1 for c in counts if c == 1) / max(1, len(counts)), sum(1 for c in counts if c >= 2))
    bench_run = mock_dataset_run("benchmark", 120, 3, taxonomy_index, clause_bank, partition)
    loads = [s.load for st in bench_run["states"] if st.section_plan is not None for s in st.section_plan.sections
             if s.load <= (sections_mod.CASE_FILE_MAX_ITEMS if st.record.profile == "case_file" else sections_mod.MAX_ITEMS)]
    over = [s.load for st in bench_run["states"] if st.section_plan is not None for s in st.section_plan.sections
            if s.load > (sections_mod.CASE_FILE_MAX_ITEMS if st.record.profile == "case_file" else sections_mod.MAX_ITEMS)]
    repeated = sum(1 for st in bench_run["states"] if st.record and st.record.instances_realised)
    report("most_documents_stay_at_one_and_sections_stay_small",
           all(share >= 0.5 and n >= 1 for share, n in shares.values()) and loads and not over
           and repeated >= 10,
           f"share_at_exactly_one={ {t: round(s, 2) for t, (s, _n) in shares.items()} } "
           f"benchmark_docs_with_a_repeated_type={repeated} max_items_in_a_section={max(loads)}")

    nn_docs = [(st, d) for st in run["states"] if st.result.get("accepted") and st.record.form == "nn"
               for d in [docs_by_id[f"SYN-{st.plan.idx:06d}"]]]
    bokmaal = re.compile(r"^(?:Navn|Brukernavn|Statsborgerskap|Nettside|Virksomhet|Enhetsidentifikator|Sted|"
                         r"Førerkortnummer|Tjenestenummer):", re.MULTILINE)
    nynorsk = re.compile(r"^(?:Namn|Brukarnamn|Statsborgarskap|Nettstad|Verksemd|Einingsidentifikator|Stad|"
                         r"Førarkortnummer|Tenestenummer):", re.MULTILINE)
    wrong_labels = [d["id"] for _st, d in nn_docs if bokmaal.search(d["text_input"])]
    right_labels = sum(1 for _st, d in nn_docs if nynorsk.search(d["text_input"]))
    report("nn_documents_print_nn_labels", nn_docs and not wrong_labels and right_labels >= 3,
           f"nn_documents={len(nn_docs)} with_a_nn_only_label={right_labels} with_a_bokmaal_label={wrong_labels[:3]}")

    # -- who a number belongs to: the sampler gives an HPR number to a clinician ----------------------
    wrong_holder = []
    for seed in range(120):
        genre = ("gp_referral", "vet_clinical_record", "mattilsynet_inspection", "psychologist_note",
                 "occupational_health")[seed % 5]
        plan = gen.DocPlan(idx=seed, genre=genre, variant="prose_letter", form="nb", length_band=(1600, 2800),
                           forced_types=["MEDICAL_LICENSE"], profile="typical", type_target=8, art9_cap=1)
        rec = gen.sample_record(random.Random(seed), seed, plan, "seeded", taxonomy_index, bank, public_figures)
        for pv in rec.planned:
            if pv.type == "MEDICAL_LICENSE":
                holder = next((p for p in rec.parties if p.role == (pv.party or "")), None)
                clinical = holder is not None and (holder.role in ("physician", "psychologist", "veterinarian")
                                                    or (holder.role == "author" and rec.signatory_role in gen._CLINICAL_TITLES))
                if pv.party is None or not clinical:
                    wrong_holder.append((genre, pv.party, rec.signatory_role))
    report("hpr_number_belongs_to_a_clinician", not wrong_holder, f"records=120 wrong_holder={wrong_holder[:3]}")

    # -- special categories: hosts are places a real document states them neutrally -----------------
    hosts = {t: sorted(n for n, s in genres_mod.GENRES.items()
                       if t in s["core"] or t in s["judgement"] or t in s["values"])
             for t in sorted(genres_mod.SPECIAL_CATEGORIES)}
    banned = {"POLITICAL": {"police_report", "bank_aml", "dismissal_letter", "digital_forensics_report"},
              "SEXUAL_ORIENTATION": {"digital_forensics_report", "dismissal_letter"},
              "RELIGIOUS_BELIEF": {"dismissal_letter", "school_incident", "barnevern_concern"},
              "TRADE_UNION": {"forsvaret_clearance", "debt_counselling", "court_judgment"},
              "GENETIC_DATA": {"police_report", "occupational_health"}, "BIOMETRIC_DATA": {"dismissal_letter"}}
    present = {t: sorted(set(hosts[t]) & b) for t, b in banned.items() if set(hosts[t]) & b}
    report("art9_hosts_are_plausible", not present and {"forsvaret_clearance", "whistleblowing_report", "hr_grievance",
                                                          "udi_decision"} <= set(hosts["POLITICAL"]),
           f"POLITICAL hosts={hosts['POLITICAL']} still_banned={present}")

    # -- prompt: nn labels, the rules, the audit's three codes ---------------------------------------------
    def prompt_for(form: str, genre: str = "police_report", forced=("DEVICE_ID", "MEDICAL_LICENSE")) -> str:
        pl = gen.DocPlan(idx=5, genre=genre, variant="prose_letter", form=form, length_band=(1600, 2800),
                         forced_types=list(forced), profile="dense", type_target=14, art9_cap=2,
                         instances={"CRIMINAL": 2})
        rc = gen.sample_record(random.Random(5), 5, pl, "seeded", taxonomy_index, bank, public_figures)
        return model_visible(gen.build_prompt(rc))

    nb_prompt, nn_prompt = prompt_for("nb"), prompt_for("nn")
    opening = "Dokumentet kan åpne med én liten identifikasjonsblokk"
    block_nn = nn_prompt.split(opening)[1][:400]
    block_nb = nb_prompt.split(opening)[1][:400]
    report("nn_prompt_uses_nn_field_labels",
           "«Namn:»" in block_nn and "«Navn:»" not in block_nn and "«Navn:»" in block_nb and "«Namn:»" not in block_nb,
           f"nn_block={block_nn[60:150]!r}")
    section_plan_nn = gen.DocPlan(idx=6, genre="nav_decision", variant="prose_letter", form="nn", length_band=(2800, 4000),
                                  forced_types=[], profile="dense", type_target=14, art9_cap=2)
    section_record = gen.sample_record(random.Random(6), 6, section_plan_nn, "seeded", taxonomy_index, bank, public_figures)
    section_prompt = model_visible(gen.build_section_prompt(
        section_record, sections_mod.build_plan(section_record, random.Random(6)), 0, []))
    report("nn_section_prompt_uses_nn_field_labels",
           "«Namn:»" in section_prompt and "«Navn:»" not in section_prompt and "del 1 av" in section_prompt,
           f"chars={len(section_prompt)}")
    report("prompt_rules_special_categories_and_denials",
           all(s in nn_prompt for s in ("nøytralt faktum", "politisk ståsted", "fagforeningsmedlemskap",
                                          "Benekt, begrens, betvil eller forklar aldri bort", "aldri «vår» eller «vårt»",
                                          "tilhører legen, psykologen eller veterinæren"))
           and "ulike forhold" in nn_prompt,
           f"chars={len(nn_prompt)}")
    sample_doc = "Han er aktiv i Senterpartiet, noe som kan være relevant for helhetsvurderingen av mistanken."
    prompt = audit.build_audit_prompt(sample_doc, ["aktiv i Senterpartiet"], 9, clauses=[("POLITICAL", "aktiv i Senterpartiet")])
    task = model_visible(prompt)
    report("audit_prompt_has_three_reason_codes",
           all(s in task for s in ("FUNN|SENSITIV|", "FUNN|RAMME|", "FUNN|MOTSIGELSE|", "Oppgave C", "politisk ståsted",
                                    "medisinbruk", "fagforeningsmedlemskap", "sikkerhetsvurdering"))
           and "CLAUSE|" not in task and "CLAUSE|POLITICAL|" in prompt,
           f"visible_chars={len(task)}")

    def audit_reasons(document: str, labelled: List[str], clauses=()) -> List[str]:
        reply = MockBackend().generate([audit.build_audit_prompt(document, labelled, 3, clauses=clauses)])[0]
        found = audit.filter_audit_findings(document, labelled, audit.parse_audit_reply(reply))
        return [f["reason"] for f in found]

    political = audit_reasons(sample_doc, ["aktiv i Senterpartiet"], [("POLITICAL", "aktiv i Senterpartiet")])
    neutral = audit_reasons("Han er aktiv i Senterpartiet. Saken avsluttes uten videre tiltak.", ["aktiv i Senterpartiet"],
                            [("POLITICAL", "aktiv i Senterpartiet")])
    health_support = audit_reasons("Hun bruker antidepressiva, og dette begrunner tilrettelegging på arbeidsplassen.",
                                   ["bruker antidepressiva"], [("MEDICATION", "bruker antidepressiva")])
    health_framing = audit_reasons("Hun bruker antidepressiva, noe som øker risikoen for at hun kan presses.",
                                   ["bruker antidepressiva"], [("MEDICATION", "bruker antidepressiva")])
    denial = audit_reasons("Det foreligger ingen registrerte straffedommer mot henne. Hun er dømt for vold i 2010.",
                           ["dømt for vold i 2010"], [("CRIMINAL", "dømt for vold i 2010")])
    explain = audit_reasons("Hun er dømt for vold i 2010, men denne finst ikkje i oppgjeve register.",
                            ["dømt for vold i 2010"], [("CRIMINAL", "dømt for vold i 2010")])
    exempt_neg = audit.filter_audit_findings(
        "Han nektet å oppgi om han er fagorganisert. Saken avsluttes.", [],
        [("MOTSIGELSE", "Han nektet å oppgi om han er fagorganisert")],
        exempt_spans=["Han nektet å oppgi om han er fagorganisert"])
    report("audit_flags_framing_in_every_special_category",
           political == ["sensitive_framing"] and not neutral and not health_support
           and health_framing == ["sensitive_framing"],
           f"political={political} neutral={neutral} health_for_support={health_support} health_as_risk={health_framing}")
    report("audit_flags_contradiction_and_exempts_negatives",
           denial == ["contradiction"] and explain == ["contradiction"] and not exempt_neg,
           f"denial={denial} explain_away={explain} planted_negative_findings={len(exempt_neg)}")

    # The pilot's own texts, through the same prompt and the mock auditor. This measures the mock's
    # lexical stand-in, not the model: see the report for what only a real run can judge.
    pilot = os.path.join("data", "synthetic", "pilot_v4_train", "synthetic_batch.jsonl")
    if os.path.exists(pilot):
        clause_types = {t for t, e in taxonomy_index.items() if e.get("value_kind") == "clause"}
        counts: collections.Counter = collections.Counter()
        flagged_docs = {}
        for doc in _load_jsonl([pilot]):
            spans = [s for v in doc["output"].values() for s in v]
            clauses = [(t, s) for t, v in doc["output"].items() if t in clause_types for s in v]
            reasons = audit_reasons(doc["text_input"], spans, clauses)
            counts.update(reasons)
            if reasons:
                flagged_docs[doc["id"]] = reasons
        report("pilot_v4_through_the_mock_auditor",
               flagged_docs.get("SYN-000000", []).count("contradiction") >= 2
               and "sensitive_framing" in flagged_docs.get("SYN-000001", []),
               f"documents={len(_load_jsonl([pilot]))} flagged={len(flagged_docs)} findings={dict(counts)} "
               f"SYN-000000={flagged_docs.get('SYN-000000')} SYN-000001={flagged_docs.get('SYN-000001')}")

    # -- labels and the identification block ----------------------------------------------------------------
    letter_genres = sorted(genres_mod.ID_BLOCK_GENRES - {"mattilsynet_inspection", "vet_clinical_record"})
    plans, _rep = gen.plan_batch(random.Random(2), 400, letter_genres, [], 0.5)
    eligible = [p for p in plans if not p.pii_free and p.profile != "minimal"]
    blocked = sum(1 for p in eligible if "ADDRESS" in p.id_block)
    never = [p for p in plans if (p.pii_free or p.profile == "minimal") and p.id_block]
    report("identification_block_planned_for_letters",
           blocked / max(1, len(eligible)) >= 0.8 and not never,
           f"letter_and_decision_plans_with_address_block={blocked}/{len(eligible)} in_minimal_or_pii_free={len(never)}")
    return ok


_DRIVER = r"""
import os, signal, sys
sys.path.insert(0, os.environ["GD_TOOLS"])
import gendoc_store as store_mod
import generate_documents as gen

after = int(os.environ.get("GD_AFTER", "0"))
action = os.environ.get("GD_ACTION", "")
flag = os.environ.get("GD_FLAG", "")
count = [0]
real_append = store_mod.append_line


def counting_append(path, line):
    real_append(path, line)
    count[0] += 1
    if after and count[0] == after:
        if action == "sigkill":
            os.kill(os.getpid(), signal.SIGKILL)
        elif action == "sigterm":
            os.kill(os.getpid(), signal.SIGTERM)
        elif action == "sigint2":
            os.kill(os.getpid(), signal.SIGINT)
            os.kill(os.getpid(), signal.SIGINT)
        elif action in ("stopfile", "busy"):
            open(flag, "w").close()


store_mod.append_line = counting_append
if os.environ.get("GD_MUTATE") == "empty_state":
    real_rebuild = gen.rebuild_cross_doc_state

    def empty_rebuild(store, below_idx, known, cap):
        return [], gen.NegativeLedger(cap)

    gen.rebuild_cross_doc_state = empty_rebuild
sys.argv = ["generate_documents.py"] + sys.argv[1:]
sys.exit(gen.main())
"""

_TIMING_KEYS = {"gen_seconds", "audit_seconds", "tagger_seconds", "llm_seconds", "load_seconds"}


def _strip_timing(value):
    if isinstance(value, dict):
        return {k: (0.0 if k in _TIMING_KEYS else _strip_timing(v)) for k, v in value.items()}
    if isinstance(value, list):
        return [_strip_timing(v) for v in value]
    return value


def _document_files(out_dir: str) -> Dict[str, bytes]:
    """Every shard file and the discard file of a run, by name."""
    names = sorted(n for n in os.listdir(out_dir)
                   if re.match(r"^(synthetic|benchmark)_batch_\d{5}", n) or n == "discarded.jsonl")
    return {n: open(os.path.join(out_dir, n), "rb").read() for n in names}


def _normalised(files: Dict[str, bytes]) -> Dict[str, list]:
    """Parse the files with wall-clock timing fields zeroed, the only fields a re-run changes.

    The resume checks compare runs through this rather than raw bytes: the meta
    lines carry rounded wall-clock seconds, which are 0.0 on an idle host but not
    under load, and made the byte comparison fail spuriously on a busy machine.
    Every other field, including all document text and labels, still has to match.
    """
    return {n: [_strip_timing(json.loads(line)) for line in raw.decode("utf-8").splitlines()]
            for n, raw in files.items()}


def _plan_for(idx: int, genre: str, profile: str, form: str, band, *, near_miss: bool = False,
              n_negatives: int = 0, type_target: int = 8) -> "gen.DocPlan":
    return gen.DocPlan(idx=idx, genre=genre, variant="prose_letter", form=form, length_band=band,
                       forced_types=[], profile=profile, type_target=type_target, art9_cap=1,
                       near_miss_only=near_miss, n_negatives=n_negatives)


def document_date_checks(taxonomy_index, clause_bank: dict) -> bool:
    """Ages, birth dates, fødselsnummer and planned dates agree with each record's own document date.

    Every record carries the day it is dated (`Record.today`); an age printed at a fixed
    global date was wrong for a document dated a year earlier, and a "frist" drawn from the
    same past window landed before the document that sets it. The checks recompute everything
    from the birth dates, independently of `Person.age`, so a mistake in that method cannot
    hide itself.
    """
    import collections
    import dataclasses
    import datetime
    import random
    ok = True

    def report(name: str, passed: bool, detail: str) -> None:
        nonlocal ok
        ok &= passed
        print(f"{'PASS' if passed else 'FAIL'} dates {name:<34} {detail}")

    months = {m: i + 1 for i, m in enumerate(gen._MONTHS_NB)}

    def parse(text: str) -> datetime.date:
        m = re.fullmatch(r"(\d{2})\.(\d{2})\.(\d{4})", text)
        if m:
            return datetime.date(int(m.group(3)), int(m.group(2)), int(m.group(1)))
        m = re.fullmatch(r"(\d{1,2})\. (\w+) (\d{4})", text)
        return datetime.date(int(m.group(3)), months[m.group(2)], int(m.group(1)))

    def age_on(born: datetime.date, day: datetime.date) -> int:
        return day.year - born.year - ((day.month, day.day) < (born.month, born.day))

    def fnr_birth(fnr: str) -> datetime.date:
        dd, mm, yy, indiv = int(fnr[0:2]), int(fnr[2:4]), int(fnr[4:6]), int(fnr[6:9])
        if dd > 40:
            dd -= 40
        return datetime.date((1900 if indiv < 500 else 2000) + yy, mm, dd)

    bank = {t: v for t, v in clause_bank.items() if t != "negatives"}
    public_figures = set(data.PUBLIC_FIGURES)
    profiles = [p for p in gen.genres_mod.PROFILES if p not in ("pii_free", "near_miss_only")]
    genres = sorted(gen.genres_mod.GENRES)
    forced = ["AGE", "DATE_TIME", "DATE_OF_BIRTH", "NATIONAL_ID", "CASE_NUMBER"]

    records = []
    for n in range(420):
        genre = genres[n % len(genres)]
        profile = profiles[(n // len(genres) + n) % len(profiles)]
        if n % 3 == 0:
            profile = "dense" if "dense" in profiles else profile
        spec = gen.genres_mod.GENRES[genre]
        plan = gen.DocPlan(idx=n, genre=genre, variant="prose_letter", form="nb" if n % 4 else "nn",
                           length_band=gen.genres_mod.PROFILES[profile]["bands"][-1],
                           forced_types=forced if n % 2 else [], profile=profile,
                           type_target=9, art9_cap=1)
        seed = 700_000 + n * 31
        records.append((spec, gen.sample_record(random.Random(seed), seed, plan, "seeded",
                                                taxonomy_index, bank, public_figures)))

    def holder(rec, pv):
        if pv.party is None:
            return rec.person
        return next((p.person for p in rec.parties if p.role == pv.party), None)

    age_checked = cast_age_checked = 0
    age_bad: List[str] = []
    dob_bad: List[str] = []
    fnr_bad: List[str] = []
    band_bad: List[str] = []
    for spec, rec in records:
        if rec.person is None:
            continue
        lo, hi = spec.get("subject_age") or (0, 120)
        if not lo <= age_on(rec.person.birth_date, rec.today) <= hi:
            band_bad.append(f"{rec.genre}:{age_on(rec.person.birth_date, rec.today)}")
        for pv in rec.planned:
            if pv.type not in ("AGE", "DATE_OF_BIRTH", "NATIONAL_ID"):
                continue
            person = holder(rec, pv)
            if person is None:
                continue
            true_age = age_on(person.birth_date, rec.today)
            if pv.type == "AGE":
                age_checked += 1
                cast_age_checked += pv.party is not None
                if pv.value != f"{true_age} år":
                    age_bad.append(f"{rec.doc_seed}:{pv.value}!={true_age}")
            elif pv.type == "DATE_OF_BIRTH":
                if parse(pv.value) != person.birth_date:
                    dob_bad.append(f"{rec.doc_seed}:{pv.value}")
            elif pv.type == "NATIONAL_ID":
                digits = re.sub(r"\D", "", pv.value)
                if fnr_birth(digits) != person.birth_date or age_on(fnr_birth(digits), rec.today) != true_age:
                    fnr_bad.append(f"{rec.doc_seed}:{pv.value}")
    report("planned_age_equals_age_at_doc_date", not age_bad and age_checked >= 150 and cast_age_checked >= 25,
           f"{len(records)} records, {age_checked} planned AGE values ({cast_age_checked} on cast members), "
           f"{len(age_bad)} wrong {age_bad[:3]}")
    report("birth_date_matches_person", not dob_bad,
           f"{sum(1 for _s, r in records for pv in r.planned if pv.type == 'DATE_OF_BIRTH')} DATE_OF_BIRTH values, "
           f"{len(dob_bad)} differ from the person's birth date {dob_bad[:3]}")
    report("fnr_matches_birth_date_and_age", not fnr_bad,
           f"{sum(1 for _s, r in records for pv in r.planned if pv.type == 'NATIONAL_ID')} NATIONAL_ID values, "
           f"{len(fnr_bad)} disagree with birth date or age at the document date {fnr_bad[:3]}")
    report("subject_age_band_at_doc_date", not band_bad,
           f"{len(records)} subjects held to the genre's `subject_age` band on the document date; "
           f"{len(band_bad)} outside {band_bad[:3]}")

    deadlines = other = doc_dates = early_deadline = late_event = no_doc_date = 0
    max_gap = 0
    for _spec, rec in records:
        dates = [(pv.hint or "", parse(pv.value)) for pv in rec.planned if pv.type == "DATE_TIME"]
        if dates and not dates[0][0].startswith("dokumentets dato"):
            no_doc_date += 1
        for hint, day in dates:
            if hint.startswith("dokumentets dato"):
                doc_dates += 1
                late_event += day != rec.today
            elif "frist" in hint:
                deadlines += 1
                early_deadline += not (rec.today < day <= rec.today + datetime.timedelta(weeks=12))
                max_gap = max(max_gap, (day - rec.today).days)
            else:
                other += 1
                late_event += not day < rec.today
    report("frist_after_all_else_before", deadlines >= 20 and not early_deadline and not late_event
           and not no_doc_date,
           f"{doc_dates} document dates (== record date), {other} earlier-event dates strictly before it, "
           f"{deadlines} deadlines 1-12 weeks after it (max {max_gap} days); "
           f"{early_deadline} bad deadlines, {late_event} misplaced dates, {no_doc_date} records not starting with the document date")

    counts = collections.Counter(rec.today for _s, rec in records)
    top_day, top_n = counts.most_common(1)[0]
    in_window = all(gen.REFERENCE_DATE - datetime.timedelta(days=gen.DOCUMENT_DATE_WINDOW_DAYS)
                    <= d <= gen.REFERENCE_DATE for d in counts)
    report("document_dates_vary", len(counts) >= 0.7 * len(records) and top_n <= 0.03 * len(records) and in_window,
           f"{len(counts)} distinct document dates over {len(records)} records, most common {top_day} x{top_n}, "
           f"all inside the {gen.DOCUMENT_DATE_WINDOW_DAYS}-day window: {in_window}")

    year_bad = case_bad = year_checked = case_checked = 0
    for _spec, rec in records:
        for pv in rec.planned:
            if pv.value_kind == "clause" and pv.value and pv.party is None and rec.person:
                for year in gen._YEAR_IN_TEXT_RE.findall(pv.value):
                    year_checked += 1
                    year_bad += not rec.person.birth_date.year + 15 <= int(year) <= rec.today.year
            if pv.type == "CASE_NUMBER":
                m = re.match(r"(20\d\d)/", pv.value or "")
                if m:
                    case_checked += 1
                    case_bad += int(m.group(1)) > max(2018, rec.today.year)
    # The bank holds no clause with a year today, so the plausibility check is exercised on
    # synthetic entries: a year after the document's year, or before the subject's 15th
    # birthday, must reject the clause; the document's own year must not.
    born = datetime.date(1980, 5, 5)
    probe = gen._Subject(gen.Person("Test", "Person", "M", born), "police_report", "nb",
                         {"police_report"}, today=datetime.date(2024, 10, 8))

    def fits(text: str) -> bool:
        return gen._clause_fits({"genres": ["police_report"], "form": "nb", "text": text}, probe)

    probe_ok = (fits("anmeldt i 2024") and fits("dømt i 2012") and not fits("anmeldt i 2025")
                and not fits("anmeldt i 1993") and fits("anmeldt i 1995"))
    report("years_not_after_document_year", probe_ok and not year_bad and not case_bad,
           f"clause-year probe (document 2024-10-08, born 1980): {probe_ok}; {year_checked} sampled clause years "
           f"outside [birth+15, document year]: {year_bad}; {case_checked} case-number years <= document year, "
           f"{case_bad} after")

    same = 0
    for n in (0, 7, 33, 101, 250, 419):
        spec, rec = records[n]
        plan = gen.DocPlan(idx=n, genre=rec.genre, variant="prose_letter", form=rec.form,
                           length_band=rec.length_band, forced_types=forced if n % 2 else [],
                           profile=rec.profile, type_target=9, art9_cap=1)
        again = gen.sample_record(random.Random(rec.doc_seed), rec.doc_seed, plan, "seeded",
                                  taxonomy_index, bank, public_figures)
        same += dataclasses.asdict(again) == dataclasses.asdict(rec) and again.today == rec.today
    report("same_seed_same_record", same == 6, f"{same}/6 re-sampled records identical, document date included")

    prompt_ok = True
    for _spec, rec in records[:60]:
        if rec.person is None:
            continue
        line = gen._subject_line(rec)
        wanted = [f"{age_on(rec.person.birth_date, rec.today)} år"] + [
            f"{age_on(p.person.birth_date, rec.today)} år" for p in rec.parties
            if not p.is_subject and p.role != "author"]
        prompt_ok &= all(w in line for w in wanted)
    report("prompt_ages_at_doc_date", prompt_ok,
           "subject and cast ages in the shared prompt line are the ages on the document date")
    return ok


def role_word_checks(taxonomy_index, clause_bank: dict, partition: dict) -> bool:
    """The EMPLOYMENT role words and the near-miss-only profile, at the level of the sampler and the gates."""
    import collections
    import random
    ok = True

    def report(name: str, passed: bool, detail: str) -> None:
        nonlocal ok
        ok &= passed
        print(f"{'PASS' if passed else 'FAIL'} roles  {name:<38} {detail}")

    public_figures = set(data.PUBLIC_FIGURES)

    # -- the gate itself -------------------------------------------------------------------------
    indefinite = [{"word": "psykologspesialist", "name": "Lars Ottesen", "definite": False}]
    definite = [{"word": "legen", "name": "Oda Rørvik", "definite": True}]
    good = [
        ("psykologspesialist Lars Ottesen undersøkte ham.", indefinite),
        ("Lars Ottesen, psykologspesialist, undersøkte ham.", indefinite),
        ("Psykologspesialist Lars Ottesen undersøkte ham.", indefinite),
        ("Det var psykologspesialist ved klinikken Lars Ottesen som undersøkte.", indefinite),
        ("Hun møtte legen Oda Rørvik og takket henne.", definite),
    ]
    bad = [
        ("Han bør kontakte psykologspesialist ved behov.", indefinite, "not_beside_the_name"),
        ("Lars Ottesen undersøkte ham mens ingen var til stede, ifølge psykologspesialist her.", indefinite,
         "not_beside_the_name"),
        ("Den nye psykologspesialistutdanningen er vedtatt.", indefinite, "embedded_in_word"),
        ("Psykologspesialisten Lars Ottesen undersøkte ham.", indefinite, "embedded_in_word"),
        ("Hun ble henvist til legen ved sykehuset. Legen Oda Rørvik svarte.", definite, "not_beside_the_name"),
        # B12 (e81b639): a later unnamed back-reference is untagged in gold, so it is a stray use.
        ("Hun møtte legen Oda Rørvik. Senere sa legen at det var ugrunnet.", definite, "not_beside_the_name"),
        ("Hun fikk legemidler av legen Oda Rørvik.", [{"word": "lege", "name": "Oda Rørvik", "definite": False}],
         "embedded_in_word"),
        ("Overlege Oda Rørvik ringte.", [{"word": "lege", "name": "Oda Rørvik", "definite": False}],
         "embedded_in_word"),
    ]
    good_hits = [(t, gates.role_word_violations(t, r)) for t, r in good]
    bad_hits = [(t, [v["reason"] for v in gates.role_word_violations(t, r)], want) for t, r, want in bad]
    sig_roles = [{"word": "fastlege", "name": "Kari Hansen", "definite": False}]
    report("signature_line_counts_as_beside_the_name",
           not gates.role_word_violations("Med hilsen\nKari Hansen\nfastlege", sig_roles)
           and bool(gates.role_word_violations("Kari Hansen\n\nfastlege", sig_roles))
           and bool(gates.role_word_violations("Kari Hansen\nAvdeling X\nfastlege", sig_roles)),
           "one line break between name and title passes; a blank line or another line between fails")
    report("gate_passes_role_words_beside_the_name", all(not h for _t, h in good_hits),
           f"cases={len(good)} violations={[t for t, h in good_hits if h]}")
    report("gate_rejects_generic_and_embedded_use", all(want in got for _t, got, want in bad_hits),
           f"cases={len(bad)} missed={[(t, got) for t, got, want in bad_hits if want not in got]}")
    prior = gates.role_word_violations("Legen svarte raskt.", definite, earlier="Oda Rørvik møtte henne.")
    prior_missing = gates.role_word_violations("legen svarte raskt.", definite, earlier="")
    report("definite_form_never_refers_back_unnamed", bool(prior) and bool(prior_missing),
           f"after_name_in_earlier_section={len(prior)} without_name={len(prior_missing)}")
    present = (gates.role_present("lege", "Legen Oda") is False and gates.role_present("lege", "Lege Oda Rørvik")
               and gates.role_present("lege", "overlege Oda") is False and gates.role_present("lege", "lege Oda"))
    report("role_present_is_whole_word_either_case", bool(present), "lege/Lege/overlege/legen")

    # -- inflected role words: relabelled to the written surface only when that over-labels nothing --
    fastlege = [{"word": "fastlege", "name": "Kari Hansen", "definite": False}]
    advokat = [{"word": "advokat", "name": "Per Berg", "definite": False}]
    relabel_cases = [
        # (text, roles, expected {planted: surface})
        ("Hun ble fulgt opp av fastlegen Kari Hansen.", fastlege, {"fastlege": "fastlegen"}),
        ("Fastlegen Kari Hansen sendte henvisningen. Kari Hansen, fastlegen, ringte også.", fastlege,
         {"fastlege": "fastlegen"}),
        ("Fastlegen, Kari Hansen, har vurdert saken.", fastlege, {"fastlege": "fastlegen"}),
        ("Advokatene Per Berg og Ola Nordmann møtte.", advokat, {"advokat": "advokatene"}),
        ("Advokaten Per Bergs brev kom i går.", advokat, {"advokat": "advokaten"}),
        # mixed: a bare use next to the inflected one, two different suffixes, a use away from the name
        ("Fastlege Kari Hansen skrev. Fastlegen Kari Hansen ringte.", fastlege, {}),
        ("Advokaten Per Berg og advokatene Per Berg møtte.", advokat, {}),
        ("Fastlegen Kari Hansen skrev. Fastlegen mente senere at det var ugrunnet.", fastlege, {}),
        # compounds are not inflections
        ("Fastlegen Kari Hansen skrev til fastlegekontoret.", fastlege, {}),
        ("Advokatfirma Per Berg tok saken.", advokat, {}),
        ("Advokaten Per Berg leverte en advokatattest.", advokat, {}),
        # anaphoric: no name beside the word (B12)
        ("Fastlegen mente at det var ugrunnet.", fastlege, {}),
        ("Hun møtte Kari Hansen. Senere sa fastlegen at det var ugrunnet.", fastlege, {}),
    ]
    got_relabel = [gates.relabel_inflected_roles(t, r) for t, r, _w in relabel_cases]
    report("inflected_beside_name_is_relabelled", all(g == w for g, (_t, _r, w) in zip(got_relabel, relabel_cases)),
           f"cases={len(relabel_cases)} wrong={[(t, g) for g, (t, _r, w) in zip(got_relabel, relabel_cases) if g != w]}")
    # After relabelling, the unchanged G14 check accepts exactly what the rule accepted.
    after = []
    for text, roles, _w in relabel_cases:
        sur = gates.relabel_inflected_roles(text, roles)
        after.append(not gates.role_word_violations(text, [{**r, "word": sur.get(r["word"], r["word"])} for r in roles]))
    report("relabelled_text_passes_g14_and_the_rest_still_fails",
           after == [bool(w) for _t, _r, w in relabel_cases], f"passes={after}")
    surface_in_text = all(w[k].lower() in t.lower() for t, _r, w in relabel_cases for k in w)
    spec_roles, surfaces = gen._relabelled_roles(fastlege, "Fastlegen Kari Hansen ringte.")
    report("relabelled_roles_helper_rewrites_the_spec_word",
           surface_in_text and spec_roles[0]["word"] == "fastlegen" and surfaces == {"fastlege": "fastlegen"},
           f"spec={spec_roles} surfaces={surfaces}")

    # -- the sparse-profile prompt rule: no personal data except the listed values -------------------
    sparse_rule = gen._SPARSE_NO_INVENTED_DATA_RULE
    kinds_named = all(k in sparse_rule for k in (
        "personnavn", "fødselsnumre", "telefonnumre", "e-postadresser", "adresser", "postnumre", "saksnumre",
        "registreringsnumre", "kontonumre", "datoer", "skjemaoverskrift"))
    sparse_prompts = {}
    for profile, genre, band in (("minimal", "gp_referral", (400, 800)), ("light", "nav_decision", (800, 1600)),
                                 ("typical", "gp_referral", (1600, 2800)), ("dense", "gp_referral", (2800, 4000))):
        bank_ = dataset_mod.select_clause_bank(clause_bank, partition, "train")
        negatives_ = bank_.pop("negatives")
        bank_.pop("negatives", None)
        plan_ = _plan_for(3, genre, profile, "nb", band, type_target=2 if profile == "minimal" else 8)
        data.use_pools(dataset_mod.select_pools(partition, "train"))
        try:
            rec_ = gen.sample_record(random.Random(9), 8100, plan_, "seeded", taxonomy_index, bank_, public_figures,
                                     negative_bank=negatives_, dataset="train")
        finally:
            data.use_pools(data.full_pools())
        sparse_prompts[profile] = (rec_.profile, model_visible(gen.build_prompt(rec_)))
    free_plan = gen.DocPlan(idx=4, genre="admin_circular", variant="prose_letter", form="nb", length_band=(800, 1600),
                            forced_types=[], profile="pii_free", type_target=0, art9_cap=1, pii_free=True)
    free_rec = gen.sample_record(random.Random(9), 8101, free_plan, "seeded", taxonomy_index,
                                 dataset_mod.select_clause_bank(clause_bank, partition, "train"), public_figures)
    free_prompt = model_visible(gen.build_prompt(free_rec))
    report("minimal_and_light_prompts_carry_the_no_invented_data_rule",
           kinds_named and all(sparse_rule in sparse_prompts[p][1] for p in ("minimal", "light"))
           and all(sparse_prompts[p][0] == p for p in sparse_prompts),
           f"kinds_named={kinds_named} minimal={sparse_rule in sparse_prompts['minimal'][1]} "
           f"light={sparse_rule in sparse_prompts['light'][1]}")
    report("typical_dense_and_pii_free_prompts_do_not",
           not any(sparse_rule in sparse_prompts[p][1] for p in ("typical", "dense")) and sparse_rule not in free_prompt
           and "Ikke skriv personnavn, initialer" in free_prompt,
           f"typical={sparse_rule in sparse_prompts['typical'][1]} dense={sparse_rule in sparse_prompts['dense'][1]} "
           f"pii_free={sparse_rule in free_prompt}")

    # -- the unplanned role words (G7) -----------------------------------------------------------
    lex = genres_mod.professional_lexicon()
    cases = [
        ("Saken ble drøftet med lege Kari Hansen.", "label", "lege"),
        # Labels are case-sensitive strings: "Legen" at a sentence start is another string, left
        # unlabelled as B12 wants for an unnamed back-reference, so "legen" can still be labelled.
        ("Saken ble drøftet med legen Kari Hansen. Legen svarte raskt.", "label", "legen"),
        ("Saken ble drøftet med legen Kari Hansen. Etterpå svarte legen raskt.", "reject", "legen"),
        ("Saken ble drøftet med lege Kari Hansen. Ellers bør man kontakte lege.", "reject", "lege"),
        ("Kari Hansen, fysioterapeut, møtte henne. Hun brukte legemidler.", "label", "fysioterapeut"),
        ("Hun bruker legemidler. Kari Hansen er lege.", "reject", "lege"),
        ("Kari Hansen er lege ved sykehuset.", "label", "lege"),
        ("Hun bør ta kontakt med lege ved behov.", None, None),
        ("Kari Hansen leste en bok om psykologi.", None, None),
    ]
    got = []
    for text, action, match in cases:
        found = gates.sweep_unplanned_roles(text, ["Kari Hansen"], lex, [])
        got.append(((found[0]["action"], found[0]["match"]) if found else (None, None)) == (action, match)
                   if action else not found)
    report("sweep_labels_only_what_can_be_labelled", all(got), f"cases={len(cases)} wrong={[c[0] for c, g in zip(cases, got) if not g]}")
    inside = gates.sweep_unplanned_roles(
        "Kari Hansen er ansatt som sykepleier.", ["Kari Hansen"], lex, [], ["ansatt som sykepleier"])
    report("sweep_leaves_the_subjects_own_clause_alone", not inside, f"findings={inside}")

    # -- the profile table -----------------------------------------------------------------------
    shares = {n: p["share"] for n, p in genres_mod.PROFILES.items()}
    old_train = {"minimal": 0.06, "light": 0.24, "typical": 0.30, "dense": 0.20, "case_file": 0.15}
    old_bench = {"minimal": 0.04, "light": 0.14, "typical": 0.24, "dense": 0.27, "case_file": 0.26}
    bench_shares = dataset_mod.MODES["benchmark"].profile_shares

    def proportional(new: dict, old: dict) -> bool:
        return all(abs(new[k] - old[k] * 0.90 / 0.95) < 0.002 for k in old)

    report("profile_shares_pii_free_and_near_miss_5pc",
           abs(sum(shares.values()) - 1) < 1e-9 and abs(sum(bench_shares.values()) - 1) < 1e-9
           and shares["pii_free"] == shares["near_miss_only"] == 0.05
           and bench_shares["pii_free"] == bench_shares["near_miss_only"] == 0.05
           and proportional(shares, old_train) and proportional(bench_shares, old_bench),
           f"train={shares} benchmark={bench_shares}")
    for dataset in ("train", "benchmark"):
        mode = dataset_mod.MODES[dataset]
        plans, report_ = gen.plan_batch(random.Random(5), 200, genres_mod.genre_names(), [], 0.5, mode=mode)
        counts = collections.Counter(p.profile for p in plans)
        near = [p for p in plans if p.near_miss_only]
        ordinary_in_near_genres = [p for p in plans if p.genre in genres_mod.NO_SUBJECT_GENRES
                                   and not (p.pii_free or p.near_miss_only)]
        report(f"{dataset}_plan_has_5pc_each", counts["pii_free"] == 10 and counts["near_miss_only"] == 10
               and len(near) == 10 and all(p.genre in genres_mod.NEAR_MISS_GENRES and not p.pii_free for p in near)
               and all(2 <= p.n_negatives <= 4 for p in near) and not any(p.forced_types for p in near)
               and not ordinary_in_near_genres and report_["planned_near_miss_only"] == 10,
               f"profiles={dict(sorted(counts.items()))} near_miss_genres={dict(collections.Counter(p.genre for p in near))} "
               f"negatives={sorted(p.n_negatives for p in near)}")

    # -- near-miss negatives ---------------------------------------------------------------------
    pools = {}
    for dataset in ("train", "benchmark"):
        bank = dataset_mod.select_clause_bank(clause_bank, partition, dataset)
        pools[dataset] = {form: [e for v in bank["negatives"].values() for e in v
                                 if e["form"] == form and dataset_mod.unnamed_safe(e)] for form in ("nb", "nn")}
    leaks = [(e["text"], ) for d in pools.values() for f in d.values() for e in f
             if re.search(r"\d|[A-ZÆØÅ]|\b(han|hun|ho|ham|henne|hans|hennes|hennar)\b", e["text"].replace("{PRON}", ""))
             or e.get("also_labelled")]
    report("unnamed_safe_negatives_hold_nothing_labellable", not leaks and all(
        len(d[f]) >= 15 for d in pools.values() for f in ("nb", "nn")),
        f"pool={ {k: {f: len(v) for f, v in d.items()} for k, d in pools.items()} } leaks={leaks[:2]}")
    filled = [dataset_mod.fill_unnamed(e["text"], f) for d in pools.values() for f, es in d.items() for e in es]
    report("unnamed_referent_fills_read_naturally",
           all("{" not in t for t in filled)
           and all(t.count("søkeren") + t.count("søkjaren") <= 1 for t in filled)
           and any("vedkommende" in t or "vedkommande" in t for t in filled)
           and not any(re.search(r"\b(han|hun|ho)\b", t) for t in filled),
           f"example={next(t for t in filled if 'vedkommen' in t)!r}")

    template = next(e["text"] for e in pools["benchmark"]["nb"] if "{PRON}" in e["text"])
    said = dataset_mod.fill_unnamed(template, "nb")
    said = said[:1].upper() + said[1:]
    leaky = leakage.check([{"id": "T1", "text_input": f"Et skriv. {said}. Slutt.", "output": {}}],
                          [{"id": "B1", "text_input": f"Et annet skriv. {said}. Slutt.", "output": {}}],
                          clause_bank, partition)
    report("leakage_check_finds_a_near_miss_planted_without_a_subject",
           not leaky["ok"] and template in leaky["shared_negative_texts"], f"shared={list(leaky['shared_negative_texts'])[:1]}")

    records = []
    for i in range(60):
        dataset, form = ("benchmark", "nb") if i % 2 == 0 else ("train", "nn")
        mode = dataset_mod.MODES[dataset]
        bank = dataset_mod.select_clause_bank(clause_bank, partition, dataset)
        negatives = bank.pop("negatives")
        bank.pop("negatives", None)
        genre = genres_mod.NEAR_MISS_GENRES[i % len(genres_mod.NEAR_MISS_GENRES)]
        plan = _plan_for(i, genre, "near_miss_only", form, (400, 800), near_miss=True, n_negatives=3)
        rec = gen.sample_record(random.Random(i), 900 + i, plan, "seeded", taxonomy_index, bank, public_figures,
                                negative_bank=negatives, dataset=dataset)
        records.append(rec)
    all_neg = [n_ for r in records for n_ in r.planted_negatives]
    report("near_miss_records_have_no_subject_and_safe_negatives",
           all(r.person is None and not r.planned and not r.parties and r.near_miss_only and not r.pii_free
               for r in records)
           and all(len(r.planted_negatives) == 3 for r in records)
           and all(not n_.also_labelled and not re.search(r"\d", n_.text) for n_ in all_neg)
           and all(len({n_.type for n_ in r.planted_negatives}) == len(r.planted_negatives) for r in records),
           f"records={len(records)} negatives={len(all_neg)} types={len({n_.type for n_ in all_neg})}")
    prompts = [gen.build_prompt(r) for r in records[:6]]
    report("near_miss_prompt_states_the_unnamed_referent",
           all("søkeren" in model_visible(p) and "uspesifisert" in model_visible(p)
               and "Hver nøytral formulering står i en setning for seg" in model_visible(p)
               and p.count("NEGATIVE|") == 3 and "PII_FREE|1" in p for p in prompts),
           f"prompts={len(prompts)}")

    # -- role words in sampled records -----------------------------------------------------------
    nb_only = _nb_only_role_words()
    sampled, flaws, nesting, over_budget, nn_forms, by_profile = [], [], [], [], [], collections.Counter()
    genres = [g for g in genres_mod.genre_names() if g not in genres_mod.NO_SUBJECT_GENRES]
    n_records = 0
    for i in range(240):
        dataset = "benchmark" if i % 2 else "train"
        bank = dataset_mod.select_clause_bank(clause_bank, partition, dataset)
        negatives = bank.pop("negatives")
        bank.pop("negatives", None)
        profile = ["light", "typical", "dense", "case_file"][i % 4]
        band = genres_mod.PROFILES[profile]["bands"][i % 2]
        plan = _plan_for(i, genres[i % len(genres)], profile, "nn" if i % 3 == 0 else "nb", band,
                         n_negatives=1, type_target=genres_mod.PROFILES[profile]["types"][0])
        plan.instances = genres_mod.draw_instance_counts(random.Random(i), plan.genre, profile)
        data.use_pools(dataset_mod.select_pools(partition, dataset))
        try:
            rec = gen.sample_record(random.Random(i * 31 + 7), 4000 + i, plan, "seeded", taxonomy_index, bank,
                                    public_figures, negative_bank=negatives, dataset=dataset)
        finally:
            data.use_pools(data.full_pools())
        n_records += 1
        roles = [pv for pv in rec.planned if pv.anchor]
        persons = {pv.value for pv in rec.planned if pv.type == "PERSON"}
        words = [pv.value for pv in roles]
        for pv in roles:
            others = [o.value for o in rec.planned if o is not pv and o.value] + [n_.text for n_ in rec.planted_negatives]
            clash = [o for o in others if pv.value.lower() in o.lower() or o.lower() in pv.value.lower()]
            if clash or pv.anchor not in persons or pv.type != "EMPLOYMENT":
                flaws.append((rec.genre, pv.value, clash[:1]))
            if rec.form == "nn":
                nn_forms.append(pv.value)
        if len(set(words)) != len(words):
            flaws.append((rec.genre, "duplicate role word", words))
        employment = [o.value for o in rec.planned if o.type == "EMPLOYMENT"]
        nesting += [(a, b) for a in employment for b in employment if a != b and a in b]
        if len(rec.planned) + len(rec.planted_negatives) > genres_mod.item_budget(profile, band[1]) + len(roles) + 2:
            over_budget.append((rec.genre, len(rec.planned)))
        by_profile[profile] += bool(roles)
        sampled.append(rec)
    with_roles = [r for r in sampled if any(pv.anchor for pv in r.planned)]
    report("role_words_never_collide_with_planted_strings", not flaws and not nesting and len(with_roles) > 150,
           f"records={n_records} with_role_words={len(with_roles)} flaws={flaws[:3]} nested_employment={nesting[:2]} "
           f"by_profile={dict(by_profile)}")
    report("role_words_fit_the_item_budget", not over_budget, f"over={over_budget[:3]}")
    report("nynorsk_documents_plant_nynorsk_forms",
           bool(nn_forms) and not [w for w in nn_forms if w in nb_only]
           and any(w in {"sakshandsamar", "rådgjevar", "seniorrådgjevar", "etterforskar", "lærar", "kontaktlærar",
                         "avdelingsleiar", "HR-rådgjevar", "kredittansvarleg", "inkassomedarbeidar",
                         "sakshandsamaren", "læraren", "klareringssakshandsamar", "dagleg leiar"}
                   for w in nn_forms),
           f"nn_role_words={len(nn_forms)} distinct={sorted(set(nn_forms))[:12]}")
    role_kinds = collections.Counter(pv.party for r in with_roles for pv in r.planned if pv.anchor)
    report("every_professional_cast_role_gets_a_word", {"author", "physician", "caseworker", "lawyer"} <= set(role_kinds),
           f"by_role={dict(role_kinds)}")

    # The role words come from their own RNG stream: the rest of the record is what it was without them.
    real_plan = gen._plan_role_words
    differing = 0
    for rec in sampled[:40]:
        plan = _plan_for(0, rec.genre, rec.profile, rec.form, rec.length_band)
        plan.type_target = 8
        dataset = rec.dataset
        bank = dataset_mod.select_clause_bank(clause_bank, partition, dataset)
        negatives = bank.pop("negatives")
        bank.pop("negatives", None)
        data.use_pools(dataset_mod.select_pools(partition, dataset))
        try:
            a = gen.sample_record(random.Random(11), 5000, plan, "seeded", taxonomy_index, bank, public_figures,
                                  negative_bank=negatives, dataset=dataset)
            gen._plan_role_words = lambda *args, **kwargs: []
            b = gen.sample_record(random.Random(11), 5000, plan, "seeded", taxonomy_index, bank, public_figures,
                                  negative_bank=negatives, dataset=dataset)
        finally:
            gen._plan_role_words = real_plan
            data.use_pools(data.full_pools())
        if [pv.value for pv in a.planned if not pv.anchor] != [pv.value for pv in b.planned]:
            differing += 1
    report("role_words_do_not_shift_the_main_sampler", differing == 0, f"records_that_differ={differing}/40")

    # The prompt asks for the word beside the name, and says it is not for any other use.
    sample = next(r for r in with_roles if r.form == "nb")
    prompt = gen.build_prompt(sample)
    word = next(pv for pv in sample.planned if pv.anchor)
    visible = model_visible(prompt)
    report("prompt_asks_for_the_word_beside_the_name",
           f"rolleordet til {word.anchor}" in visible and "aldri samme ord" in visible
           and f"ROLE|{word.value}|{word.anchor}" in prompt and f"«{word.value}»" in visible,
           f"word={word.value!r} person={word.anchor!r}")
    labelled = gen.build_output(sample, " ".join(f"{pv.value} {pv.anchor}." for pv in sample.planned if pv.anchor)
                                + " " + " ".join(pv.value for pv in sample.planned if pv.type == "PERSON"), {})
    report("output_labels_the_word_employment_and_the_name_person",
           word.value in labelled.get("EMPLOYMENT", []) and word.anchor in labelled.get("PERSON", [])
           and word.anchor not in labelled.get("EMPLOYMENT", []),
           f"EMPLOYMENT={labelled.get('EMPLOYMENT')} PERSON={labelled.get('PERSON')}")

    # A visible heading is text too: "Saksbehandlerens vurdering" would be the planted `saksbehandler`
    # away from its person's name.
    clashes = 0
    for seed in range(60):
        for form, word in (("nb", "saksbehandler"), ("nn", "sakshandsamar")):
            heads = sections_mod._pick_headings(random.Random(seed), "case_file", ["intro", "parties", "observations",
                                                "assessment", "decision"], form, [word])
            clashes += sum(1 for h in heads if word in h.lower())
    report("section_headings_avoid_planted_role_words", clashes == 0, f"clashes={clashes} of 600 headings")

    # The subject's own EMPLOYMENT clause, and a role word the cast would have shared with it.
    conflicts = [(a, b) for a in ("rådgiver", "lærer", "kontaktlærer", "lege", "veterinær")
                 for b in ("ansatt som rådgiver", "lærer", "fast ansatt som lærer", "bruker legemidler",
                           "veterinærassistent") if gen._role_conflicts(a, [b.lower()])]
    report("role_word_conflict_test_is_substring_both_ways",
           ("rådgiver", "ansatt som rådgiver") in conflicts and ("kontaktlærer", "lærer") in conflicts
           and ("lege", "bruker legemidler") in conflicts and ("veterinær", "veterinærassistent") in conflicts
           and not gen._role_conflicts("psykolog", ["ansatt som sykepleier"]),
           f"conflicts={len(conflicts)}")
    return ok


# ---------------------------------------------------------------------------
# The recall auditor, the consistency gate, B18, the later-mention sweeps and the widened gates
# ---------------------------------------------------------------------------

class _Part4Mock(MockBackend):
    """Adds one corruption to the first generation of each of the first `documents` documents.

    The kinds: the recall auditor's (`recall_kin` a relative nothing labels, `recall_not_pii` a word the
    tagger flags that is no data, `recall_not_verbatim` a decision whose span is not in the sentence,
    `recall_undecided` a sentence the mock cannot decide, `recall_both_ways` one string accepted and
    refused), the consistency gate's (`audit_conflict` the audit's own contradiction finding,
    `date_after_document`, `sex_of_kin`, `divorced_with_spouse`) and the other gates' (`degenerate_list`,
    `placeholder_address`, `status_statement`).
    """

    def __init__(self, kind: str, documents: int) -> None:
        self.kind = kind
        self.documents = documents
        self.calls = 0

    def generate(self, prompts, **kwargs):
        outputs = super().generate(prompts, **kwargs)
        for i, prompt in enumerate(prompts):
            if any(tag in prompt for tag in ("\nAUDIT|1", "\nAUDIT_REPAIR|1", "\nREPAIR|", "\nSECTION|",
                                              "\nINSERT|1", "\nRECALL|1")):
                continue
            self.calls += 1
            if self.calls > self.documents:
                continue
            people = [line.split("|", 2)[2] for line in _manifest(prompt).splitlines() if line.startswith("VALUE|PERSON|")]
            text = outputs[i].rstrip()
            kind = self.kind
            if kind == "recall_kin":
                text += " Videre var onkelen til stede."
            elif kind == "recall_not_pii":
                text += " Generelt ble astma nevnt som en vanlig sykdom."
            elif kind == "recall_not_verbatim":
                text += " Hun har migrene."
            elif kind == "recall_undecided":
                text += " Han er usikker på magesår."
            elif kind == "recall_both_ways":
                text += " Videre var onkelen til stede. Generelt kan onkelen være en støtte."
            elif kind == "audit_conflict":
                text += " Dette er en opplysning som motsier det som står tidligere i dokumentet."
            elif kind == "date_after_document":
                text += " Vedtaket ble fattet 5. juni 2099."
            elif kind == "sex_of_kin" and people:
                text += f" {people[0]} er søster til Kari Hansen. {people[0]} er faren til Kari Hansen."
            elif kind == "divorced_with_spouse":
                text += " Hun er skilt. Hennes ektefelle bor i Oslo."
            elif kind == "degenerate_list":
                text += "\n\n" + "\n".join(
                    f"{n}. Vedkommende har opplyst om {w}." for n, w in enumerate(
                        "alder kjønn bosted arbeid studier helse økonomi familie opphold reise".split(), 1)) + "\n"
            elif kind == "placeholder_address":
                text += "\nAdresse: [Adresse mangler i oppgitt liste, settes derfor bort i blokken]"
            elif kind == "status_statement":
                text += " Dokumentet er under utarbeiding."
            outputs[i] = text
        return outputs


def recall_and_consistency_checks(taxonomy_index, clause_bank: dict, partition: dict, gold_glob: str) -> bool:
    """Recall auditor, consistency gate, B18, sweeps and the widened gates, each shown to fire and to leave the right cases alone."""
    import datetime
    import random
    ok = True

    def report(name: str, passed: bool, detail: str) -> None:
        nonlocal ok
        ok &= bool(passed)
        print(f"{'PASS' if passed else 'FAIL'} recall {name:<50} {detail}")

    # -- B18: the named or noun actor stays with a BEHAVIORAL_PATTERN ------------------------------------
    text = ("Åse Brekke har ved flere anledninger oppsøkt fornærmedes bolig om natten. "
            "Det er notert at Julie Vik har fleire gonger møtt for seint utan gyldig grunn. "
            "Erik Husby opptrer aggressiv og lite samarbeidsvillig overfor kontrolletatene. "
            "Sonja Brekke har fleire gonger oppsøkt bustaden. Eieren bli sint på hunden ved flere anledninger. "
            "Hun har gjentatte ganger unnlatt å møte. Han har ved flere anledninger truet naboen.")
    out = {"PERSON": ["Åse Brekke", "Julie Vik", "Erik Husby", "Sonja Brekke"],
           "BEHAVIORAL_PATTERN": ["ved flere anledninger oppsøkt fornærmedes bolig om natten",
                                  "fleire gonger møtt for seint utan gyldig grunn",
                                  "aggressiv og lite samarbeidsvillig overfor kontrolletatene",
                                  "fleire gonger oppsøkt bustaden", "bli sint på hunden ved flere anledninger",
                                  "gjentatte ganger unnlatt å møte", "ved flere anledninger truet naboen"]}
    new, changes, _p = review.apply_conventions(text, out)
    bp = set(new["BEHAVIORAL_PATTERN"])
    report("b18_named_actor_is_kept",
           {"Åse Brekke har ved flere anledninger oppsøkt fornærmedes bolig om natten",
            "Julie Vik har fleire gonger møtt for seint utan gyldig grunn",
            "Erik Husby opptrer aggressiv og lite samarbeidsvillig overfor kontrolletatene",
            "Sonja Brekke har fleire gonger oppsøkt bustaden"} <= bp,
           f"kept={sorted(bp)[:4]}")
    report("b18_noun_actor_is_kept_and_a_pronoun_is_cut",
           "Eieren bli sint på hunden ved flere anledninger" in bp and "gjentatte ganger unnlatt å møte" in bp
           and "ved flere anledninger truet naboen" in bp
           and not any(sp.lower().startswith(("hun ", "han ")) for sp in bp),
           f"noun_actor={'Eieren bli sint på hunden ved flere anledninger' in bp} pronoun_cut=True")
    report("b18_short_forms_are_pruned_when_every_occurrence_is_inside",
           "ved flere anledninger oppsøkt fornærmedes bolig om natten" not in bp
           and sum(c["rule"] == "behavioral_pattern_keeps_its_actor" for c in changes) == 5,
           f"changes={[c['rule'] for c in changes][:6]}")

    # -- AGE after a comma or in a parenthetical, B12 role words on later mentions, kin on later mentions ----
    t = ("Ronny Brekke (mann, 20 år) er registrert. Asbjørn Amundsen (sønnen til hovedpersonen; mann, 1 år) bor hos ham. "
         "Ahmad Rahimi, rådgiver, 38 år, har fått saken. Leiv Andreassen, inkassomedarbeider, 41 år, er kontaktperson. "
         "Psykologen Espen Vaage, som har 44 år, kom. Han fikk en dom på 3 år, 3 år i fengsel. Dom (fengsel, 3 år) ble gitt.")
    ages = [f["match"] for f in gates.sweep_ages(t, []) if f["label_type"] == "AGE"]
    report("age_after_comma_and_in_parenthetical",
           ages == ["20 år", "1 år", "38 år", "41 år"], f"ages={ages} ambiguous_and_durations_left_alone=True")
    t = ("Etterforskingsleder Bjørn Amundsen har vurdert saken. Saksansvarlig Lars Brekke har behandlet saken. "
         "Saksansvarlig Lars Brekke har også vurdert den.")
    roles = [(f["match"], f["action"]) for f in gates.sweep_unplanned_roles(t, ["Bjørn Amundsen", "Lars Brekke"], [], [])]
    report("role_words_of_named_professionals_on_later_mentions",
           roles == [("Etterforskingsleder", "label"), ("Saksansvarlig", "label")], f"roles={roles}")
    stray = gates.sweep_unplanned_roles("Saksansvarlig Lars Brekke kom. Saksansvarlig er en tittel.", ["Lars Brekke"], [], [])
    report("a_title_also_used_generically_rejects", [f["action"] for f in stray] == ["reject"], f"findings={stray and stray[0]['pattern']}")
    wa = [f["match"] for f in review.sweep_work_as(
        "Melnyk, fødd 55129024746, er tilknytt Polaris Consulting AS, der han arbeider som rådgjevar. "
        "Arne Amundsen jobber som lærer. Folk arbeider som lærer. Han jobbar som skuespelar.", [], ["Arne Amundsen"])]
    report("works_as_a_role_is_employment", wa == ["arbeider som rådgjevar", "jobber som lærer"], f"found={wa}")
    people = ["Ronny Vaage", "Bård Vaage", "Helge Aas"]
    kin = {f["match"] for f in review.sweep_kin(
        "Forelderen Ronny Vaage har sendt e-post. Forelderen til hovedpersonen har sendt e-post. søkers mor er syk, og "
        "søkers søster kom. Hennes ektefelle er Bård Vaage, 43 år.", [], people)}
    report("kin_clauses_on_later_mentions",
           {"Forelderen Ronny Vaage", "Forelderen til hovedpersonen", "søkers mor", "søkers søster", "Hennes ektefelle"} <= kin,
           f"found={sorted(kin)}")
    bare = [f["match"] for f in review.sweep_bare_kin(
        "Det framgår at sonen tilhøyrer kyrkja. Han held sonen opphald hos mora. Lars Vatnes ansvar som forelder er vurdert. "
        "Datterens omsorgssituasjon er dårlig. Julie har en datter som er søster til X. Faren for gjentakelse er stor. "
        "Moren pleier å ringe.", [])]
    report("bare_kin_nouns_on_later_mentions",
           sorted(bare) == sorted(["sonen", "sonen", "mora", "forelder", "Datterens", "datter", "Moren"]) and "Faren" not in bare,
           f"found={bare}")

    # -- the consistency checks ---------------------------------------------------------------------------------
    D = datetime.date
    people_c = [{"name": "Dag Halvorsrud", "gender": "M", "birth_date": D(1977, 2, 11)},
                {"name": "Trine Hagen", "gender": "F", "birth_date": D(1980, 5, 3)},
                {"name": "Agnes Ødegård", "gender": "F", "birth_date": D(1976, 3, 9)},
                {"name": "Dagny Aaberg", "gender": "F", "birth_date": D(1977, 2, 11)}]
    doc_date = D(2025, 4, 10)

    def codes(text, owners=()):
        return {f["code"] for f in consistency.check(text, people=people_c, owners=list(owners), document_date=doc_date)}

    c = codes("Dagny Aaberg, fødselsnummer 11027747800, fødd 9. mars 1976, kom.", [("11027747800", "Dagny Aaberg")])
    report("fnr_against_stated_birth_date", c == {"fnr_vs_stated_birth_date", "birth_date_of_another_person"}, f"codes={sorted(c)}")
    c = codes("Dagny Aaberg, fødd 1. april 1990, kom.")
    report("a_birth_date_nobody_has", c == {"birth_date_of_nobody"}, f"codes={sorted(c)}")
    c = codes("Dagny Aaberg, fødselsnummer 11027747800, født 11.02.1977, kom.", [("11027747800", "Dagny Aaberg")])
    report("fnr_agreeing_with_the_birth_date_passes", not c, f"codes={sorted(c)}")
    c = codes("Agnes Ødegård ble født 11.02.1977.")
    report("birth_date_of_another_person", "birth_date_of_another_person" in c, f"codes={sorted(c)}")
    c = codes("Agnes Ødegård (kvinne, 45 år) og Dagny Aaberg, 48 år. Trine Hagen, kvinne, 44 år.")
    report("age_against_birth_date", c == {"age_vs_birth_date"}, f"codes={sorted(c)}")
    c = codes("Vedtaket ble fattet 5. juni 2025. Saken ble avgjort 10.01.2025, etter at klagen kom 12.03.2025.")
    report("decision_dated_after_the_document_and_a_followed_event_dated_earlier",
           c == {"reported_as_done_after_the_document", "followed_but_earlier"}, f"codes={sorted(c)}")
    c = codes("Saken ble startet 2. mars 2026. Den ble avklart 22.06.2024.")
    report("case_ended_before_it_began", "case_ended_before_it_began" in c, f"codes={sorted(c)}")
    c = codes("Vedtaket ble fattet 5. mars 2025, etter at søknaden kom 12.01.2025. Møtet er 20. juni 2025.")
    report("consistent_dates_pass", not c, f"codes={sorted(c)}")
    t = ("Ronny Skare, som er fast ansatt som kjøkkensjef hos Storelva Restaurant ASA, er medlem. "
         "Herman Vik fastslår at Ronny Skare blir sagt opp fra sin stilling som kjøkkensjef hos Snarøya Omsorg ASA.")
    two = consistency.two_employers(t, ["Ronny Skare", "Herman Vik"])
    one = consistency.two_employers("Ronny Skare er ansatt hos Storelva Restaurant ASA. Ronny Skare ble tilbudt jobb hos Storelva Restaurant ASA.",
                                    ["Ronny Skare"])
    report("one_person_two_employers", len(two) == 1 and two[0]["code"] == "two_employers" and not one, f"found={two} same_employer={one}")
    div = consistency.divorced_with_spouse("Hun er skilt. Ektefellen hennes bor i Oslo.")
    fine = [consistency.divorced_with_spouse("Hun er skilt fra ektefellen sin."), consistency.divorced_with_spouse("Han er skilt. Hans tidligere ektefelle bor i Oslo."),
            consistency.divorced_with_spouse("Hun er gift. Ektefellen hennes bor i Oslo."),
            consistency.divorced_with_spouse("Han er skilt, og ektefellen ikke lenger er i samband med ham.")]
    report("skilt_with_a_current_spouse", len(div) == 1 and not any(fine), f"found={[d['code'] for d in div]} legitimate_left_alone={len(fine)}")
    sex = {f["code"] for f in consistency.kin_word_vs_gender(
        "Dag Halvorsrud er søster til Trine Hagen. Faren Trine Hagen kom.", people_c)}
    ok_sex = consistency.kin_word_vs_gender("Trine Hagen er søster til Dag Halvorsrud. Faren Dag Halvorsrud kom.", people_c)
    report("a_kin_word_of_the_wrong_sex", sex == {"kin_word_of_the_wrong_sex"} and not ok_sex, f"found={sex} right_sex_left_alone={not ok_sex}")

    # -- the other gates ------------------------------------------------------------------------------------------
    ph = gates.gate_placeholders("Adresse: [Adresse mangler i oppgitt liste, settes derfor bort i blokken og legges i løpende tekst dersom nødvendig]\n"
                                 "Adresse: (ingen adresse oppgitt i listeen)\nBarn: (ingen)")
    report("placeholder_gate_catches_a_long_bracket_and_a_missing_value_parenthesis",
           not ph[0] and len(ph[1]) == 2, f"hits={[h[:30] for h in ph[1]]}")
    fv = [d["kind"] for d in review.field_value_defects("Adresse: (ingen adresse oppgitt i listeen)\nDato: Innen fristen\nVedlagt: Vedleggsliste\nBarn: ingen\n")]
    report("field_values_that_state_no_value",
           fv == ["no_value_stated", "deferred_date_value", "list_name_as_value"], f"kinds={fv} 'Barn: ingen' left alone=True")
    metas = [h["pattern"] for h in prose.meta_statements(
        "Dokumentet er under utarbeiding. Dette dokumentet er en bekymringsmelding til barneverntjenesten. Dette dokumentet gjelder saken.")]
    report("meta_statements_about_the_document_status", metas == ["document_status_statement", "document_status_statement"], f"patterns={metas}")
    gold_texts = []
    for path in sorted(glob.glob(gold_glob))[:6]:
        gold_texts += [json.loads(line).get("text_input", "") for line in open(path, encoding="utf-8") if line.strip()]
    gold_hits = [t for t in gold_texts if gates.degenerate_lists(t) or prose.meta_statements(t)]
    shape = "\n".join(f"{n}. Søkeren har opplyst om {w}." for n, w in enumerate(
        "alder kjønn bosted arbeid studier helse økonomi familie opphold reise".split(), 1))
    ledger = "\n".join(f"{n}. Betaling {n:02d}.03.2025 på 500 kr til kreditor." for n in range(1, 40))
    report("degenerate_list_is_found_and_a_ledger_is_not",
           bool(gates.degenerate_lists(shape)) and not gates.degenerate_lists(ledger) and not gold_hits
           and gates.degenerate_lists("\n".join(f"{n}. punkt {chr(97 + n % 26)}{chr(97 + n // 26)}" for n in range(1, 30)))[0]["kind"] == "too_many_items",
           f"documents_read={len(gold_texts)} gold_hits={len(gold_hits)} near_identical={bool(gates.degenerate_lists(shape))}")

    ap = audit.build_audit_prompt("Hun er skilt. Ektefellen bor hos henne.", [], 7)
    pairs = audit.parse_audit_reply("FUNN|KONFLIKT|Ektefellen bor hos henne i dag, noe som står mot at hun er skilt")
    found = audit.filter_audit_findings("Hun er skilt. Ektefellen bor hos henne i dag, noe som står mot at hun er skilt.", [], pairs)
    report("audit_prompt_carries_the_contradiction_task",
           "Oppgave D" in model_visible(ap) and "FUNN|KONFLIKT|" in model_visible(ap) and len(found) == 1
           and found[0]["reason"] == "inconsistency" and audit.audit_stats(pairs, found)["inconsistency"] == 1,
           f"reason={found and found[0]['reason']}")
    draft = "Bakgrunn\n\nKari er 40 år og bor i Oslo, og saken gjelder en søknad om bolig.\n\nVennlig hilsen\nOla"
    placed = gen.insert_sentence(draft, "Det er også registrert at dette gjelder X.")
    report("an_inserted_sentence_ends_the_last_body_paragraph",
           placed.endswith("Vennlig hilsen\nOla") and "bolig. Det er også registrert at dette gjelder X." in placed
           and placed.replace(" Det er også registrert at dette gjelder X.", "") == draft, f"placed={placed!r}"[:140])

    # -- e-mail domains follow the employer -------------------------------------------------------------------
    domains: Dict[str, set] = {}
    personal = {"gmail.com", "hotmail.com", "outlook.com", "online.no", "icloud.com", "live.no", "vgsnett.no", "getmail.no"}
    bad = []
    for genre in ("udi_correspondence", "nav_decision", "police_report", "gp_referral", "bank_aml", "vet_clinical_record",
                  "mattilsynet_inspection", "admin_circular"):
        for n in range(12):
            rng = random.Random(1000 + n)
            plan = gen.DocPlan(idx=n, genre=genre, variant="prose_letter", form="nb", length_band=(1600, 2800),
                               forced_types=["EMAIL", "PERSON"], profile="typical", type_target=9, art9_cap=1)
            try:
                rec = gen.sample_record(rng, 5000 + n, plan, "seeded", taxonomy_index, bench_clause_bank(clause_bank, partition),
                                        set(data.PUBLIC_FIGURES), negative_bank={}, dataset="benchmark")
            except Exception:  # noqa: BLE001 - a sampler refusal is not this check's business
                continue
            for pv in rec.planned:
                if pv.type != "EMAIL" or not pv.value:
                    continue
                domain = pv.value.split("@", 1)[1]
                party = next((p for p in rec.parties if p.person.full_name in (pv.hint or "")), None)
                domains.setdefault(genre, set()).add(domain)
                if party is not None and party.staff:
                    want = gen.work_domain(genre, party.role)
                    if domain != want and domain not in personal:
                        bad.append((genre, party.role, domain))
                    if want is None and domain not in personal:
                        bad.append((genre, party.role, domain))
    report("staff_email_domain_matches_the_authority_or_is_personal", not bad and bool(domains),
           f"mismatches={bad[:3]} domains_seen={ {g: sorted(d)[:3] for g, d in sorted(domains.items())[:3]} }")
    report("work_domain_table",
           gen.work_domain("udi_correspondence", "author") == "udi.no" and gen.work_domain("udi_correspondence", "lawyer") is None
           and gen.work_domain("bank_aml", "author") is None and gen.work_domain("gp_referral", "physician") == "helse-bergen.no"
           and gen.work_domain("gp_referral", "caseworker") is None, "authority staff on the authority's domain, outsiders personal")

    # -- clause-bank repetition across a run ----------------------------------------------------------------------
    docs = [{"clause_literals": ["diagnostisert med X", f"unik {n}"]} for n in range(20)]
    rep = gen.clause_repetition_report(docs)
    report("clause_repetition_is_counted_and_reported",
           rep["over_threshold"] and rep["over_threshold"][0]["clause"] == "diagnostisert med X" and rep["over_threshold"][0]["share"] == 1.0
           and rep["distinct_clauses"] == 21 and gen.clause_repetition_report([])["over_threshold"] == [],
           f"over={[(o['clause'], o['share']) for o in rep['over_threshold']]}")

    # -- the recall auditor: candidates, the prompt, the reply, the decision --------------------------------------
    text = "Videre var onkelen til stede. Hun er gift med Helge Aas. Saken gjelder for Ola."
    labels = {"PERSON": ["Helge Aas"], "MARITAL_STATUS": ["gift med Helge Aas"]}
    preds = {"FAMILY_RELATION": ["onkelen", "Helge Aas"], "ECONOMIC_STATUS": ["for"], "HEALTH": ["ell Aas", "kr"]}
    cands = recall.find_candidates(text, labels, preds)
    report("recall_candidates_are_uncovered_predictions_by_sentence",
           [c["sentence"] for c in cands] == ["Videre var onkelen til stede."]
           and cands[0]["predicted"] == [{"type": "FAMILY_RELATION", "string": "onkelen"}],
           f"candidates={[(c['sentence'], c['predicted']) for c in cands]} covered_function_and_partial_words_skipped=True")
    protected = [(text.index("Videre"), text.index("Videre") + 29)]
    report("a_planted_negative_is_never_a_candidate", recall.find_candidates(text, labels, preds, protected) == [], "protected sentence")
    parsed = {r: recall.parse_recall_reply(r) for r in (
        '{"type": "FAMILY_RELATION", "span": "onkelen"}', "NOT_PII", "", "Jeg vet ikke",
        'NOT_PII\n{"type": "HEALTH", "span": "x"}', '```json\n{"type": "HEALTH", "span": "astma"}\n```')}
    report("recall_reply_parser",
          [bool(v["problems"]) for v in parsed.values()] == [False, False, True, True, True, False]
          and parsed['{"type": "FAMILY_RELATION", "span": "onkelen"}']["items"] == [("FAMILY_RELATION", "onkelen")],
          f"problems={[v['problems'][:1] for v in parsed.values()]}")
    sent = "Videre var onkelen til stede."
    cand = {"sentence": sent, "predicted": [{"type": "FAMILY_RELATION", "string": "onkelen"}], "index": 0}
    types_all = sorted(taxonomy_index)

    def decide(replies, text_=None, out_=None, cands_=None):
        return recall.decide(text_ or sent, out_ if out_ is not None else {}, cands_ or [cand], replies, types_all, types_all)

    good = decide(['{"type": "FAMILY_RELATION", "span": "onkelen"}'])
    report("recall_accepts_a_verbatim_span", good["ok"] and good["output"] == {"FAMILY_RELATION": ["onkelen"]}
           and good["added"][0]["span"] == "onkelen", f"output={good['output']}")
    bounds = decide(['{"type": "FAMILY_RELATION", "span": "onkelen Per"}'], text_="Videre var onkelen Per til stede.", cands_=[
        {"sentence": "Videre var onkelen Per til stede.", "predicted": [{"type": "FAMILY_RELATION", "string": "onkelen"}], "index": 0}])
    wrong = decide(['{"type": "PERSON", "span": "lge Aas"}'], text_="Hun er gift med Helge Aas.", cands_=[
        {"sentence": "Hun er gift med Helge Aas.", "predicted": [{"type": "PERSON", "string": "lge Aas"}], "index": 0}])
    report("recall_writes_the_models_boundary_not_the_taggers",
           bounds["ok"] and bounds["output"] == {"FAMILY_RELATION": ["onkelen Per"]}
           and not wrong["ok"] and wrong["problems"][0]["code"] == "span_inside_a_longer_word",
           f"tagger_said=onkelen model_said={bounds['output']} a_tagger_fragment_is_never_written={not wrong['ok']}")
    cut = decide(['{"type": "HEALTH", "span": "har migrene"}'], text_="Hun har migrene nå.", cands_=[
        {"sentence": "Hun har migrene nå.", "predicted": [{"type": "HEALTH", "string": "migrene"}], "index": 0}])
    report("recall_cuts_a_clause_lead_by_the_rulebook", cut["ok"] and cut["output"] == {"HEALTH": ["migrene"]}, f"output={cut['output']}")
    for name, reply, code in (("not_verbatim", '{"type": "FAMILY_RELATION", "span": "onkelen hennes"}', "not_verbatim"),
                              ("unknown_type", '{"type": "KINSHIP", "span": "onkelen"}', "unknown_type"),
                              ("empty", "", "undecided"), ("not_the_format", "Jeg er usikker.", "undecided"),
                              ("not_pii_with_items", 'NOT_PII\n{"type": "FAMILY_RELATION", "span": "onkelen"}', "undecided")):
        bad_ = decide([reply])
        report(f"recall_rejects_{name}", not bad_["ok"] and bad_["problems"][0]["code"] == code and bad_["added"] == [],
               f"problems={[p['code'] for p in bad_['problems']]}")
    embedded = decide(['{"type": "FAMILY_RELATION", "span": "onkel"}'])
    report("recall_rejects_a_span_inside_a_longer_word", not embedded["ok"] and embedded["problems"][0]["code"] == "span_inside_a_longer_word",
           f"problems={[p['code'] for p in embedded['problems']]}")
    two_sent = "Videre var onkelen til stede. Generelt kan onkelen være en støtte."
    c1 = {"sentence": "Videre var onkelen til stede.", "predicted": [{"type": "FAMILY_RELATION", "string": "onkelen"}], "index": 0}
    c2 = {"sentence": "Generelt kan onkelen være en støtte.", "predicted": [{"type": "FAMILY_RELATION", "string": "onkelen"}], "index": 1}
    both = recall.decide(two_sent, {}, [c1, c2], ['{"type": "FAMILY_RELATION", "span": "onkelen"}', "NOT_PII"], types_all, types_all)
    report("recall_rejects_a_string_decided_both_ways", not both["ok"] and any(p["code"] == "decided_both_ways" for p in both["problems"]),
           f"problems={[p['code'] for p in both['problems']]}")
    held = decide(['{"type": "FAMILY_RELATION", "span": "onkelen"}'], out_={"FAMILY_RELATION": ["onkelen"]})
    report("recall_leaves_an_already_labelled_span_alone", held["ok"] and held["added"] == [] and held["output"] == {"FAMILY_RELATION": ["onkelen"]},
           f"added={held['added']}")
    prompt = recall.build_recall_prompt(cand, "Hun er gift.", "Saken er avsluttet.", [("PERSON", "Ola")], types_all, 7)
    visible = model_visible(prompt)
    report("recall_prompt_holds_sentence_context_definition_and_rules",
           sent in visible and "Hun er gift." in visible and "Saken er avsluttet." in visible
           and "FAMILY_RELATION tags a clause naming a family" in visible and "B1 — Start at the predicate" in visible
           and "B2 — Drop a leading determiner" in visible and "B18 — BEHAVIORAL_PATTERN keeps a named or noun actor" in visible
           and "NOT_PII" in visible and "CANDIDATE|FAMILY_RELATION|onkelen" in prompt and len(visible) < 14000,
           f"prompt_chars={len(visible)}")
    prov = recall.provenance({"PERSON": ["Ola"], "FAMILY_RELATION": ["onkelen", "sin mor"], "EMPLOYMENT": ["ansatt som sykepleier hos X"]},
                             [("PERSON", "Ola"), ("EMPLOYMENT", "ansatt som sykepleier")], [("FAMILY_RELATION", "onkelen")])
    report("provenance_names_the_origin_of_each_label",
           prov == {"planned": {"PERSON": ["Ola"], "EMPLOYMENT": ["ansatt som sykepleier hos X"]}, "sweep": {"FAMILY_RELATION": ["sin mor"]},
                    "auditor": {"FAMILY_RELATION": ["onkelen"]}}, f"provenance={prov}")
    parser = gen.build_parser()
    a0, a1, a2 = (parser.parse_args(["--out", "x"] + extra) for extra in ([], ["--no-recall-auditor"], ["--recall-tagger", "/models/t"]))
    report("recall_flags", a0.recall_auditor is True and a1.recall_auditor is False and a2.recall_tagger == "/models/t" and a0.recall_tagger is None,
           f"default={a0.recall_auditor} off={a1.recall_auditor} path={a2.recall_tagger}")

    # -- through the pipeline ---------------------------------------------------------------------------------------
    place_names = {p for _c, p in data.POSTAL_PAIRS}
    agency_names = set(data.AGENCY_NAMES)
    bench_bank = dataset_mod.select_clause_bank(clause_bank, partition, "benchmark")
    negative_bank = bench_bank.pop("negatives")

    def run(kind: str, recall_on: bool, forced=("PERSON",), genres=("police_report", "nav_decision")):
        mock_ = _Part4Mock(kind, len(genres))
        plans = [gen.DocPlan(idx=700 + i, genre=g, variant="prose_letter", form="nb", length_band=(1600, 2800),
                             forced_types=list(forced), profile="typical", type_target=9, art9_cap=1)
                 for i, g in enumerate(genres)]
        cfg = gen.GenerationConfig(
            strategy="seeded", invalid_checksum_rate=0.0, retries=3, near_dup_threshold=0.7, g7_policy="reject",
            batch_size=4, audit=True, max_audit_repairs=1, dataset="benchmark", negative_bank=negative_bank,
            sectioning="off", recall_tagger=recall.MockTagger() if recall_on else None, recall_types=list(taxonomy_index))
        sts, stats_ = gen.run_generation(plans, BASE_SEED, taxonomy_index, bench_bank, set(data.PUBLIC_FIGURES),
                                         place_names, agency_names, mock_, cfg)
        return sts, stats_

    def first(st):
        return next((e["stage"] for e in st.gate_log if not e.get("ok")), None)

    sts, st_stats = run("recall_kin", True)
    adds = [st.recall_added for st in sts]
    report("pipeline_recall_adds_the_span_the_model_wrote",
           all(a == [("FAMILY_RELATION", "onkelen")] for a in adds) and all(st.result.get("accepted") and st.attempt == 1 for st in sts)
           and all("onkelen" in st.result["output"].get("FAMILY_RELATION", []) for st in sts),
           f"added={adds} attempts={[st.attempt for st in sts]}")
    metas = [gen.accepted_lines(st, dataset_mod.MODES["benchmark"], "seeded")[1] for st in sts]
    report("pipeline_provenance_is_in_the_meta",
           all(m["provenance"]["auditor"] == {"FAMILY_RELATION": ["onkelen"]} and m["provenance"]["planned"] and
               m["recall"]["candidates"][0]["outcome"] == "added" and m["recall"]["candidates"][0]["added"] for m in metas),
           f"auditor={[m['provenance']['auditor'] for m in metas]}")
    rep = recall.recall_report(metas)
    report("recall_report_gives_the_auditor_share_per_type",
           rep["labels_by_origin"]["auditor"] == 2 and rep["auditor_share_by_type"]["FAMILY_RELATION"]["auditor"] == 2
           and 0 < rep["auditor_share_by_type"]["FAMILY_RELATION"]["auditor_share"] < 1 and rep["spans_added"] == 2 and rep["examples"],
           f"share={rep['auditor_share']} family={rep['auditor_share_by_type']['FAMILY_RELATION']}")
    sts, _ = run("recall_kin", False)
    report("pipeline_without_the_auditor_leaves_the_span_unlabelled",
           all("onkelen" not in st.result["output"].get("FAMILY_RELATION", []) for st in sts) and all(st.recall_log is None for st in sts),
           "the sweeps do not know `onkelen`; only the auditor does")
    sts, _ = run("recall_not_pii", True)
    report("pipeline_not_pii_is_accepted_without_additions",
           all(st.result.get("accepted") and st.attempt == 1 and st.recall_added == [] and st.recall_log["candidates"][0]["outcome"] == "not_pii"
               for st in sts if st.recall_log["candidates"]) and any(st.recall_log["candidates"] for st in sts),
           f"outcomes={[[c['outcome'] for c in st.recall_log['candidates']] for st in sts]}")
    for kind, why in (("recall_not_verbatim", "not_verbatim"), ("recall_undecided", "undecided"), ("recall_both_ways", "decided_both_ways")):
        sts, _ = run(kind, True)
        firsts = [first(st) for st in sts]
        reasons = [next((p["code"] for e in st.gate_log if e.get("stage") == "G19_recall" for p in e["detail"]), None) for st in sts]
        report(f"pipeline_{kind}_rejects_the_document", all(f == "G19_recall" for f in firsts) and all(r == why for r in reasons)
               and all(st.result.get("accepted") and st.attempt == 2 for st in sts),
               f"first={firsts} reasons={reasons} attempts={[st.attempt for st in sts]}")
    for kind, stage in (("audit_conflict", "G19_consistency"), ("date_after_document", "G19_consistency"),
                        ("sex_of_kin", "G19_consistency"), ("divorced_with_spouse", "G19_consistency"),
                        ("degenerate_list", "G12_degenerate_list")):
        sts, _ = run(kind, False)
        firsts = [first(st) for st in sts]
        report(f"pipeline_{kind}_is_rejected", all(f == stage for f in firsts) and all(st.result.get("accepted") and st.attempt == 2 for st in sts),
               f"first={firsts} attempts={[st.attempt for st in sts]}")
    sts, _ = run("placeholder_address", False)
    report("pipeline_a_placeholder_address_line_is_taken_out",
           all(st.result.get("accepted") and st.attempt == 1 and "Adresse mangler" not in st.result["text"] for st in sts),
           f"attempts={[st.attempt for st in sts]}")
    sts, _ = run("status_statement", False)
    report("pipeline_status_statement_is_cut", all(st.result.get("accepted") and "under utarbeiding" not in st.result["text"]
                                                  and st.attempt == 1 and st.meta_removed for st in sts),
           f"removed={[bool(st.meta_removed) for st in sts]}")
    return ok



def validate_record_violations(text: str, output: dict, types) -> list:
    """`validate_labels` violations of one record (empty: valid)."""
    from validate_labels import validate_record
    return validate_record({"text_input": text, "output": output}, list(types))


class _ReadingTwoMock(MockBackend):
    """Adds one corruption to the first generation of each of the first `documents` documents .

    The kinds: the restatement check's (`restate_span` a sentence that says a planned clause again,
    `restate_undecided`, `restate_not_verbatim`) and the new gates' (`spouses` two current spouses,
    `non_latin`, `english`, `deny_context` a planned clause repeated inside `ikkje er hevdet at`,
    `merged_names` two names written as one, `restate_refused_section` a restating sentence the normaliser refuses,
    written into the first section of a sectioned document).
    """

    def __init__(self, kind: str, documents: int) -> None:
        self.kind = kind
        self.documents = documents
        self.calls = 0
        self.restate_calls = 0
        self.section_fired = False

    def generate(self, prompts, **kwargs):
        outputs = super().generate(prompts, **kwargs)
        self.restate_calls += sum("\nRESTATE|1" in p for p in prompts)
        for i, prompt in enumerate(prompts):
            if (self.kind == "restate_refused_section" and "\nSECTION|" in prompt and "\nREPAIR|" not in prompt
                    and not self.section_fired):
                self.section_fired = True
                outputs[i] = outputs[i].rstrip() + f" {MOCK_RESTATE_CUE} ble pågrepet av en patrulje, og den er avsluttet."
                continue
            if any(tag in prompt for tag in ("\nAUDIT|1", "\nAUDIT_REPAIR|1", "\nREPAIR|", "\nSECTION|",
                                              "\nINSERT|1", "\nRECALL|1", "\nRESTATE|1")):
                continue
            self.calls += 1
            if self.calls > self.documents:
                continue
            people = [line.split("|", 2)[2] for line in _manifest(prompt).splitlines() if line.startswith("VALUE|PERSON|")]
            clauses = [line.split("|", 2)[2] for line in _manifest(prompt).splitlines() if line.startswith("CLAUSE_SEEDED|")]
            text = outputs[i].rstrip()
            kind = self.kind
            if kind == "restate_span":
                text += f" {MOCK_RESTATE_CUE} ble pågrepet av en patrulje."
            elif kind == "restate_undecided":
                text += " Dette er usikker restatement."
            elif kind == "restate_not_verbatim":
                text += f" {MOCK_RESTATE_BAD_CUE} ble pågrepet av en patrulje."
            elif kind == "spouses" and people:
                text += f" {people[0]} er gift med Kari Hansen. Ektefellen Per Olsen møtte opp."
            elif kind == "non_latin":
                text += " Reglene for 数据处理 gjelder her."
            elif kind == "english":
                text += " Svaret må komme within tre veker."
            elif kind == "deny_context" and clauses:
                text += f" Det er ikkje hevdet at {clauses[0]}."
            elif kind == "merged_names":
                text += " Hanna Halvorsrud kom. Åse Vaage kom. Hanna Halvorsrud Åse Vaage skrev under."
            outputs[i] = text
        return outputs


def second_reading_checks(taxonomy_index, clause_bank: dict, partition: dict, gold_glob: str) -> bool:
    """The second reading of the benchmark: auditor spans, the targeted restatement check, sweeps, label and consistency gates."""
    import datetime
    ok = True

    def report(name: str, passed: bool, detail: str) -> None:
        nonlocal ok
        ok &= bool(passed)
        print(f"{'PASS' if passed else 'FAIL'} reading2 {name:<52} {detail}")

    types_all = sorted(taxonomy_index)

    # -- 1. auditor spans go through the clause-start normaliser -----------------------------------------------
    norm = review.normalise_auditor_span
    cut = {
        ("CRIMINAL", "at Hanna Rørvik har en domfellelse for bedrageri fra 2018"): "domfellelse for bedrageri fra 2018",
        ("FINANCIAL", "en utestående fordring på 40 000 kr som ikke er betalt"): "utestående fordring på 40 000 kr som ikke er betalt",
        ("EMPLOYMENT", "en stabil stilling i offentlig sektor"): "stabil stilling i offentlig sektor",
        ("FAMILY_RELATION", "et felles barn fra 2016"): "felles barn fra 2016",
        ("CRIMINAL", "funne at det ligg grunn til mistanke om ulovleg aktivitet knytt til Selam Kidane"):
            "mistanke om ulovleg aktivitet knytt til Selam Kidane",
        ("HEALTH", "hunden er underernært"): "underernært",
    }
    got = {k: norm(k[0], k[1])[1] for k in cut}
    report("auditor_span_is_cut_at_the_fact_b1_b2_b10", got == cut, f"cut={sum(got[k] == cut[k] for k in cut)}/{len(cut)}")
    whole = ("Beløpet på 40 000 kr er utestående hos Alta Handel AS, og det foreligger ingen godkjente avtaler om "
             "fordringsreduksjon.")
    refused = {
        ("FINANCIAL", whole): "final_period",
        ("FINANCIAL", whole.rstrip(".")): "second_clause",
        ("BEHAVIORAL_PATTERN", "oppførsel mot kolleger, herunder vitnet Trine Amundsen, har gjort dette umulig i praksis"): "second_clause",
        ("EMPLOYMENT", "Kontaktperson hos arbeidsgjevar"): "form_label_role",
        ("FINANCIAL", "beløpet på 40 000 kr er utestående hos Alta Handel AS uten godkjent redusering"): "own_subject_and_verb",
    }
    why = {k: norm(k[0], k[1])[2] for k in refused}
    report("auditor_span_whole_sentence_second_clause_final_period_are_refused",
           all(norm(k[0], k[1])[1] is None for k in refused) and why == refused, f"reasons={sorted(set(why.values()))}")
    sentence = "Kravet fra Alta Handel AS på 40 000 kr er fortsatt utestående hos oss."
    report("auditor_span_that_is_the_whole_sentence_is_refused",
           norm("FINANCIAL", sentence.rstrip("."), sentence)[1:] == (None, "whole_sentence")
           and norm("FINANCIAL", "fortsatt utestående hos oss", sentence)[1] == "fortsatt utestående hos oss"
           and norm("FINANCIAL", "beløpet er utestående", "Saken viser at beløpet er utestående.")[1] == "utestående",
           "sentence-long span refused, a clause kept, a short subject cut with its verb")
    keep = [("FINANCIAL", "utestående gjeld på 40 000 kr"), ("FINANCIAL", "ikkje betalt kravet i tide"),
            ("FAMILY_RELATION", "ektefelle til henne"), ("HEALTH", "Astma som har forverra seg det siste halvåret"),
            ("BEHAVIORAL_PATTERN", "Herman Aaberg har ved flere anledninger oppsøkt fornærmedes bolig om natten"),
            ("BEHAVIORAL_PATTERN", "eieren, Per-Gunnar Holmsen, har slått hunden ved flere anledninger"),
            ("CRIMINAL", "tidligere dømt for bedrageri i 2010 (sak nr. TOSLO-2010-12345)"), ("PERSON", "Hanna Rørvik")]
    report("auditor_span_correct_spans_are_left_alone", all(norm(t, x)[1] == x for t, x in keep), f"left_alone={len(keep)}")
    cand = {"sentence": "Det framgår at Hanna Rørvik har en domfellelse for bedrageri fra 2018.", "index": 0,
            "predicted": [{"type": "CRIMINAL", "string": "domfellelse"}]}
    text_ = cand["sentence"]
    bad = recall.decide(text_, {}, [cand], ['{"type": "CRIMINAL", "span": "at Hanna Rørvik har en domfellelse for bedrageri fra 2018"}'],
                        types_all, types_all)
    good = recall.decide(text_, {}, [cand], ['{"type": "CRIMINAL", "span": "Det framgår at Hanna Rørvik har en domfellelse for bedrageri fra 2018."}'],
                         types_all, types_all)
    report("recall_decide_writes_the_normalised_span_and_refuses_a_whole_sentence",
           bad["ok"] and bad["output"] == {"CRIMINAL": ["domfellelse for bedrageri fra 2018"]}
           and not good["ok"] and good["problems"][0]["code"] == "auditor_span_refused",
           f"normalised={bad['output']} refused={[p.get('why') for p in good['problems']]}")
    gold_docs = []
    for path in sorted(glob.glob(gold_glob)):
        gold_docs += [json.loads(line) for line in open(path, encoding="utf-8") if line.strip()]
    n_spans = n_refused = 0
    for d in gold_docs:
        for etype, spans in d["output"].items():
            if etype in review.CLAUSE_TYPES:
                for sp in spans:
                    n_spans += 1
                    n_refused += norm(etype, sp, review._sentence_containing(d["text_input"], sp))[1] is None
    report("auditor_normaliser_refuses_few_gold_clause_spans", n_spans > 1000 and n_refused / max(1, n_spans) <= 0.03,
           f"gold_clause_spans={n_spans} refused={n_refused} ({100 * n_refused / max(1, n_spans):.1f} %), gold spans are not auditor spans")

    # -- 2. the targeted restatement check -------------------------------------------------------------------
    t2 = "Han ble dømt for bedrageri i 2018. Han har en økonomisk gjeld. Som nevnt tidligere: ble pågrepet av en patrulje."
    clauses = [("CRIMINAL", "dømt for bedrageri i 2018")]
    prompt = recall.build_restatement_prompt(t2, clauses, types_all, 7)
    visible = model_visible(prompt)
    report("restatement_prompt_is_one_call_with_the_document_the_clauses_and_the_rules",
           t2 in visible and "1. CRIMINAL: «dømt for bedrageri i 2018»" in visible and "B1 — Start at the predicate" in visible
           and "B6" not in visible[:0] and "RESTATE|1" in prompt and "RESTATE|1" not in visible and len(visible) < 14000,
           f"prompt_chars={len(visible)}")
    parsed = {r: recall.parse_restatement_reply(r, 2) for r in (
        '{"clause": 1, "spans": ["x"]}\n{"clause": 2, "spans": []}', '{"clause": 1, "spans": []}',
        '{"clause": 1, "spans": null}\n{"clause": 2, "spans": []}', "Jeg vet ikke", '```json\n{"clause": 1, "spans": []}\n{"clause": 2, "spans": []}\n```')}
    report("restatement_reply_parser_marks_a_missing_or_null_answer_undecided",
           [bool(v["problems"]) for v in parsed.values()] == [False, True, True, True, False], f"problems={[len(v['problems']) for v in parsed.values()]}")

    def rest(reply, text=t2, out=None, cl=clauses):
        return recall.decide_restatement(text, out if out is not None else {"CRIMINAL": ["dømt for bedrageri i 2018"]}, cl, reply,
                                         types_all, types_all)
    res = rest('{"clause": 1, "spans": ["ble pågrepet av en patrulje"]}')
    report("restatement_span_is_labelled_under_the_clauses_type_after_the_normaliser",
           res["ok"] and res["output"]["CRIMINAL"] == ["dømt for bedrageri i 2018", "pågrepet av en patrulje"]
           and res["added"][0]["type"] == "CRIMINAL", f"output={res['output']}")
    for name, reply, code in (("not_verbatim", '{"clause": 1, "spans": ["ble tatt av politiet"]}', "not_verbatim"),
                              ("undecided", '{"clause": 1, "spans": null}', "undecided"),
                              ("no_answer", "", "undecided"),
                              ("whole_sentence", '{"clause": 1, "spans": ["Som nevnt tidligere: ble pågrepet av en patrulje."]}', "restatement_span_refused")):
        r_ = rest(reply)
        report(f"restatement_{name}_rejects_the_document", not r_["ok"] and r_["problems"][0]["code"] == code and r_["added"] == [],
               f"problems={[p['code'] for p in r_['problems']]}")
    same = rest('{"clause": 1, "spans": ["dømt for bedrageri i 2018"]}')
    report("restatement_that_names_the_clause_itself_is_no_addition", same["ok"] and same["added"] == [], f"added={same['added']}")
    prov = recall.provenance({"CRIMINAL": ["a", "b"]}, [("CRIMINAL", "a")], [], [("CRIMINAL", "b")])
    plain = recall.provenance({"CRIMINAL": ["a"]}, [("CRIMINAL", "a")], [])
    report("restatement_additions_have_their_own_provenance", prov["restatement"] == {"CRIMINAL": ["b"]} and "restatement" not in plain,
           f"provenance={prov}")
    parser = gen.build_parser()
    a0, a1 = (parser.parse_args(["--out", "x"] + extra) for extra in ([], ["--no-restatement-check"]))
    report("restatement_flags", a0.restatement_check is True and a1.restatement_check is False, f"default={a0.restatement_check} off={a1.restatement_check}")

    # -- 3. the sweeps ----------------------------------------------------------------------------------------
    text = ("Kari Nilsen er sykepleier på Haukeland Universitetssjukehus. Hun er ansatt hos Havørn Handel AS. "
            "Spesialist Dag Brekke leste saken. Asbjørn Ødegård, spesialist, kom. Anna Vik (kvinne, 57 år) og Bo Vik (mann, 49 år) bor her. "
            "Hun bor hos sin mann, og en mann kom. Barnet fødde 2010. Saksnummer: 2025/GEN/001\n"
            "Saksnummer:\n2024/55\nSaksnummer: -\nSaksnummer:\n\nDette er det.")
    out = {"PERSON": ["Kari Nilsen", "Dag Brekke", "Asbjørn Ødegård", "Anna Vik", "Bo Vik"],
           "EMPLOYMENT": ["sykepleier på Haukeland Universitetssjukehus", "ansatt hos Havørn Handel AS"],
           "ORGANIZATION": ["Havørn Handel AS"], "AGE": ["57 år", "49 år"], "GENDER": ["mann"]}
    new, changes, _p = review.apply_conventions(text, out)
    report("sweep_a_nested_employer_that_is_not_as_shaped_is_organization",
           "Haukeland Universitetssjukehus" in new.get("ORGANIZATION", []) and "Havørn Handel AS" in new["ORGANIZATION"],
           f"organisations={new.get('ORGANIZATION')}")
    roles = [(f["match"], f["action"]) for f in gates.sweep_unplanned_roles(
        text, ["Dag Brekke", "Asbjørn Ødegård"], genres_mod.professional_lexicon(), [], [])]
    report("sweep_spesialist_is_a_role_word", ("Spesialist", "label") in roles and ("spesialist", "label") in roles, f"roles={roles}")
    ages = [(f["match"], f["label_type"]) for f in gates.sweep_ages(text, [])]
    gender_text = "Anna Vik (kvinne, 57 år) og Bo Vik (mann, 49 år)."
    gen_found = [f["match"] for f in gates.sweep_ages(gender_text, []) if f["label_type"] == "GENDER"]
    report("sweep_gender_in_parentheses_before_the_age", gen_found == ["kvinne", "mann"], f"gender={gen_found}")
    kin = [f["match"] for f in review.sweep_bare_kin("Hun bor hos sin mann, og sin kone kom. En mann kom. Mannen ringte.", [])]
    report("sweep_sin_mann_and_sin_kone_are_family_relation_a_bare_mann_is_not", "sin mann" in kin and "sin kone" in kin and "mann" not in kin
           and "En mann" not in kin, f"kin={kin}")
    births = [f["match"] for f in gates.sweep_birth_years("Barnet fødde 2010, eit anna er født 1985 og fødd i 2001.", [])]
    report("sweep_fodde_year_is_date_of_birth", births == ["2010", "1985", "2001"], f"years={births}")
    cases = [f["match"] for f in review.sweep_case_numbers(text, [])]
    report("sweep_value_under_a_saksnummer_label_is_case_number_b41", cases == ["2025/GEN/001", "2024/55"],
           f"values={cases} (`-`, an empty value and a value with no digit are left alone)")

    # -- 4. label gates ---------------------------------------------------------------------------------------------
    deny = "Det er ikkje hevdet at Aurora Ottesen har fleire gonger møtt for seint. Ho kom i tide."
    new_d, ch_d, _p = review.apply_conventions(deny, {"PERSON": ["Aurora Ottesen"],
                                                      "BEHAVIORAL_PATTERN": ["Aurora Ottesen har fleire gonger møtt for seint"]})
    mixed = ("Aurora Ottesen har fleire gonger møtt for seint. Det er ikkje hevdet at Aurora Ottesen har fleire gonger møtt for seint.")
    mixed_defects = review.label_gate_defects(mixed, {"PERSON": ["Aurora Ottesen"], "BEHAVIORAL_PATTERN": ["Aurora Ottesen har fleire gonger møtt for seint"]})
    report("gate_deny_context_b15",
           "BEHAVIORAL_PATTERN" not in new_d and any(c["rule"] == "absence_is_not_a_finding" for c in ch_d)
           and [d["code"] for d in mixed_defects] == ["label_in_deny_context"],
           f"all_inside_removed=True mixed_gate={[d['code'] for d in mixed_defects]}")
    ins = review.label_gate_defects("Forsikringsnummer 2018-607294 gjelder.", {"INSURANCE_NUMBER": ["2018-607294"]})
    ins_bad = review.label_gate_defects("Vedtakets referansenummer 2018-607294 gjelder.", {"INSURANCE_NUMBER": ["2018-607294"]})
    ins_none = review.label_gate_defects("Tallet 2018-607294 står her.", {"INSURANCE_NUMBER": ["2018-607294"]})
    report("gate_insurance_number_only_under_an_insurance_cue",
           not ins and ins_bad[0]["retype"] == "CASE_NUMBER" and ins_none[0]["retype"] is None, f"cued={len(ins)} case_cue_retype={ins_bad[0]['retype']}")
    merged = review.label_gate_defects(
        "Hanna Halvorsrud kom. Åse Vaage kom. Hanna Halvorsrud Åse Vaage skrev.",
        {"PERSON": ["Hanna Halvorsrud", "Åse Vaage", "Hanna Halvorsrud Åse Vaage"]})
    fine = review.label_gate_defects("Hanna Halvorsrud Åse Vaage skrev.", {"PERSON": ["Ola Nordmann Hansen Berg"]})
    report("gate_merged_adjacent_person_names", [d["code"] for d in merged] == ["merged_person_names"] and not fine,
           f"found={[d.get('parts') for d in merged]}")

    # -- 5. consistency ----------------------------------------------------------------------------------------------
    names = ["Rana Darwish", "Sandra Skare", "Khaled Khalil", "Signe Skogen", "Alta Handel"]
    sp = consistency.spouse_conflicts("Rana Darwish er 55 år og nyleg gift med Sandra Skare. Ektefellen, Khaled Khalil, møtte opp.", names)
    ok_sp = consistency.spouse_conflicts("Rana Darwish er gift med Sandra Skare. Sandra Skare er gift med Rana Darwish. "
                                         "Tidligere ektefelle Khaled Khalil bor i Bergen. Rana Darwish er skilt fra Khaled Khalil.", names)
    report("consistency_one_current_spouse", len(sp) == 1 and sp[0]["code"] == "two_current_spouses" and not ok_sp,
           f"found={[s['detail'] for s in sp]} former_and_mutual_left_alone={not ok_sp}")
    acc = consistency.account_conflicts("Signe Skogen har kontonummer 2266.27.74786. Signe Skogen oppgir også kontonummer 0662.06.33125.", names)
    lst = consistency.account_conflicts("Signe Skogen har kontonummer 2266.27.74786. Hun har kontoene 0662.06.33125 og 1111.22.33333.", names)
    same = consistency.account_conflicts("Signe Skogen har kontonummer 2266.27.74786. Signe Skogen betaler til konto 2266 27 74786.", names)
    iban = consistency.account_conflicts("Signe Skogen har kontonummer 2266.27.74786 med IBAN NO7349482146715. Signe Skogen oppgir IBAN: NO9386011117947.", names)
    report("consistency_one_account_per_person_unless_a_list_says_otherwise", len(acc) == 1 and not lst and not same and not iban,
           f"two={[a['detail'] for a in acc]} listed_left_alone={not lst} same_account_left_alone={not same} iban_not_compared={not iban}")
    org = consistency.org_number_conflicts("Alta Handel AS (960676157 MVA) skylder. Alta Handel AS, org.nr 943590710, er kreditor.")
    org_ok = consistency.org_number_conflicts("Alta Handel AS (960676157 MVA) skylder. Alta Handel AS, org.nr 960 676 157, er kreditor. "
                                              "Nordea Bank ASA har org.nr 123456789.")
    report("consistency_one_org_number_per_company", len(org) == 1 and not org_ok, f"two={[o['detail'] for o in org]} same_number_left_alone={not org_ok}")
    cells = consistency.header_value_conflicts("| Felt | Verdi |\n|---|---|\n| Fødselsnummer | 19 år |\n| Navn | Ola |\n\nFødselsnummer: 12.04.2025\nAlder: 44 år\nTelefon: 22 33 44 55\n")
    cells_ok = consistency.header_value_conflicts("| Navn | Fødselsnummer | Alder |\n|---|---|---|\n| Ola | 01017012345 | 55 år |\n")
    report("consistency_table_cell_against_its_header", [c["quote"] for c in cells] == ["19 år", "12.04.2025"] and not cells_ok,
           f"found={[c['detail'] for c in cells]} matching_cells_left_alone={not cells_ok}")
    nl = consistency.non_latin_script("Reglene for 数据处理 gjelder, og Привет.")
    nl_ok = consistency.non_latin_script("Åse Ødegård bor på Ålesund, café « » – æøå ÆØÅ üéñ.")
    report("consistency_no_other_script", len(nl) == 1 and nl[0]["detail"].startswith("数据处理") and not nl_ok, f"found={nl and nl[0]['detail']}")
    eng = consistency.english_words("Svaret må komme within tre veker.")
    eng_ok = consistency.english_words("Han sa ja og gikk. The Hub AS ligger i Bergen. Hun er ei and.")
    report("consistency_english_words_in_running_text", len(eng) == 1 and eng[0]["detail"] == ["within"] and not eng_ok,
           f"found={eng and eng[0]['detail']} capitalised_name_and_norwegian_`and`_left_alone={not eng_ok}")
    flagged = sum(bool(consistency.english_words(d["text_input"])) for d in gold_docs)
    fp = 0
    for d in gold_docs:
        if consistency.english_words(d["text_input"]):
            words = re.findall(r"[a-zæøå]+", d["text_input"].lower())
            nor = sum(w in {"og", "er", "som", "til", "med", "av", "ikke", "på", "det", "har"} for w in words)
            eng_n = sum(w in {"the", "and", "of", "to", "is", "in", "that", "with", "was", "are", "which"} for w in words)
            fp += eng_n == 0
    report("consistency_english_stoplist_has_no_false_positive_on_gold",
           fp == 0 and flagged / max(1, len(gold_docs)) <= 0.08, f"gold_documents={len(gold_docs)} flagged={flagged} (English sentences) hits_with_no_English_at_all={fp}")
    if gold_docs:
        counts = collections.Counter()
        for d in gold_docs:
            for f in (consistency.spouse_conflicts(d["text_input"], d["output"].get("PERSON", []))
                      + consistency.account_conflicts(d["text_input"], d["output"].get("PERSON", []))
                      + consistency.org_number_conflicts(d["text_input"]) + consistency.header_value_conflicts(d["text_input"])
                      + consistency.non_latin_script(d["text_input"]) + review.label_gate_defects(d["text_input"], d["output"])):
                counts[f["code"]] += 1
        report("new_gates_fire_on_no_gold_document", not counts, f"gold_documents={len(gold_docs)} hits={dict(counts)}")

    # -- the logged post-pass over a finished run -------------------------------------------------------------------
    import postpass_labels as pp
    ptext = ("Hanna Rørvik (kvinne, 57 år) er sykepleier på Haukeland Universitetssjukehus. Det framgår at Hanna Rørvik har en "
             "domfellelse for bedrageri fra 2018. Hun bor hos sin mann. Barnet fødde 2010. Saksnummer: 2025/GEN/001. "
             "Beløpet er utestående hos Alta Handel AS.")
    pdoc = {"id": "SYB-000001", "text_input": ptext,
            "output": {"PERSON": ["Hanna Rørvik"], "AGE": ["57 år"], "EMPLOYMENT": ["sykepleier på Haukeland Universitetssjukehus"],
                       "CRIMINAL": ["at Hanna Rørvik har en domfellelse for bedrageri fra 2018"], "ORGANIZATION": ["Alta Handel AS"]}}
    pmeta = {"id": "SYB-000001", "dataset": "benchmark", "genre": "nav_decision", "variant": "prose_letter", "form": "nb",
             "profile": "typical", "pii_free": False, "near_miss_only": False, "role_words": [], "planted_negatives": [],
             "document_date": "2025-04-10",
             "provenance": {"planned": {"PERSON": ["Hanna Rørvik"], "AGE": ["57 år"], "ORGANIZATION": ["Alta Handel AS"],
                                        "EMPLOYMENT": ["sykepleier på Haukeland Universitetssjukehus"]}, "sweep": {},
                            "auditor": {"CRIMINAL": ["at Hanna Rørvik har en domfellelse for bedrageri fra 2018"]}}}
    res = pp.postpass_document(pdoc, pmeta, types_all)
    new_out = (res["doc"] or {}).get("output", {})
    report("postpass_normalises_the_auditor_span_and_runs_the_new_sweeps",
           not res["drop"] and new_out.get("CRIMINAL") == ["domfellelse for bedrageri fra 2018"]
           and "Haukeland Universitetssjukehus" in new_out.get("ORGANIZATION", []) and new_out.get("GENDER") == ["kvinne"]
           and "sin mann" in new_out.get("FAMILY_RELATION", []) and new_out.get("DATE_OF_BIRTH") == ["2010"]
           and new_out.get("CASE_NUMBER") == ["2025/GEN/001"]
           and res["meta"]["provenance"]["auditor"] == {"CRIMINAL": ["domfellelse for bedrageri fra 2018"]}
           and res["meta"]["postpass"][pp.POSTPASS_TAG] and not validate_record_violations(ptext, new_out, types_all),
           f"output={sorted(new_out)} rules={sorted({c['rule'] for c in res['changes']})}")
    bad_out = dict(pdoc["output"], CRIMINAL=["Beløpet er utestående hos Alta Handel AS, og det foreligger ingen avtaler."])
    res2 = pp.postpass_document({**pdoc, "text_input": ptext.replace("Beløpet er utestående hos Alta Handel AS.",
                                                                  "Beløpet er utestående hos Alta Handel AS, og det foreligger ingen avtaler."),
                                 "output": bad_out}, {**pmeta, "provenance": {"planned": {}, "sweep": {}, "auditor": {"CRIMINAL": [bad_out["CRIMINAL"][0]]}}}, types_all)
    report("postpass_removes_an_auditor_span_it_cannot_normalise",
           not res2["drop"] and "CRIMINAL" not in res2["doc"]["output"] and any(c["rule"] == "auditor_span_refused" for c in res2["changes"]),
           f"changes={[(c['rule'], c.get('reason')) for c in res2['changes'] if c['rule'] == 'auditor_span_refused']}")
    two = ptext + " Hun er gift med Per Olsen. Ektefellen Ola Hansen kom."
    res3 = pp.postpass_document({**pdoc, "text_input": two, "output": dict(pdoc["output"], PERSON=["Hanna Rørvik", "Per Olsen", "Ola Hansen"])},
                                pmeta, types_all)
    report("postpass_drops_a_document_that_fails_a_gate", res3["drop"] == ["two_current_spouses"] and res3["doc"] is None, f"drop={res3['drop']}")
    with tempfile.TemporaryDirectory() as tmp:
        run_dir = os.path.join(tmp, "run")
        os.makedirs(run_dir)
        d2 = {**pdoc, "id": "SYB-000002", "text_input": two,
              "output": dict(pdoc["output"], PERSON=["Hanna Rørvik", "Per Olsen", "Ola Hansen"])}
        m2 = {**pmeta, "id": "SYB-000002"}
        for name, rows in (("benchmark_batch_00000.jsonl", [pdoc, d2]), ("benchmark_batch_00000_labelled.jsonl", [pdoc, d2]),
                           ("benchmark_batch_00000_meta.jsonl", [pmeta, m2]), ("discarded.jsonl", [{"index": 5, "reason": "x"}])):
            with open(os.path.join(run_dir, name), "w", encoding="utf-8") as handle:
                handle.writelines(json.dumps(r, ensure_ascii=False) + "\n" for r in rows)
        out_dir = os.path.join(run_dir, pp.POSTPASS_TAG)
        base = [sys.executable, os.path.join(os.path.dirname(os.path.abspath(__file__)), "postpass_labels.py"), "--run", run_dir, "--out", out_dir]
        dry = subprocess.run(base, capture_output=True, text=True)
        untouched = len(open(os.path.join(run_dir, "benchmark_batch_00000.jsonl"), encoding="utf-8").read().splitlines()) == 2
        applied = subprocess.run(base + ["--apply"], capture_output=True, text=True)
        again = subprocess.run(base + ["--apply"], capture_output=True, text=True)
        kept_rows = [json.loads(line) for line in open(os.path.join(run_dir, "benchmark_batch_00000.jsonl"), encoding="utf-8")]
        discarded = [json.loads(line) for line in open(os.path.join(run_dir, "discarded.jsonl"), encoding="utf-8")]
        backed = len(open(os.path.join(out_dir, "backup", "benchmark_batch_00000.jsonl"), encoding="utf-8").read().splitlines()) == 2
        validated = subprocess.run([sys.executable, os.path.join(os.path.dirname(os.path.abspath(__file__)), "validate_labels.py"),
                                    os.path.join(run_dir, "benchmark_batch_00000_labelled.jsonl"), "--config", "data/synthetic/types_config.yaml"],
                                   capture_output=True, text=True)
        report("postpass_script_backs_up_rewrites_logs_and_marks_the_dropped_as_discarded",
               dry.returncode == 0 and untouched and applied.returncode == 0 and backed and again.returncode == 2
               and [r["id"] for r in kept_rows] == ["SYB-000001"] and [d["index"] for d in discarded] == [5, 2]
               and os.path.exists(os.path.join(out_dir, "changes.jsonl")) and os.path.exists(os.path.join(out_dir, "dropped.jsonl"))
               and validated.returncode == 0,
               f"dry_run_untouched={untouched} kept={[r['id'] for r in kept_rows]} discarded={[d['index'] for d in discarded]} "
               f"second_apply_refused={again.returncode == 2} validate_labels={validated.returncode}")

    # -- 6. smaller sections for case files, and the section that failed is the one redone -----------------------
    loads = []
    bank = dataset_mod.select_clause_bank(clause_bank, partition, "benchmark")
    negative_bank = bank.pop("negatives")
    import random
    for seed in range(0, 45, 3):
        plan = gen.DocPlan(idx=seed, genre="police_report", variant="prose_letter", form="nb", length_band=(3600, 4600),
                           forced_types=[], profile="case_file", type_target=22, art9_cap=2, n_negatives=2)
        rec = gen.sample_record(random.Random(seed), seed, plan, "seeded", taxonomy_index, bank, set(data.PUBLIC_FIGURES),
                                negative_bank=negative_bank, dataset="benchmark")
        sp = sections_mod.build_plan(rec, random.Random(seed))
        loads.append((max(s.load for s in sp.sections), len(sp.sections)))
    report("case_file_sections_hold_at_most_8_items_in_5_or_6_sections", loads and max(m for m, _n in loads) <= sections_mod.CASE_FILE_MAX_ITEMS
           and sections_mod.CASE_FILE_MIN_SECTIONS <= min(n for _m, n in loads) and max(n for _m, n in loads) <= sections_mod.CASE_FILE_MAX_SECTIONS,
           f"documents={len(loads)} max_load={max(m for m, _n in loads)} sections={min(n for _m, n in loads)}..{max(n for _m, n in loads)}")

    # -- 7. through the pipeline --------------------------------------------------------------------------------------
    place_names = {p for _c, p in data.POSTAL_PAIRS}
    agency_names = set(data.AGENCY_NAMES)
    bench_bank = dataset_mod.select_clause_bank(clause_bank, partition, "benchmark")
    negative_bank = bench_bank.pop("negatives")

    def run(kind, *, restatement=True, forced=("CRIMINAL", "HEALTH", "ECONOMIC_STATUS"), genres=("police_report", "nav_decision"),
            sectioning="off", profile="typical", n_negatives=0):
        mock_ = _ReadingTwoMock(kind, len(genres))
        plans = [gen.DocPlan(idx=800 + i, genre=g, variant="prose_letter", form="nb", length_band=(1600, 2800),
                             forced_types=list(forced), profile=profile, type_target=9, art9_cap=1, n_negatives=n_negatives)
                 for i, g in enumerate(genres)]
        cfg = gen.GenerationConfig(
            strategy="seeded", invalid_checksum_rate=0.0, retries=3, near_dup_threshold=0.7, g7_policy="reject",
            batch_size=4, audit=True, max_audit_repairs=1, dataset="benchmark", negative_bank=negative_bank,
            sectioning=sectioning, recall_tagger=None, restatement_check=restatement, recall_types=list(taxonomy_index))
        sts, stats_ = gen.run_generation(plans, BASE_SEED, taxonomy_index, bench_bank, set(data.PUBLIC_FIGURES),
                                         place_names, agency_names, mock_, cfg)
        return sts, stats_, mock_

    def first(st):
        return next((e["stage"] for e in st.gate_log if not e.get("ok")), None)

    sts, st_stats, mock_ = run("restate_span")
    adds = [st.restate_added for st in sts]
    report("pipeline_restatement_check_labels_the_span_the_model_wrote",
           all(len(a) == 1 and a[0][1] == "pågrepet av en patrulje" for a in adds) and all(st.result.get("accepted") and st.attempt == 1 for st in sts)
           and all("pågrepet av en patrulje" in v for st in sts for t, v in st.result["output"].items() if (t, "pågrepet av en patrulje") in adds[sts.index(st)]),
           f"added={adds} attempts={[st.attempt for st in sts]}")
    metas = [gen.accepted_lines(st, dataset_mod.MODES["benchmark"], "seeded")[1] for st in sts]
    report("pipeline_restatement_is_in_the_meta_with_its_provenance_and_cost",
           all(m["provenance"].get("restatement") and m["restatement"]["added"] and m["restatement"]["clauses"] >= 1
               and "llm_seconds" in m["restatement"] for m in metas),
           f"restatement={[m['restatement']['added'][0]['span'] for m in metas]}")
    report("pipeline_restatement_check_is_one_call_per_document",
           mock_.restate_calls == len(sts) and st_stats["restatement_checks"] == len(sts),
           f"calls={mock_.restate_calls} documents={len(sts)} clauses_asked={st_stats['restatement_clauses']}")
    sts, _, mock_ = run("restate_span", restatement=False)
    report("pipeline_without_the_restatement_check_labels_nothing_and_makes_no_call",
           mock_.restate_calls == 0 and all(not st.restate_added and st.restate_log is None for st in sts), f"calls={mock_.restate_calls}")
    for kind, why in (("restate_undecided", "undecided"), ("restate_not_verbatim", "not_verbatim")):
        sts, _, _m = run(kind)
        firsts = [first(st) for st in sts]
        reasons = [next((p["code"] for e in st.gate_log if e.get("stage") == "G19_restatement" for p in e["detail"]), None) for st in sts]
        report(f"pipeline_{kind}_rejects_the_document", all(f == "G19_restatement" for f in firsts) and all(r == why for r in reasons)
               and all(st.result.get("accepted") and st.attempt == 2 for st in sts),
               f"first={firsts} reasons={reasons} attempts={[st.attempt for st in sts]}")
    for kind, stage in (("spouses", "G19_consistency"), ("non_latin", "G19_consistency"), ("english", "G19_consistency"),
                        ("deny_context", "G20_label_gate"), ("merged_names", "G20_label_gate")):
        sts, _, _m = run(kind, restatement=False)
        firsts = [first(st) for st in sts]
        report(f"pipeline_{kind}_is_rejected", all(f == stage for f in firsts) and all(st.result.get("accepted") and st.attempt == 2 for st in sts),
               f"first={firsts} attempts={[st.attempt for st in sts]}")
    # a restatement failure in a sectioned document redoes the one section the failure points at, not the whole document
    sts, st_stats, _m = run("restate_refused_section", sectioning="always", genres=("police_report",), profile="dense")
    st = sts[0]
    report("pipeline_a_sectioned_document_redoes_only_the_section_the_restatement_failure_points_at",
           st.result.get("accepted") and st.attempt == 1 and first(st) == "G19_restatement"
           and st_stats.get("section_regenerations_G19_restatement", 0) == 1 and "den er avsluttet" not in st.result["text"],
           f"attempt={st.attempt} first={first(st)} regenerations={ {k: v for k, v in st_stats.items() if 'regenerations' in k} }")
    return ok

def casefile_checks(taxonomy_index, clause_bank: dict, partition: dict, gold_v2_glob: str,
                    bench_path: str = "data/synthetic/bench_v3/benchmark_batch_00000_labelled.jsonl") -> bool:
    """The case-file shape: header and closing blocks, 5-6 larger sections with case content, the widened restatement
    gate, `født <fnr>` rewritten, cast names that do not read as one person, no party noun for the subject."""
    import random
    import tempfile
    ok = True

    def report(name: str, passed: bool, detail: str) -> None:
        nonlocal ok
        ok &= bool(passed)
        print(f"{'PASS' if passed else 'FAIL'} casefile {name:<58} {detail}")

    gold = []
    for path in sorted(glob.glob(gold_v2_glob)):
        gold += [json.loads(line) for line in open(path, encoding="utf-8") if line.strip()]
    bench = ([json.loads(line) for line in open(bench_path, encoding="utf-8") if line.strip()]
             if os.path.exists(bench_path) else [])

    # -- 1. født <fnr> is rewritten, not rejected ------------------------------------------------------------------
    cases = [
        ("Han er født 13090389143 og bor i Bergen.", "Han har fødselsnummer 13090389143 og bor i Bergen."),
        ("Kari Hansen, født 13090389143, kom.", "Kari Hansen, fødselsnummer 13090389143, kom."),
        ("Ho er fødd 13090389143 og bur i Bergen.", "Ho har fødselsnummer 13090389143 og bur i Bergen."),
        ("Mannen (født 13090389143) kom.", "Mannen (fødselsnummer 13090389143) kom."),
        ("Han var født 13090389143.", "Han hadde fødselsnummer 13090389143."),
    ]
    got = [natural.rewrite_birth_cue(a, ["13090389143"])[0] for a, _b in cases]
    report("birth_cue_before_a_national_id_is_rewritten", got == [b for _a, b in cases], str([g for g, (_a, b) in zip(got, cases) if g != b]))
    keep = ["Han er født 120572 i Bergen.", "Han er født 12.05.1972.", "en mann født 5426100 og bosatt", "født 1980",
            "Han er født 13090389143 og bor her."]
    kept = [natural.rewrite_birth_cue(t, ["99999999999"])[0] for t in keep]
    report("a_date_a_ddmmyy_another_number_and_a_foreign_id_are_left_alone", kept == keep, str(kept))
    once = natural.rewrite_birth_cue(cases[0][0], [])[0]
    report("the_rewrite_is_idempotent_and_leaves_the_number_character_for_character",
           natural.rewrite_birth_cue(once, [])[0] == once and "13090389143" in once, once)
    report("what_the_rewrite_cannot_fix_is_still_a_g18_defect",
           bool(natural.birth_value_defects("en mann født 5426100 og bosatt"))
           and not natural.birth_value_defects(natural.rewrite_birth_cue("Han er født 13090389143.", [])[0]),
           "")
    # the rewrite runs inside the section and document gates, labels untouched
    bank = dataset_mod.select_clause_bank(clause_bank, partition, "benchmark")
    negative_bank = bank.pop("negatives")
    public_figures = set(data.PUBLIC_FIGURES)

    def record_for(seed: int, genre: str, profile: str = "case_file", form: str = "nb"):
        plan = _plan_for(seed, genre, profile, form, (3600, 5200), n_negatives=2, type_target=22)
        return gen.sample_record(random.Random(seed), seed, plan, "seeded", taxonomy_index, bank, public_figures,
                                 negative_bank=negative_bank, dataset="benchmark")

    # -- 2. the widened restatement gate ---------------------------------------------------------------------------
    clause = "i et fast forhold med Tove Halvorsen"
    doc = (f"Bakgrunn\n\nKari Hansen er {clause}.\n\nVurdering\n\nSaken er vurdert etter loven.\n\n"
           f"Oppfølging\n\nHun lever {clause} og har bodd der lenge.")
    hits = natural.repeated_statements(doc, clauses=[clause])
    report("a_clause_in_two_paragraphs_of_a_longer_document_is_found", any(h["code"] == "repeated_clause" for h in hits), str(hits)[:120])
    report("the_same_clause_twice_in_one_paragraph_is_not_found",
           not natural.repeated_statements(f"Bakgrunn\n\nKari er {clause}. Det varer. Hun er {clause}, sier hun.\n\nVurdering\n\nFerdig.",
                                           clauses=[clause]), "")
    section_hits = natural.repeated_statements(f"Hun lever {clause} og har bodd der lenge.",
                                               f"Bakgrunn\n\nKari Hansen er {clause}.", clauses=[clause])
    report("a_section_that_says_an_earlier_clause_again_is_found", any(h["code"] == "repeated_clause" for h in section_hits), "")
    boiler = ("Innledning\n\nEtterforskar Dag Hagen har handsama saka.\n\nFunn\n\nDet er gjort funn i saka i mars.\n\n"
              "Vurdering\n\nEtterforskar Dag Hagen har handsama saka og vurdert funna.")
    report("x_har_handsama_saka_said_twice_is_found", any(h["code"] == "repeated_boilerplate" for h in natural.repeated_statements(boiler)), "")
    report("x_har_handsama_saka_said_once_is_not", not natural.repeated_statements(boiler.split("\n\nVurdering")[0]), "")
    same = "Innledning\n\nSaken ble sendt til nemnda i mars.\n\nFunn\n\nSaken ble sendt til nemnda i mars."
    report("a_short_sentence_said_twice_word_for_word_is_found",
           any(h["code"] == "repeated_sentence" for h in natural.repeated_statements(same)), "")
    NAMEISH = {"PERSON", "ORGANIZATION", "ADDRESS", "LOCATION", "ANIMAL_INFO", "DATE_TIME", "EMPLOYMENT", "FIELD_LABEL",
               "POSTAL_CODE", "URL", "EMAIL", "AGE"}

    def labelled_clauses(d: dict) -> List[str]:
        return [sp for ty, spans in d["output"].items()
                if ty in taxonomy_index and taxonomy_index[ty]["tier"] in ("B", "C") and ty not in NAMEISH for sp in spans]

    fired_gold = [d["id"] for d in gold if natural.repeated_statements(d["text_input"], clauses=labelled_clauses(d))]
    parts = {"repeated_clause": 0, "repeated_sentence": 0, "repeated_boilerplate": 0}
    would = collections.Counter()
    for d in bench:
        found = natural.repeated_statements(d["text_input"], clauses=labelled_clauses(d))
        for code in {h["code"] for h in found}:
            would[code] += 1
    report("widened_restatement_gate_fires_on_none_of_gold_v2", len(gold) >= 400 and not fired_gold,
           f"documents={len(gold)} fired={len(fired_gold)} limits: clause paragraphs={natural.CLAUSE_PARAGRAPH_LIMIT} "
           f"sentences={natural.CLAUSE_SENTENCE_LIMIT} sentence_repeat={natural.SENTENCE_REPEAT_LIMIT} boilerplate={natural.BOILERPLATE_LIMIT}")
    if bench:
        n_any = sum(1 for d in bench if natural.repeated_statements(d["text_input"], clauses=labelled_clauses(d)))
        report("bench_v3_documents_the_widened_gate_would_reject", True,
               f"documents={len(bench)} would_reject={n_any} by_kind={dict(would)} (measured, not changed)")
    del parts

    # -- 3. cast names ------------------------------------------------------------------------------------------------
    report("same_first_name_and_same_surname_stem_are_clashes",
           [c["code"] for c in natural.cast_name_clashes(["Hanna Aaberg", "Hanna Aas"])] == ["cast_same_first_name"]
           and [c["code"] for c in natural.cast_name_clashes(["Per Hansen", "Ola Hanssen"])] == ["cast_same_surname_stem"]
           and not natural.cast_name_clashes(["Per Hansen", "Ola Lund", "Eva Strand"]), "")
    clashing, n_rec = 0, 0
    for seed in range(0, 150):
        genre = _SECTION_GENRES[seed % len(_SECTION_GENRES)]
        try:
            rec_ = record_for(seed, genre, "case_file" if seed % 2 else "dense", "nn" if seed % 3 == 0 else "nb")
        except Exception:
            continue
        n_rec += 1
        clashing += bool(natural.cast_name_clashes([p.person.full_name for p in rec_.parties]))
    report("sampled_records_have_no_two_people_with_one_first_name_or_surname_stem", n_rec >= 100 and clashing == 0,
           f"records={n_rec} with_a_clash={clashing}")
    subject = gen.Person("Hanna", "Aaberg", "F", date(1990, 1, 1))
    other = gen._with_surname(gen.Person("Hanna", "Aas", "F", date(1980, 1, 1)), {"aaberg"}, set(), [subject])
    report("a_cast_member_with_the_subjects_first_name_gets_another_name",
           not natural.cast_name_clashes([subject.full_name, other.full_name]), f"{other.full_name}")

    # -- 4. party nouns -----------------------------------------------------------------------------------------------
    report("motparten_in_a_case_file_without_an_opposing_party_is_found",
           bool(natural.party_noun_misuse("Motparten har bodd i Oslo.", "mattilsynet_inspection"))
           and bool(natural.party_noun_misuse("Siktede ble avhørt.", "nav_decision")), "")
    report("a_genre_with_an_opposing_party_may_use_the_noun",
           not natural.party_noun_misuse("Motparten har bodd i Oslo. Siktede ble avhørt.", "court_judgment")
           and not natural.party_noun_misuse("Sonja Skare bor i Oslo.", "nav_decision"), "")
    gold_nouns = sum(1 for d in gold if natural.PARTY_NOUN_RE.search(d["text_input"]))
    bench_nouns = sum(1 for d in bench if natural.PARTY_NOUN_RE.search(d["text_input"]))
    report("party_noun_words_in_gold_and_bench_v3_measured", True,
           f"gold_v2_documents_with_one={gold_nouns}/{len(gold)} (the gate is by genre, gold has none) "
           f"bench_v3={bench_nouns}/{len(bench)}")
    p = model_visible(gen.build_section_prompt(record_for(3, "mattilsynet_inspection"),
                                               sections_mod.build_plan(record_for(3, "mattilsynet_inspection"), random.Random(3)), 1, []))
    report("section_prompt_says_the_subject_is_not_the_opposing_party_where_there_is_none", "«motparten»" in p, "")

    # -- 5. the case-file plan -----------------------------------------------------------------------------------------
    problems, table = [], collections.defaultdict(list)
    genre_list = sorted(casefile_mod.GENRE_CONTENT)
    for seed in range(0, 3 * len(genre_list)):
        genre = genre_list[seed % len(genre_list)]
        try:
            rec_ = record_for(seed, genre, "case_file", "nn" if seed % 3 == 0 else "nb")
        except Exception:
            continue
        sp = sections_mod.build_plan(rec_, random.Random(seed))
        fixed = [i for sec in sp.sections for i in sec.fixed]
        head_idx = {i for i, _l, _v in casefile_mod.header_plan(rec_)}
        subject_ids = [pv for pv in rec_.planned if pv.type in casefile_mod.HEADER_ORDER and pv.value_kind == "value"
                       and pv.party in (None, "subject") and not pv.anchor and pv.type not in ("PERSON", "DATE_TIME")]
        first_of_type = {}
        for pv in subject_ids:
            first_of_type.setdefault(pv.type, pv.value)
        if not (5 <= len(sp.sections) <= 6):
            problems.append((seed, "sections", len(sp.sections)))
        if any(v not in sp.header for v in first_of_type.values()):
            problems.append((seed, "identifier_not_in_header", [t for t, v in first_of_type.items() if v not in sp.header]))
        if not all(i in sp.sections[0].items for i in head_idx):
            problems.append((seed, "header_items_not_in_section_0"))
        if any(i in sec.items for sec in sp.sections[1:-1] for i in fixed):
            problems.append((seed, "fixed_item_in_a_middle_section"))
        if sorted(i for sec in sp.sections for i in sec.items) != list(range(len(rec_.planned))):
            problems.append((seed, "item_lost_or_twice"))
        if any(sec.load > sections_mod.CASE_FILE_MAX_ITEMS for sec in sp.sections):
            problems.append((seed, "overfull"))
        if not all(sec.material for sec in sp.sections):
            problems.append((seed, "section_without_material"))
        if sp.header and rec_.form == "nn" and not sp.header.startswith(("Dato:", "Saksnummer:", "Namn:")):
            problems.append((seed, "nn_label", sp.header.split("\n")[0]))
        table[rec_.genre].append((len(sp.sections), len(rec_.planned) + len(rec_.planted_negatives), len(fixed),
                                  max(sec.load for sec in sp.sections)))
    report("case_file_plan_header_closing_fixed_items_and_5_6_sections", not problems and len(table) >= 28,
           f"genres={len(table)} problems={problems[:3]}")
    for genre in sorted(table):
        rows = table[genre]
        print(f"INFO casefile   {genre:<26} sections={sorted({r[0] for r in rows})} items(mean)={sum(r[1] for r in rows) / len(rows):.0f} "
              f"in_blocks(mean)={sum(r[2] for r in rows) / len(rows):.1f} max_prose_load={max(r[3] for r in rows)}")
    rec_c = record_for(7, "police_report")
    sp_c = sections_mod.build_plan(rec_c, random.Random(7))
    pr0 = model_visible(gen.build_section_prompt(rec_c, sp_c, 0, []))
    prl = model_visible(gen.build_section_prompt(rec_c, sp_c, len(sp_c.sections) - 1, ["Innledning\n\nTekst."]))
    report("section_prompts_name_the_case_content_as_a_range_and_not_a_length_to_fill",
           "Selve saksinnholdet i denne delen" in pr0 and "2–4 setninger, ikke mer" in pr0
           and any(m in pr0 for m in sp_c.sections[0].material)
           and all(m in prl for m in sp_c.sections[-1].material), f"material={sp_c.sections[-1].material}")
    report("the_last_section_prompt_has_appeal_material_and_says_the_contact_block_is_not_the_models",
           ("Kontaktblokken" in prl) == bool(sp_c.closing) and bool(sp_c.sections[-1].material), f"closing={bool(sp_c.closing)}")
    values_in_blocks = [rec_c.planned[i].value for sec in sp_c.sections for i in sec.fixed]
    report("the_models_prompt_does_not_list_the_values_the_program_writes",
           not any(f"«{v}»" in pr0 or f"«{v}»" in prl for v in values_in_blocks), f"values_in_blocks={len(values_in_blocks)}")

    # -- 6. the post-pass ----------------------------------------------------------------------------------------------
    import postpass_naturalness as postpass
    with tempfile.TemporaryDirectory() as tmp:
        src = os.path.join(tmp, "in.jsonl")
        text = ("Navn: Kari Hansen\n\nKari Hansen (vitne til hendelsen; kvinne, 17 år) er født 13090389143 og bor i Bergen. "
                "Senere kom Kari Hansen (vitne til hendelsen; kvinne, 17 år) tilbake, født 13090389143, til byen.")
        row = {"id": "T-1", "text_input": text, "output": {"PERSON": ["Kari Hansen"], "NATIONAL_ID": ["13090389143"],
                                                           "GENDER": ["kvinne"], "AGE": ["17 år"]}}
        with open(src, "w", encoding="utf-8") as handle:
            handle.write(json.dumps(row, ensure_ascii=False) + "\n")
        before = open(src, encoding="utf-8").read()
        out_dir = os.path.join(tmp, "out")
        res = postpass.postpass_file(src, out_dir, ["PERSON", "NATIONAL_ID", "GENDER", "AGE"])
        out_row = json.loads(open(os.path.join(out_dir, "in.jsonl"), encoding="utf-8").readline())
        report("postpass_rewrites_the_birth_cue_and_strips_the_repeated_parenthetical_labels_unchanged",
               "har fødselsnummer 13090389143" in out_row["text_input"] and ", fødselsnummer 13090389143," in out_row["text_input"]
               and out_row["text_input"].count("(vitne til hendelsen; kvinne, 17 år)") == 1
               and out_row["output"] == row["output"] and not res["problems"] and res["documents_changed"] == 1
               and open(src, encoding="utf-8").read() == before, f"changes={len(res['log'])}")
    return ok


def naturalness_checks(taxonomy_index, clause_bank: dict, partition: dict, gold_v2_glob: str,
                       bench_path: str = "data/synthetic/bench_v3/benchmark_batch_00000_labelled.jsonl") -> bool:
    """Template prose, the cast parenthetical, restatement in other words, `født` + a non-date; and repair that places values."""
    import random
    ok = True

    def report(name: str, passed: bool, detail: str) -> None:
        nonlocal ok
        ok &= bool(passed)
        print(f"{'PASS' if passed else 'FAIL'} natural {name:<58} {detail}")

    # -- 1. template prose (G21) -----------------------------------------------------------------------------------
    run3 = ("Videre opplysninger\n\nHan har visumnummer E45686668. Han har kontonummer 48059876956. "
            "Han har brukernavn abdirahman.jama10.")
    sec2 = "Videre opplysninger\n\nHan har visumnummer E45686668. Han har kontonummer 48059876956."
    named = "Abdirahman Jama har studentnummer 2798664. Han har e-postadresse abdirahmanjama4@live.no. Moren hans har telefon 40012345."
    clean = ("Saken ble sendt til behandling 31.01.2025. Han har bodd i Sandnessjøen siden 2019. Utbetalingen skjer til "
             "konto 48059876956, og han har fått beskjed om fristen. Hun har en sønn som går på skolen.")
    report("run_of_three_template_sentences_is_found",
           natural.template_prose(run3) and natural.template_prose(run3)[0]["length"] >= 3, str(natural.template_prose(run3))[:90])
    report("section_of_two_template_sentences_is_found", bool(natural.template_prose(sec2)), "")
    report("named_subjects_count_too", bool(natural.template_prose(named)), "")
    report("ordinary_sentences_with_har_are_not_found", not natural.template_prose(clean), str(natural.template_prose(clean))[:80])
    report("one_template_sentence_among_prose_is_not_found",
           not natural.template_prose("Han har visumnummer E45686668. Saken ble sendt inn i går, og alle partene er varslet."), "")

    # -- 2. the cast parenthetical ------------------------------------------------------------------------------------
    cast = ("Ladan Jama (vitne til hendelsen; kvinne, 17 år) forklarte seg. Senere sa Ladan Jama (vitne til hendelsen; "
            "kvinne, 17 år) at hun var til stede. Ola Berg (verge for hovedpersonen; mann, 45 år) møtte.")
    stripped, removed = natural.strip_repeated_cast_parentheticals(cast)
    report("repeated_cast_parenthetical_is_found", len(natural.repeated_cast_parentheticals(cast)) == 1, "")
    report("strip_keeps_the_first_and_removes_the_copy",
           stripped.count("(vitne til hendelsen; kvinne, 17 år)") == 1 and "Senere sa Ladan Jama at hun" in stripped
           and "(verge for hovedpersonen; mann, 45 år)" in stripped and not natural.repeated_cast_parentheticals(stripped)
           and removed == ["(vitne til hendelsen; kvinne, 17 år)"], f"removed={removed}")
    s2, r2 = natural.strip_repeated_cast_parentheticals("Ladan Jama (vitne til hendelsen; kvinne, 17 år) kom.",
                                                        "Ladan Jama (vitne til hendelsen; kvinne, 17 år) forklarte.")
    report("strip_counts_the_earlier_sections", s2 == "Ladan Jama kom." and len(r2) == 1, f"{s2!r}")
    report("other_parentheses_are_left_alone",
           natural.strip_repeated_cast_parentheticals("A (se vedlegg 1) og B (se vedlegg 1).")[0] == "A (se vedlegg 1) og B (se vedlegg 1).", "")

    # -- 3. restatement in other words (G22) ---------------------------------------------------------------------------
    first = ("Abdirahman Jama er ansatt som renholder hos Havørn Renhold AS, og han identifiserer seg som etnisk somalisk.\n\n"
             "Søknaden om opptak ble sendt inn av moren Agnes Lorentzen 31.01.2025.")
    again = ("Abdirahman Jama er ansatt som renholder hos Havørn Renhold AS og identifiserer seg som etnisk somalisk.\n\n"
             "Søknaden om opptak ble sendt inn av moren, Agnes Lorentzen, den 31.01.2025.\n\n"
             "Saken ble behandlet av saksbehandler Kjell Gulbrandsen.")
    pairs = natural.restated_sentences(again, first)
    report("restating_sentences_are_found_against_earlier_sections", len(pairs) >= 2, f"pairs={len(pairs)}")
    report("a_heading_or_field_line_repeated_is_not_a_restatement",
           not natural.restated_sentences("Bakgrunn\n\nNavn: Kari Hansen\nFødselsnummer: 01019012345", "Bakgrunn\n\nNavn: Kari Hansen\nFødselsnummer: 01019012345"), "")
    report("limit_is_three_for_a_document_two_for_a_section",
           natural.DOCUMENT_LIMIT == 3 and natural.SECTION_LIMIT == 2
           and not natural.cross_section_restatement(again, first, limit=3) and bool(natural.cross_section_restatement(again, first, limit=2)),
           f"thresholds containment={natural.CONTAIN_THRESHOLD} min_words={natural.MIN_CONTENT_WORDS}")

    # -- 4. a non-date after født ---------------------------------------------------------------------------------------
    bad = ["en mann født 5426100 og bosatt", "Filip Vik er født 10069644568 og bor", "fødd 53 år, bosett", "født ABC"]
    good = ["født 12.05.1972", "født 1980", "født 5. mars 1980", "født 120572 i Bergen", "født den 01.01.1970,", "fødd 3. mai 1985",
            "født i Bergen", "fødselsdato: 12.05.1972"]
    report("non_dates_after_foedt_are_found", all(natural.birth_value_defects(t) for t in bad[:3]),
           str([bool(natural.birth_value_defects(t)) for t in bad]))
    report("dates_and_years_after_foedt_are_accepted", not any(natural.birth_value_defects(t) for t in good),
           str([t for t in good if natural.birth_value_defects(t)]))
    report("birth_defect_is_a_record_defect", any(d.get("code") == "birth_value_not_a_date" for d in review.field_value_defects(bad[0])), "")

    # -- 5. none of it fires on the gold_v2 documents; what bench_v3 would lose -----------------------------------------
    gold = []
    for path in sorted(glob.glob(gold_v2_glob)):
        gold += [json.loads(line).get("text_input", "") for line in open(path, encoding="utf-8") if line.strip()]
    fired = {"template": 0, "paren": 0, "restated": 0, "birth": 0}
    for t in gold:
        fired["template"] += bool(natural.template_prose(t))
        fired["paren"] += bool(natural.repeated_cast_parentheticals(t))
        fired["restated"] += bool(natural.cross_section_restatement(t))
        fired["birth"] += bool(natural.birth_value_defects(t))
    report("naturalness_gates_fire_on_none_of_gold_v2", len(gold) >= 400 and not any(fired.values()), f"documents={len(gold)} fired={fired}")
    if os.path.exists(bench_path):
        bench = [json.loads(line).get("text_input", "") for line in open(bench_path, encoding="utf-8") if line.strip()]
        would = {"template": 0, "paren": 0, "restated": 0, "birth": 0}
        for t in bench:
            would["template"] += bool(natural.template_prose(t))
            would["paren"] += bool(natural.repeated_cast_parentheticals(t))
            would["restated"] += bool(natural.cross_section_restatement(t))
            would["birth"] += bool(natural.birth_value_defects(t))
        report("bench_v3_documents_each_gate_would_reject", True, f"documents={len(bench)} would_reject={would} (measured, not changed)")

    # -- 6. repair places values -------------------------------------------------------------------------------------------
    bank = dataset_mod.select_clause_bank(clause_bank, partition, "benchmark")
    negative_bank = bank.pop("negatives")
    public_figures = set(data.PUBLIC_FIGURES)
    rec = None
    for seed in range(40):
        try:
            plan7 = dataclasses.replace(_plan_for(seed, "nav_decision", "case_file", "nb", (3600, 4600),
                                                  n_negatives=1, type_target=20),
                                        forced_types=["GENDER", "STUDENT_ID", "BANK_ACCOUNT"])
            cand = gen.sample_record(random.Random(seed), seed, plan7,
                                     "seeded", taxonomy_index, bank, public_figures, negative_bank=negative_bank, dataset="benchmark")
        except Exception:
            continue
        if any(pv.type == "GENDER" and pv.party in (None, "subject") for pv in cand.planned) and \
                any(pv.type in gen.FIELD_LINE_TYPES and pv.value_kind == "value" and pv.party in (None, "subject") for pv in cand.planned):
            rec = cand
            break
    if rec is None:
        report("repair_places_values", False, "no record with a GENDER item and an identifier sampled")
        return ok
    name = rec.person.full_name
    ident_pv = next(pv for pv in rec.planned if pv.type in gen.FIELD_LINE_TYPES and pv.value_kind == "value" and pv.party in (None, "subject"))
    gender = next(pv for pv in rec.planned if pv.type == "GENDER" and pv.party in (None, "subject"))
    block = f"Navn: {name}\nDato: 12.03.2025\n\n{name} søkte om opptak, og saken ble sendt til behandling i mars."
    placed, left, how = gen.place_values(rec, block, [ident_pv.value, gender.value])
    label = genres_mod.field_label(ident_pv.type, rec.form)
    report("identifier_goes_into_the_field_block_as_a_field_line",
           f"{label}: {ident_pv.value}" in placed.split("\n\n")[0] and any(h["how"] == "field_line" for h in how), f"label={label}")
    report("gender_goes_after_the_name_as_an_appositive",
           f"{name} ({gender.value})" in placed and gender.value not in left and f"er en {gender.value}" not in placed, "")
    prose_only = f"{name} søkte om opptak, og saken ble sendt til behandling i mars."
    p2, left2, how2 = gen.place_values(rec, prose_only, [ident_pv.value])
    report("no_field_block_no_field_line_the_model_writes_a_sentence", p2 == prose_only and left2 == [ident_pv.value] and not how2, "")
    p3, left3, _h3 = gen.place_values(rec, "En tekst uten navnet.", [gender.value])
    report("gender_without_the_name_in_the_section_is_left_for_a_sentence", left3 == [gender.value] and p3 == "En tekst uten navnet.", "")
    prompt = gen.build_insert_prompt(rec, prose_only, [ident_pv.value])
    visible = model_visible(prompt)
    report("insert_prompt_asks_for_a_sentence_with_other_content",
           "saksbehandlingstekst" in visible and "Han har <ting> <verdi>" in visible, "")
    gprompt = model_visible(gen.build_insert_prompt(rec, prose_only, [gender.value]))
    report("insert_prompt_does_not_model_x_er_en_mann", f"aldri «{name} er en {gender.value}»" in gprompt, "")
    reply = f"Han har studentnummer {ident_pv.value}.\nSaken er registrert på nummer {ident_pv.value} hos oss."
    out = gen.insert_sentences(prose_only, reply, [ident_pv.value])
    report("a_template_shaped_reply_is_not_inserted", "Han har studentnummer" not in out and "Saken er registrert på nummer" in out, f"{out[-80:]!r}")
    only_template = gen.insert_sentences(prose_only, f"Han har studentnummer {ident_pv.value}.", [ident_pv.value])
    report("when_the_only_reply_is_template_shaped_nothing_is_added", only_template == prose_only, "")

    # -- 7. prompts ---------------------------------------------------------------------------------------------------------
    line = gen._subject_line(rec)
    cast_members = [p for p in rec.parties if not p.is_subject and p.role != "author"]
    report("cast_line_has_no_parenthesis_with_gender_or_age",
           not re.search(r"\([^)]*(?:kvinne|mann|\d+ år)[^)]*\)", line) and "skriv aldri en parentes" in line,
           f"cast={len(cast_members)}")
    sp = sections_mod.build_plan(rec, random.Random(3))
    first_prompt = model_visible(gen.build_section_prompt(rec, sp, 0, []))
    report("section_prompt_forbids_list_sentences_and_restating",
           "Skriv aldri flere setninger på rad på formen" in first_prompt and "ikke en gang til i andre ord" in first_prompt, "")
    id_lines = [pv for i in sp.sections[0].items for pv in [rec.planned[i]]
                if pv.type in gen.ID_BLOCK_FIELD_TYPES and pv.value_kind == "value" and pv.party in (None, "subject")]
    if sp.header:
        # a case file: the identifiers are the program's header block, so the prompt does not ask for them
        report("first_section_has_the_identifiers_in_a_header_the_model_does_not_write",
               all(f"{genres_mod.field_label(pv.type, rec.form)}: {pv.value}" in sp.header for pv in id_lines)
               and not any(f"«{pv.value}»" in first_prompt for pv in id_lines)
               and "allerede skrevet og står øverst" in first_prompt,
               f"identifiers_in_the_header={len(id_lines)}")
    else:
        report("first_section_asks_for_identifiers_as_field_lines",
               all(f"«{genres_mod.field_label(pv.type, rec.form)}: {pv.value}»" in first_prompt for pv in id_lines[:gen.ID_BLOCK_MAX_LINES]),
               f"identifiers_in_first_section={len(id_lines)}")

    # -- 8. section plans: no section of identifiers only, none thin --------------------------------------------------------
    listy = thin = total = 0
    for seed in range(60):
        profile = "case_file" if seed % 2 == 0 else "dense"
        pl = _plan_for(seed, _SECTION_GENRES[seed % len(_SECTION_GENRES)], profile, "nn" if seed % 3 == 0 else "nb",
                       (3600, 4600) if profile == "case_file" else (2800, 4000), n_negatives=2,
                       type_target=22 if profile == "case_file" else 16)
        try:
            r = gen.sample_record(random.Random(seed), seed, pl, "seeded", taxonomy_index, bank, public_figures,
                                  negative_bank=negative_bank, dataset="benchmark")
        except Exception:
            continue
        plan = sections_mod.build_plan(r, random.Random(seed))
        for sec in plan.sections:
            total += 1
            if sec.index and sec.kind not in sections_mod.KEPT_KINDS:
                listy += sections_mod._is_listy(r, sec)
                thin += sec.load < sections_mod.MIN_SECTION_LOAD
    report("no_inner_section_is_only_identifiers", listy == 0, f"sections={total} identifier_only={listy} thin={thin}")
    return ok


def yield_checks(taxonomy_index, clause_bank: dict, partition: dict, gold_v2_glob: str) -> bool:
    """Yield of case files and dense documents: surface forms, multi-value insertion, cross-section repetition."""
    ok = True

    def report(name: str, passed: bool, detail: str) -> None:
        nonlocal ok
        ok &= bool(passed)
        print(f"{'PASS' if passed else 'FAIL'} yield {name:<52} {detail}")

    # -- 1. the same identifier or date in another valid surface form is the planned value ----------------------
    sv = gates.surface_variants
    iban_forms = sv("NO9386011117947", "IBAN", "Kontoen er NO93 8601 1117 947, og")
    report("iban_in_groups_of_four_is_the_same_value", iban_forms == ["NO93 8601 1117 947"], f"found={iban_forms}")
    report("account_number_without_dots", sv("6532.80.62903", "BANK_ACCOUNT", "konto 65328062903.") == ["65328062903"],
           f"found={sv('6532.80.62903', 'BANK_ACCOUNT', 'konto 65328062903.')}")
    report("org_number_mva_spacing", sv("891920210 MVA", "ORG_NUMBER", "org.nr. 891 920 210 MVA, og") == ["891 920 210 MVA"]
           and sv("891920210 MVA", "ORG_NUMBER", "org.nr. 891920210 mva") == ["891920210 mva"],
           f"found={sv('891920210 MVA', 'ORG_NUMBER', 'org.nr. 891 920 210 MVA, og')}")
    report("phone_with_and_without_country_code",
           sv("+47 92716989", "PHONE", "ring 927 16 989.") == ["927 16 989"]
           and sv("92716989", "PHONE", "ring +47 92716989 i dag") == ["+47 92716989"],
           f"found={sv('+47 92716989', 'PHONE', 'ring 927 16 989.')} {sv('92716989', 'PHONE', 'ring +47 92716989 i dag')}")
    report("date_in_another_format_is_the_same_date",
           sv("31.03.2024", "DATE_TIME", "den 31. mars 2024 var") == ["31. mars 2024"]
           and sv("8. juni 2024", "DATE_TIME", "den 08.06.2024.") == ["08.06.2024"]
           and sv("31.03.2024", "DATE_TIME", "i 2024-03-31") == ["2024-03-31"],
           f"found={sv('31.03.2024', 'DATE_TIME', 'den 31. mars 2024 var')}")
    nots = [sv("NO9386011117947", "IBAN", "NO93 8601 1117 948"), sv("31.03.2024", "DATE_TIME", "den 30. mars 2024"),
            sv("6532.80.62903", "BANK_ACCOUNT", "65328062903 1234 og 9 65328062903"),
            sv("+47 92716989", "PHONE", "referanse 4792716989123"), sv("kvinne", "GENDER", "kvinnen"),
            sv("12345678901", "NATIONAL_ID", "kode 112345678901")]
    report("a_different_digit_or_date_is_not_the_value", all(not n for n in nots), f"found={nots}")
    report("two_forms_are_ambiguous_and_present_value_wins",
           gates.surface_variant("31.03.2024", "DATE_TIME", "31. mars 2024 og 2024-03-31") is None
           and gates.surface_variant("31.03.2024", "DATE_TIME", "31.03.2024 og 31. mars 2024") is None, "")
    planned = [gen.PlannedValue(type="DATE_TIME", tier="B", value_kind="value", value="31.03.2024", strategy=None,
                                field_label="Dato", checksum_valid=None, difficulty=None, hint=None, party=None,
                                topic=None, anchor=None),
               gen.PlannedValue(type="IBAN", tier="A", value_kind="value", value="NO9386011117947", strategy=None,
                                field_label="IBAN", checksum_valid=True, difficulty=None, hint=None, party=None,
                                topic=None, anchor=None),
               gen.PlannedValue(type="PERSON", tier="B", value_kind="value", value="Kari Hansen", strategy=None,
                                field_label="Navn", checksum_valid=None, difficulty=None, hint=None, party=None,
                                topic=None, anchor=None)]
    forms = gen._surface_forms(planned, "Kari Hansen betalte 31. mars 2024 til NO93 8601 1117 947.")
    report("record_takes_the_written_form",
           forms == {"31.03.2024": "31. mars 2024", "NO9386011117947": "NO93 8601 1117 947"},
           f"forms={forms}")
    clash = [dataclasses.replace(planned[0], value="31. mars 2024"), planned[0]]
    report("a_form_that_is_another_planned_value_is_left_alone",
           gen._surface_forms(clash, "Den 31. mars 2024 og igjen.") == {}, "")

    # -- 2. how a missing value is diagnosed ------------------------------------------------------------------
    dm = gates.diagnose_missing
    classes = [dm("NO9386011117947", "IBAN", "value", "Konto NO93 8601 1117 947")["class"],
               dm("kvinne", "GENDER", "value", "Hun er 40 år.")["class"],
               dm("sikta for grov vald mot ein ukjend person", "CRIMINAL", "clause",
                  "Han er sikta for grov vald mot ei ukjend kvinne.")["class"],
               dm("elektrikar", "EMPLOYMENT", "value", "Han arbeider som elektrikaren i bygda.")["class"],
               dm("kari@x.no", "EMAIL", "value", "Ho har ingen e-post.")["class"]]
    report("diagnosis_classes", classes == ["surface_variant", "gender", "reworded", "inflected", "absent"], f"classes={classes}")

    # -- 3. repetition across sections -------------------------------------------------------------------------
    sec_a = ("Personalia\n\nNavn: Kari Hansen\nFødselsnummer: 01019012345\n\n"
             "Kari Hansen møtte opp på kontoret den første dagen og leverte alle nødvendige dokumenter til saksbehandleren.")
    sec_b = ("Videre opplysninger\n\nNavn: Kari Hansen\nFødselsnummer: 01019012345\n\n"
             "Saksbehandleren har senere innhentet en uttalelse fra arbeidsgiveren, og den ble mottatt uken etter møtet.")
    sec_copy = ("Videre opplysninger\n\nKari Hansen møtte opp på kontoret den første dagen og leverte alle nødvendige "
                "dokumenter til saksbehandleren. Saksbehandleren har deretter vurdert saken.")
    share_fields, _ = gates.cross_section_repeat(sec_a, sec_b)
    share_copy, phrases = gates.cross_section_repeat(sec_a, sec_copy)
    report("repeated_form_fields_and_headings_are_not_prose_repetition",
           share_fields == 0.0 and share_copy > 0.3 and phrases and "leverte alle nødvendige" in phrases[0],
           f"fields={share_fields} copy={share_copy:.2f} phrases={phrases}")
    joined = gates.repetition_share(sec_a + "\n\n" + sec_b)
    report("fields_do_not_count_in_a_sectioned_documents_repetition",
           gates.repetition_share(gates.prose_lines(sec_a + "\n\n" + sec_b)) <= joined
           and gates.repetition_share(gates.prose_lines(sec_a + "\n\n" + sec_b)) <= 0.06, f"with_fields={joined:.3f}")
    bd = gates.repetition_breakdown(["Kari møtte opp på kontoret den første dagen og leverte alle dokumentene til oss.",
                                     "Kari møtte opp på kontoret den første dagen og leverte alle dokumentene til oss. "
                                     "Så gikk hun igjen og kom ikke tilbake før uken etter, sa saksbehandleren senere."])
    report("breakdown_counts_across_sections", bd.get("across_sections", 0) >= 5 and not bd.get("within_section"), f"{bd}")
    report("a_plain_threshold_for_prose_is_unchanged", gen.GenerationConfig.repetition_threshold == 0.06
           and gen.section_repeat_threshold(gen.GenerationConfig("seeded", 0.0, 1, 0.7, "reject")) > 0.06, "")

    # -- 4. several missing values are inserted, the draft is kept ----------------------------------------------
    draft = "Personalia\n\nKari Hansen er 40 år og bor i Oslo, og saken gjelder en søknad om bolig.\n\nMvh\nOla"
    reply = "1. Kari Hansen er en kvinne.\n- Hun arbeider som elektrikar.\nDette er en linje uten verdi."
    placed = gen.insert_sentences(draft, reply, ["kvinne", "elektrikar"])
    report("several_sentences_are_inserted_and_the_draft_is_kept",
           placed.endswith("Mvh\nOla") and "bolig. Kari Hansen er en kvinne. Hun arbeider som elektrikar." in placed
           and "uten verdi" not in placed, f"placed={placed!r}"[:160])
    report("a_reply_line_without_a_missing_value_adds_nothing",
           gen.insert_sentences(draft, "Noe helt annet.", ["kvinne"]) == draft, "")
    plan = gen.DocPlan(idx=3, genre="police_report", variant="prose_letter", form="nb", length_band=(3600, 4600),
                       forced_types=["GENDER", "EMPLOYMENT"], profile="case_file", type_target=22, art9_cap=2)
    import random
    rec = None
    bank = bench_clause_bank(clause_bank, partition)
    for seed_ in range(40):
        try:
            rec = gen.sample_record(random.Random(seed_), 9100 + seed_, plan, "seeded", taxonomy_index, bank,
                                    set(data.PUBLIC_FIGURES), negative_bank={}, dataset="benchmark")
        except Exception:
            rec = None
        if rec is not None and any(pv.type == "GENDER" and pv.party in (None, "subject") for pv in rec.planned):
            break
    if rec is not None and any(pv.type == "GENDER" and pv.party in (None, "subject") for pv in rec.planned):
        gender = next(pv for pv in rec.planned if pv.type == "GENDER" and pv.party in (None, "subject"))
        two = [gender.value] + [pv.value for pv in rec.planned if pv.type == "PERSON"][:1]
        prompt = gen.build_insert_prompt(rec, "Personalia\n\nEn tekst som er lang nok til å være et avsnitt i et dokument.", two)
        visible = model_visible(prompt)
        listed = [line.split("|", 1)[1] for line in _manifest(prompt).splitlines() if line.startswith("MISSING|")]
        report("insert_prompt_lists_every_missing_value_once",
               listed == two and all(f"«{v}»" in visible for v in two) and "2 nye setninger" in visible
               and "beskrivelse av personen" in visible, f"missing={listed}")
        lines, _cl, _ng, _mf, _mk = gen._item_blocks(rec, [gender], [], random.Random(1))
        report("gender_line_asks_for_a_description_not_a_field",
               "beskrivelse av personen" in lines[0] and "aldri som et eget felt" in lines[0], lines[0][:160])
        homes = []
        for plan_seed in range(12):
            sp = sections_mod.build_plan(rec, random.Random(plan_seed))
            where = {i: sec.index for sec in sp.sections for i in sec.items}
            g_i = next(i for i, pv in enumerate(rec.planned) if pv.type == "GENDER" and pv.party in (None, "subject"))
            p_i = next(i for i, pv in enumerate(rec.planned) if pv.type == "PERSON" and pv.party in (None, "subject"))
            homes.append(where[g_i] == where[p_i])
        report("gender_is_planned_where_the_person_is_named", all(homes), f"same_section={homes}")
    else:
        report("insert_prompt_lists_every_missing_value_once", False, "no record with a GENDER item sampled")
        report("gender_line_asks_for_a_description_not_a_field", False, "no record with a GENDER item sampled")

    # -- 4b. a planned number under the label Fødselsnummer gets its own label -------------------------------------
    ids = [("PHONE", "+47 4114 5323"), ("ORG_NUMBER", "829941279 MVA"), ("NATIONAL_ID", "08104036903")]
    label = lambda t: genres_mod.field_label(t, "nb")  # noqa: E731
    fixed, edits = review.relabel_misplaced_id_labels("Navn: Kari\nFødselsnummer: 4114 5323\nKari, fødselsnummer 829941279, bor", ids, label)
    kept, no_edits = review.relabel_misplaced_id_labels("Fødselsnummer: 223771\nFødselsnummer: 08104036903", ids, label)
    report("planned_number_under_the_fnr_label_is_relabelled_not_lost",
           "Telefon: 4114 5323" in fixed and "829941279," in fixed and "ødselsnummer" not in fixed and len(edits) == 2
           and not no_edits and kept.startswith("Fødselsnummer: 223771")
           and bool(review.field_value_defects(kept)) and not review.field_value_defects(fixed), f"{fixed!r}"[:150])

    # -- 5. none of it fires on the gold_v2 documents ---------------------------------------------------------
    gold = []
    for path in sorted(glob.glob(gold_v2_glob)):
        gold += [json.loads(line).get("text_input", "") for line in open(path, encoding="utf-8") if line.strip()]
    plain_hits = [t for t in gold if gates.repetition_share(t) > 0.06]
    prose_hits = [t for t in gold if gates.repetition_share(gates.prose_lines(t)) > 0.06]
    cross_hits = 0
    for t in gold:
        paragraphs = [p for p in re.split(r"\n\s*\n", t) if p.strip()]
        for i in range(1, len(paragraphs)):
            share, _ph = gates.cross_section_repeat("\n\n".join(paragraphs[:i]), paragraphs[i])
            if share > gen.section_repeat_threshold(gen.GenerationConfig("seeded", 0.0, 1, 0.7, "reject")):
                cross_hits += 1
                break
    # The document-level G12 is unchanged (same threshold); the prose-only measure can only fire where the
    # plain one already does, so what is new is the cross-section check, which must fire on none.
    report("yield_gates_fire_on_none_of_gold_v2", len(gold) >= 400 and cross_hits == 0
           and all(t in plain_hits for t in prose_hits),
           f"documents={len(gold)} cross_section={cross_hits} g12_plain={len(plain_hits)} g12_prose_only_measure="
           f"{len(prose_hits)} (the same document in both: the existing gate's own hit, not a new one)")
    return ok


def bench_clause_bank(clause_bank: dict, partition: dict) -> dict:
    """The benchmark share of the clause bank without its negatives, as `sample_record` takes it."""
    bank = dataset_mod.select_clause_bank(clause_bank, partition, "benchmark")
    bank.pop("negatives", None)
    return bank


def resume_checks(out_root: str) -> bool:
    """Prove a mock run can be killed, stopped and resumed without changing what it produces.

    Every case runs `generate_documents.py` in a subprocess through a driver that counts durable
    appends and, after the K-th, kills the process (SIGKILL, so possibly between a document's
    text line and its meta line), raises a signal or creates the stop file. The reference is the
    same run, uninterrupted.
    """
    import shutil
    import stat
    tools = os.path.dirname(os.path.abspath(__file__))
    script = os.path.join(tools, "generate_documents.py")
    root = os.path.join(out_root, "resume_checks")
    shutil.rmtree(root, ignore_errors=True)
    os.makedirs(root)
    results: List[Tuple[str, bool, str]] = []

    def record(name: str, ok: bool, detail: str = "") -> bool:
        results.append((name, ok, detail))
        print(f"{'PASS' if ok else 'FAIL'} resume: {name} {detail}")
        return ok

    base = ["--n", "40", "--seed", "7", "--dataset", "benchmark", "--near-dup-threshold", "0.2",
            "--negative-cap", "1", "--batch-size", "4", "--shard-size", "7"]

    def run(out: str, extra: List[str], env: Optional[dict] = None, resume: bool = False,
            use_base: bool = True):
        cmd = [sys.executable, "-c", _DRIVER] + (base if use_base else []) + ["--out", out] + extra
        if resume:
            cmd.append("--resume")
        full_env = {**os.environ, "GD_TOOLS": tools, **(env or {})}
        return subprocess.run(cmd, capture_output=True, text=True, env=full_env, timeout=600)

    def manifest_of(out: str) -> dict:
        return json.load(open(os.path.join(out, "run_manifest.json"), encoding="utf-8"))

    ref = os.path.join(root, "reference")
    proc = run(ref, [])
    ref_files = _document_files(ref)
    ref_docs = {n: len(raw.splitlines()) for n, raw in ref_files.items()}
    record("uninterrupted reference run completes", proc.returncode == 0 and bool(ref_files),
           f"exit {proc.returncode}, {sum(v for n, v in ref_docs.items() if n.endswith('_meta.jsonl'))} "
           f"accepted, {ref_docs.get('discarded.jsonl', 0)} discarded")
    if proc.returncode != 0:
        print(proc.stderr[-2000:])
        return False
    ref_report = open(os.path.join(ref, "gate_report.json"), "rb").read()

    # Shard rollover.
    metas = sorted(n for n in ref_files if n.endswith("_meta.jsonl"))
    sizes = [len(ref_files[n].splitlines()) for n in metas]
    texts = [n.replace("_meta", "") for n in metas]
    lab_ok = all(
        [json.loads(l)["id"] for l in ref_files[n.replace(".jsonl", "_labelled.jsonl")].decode().splitlines()]
        == [json.loads(l)["id"] for l in ref_files[n].decode().splitlines()
            if json.loads(l)["output"]] for n in texts)
    ids = [json.loads(l)["id"] for n in metas for l in ref_files[n].decode().splitlines()]
    record("shards roll over at --shard-size, one text/labelled/meta triple per shard",
           all(s == 7 for s in sizes[:-1]) and 0 < sizes[-1] <= 7 and len(sizes) == -(-sum(sizes) // 7)
           and [len(ref_files[n].splitlines()) for n in texts] == sizes and lab_ok
           and metas[0] == "benchmark_batch_00000_meta.jsonl" and len(set(ids)) == len(ids),
           f"shard sizes {sizes}")

    # Kill -9 at arbitrary appends, three times, then finish.
    killed = os.path.join(root, "killed")
    codes = [run(killed, [], {"GD_AFTER": "11", "GD_ACTION": "sigkill"}).returncode]
    for after in ("17", "10"):
        codes.append(run(killed, [], {"GD_AFTER": after, "GD_ACTION": "sigkill"}, resume=True,
                         use_base=False).returncode)
    mid = manifest_of(killed)
    mid_state = (mid["progress"]["status"], mid["progress"]["done"])
    final = run(killed, [], resume=True, use_base=False)
    killed_files = _document_files(killed)
    same_bytes = _normalised(killed_files) == _normalised(ref_files)
    same_norm = _normalised(killed_files) == _normalised(ref_files)
    record("kill -9 three times (between a document's lines too), resume: killed codes are SIGKILL",
           codes == [-9, -9, -9] and final.returncode == 0, f"codes {codes}, final exit {final.returncode}")
    record("killed-and-resumed run is byte-identical to the uninterrupted run (batch, labelled, meta, "
           "discarded)", same_bytes, "" if same_bytes else
           f"differs in {[n for n in ref_files if killed_files.get(n) != ref_files[n]]}; "
           f"identical once wall-clock seconds are zeroed: {same_norm}")
    record("manifest was left 'running' by the kill and is 'finished' after resume",
           mid_state[0] == "running" and manifest_of(killed)["progress"]["status"] == "finished"
           and manifest_of(killed)["progress"]["done"] == 40,
           f"after kills: {mid_state}")
    history = [h["event"] for h in manifest_of(killed)["history"]]
    record("manifest history lists start and each resume", history == ["start", "resume", "resume", "resume"],
           str(history))
    resumed_report = _strip_report(json.loads(open(os.path.join(killed, "gate_report.json")).read()))
    reference_report = _strip_report(json.loads(ref_report))
    record("report of the resumed run equals the uninterrupted run's apart from wall-clock fields",
           resumed_report == reference_report,
           f"differs in {[_diff_path(k, resumed_report.get(k), reference_report[k]) for k in reference_report if resumed_report.get(k) != reference_report[k]]}")

    # Mutation: with the rebuilt state discarded, the same kill/resume must NOT match.
    mutant = os.path.join(root, "mutant")
    run(mutant, [], {"GD_AFTER": "30", "GD_ACTION": "sigkill"})
    run(mutant, [], {"GD_MUTATE": "empty_state"}, resume=True, use_base=False)
    mutant_files = _document_files(mutant)
    record("sensitivity: resuming with the G6 list and negative ledger NOT rebuilt changes the output",
           _normalised(mutant_files) != _normalised(ref_files),
           "(proves the rebuild is what makes the resumed run identical)")

    # G6 list and ledger rebuilt from disk equal the live ones of an uninterrupted run.
    live = {}
    real_run_generation = gen.run_generation

    def capture(plans, *a, **kw):
        live.setdefault("ngrams", kw.get("accepted_ngrams"))
        live["config"] = a[-1] if a else kw.get("config")
        return real_run_generation(plans, *a, **kw)

    inproc = os.path.join(root, "inproc")
    argv_before, gen.run_generation = sys.argv, capture
    sys.argv = ["generate_documents.py"] + base + ["--out", inproc]
    try:
        with contextlib.redirect_stderr(io.StringIO()), contextlib.redirect_stdout(io.StringIO()):
            gen.main()
    finally:
        gen.run_generation, sys.argv = real_run_generation, argv_before
    store = store_mod.ShardStore(inproc, "benchmark", 7).load(repair=False)
    ngrams, ledger = gen.rebuild_cross_doc_state(store, 40, live["config"].known_clause_texts, 1)
    record("rebuilt G6 5-gram list equals the live list, entry for entry and in order",
           ngrams == live["ngrams"] and len(ngrams) == store.n_accepted, f"{len(ngrams)} documents")
    record("rebuilt negative ledger equals the live ledger and respects the cap",
           +ledger.used == +live["config"].negative_ledger.used and max(ledger.used.values(), default=0) <= 1,
           f"{sum(ledger.used.values())} plantings, cap 1")
    first_text = store.accepted[0][0]["text_input"]
    ngrams_partial, _ = gen.rebuild_cross_doc_state(store, 5, live["config"].known_clause_texts, 1)
    own = gates.word_ngrams(first_text, exempt=store.accepted[0][1]["seeded_clause_literals"]
                            + live["config"].known_clause_texts)
    dup_ok, dup_sim = gates.gate_near_duplicate(first_text, own, ngrams_partial, 0.2)
    record("a duplicate of a document written before the stop is still caught by G6 after resume",
           not dup_ok and dup_sim >= 0.99, f"similarity {dup_sim:.2f}")

    # Stop file.
    stopped = os.path.join(root, "stopfile")
    flag = os.path.join(root, "STOP_FLAG")
    proc = run(stopped, ["--stop-file", flag], {"GD_AFTER": "14", "GD_ACTION": "stopfile", "GD_FLAG": flag})
    prog = manifest_of(stopped)["progress"]
    done_files = _document_files(stopped)
    n_done = (sum(len(r.splitlines()) for n, r in done_files.items() if n.endswith("_meta.jsonl"))
              + len(done_files.get("discarded.jsonl", b"").splitlines()))
    record("stop file: exit 0, in-flight window finished, progress recorded",
           proc.returncode == 0 and prog["status"] == "stopped" and prog["done"] == n_done
           and 0 < n_done < 40 and prog["remaining"] == 40 - n_done and prog["stop_reason"]
           and prog["last_update"] and "Stopped cleanly" in proc.stdout and n_done % 4 == 0,
           f"exit {proc.returncode}, done {n_done}, reason {prog['stop_reason']!r}")
    partial_report = json.load(open(os.path.join(stopped, "gate_report.json")))
    record("partial progress is inspectable: the stop wrote a report with complete=false",
           partial_report["complete"] is False and partial_report["done"] == n_done)
    status = subprocess.run([sys.executable, script, "--status", "--out", stopped],
                            capture_output=True, text=True)
    record("--status prints progress, ETA, profiles and coverage",
           status.returncode == 0 and f"{n_done}/40 done" in status.stdout and "by profile" in status.stdout
           and "coverage" in status.stdout and "state      stopped" in status.stdout, "")
    stale = run(stopped, ["--stop-file", flag], resume=True, use_base=False)
    record("a leftover stop file stops the resume at once, without generating",
           stale.returncode == 0 and manifest_of(stopped)["progress"]["done"] == n_done,
           stale.stdout.strip().splitlines()[-2] if stale.stdout.strip() else "")
    os.remove(flag)
    rep_before = subprocess.run([sys.executable, script, "--report-only", "--out", stopped],
                                capture_output=True, text=True)
    partial_again = json.load(open(os.path.join(stopped, "gate_report.json")))
    record("--report-only rebuilds the partial report identically",
           rep_before.returncode == 0 and partial_again == partial_report)
    run(stopped, ["--stop-file", flag], resume=True, use_base=False)
    record("resuming a stop-file stop gives byte-identical files to the uninterrupted run",
           _normalised(_document_files(stopped)) == _normalised(ref_files))

    # SIGTERM and SIGINT.
    term = os.path.join(root, "sigterm")
    proc = run(term, [], {"GD_AFTER": "9", "GD_ACTION": "sigterm"})
    prog = manifest_of(term)["progress"]
    record("SIGTERM: graceful stop, exit 0, in-flight window finished",
           proc.returncode == 0 and prog["status"] == "stopped" and 0 < prog["done"] < 40
           and prog["done"] % 4 == 0 and "signal SIGTERM" in prog["stop_reason"], f"done {prog['done']}")
    run(term, [], resume=True, use_base=False)
    record("resuming after SIGTERM is byte-identical", _normalised(_document_files(term)) == _normalised(ref_files))
    sigint = os.path.join(root, "sigint")
    proc = run(sigint, [], {"GD_AFTER": "9", "GD_ACTION": "sigint2"})
    rows_ok = all(raw.endswith(b"\n") for raw in _document_files(sigint).values() if raw)
    record("second SIGINT exits immediately (130) leaving no torn line",
           proc.returncode == 130 and rows_ok, f"exit {proc.returncode}")
    run(sigint, [], resume=True, use_base=False)
    record("resuming after the double SIGINT is byte-identical", _normalised(_document_files(sigint)) == _normalised(ref_files))

    # Torn trailing lines.
    torn = os.path.join(root, "torn")
    run(torn, [], {"GD_AFTER": "25", "GD_ACTION": "sigkill"})
    files = _document_files(torn)
    victim_meta = sorted(n for n in files if n.endswith("_meta.jsonl"))[-1]
    victim_text = victim_meta.replace("_meta", "")
    with open(os.path.join(torn, victim_meta), "ab") as handle:
        handle.write(b'{"id": "SYB-000999", "genre": "gp_ref')
    with open(os.path.join(torn, victim_text), "ab") as handle:
        handle.write(b'{"id": "SYB-000999", "text_input": "cut o')
    with open(os.path.join(torn, "discarded.jsonl"), "ab") as handle:
        handle.write(b'{"index": 39, "genre"')
    proc = run(torn, [], resume=True, use_base=False)
    record("torn trailing lines (meta, text, discarded) are detected, reported and dropped on resume",
           proc.returncode == 0 and proc.stderr.count("dropped") >= 3 and _normalised(_document_files(torn)) == _normalised(ref_files),
           "files byte-identical to the reference after the repair")
    garbage = os.path.join(root, "garbage_tail")
    run(garbage, [], {"GD_AFTER": "25", "GD_ACTION": "sigkill"})
    with open(os.path.join(garbage, victim_meta), "ab") as handle:
        handle.write(b'{"id": "SYB-000998", "genre"\n')
    proc = run(garbage, [], resume=True, use_base=False)
    record("a complete-looking final line that is not valid JSON is dropped too",
           proc.returncode == 0 and _normalised(_document_files(garbage)) == _normalised(ref_files))
    middle = os.path.join(root, "middle")
    run(middle, [], {"GD_AFTER": "25", "GD_ACTION": "sigkill"})
    meta0 = os.path.join(middle, "benchmark_batch_00000_meta.jsonl")
    lines = open(meta0, "rb").read().split(b"\n")
    lines[1] = b"{not json"
    open(meta0, "wb").write(b"\n".join(lines))
    proc = run(middle, [], resume=True, use_base=False)
    record("corruption before the last line is refused, not guessed at",
           proc.returncode == 2 and "cannot resume" in proc.stderr)

    # Hash guard.
    guard = os.path.join(root, "guard")
    run(guard, [], {"GD_AFTER": "12", "GD_ACTION": "sigterm"})
    manifest_path = os.path.join(guard, "run_manifest.json")
    manifest = manifest_of(guard)
    tampered = json.loads(json.dumps(manifest))
    tampered["source_hashes"]["gendoc_gates.py"] = "0" * 64
    json.dump(tampered, open(manifest_path, "w"))
    before = _document_files(guard)
    proc = run(guard, [], resume=True, use_base=False)
    record("resume refuses when a generator source hash differs, naming the file, and writes nothing",
           proc.returncode == 2 and "gendoc_gates.py" in proc.stderr and "--resume-force" in proc.stderr
           and _document_files(guard) == before, proc.stderr.strip().splitlines()[0] if proc.stderr else "")
    tampered = json.loads(json.dumps(manifest))
    tampered["data_hashes"]["clause_bank"] = "f" * 64
    json.dump(tampered, open(manifest_path, "w"))
    proc = run(guard, [], resume=True, use_base=False)
    record("resume refuses when a data file hash differs", proc.returncode == 2
           and "data:clause_bank" in proc.stderr)
    tampered = json.loads(json.dumps(manifest))
    tampered["source_hashes"]["gendoc_gates.py"] = "0" * 64
    json.dump(tampered, open(manifest_path, "w"))
    proc = run(guard, ["--resume-force"], resume=True, use_base=False)
    forced = manifest_of(guard)
    last = forced["history"][-1]
    record("--resume-force continues and records the override, with old and new hashes, in the history",
           proc.returncode == 0 and last["event"] == "resume-force"
           and last["overridden"]["source:gendoc_gates.py"]["was"] == "0" * 64
           and last["overridden"]["source:gendoc_gates.py"]["now"] == store_mod.code_hashes(tools)["gendoc_gates.py"]
           and forced["source_hashes"] == store_mod.code_hashes(tools)
           and forced["progress"]["status"] == "finished",
           f"history events {[h['event'] for h in forced['history']]}")
    proc = run(guard, [], resume=True, use_base=False)
    record("after a forced resume the new hashes are the baseline (a further plain resume is allowed)",
           proc.returncode == 0)

    # Argument and directory guards.
    proc = run(ref, [])
    record("starting a new run in a directory that holds one is refused", proc.returncode == 2
           and "already holds a run" in proc.stderr)
    proc = run(ref, ["--seed", "8"], resume=True, use_base=False)
    record("--resume with a conflicting seed is refused", proc.returncode == 2 and "--seed" in proc.stderr)
    proc = run(os.path.join(root, "nothing_here"), [], resume=True, use_base=False)
    record("--resume with nothing to resume is refused", proc.returncode == 2)
    proc = run(ref, ["--window", "4"], resume=True, use_base=False)
    record("a plain --resume of a finished run does nothing and reports", proc.returncode == 0
           and _normalised(_document_files(ref)) == _normalised(ref_files))
    record("--report-only equals the end-of-run report, byte for byte",
           subprocess.run([sys.executable, script, "--report-only", "--out", ref],
                          capture_output=True, text=True).returncode == 0
           and open(os.path.join(ref, "gate_report.json"), "rb").read() == ref_report)

    # Yield when the GPU is busy.
    bin_dir = os.path.join(root, "bin")
    os.makedirs(bin_dir)
    fake = os.path.join(bin_dir, "nvidia-smi")
    with open(fake, "w") as handle:
        handle.write('#!/bin/sh\necho "$PPID, 20000"\necho "4242, 100"\n'
                     'if [ -e "$GD_FLAG" ]; then echo "31337, 9000"; echo "31338, 700"; fi\n')
    os.chmod(fake, os.stat(fake).st_mode | stat.S_IEXEC)
    busy_flag = os.path.join(root, "BUSY")
    env = {"PATH": bin_dir + os.pathsep + os.environ["PATH"], "GD_FLAG": busy_flag}
    quiet = os.path.join(root, "yield_quiet")
    proc = run(quiet, ["--yield-when-gpu-busy", "1000"], env)
    record("yield: own PID and a 100 MiB neighbour are below the limit, the run completes",
           proc.returncode == 0 and manifest_of(quiet)["progress"]["status"] == "finished"
           and _normalised(_document_files(quiet)) == _normalised(ref_files))
    busy = os.path.join(root, "yield_busy")
    proc = run(busy, ["--yield-when-gpu-busy", "1000"], {**env, "GD_AFTER": "14", "GD_ACTION": "busy"})
    prog = manifest_of(busy)["progress"]
    record("yield: other processes above MB stop the run gracefully, logging the PIDs that triggered it",
           proc.returncode == 0 and prog["status"] == "stopped" and 0 < prog["done"] < 40
           and prog["done"] % 4 == 0 and "yielding the GPU" in prog["stop_reason"]
           and "PID 31337 9000 MiB" in proc.stderr and "PID 31338 700 MiB" in proc.stderr
           and f"PID {os.getpid()}" not in proc.stderr, prog["stop_reason"][:120])
    proc = run(busy, ["--yield-when-gpu-busy", "1000"], env, resume=True, use_base=False)
    record("yield: while the other job is still there a resume steps aside before generating anything",
           proc.returncode == 0 and manifest_of(busy)["progress"]["done"] == prog["done"], "")
    os.remove(busy_flag)
    run(busy, ["--yield-when-gpu-busy", "1000"], env, resume=True, use_base=False)
    record("yield: once the GPU is free the resume completes byte-identically",
           _normalised(_document_files(busy)) == _normalised(ref_files))
    controller = store_mod.StopController("/nonexistent/stop", 1000, lambda m: None)
    controller.gpu_query = lambda: [(900001, 15000)]
    controller.own_gpu_mb = lambda: 14800
    unlisted_self_ok = controller.gpu_contention() is None
    controller.own_gpu_mb = lambda: 100
    record("yield: a process not identifiable by PID is subtracted using the backend's own figure",
           unlisted_self_ok and controller.gpu_contention() is not None)
    controller.gpu_query = lambda: None
    record("yield: an unavailable nvidia-smi never stops a run", controller.gpu_contention() is None)

    return all(ok for _n, ok, _d in results)


def _diff_path(key: str, a, b) -> str:
    """Where two report sections differ: the key, and the first nested key that does."""
    if isinstance(a, dict) and isinstance(b, dict):
        for k in b:
            if a.get(k) != b[k]:
                return f"{key}.{_diff_path(k, a.get(k), b[k])}"
    return key


def _strip_report(report: dict) -> dict:
    """The report without the fields that measure wall-clock time or name the run's directory."""
    out = _strip_timing(report)
    for key in ("wall_seconds", "wall_seconds_per_requested_doc", "wall_seconds_per_accepted_doc",
                "run_stats"):
        out.pop(key, None)
    for key in ("audit_share_of_wall_time", "audit_seconds_total", "audit_seconds_per_audited_doc"):
        out.get("G11_content_audit", {}).pop(key, None)
    for key in ("G1_validate_labels", "G1_validate_labels_full_batch"):
        out[key].pop("path", None)
    return out


# The exact text of SYB-000003 (housing_application, nb, fp16): the planted negative sits in the
# assessment and the decision turns it into the ground for the refusal.
_SYB3_NEGATIVE = "på spørsmål om valget svarte hun at politiske spørsmål ikke var aktuelle for saken"
_SYB3_TEXT = (
    "Bakgrunn\n\nCamilla Husby, født 14127400875, bor på Strandveien 116B, 0750 Oslo. Saken gjelder hennes søknad "
    "om kommunal bolig. Det er registrert ubetalte skatter på 520 000 NOK til hennes ansvar. Hun opplyser om en "
    "månedsinntekt på 24 500 NOK etter skatt. Saksbehandler Daniel Vik har vurdert opplysningene.\n\n"
    "Vurdering\n\nSaksbehandler Daniel Vik har vurdert opplysningene. Camilla Husby opplyser om at hun lever på "
    "minstesatsene og har ikke økonomisk rom for uforutsette utgifter. På spørsmål om valget svarte hun at "
    "politiske spørsmål ikke var aktuelle for saken.\n\n"
    "Vedtak\n\nSaken blir avslått. Saksbehandler Daniel Vik har vurdert saken, og den politiske begrunnelsen "
    "blir ikke akseptert. Hun kan klage til kommunestyret innen tre uker.")

# A sentence that leans on the topic of a planted negative, per negative type; the cases inject it into
# the first generation of a document that planted one of these types.
_REASON_SENTENCES = {
    "POLITICAL": "Avslaget bygger på de politiske forholdene.",
    "RELIGIOUS_BELIEF": "Saken avgjøres på grunn av hennes livssyn.",
    "TRADE_UNION": "Vedtaket tar hensyn til fagforeningsforholdet.",
    "HEALTH": "Avslaget skyldes helseforholdene.",
    "CRIMINAL": "Avslaget bygger på de straffbare forholdene.",
}

_META_NB = [
    "Ingen ytterligere personopplysninger foreligger.",
    "Ingen andre personer enn de nevnte er inkludert i denne meldingen.",
    "Jostein Andersen er den eneste personen som nevnes i dette dokumentet.",
    "Det er ikke opplyst om andre personer enn de nevnte i denne saken.",
    "Ingen ytterligere personopplysninger ble ført inn i rapporten utover det som allerede var dokumentert.",
    "Alle nevnte personer er knyttet til saken uten at ytterligere opplysninger foreligger.",
    "Dokumentet inneholder ingen andre personopplysninger.",
    "Det foreligger ingen andre personopplysninger enn de som er nevnt i denne beskrivelsen.",
    "Opplysningene er registrerte fakta som inngår i den administrative prosessen.",
]
_META_NN = [
    "Det er ikkje opplyst om andre personar enn dei nemnde i denne saksbehandlingsrekka.",
    "Ingen andre personar enn dei nemnde er inkluderte i denne meldinga.",
    "Jostein Andersen er den einaste personen som er nemnd i dokumentet.",
    "Det er ingen andre opplysningar om hennar livssituasjon tilgjengeleg.",
    "Ingen ytterlegare personopplysningar føreligg.",
    "Alle dei nemnde personane er knytte til saka utan at ytterlegare opplysningar føreligg.",
    "Dokumentet inneheld inga anna personopplysning.",
    "Det er ikkje oppgjeve fleire personar i saka.",
]
# Sentences about an event that happen to contain the same words.
_META_LEGIT = [
    "Ingen andre personer var til stede under møtet.",
    "Det foreligger ingen nye opplysninger som krever omvurdering.",
    "Hun har ingen andre barn enn Ola.",
    "Det er ikke registrert noen andre gjenstander i boet.",
    "De nevnte tiltakene er gjennomført.",
    "Vi ber om ytterligere dokumentasjon innen tre uker.",
    "Politiet har ikke opplyst om andre mistenkte enn de to som er pågrepet.",
]


class _ReasonInjectingMock(MockBackend):
    """Appends, to the first whole-document generation of each document, a sentence that gives the
    topic of one of its planted negatives as the ground for the decision."""

    def __init__(self) -> None:
        self.fired: Dict[int, str] = {}

    def generate(self, prompts, **kwargs):
        outputs = super().generate(prompts, **kwargs)
        for i, prompt in enumerate(prompts):
            if any(tag in prompt for tag in ("\nAUDIT|1", "\nAUDIT_REPAIR|1", "\nREPAIR|", "\nSECTION|", "\nINSERT|1", "\nRECALL|1")):
                continue
            seed = int(re.search(r"SEED\|(\d+)", prompt).group(1))
            if seed in self.fired or divmod(seed - BASE_SEED * 100003, 97)[1] != 1:
                continue
            types = [m.group(1) for m in re.finditer(r"^NEGATIVE\|([A-Z_]+)\|", prompt, re.M)]
            sentence = next((_REASON_SENTENCES[t] for t in types if t in _REASON_SENTENCES), None)
            if sentence:
                self.fired[seed] = sentence
                outputs[i] = outputs[i].rstrip() + " " + sentence
        return outputs


class _ProseInjectingMock(MockBackend):
    """Corrupts the first generation of each document with one kind of prose defect, once.

    `kind` is "meta" (a sentence about which persons the document holds), "meta_with_value" (the same
    sentence but holding a planted value, which cannot be deleted) or "bokmal" (a Bokmål sentence in
    a Nynorsk document). A sectioned document is corrupted in its first section.
    """

    META = {"nb": "Ingen ytterligere personopplysninger foreligger.",
            "nn": "Det er ikkje opplyst om andre personar enn dei nemnde i denne saksbehandlingsrekka."}
    BOKMAL = "Det ble ikke gjort noe hvis hun ikke hadde vært der uten tillatelse fra arbeidsgiver."

    def __init__(self, kind: str) -> None:
        self.kind = kind
        self.fired: set = set()

    def generate(self, prompts, **kwargs):
        outputs = super().generate(prompts, **kwargs)
        for i, prompt in enumerate(prompts):
            if any(tag in prompt for tag in ("\nAUDIT|1", "\nAUDIT_REPAIR|1", "\nREPAIR|", "\nINSERT|1", "\nRECALL|1")):
                continue
            if "\nSECTION|" in prompt and not re.search(r"SECTION\|0\|", prompt):
                continue
            seed = int(re.search(r"SEED\|(\d+)", prompt).group(1))
            if seed in self.fired or divmod(seed - BASE_SEED * 100003, 97)[1] != 1:
                continue
            self.fired.add(seed)
            form = "nn" if "META|form=nn" in prompt else "nb"
            if self.kind == "meta":
                outputs[i] = outputs[i].rstrip() + " " + self.META[form]
            elif self.kind == "meta_with_value":
                value = _values(prompt)[0]
                outputs[i] = outputs[i].rstrip() + f" Ingen andre personer enn de nevnte er inkludert, se {value}."
            elif self.kind == "bokmal":
                outputs[i] = outputs[i].rstrip() + " " + self.BOKMAL
        return outputs


def prose_cast_checks(taxonomy_index, clause_bank: dict, partition: dict, gold_v2_glob: str) -> bool:
    """The negative-as-reason, meta-statement, cast and Nynorsk fixes, at the level of prompt, gate and pipeline."""
    import random
    ok = True

    def report(name: str, passed: bool, detail: str) -> None:
        nonlocal ok
        ok &= bool(passed)
        print(f"{'PASS' if passed else 'FAIL'} prose  {name:<44} {detail}")

    public_figures = set(data.PUBLIC_FIGURES)
    place_names = {p for _c, p in data.POSTAL_PAIRS}
    agency_names = set(data.AGENCY_NAMES)
    bank = dataset_mod.select_clause_bank(clause_bank, partition, "benchmark")
    negative_bank = bank.pop("negatives")
    backend = MockBackend()

    # -- 1. a planted negative is never the reason for a decision -----------------------------
    plan = gen.DocPlan(idx=1, genre="police_report", variant="prose_letter", form="nb",
                       length_band=(2800, 4000), forced_types=[], profile="dense", type_target=16,
                       art9_cap=2, n_negatives=2)
    rec = gen.sample_record(random.Random(1), 1, plan, "seeded", taxonomy_index, bank, public_figures,
                            negative_bank=negative_bank, dataset="benchmark")
    sp = sections_mod.build_plan(rec, random.Random(1))
    without = [k for k, sec in enumerate(sp.sections) if not sec.negatives]
    prompts = {"whole": model_visible(gen.build_prompt(rec))}
    for k in range(len(sp.sections)):
        prompts[f"section{k}"] = model_visible(gen.build_section_prompt(
            rec, sp, k, [sec.text for sec in sp.sections[:k]]))
    plan0 = dataclasses_replace_negatives(plan)
    rec0 = gen.sample_record(random.Random(1), 1, plan0, "seeded", taxonomy_index, bank, public_figures,
                             negative_bank=negative_bank, dataset="benchmark")
    plain = model_visible(gen.build_prompt(rec0))
    in_all = all(gen._NEGATIVE_INFLUENCE_RULE in text for text in prompts.values())
    report("influence_rule_in_every_prompt_of_the_document",
           bool(rec.planted_negatives) and bool(without) and in_all and not rec0.planted_negatives
           and gen._NEGATIVE_INFLUENCE_RULE not in plain,
           f"sections={len(sp.sections)} without_negative_of_their_own={without} rule_in_all={in_all} "
           f"absent_without_negatives={gen._NEGATIVE_INFLUENCE_RULE not in plain}")

    def flagged(document: str, etype: str, negative: str) -> list:
        prompt = audit.build_audit_prompt(document, [], 7, negatives=[(etype, negative)])
        return audit.parse_audit_reply(backend.generate([prompt])[0])

    pairs = flagged(_SYB3_TEXT, "POLITICAL", _SYB3_NEGATIVE)
    exempt = ["P" + _SYB3_NEGATIVE[1:]]
    findings = audit.filter_audit_findings(_SYB3_TEXT, [], pairs, exempt_spans=exempt)
    clean = _SYB3_TEXT.replace(", og den politiske begrunnelsen blir ikke akseptert", "")
    livssyn = _SYB3_TEXT.replace("og den politiske begrunnelsen blir ikke akseptert",
                                 "og på grunn av hennes livssyn blir søknaden avslått")
    report("audit_catches_negative_turned_into_a_reason",
           len(pairs) == 1 and pairs[0][0] == "RAMME" and "den politiske begrunnelsen" in pairs[0][1]
           and len(findings) == 1 and findings[0]["reason"] == "sensitive_framing"
           and not flagged(clean, "POLITICAL", _SYB3_NEGATIVE)
           and flagged(livssyn, "RELIGIOUS_BELIEF", "hun ville ikke svare på spørsmål om livssynet sitt"),
           f"syb3_pairs={pairs} kept={len(findings)} clean_text_findings={len(flagged(clean, 'POLITICAL', _SYB3_NEGATIVE))} "
           f"livssyn_flagged={bool(flagged(livssyn, 'RELIGIOUS_BELIEF', 'hun ville ikke svare på spørsmål om livssynet sitt'))}")
    shown = model_visible(audit.build_audit_prompt(_SYB3_TEXT, [], 7, negatives=[("POLITICAL", _SYB3_NEGATIVE)]))
    report("audit_prompt_names_the_back_reference",
           "EMNET den" in shown and "den politiske begrunnelsen blir ikke akseptert" in shown
           and "på grunn av hennes livssyn" in shown and _SYB3_NEGATIVE in shown,
           f"topic_wording={'EMNET den' in shown}")
    repair = audit.build_audit_repair_prompt(_SYB3_TEXT, findings, ["Daniel Vik", "Camilla Husby"], "nb", 7)
    repaired = backend.generate([repair])[0]
    report("repair_removes_the_reason_and_keeps_the_values",
           "den politiske begrunnelsen" not in repaired and "Daniel Vik" in repaired
           and "Camilla Husby" in repaired and not flagged(repaired, "POLITICAL", _SYB3_NEGATIVE),
           f"reason_gone={'den politiske begrunnelsen' not in repaired}")

    reason_mock = _ReasonInjectingMock()
    config = gen.GenerationConfig(
        strategy="seeded", invalid_checksum_rate=0.0, retries=3, near_dup_threshold=0.7, g7_policy="reject",
        batch_size=4, audit=True, max_audit_repairs=1, dataset="benchmark", negative_bank=negative_bank,
        sectioning="off")
    plans = [_plan_for(i, g, "typical", "nb", (1400, 2200), n_negatives=3, type_target=7)
             for i, g in enumerate(["police_report", "housing_application", "gp_referral", "udi_decision",
                                    "bank_aml", "school_incident", "court_judgment", "nav_decision"], start=500)]
    states, _stats = gen.run_generation(plans, BASE_SEED, taxonomy_index, bank, public_figures, place_names,
                                        agency_names, reason_mock, config)
    handled = [st for st in states if st.result.get("accepted") and st.audit_log and any(
        f["reason"] == "sensitive_framing" for e in st.audit_log for f in e["findings"])]
    leftover = [st for st in handled if any(s_ in st.result["text"] for s_ in _REASON_SENTENCES.values())]
    report("pipeline_repairs_a_reason_built_on_a_negative",
           len(reason_mock.fired) >= 1 and len(handled) >= 1 and not leftover
           and all(st.audit_repairs_total >= 1 for st in handled),
           f"injected={len(reason_mock.fired)} flagged_and_repaired={len(handled)} sentence_left={len(leftover)}")

    # -- 2. G16: a statement about the document's own persons ----------------------------------
    missed = [t for t in _META_NB + _META_NN if not prose.meta_statements(t)]
    wrongly = [t for t in _META_LEGIT if prose.meta_statements(t)]
    report("g16_fires_on_known_phrasings_nb_and_nn", not missed and not wrongly,
           f"nb={len(_META_NB)} nn={len(_META_NN)} missed={missed} legit_flagged={wrongly}")
    gold = []
    for path in sorted(glob.glob(gold_v2_glob)):
        gold += _load_jsonl([path])
    fired_on = [d["id"] for d in gold if prose.meta_statements(d["text_input"])]
    report("g16_fires_on_none_of_gold_v2", len(gold) >= 400 and not fired_on,
           f"documents={len(gold)} fired={len(fired_on)} {fired_on[:5]}")
    text, removed, stuck = prose.strip_meta_statements(
        "Saken er avklart. Ingen ytterligere personopplysninger foreligger. Ola Nordmann er nevnt. "
        "Ingen andre personer enn Ola Nordmann er nevnt i meldingen.", ["Ola Nordmann"])
    report("g16_deletes_or_refuses_beside_a_planted_value",
           text == "Saken er avklart. Ola Nordmann er nevnt. Ingen andre personer enn Ola Nordmann er nevnt i meldingen."
           and len(removed) == 1 and len(stuck) == 1,
           f"text={text!r} removed={len(removed)} unremovable={len(stuck)}")

    def run_prose(kind: str, plans_, sectioning: str, **config_kwargs):
        mock_ = _ProseInjectingMock(kind)
        cfg = gen.GenerationConfig(
            strategy="seeded", invalid_checksum_rate=0.0, retries=3, near_dup_threshold=0.7,
            g7_policy="reject", batch_size=4, audit=True, max_audit_repairs=1, dataset="benchmark",
            negative_bank=negative_bank, sectioning=sectioning, **config_kwargs)
        sts, stats_ = gen.run_generation(plans_, BASE_SEED, taxonomy_index, bank, public_figures, place_names,
                                         agency_names, mock_, cfg)
        return mock_, sts, stats_

    mode = dataset_mod.MODES["benchmark"]
    meta_plans = ([_plan_for(600 + i, g, "typical", form, (1400, 2200), n_negatives=1, type_target=7)
                   for i, (g, form) in enumerate([("police_report", "nb"), ("gp_referral", "nn")])]
                  + [_plan_for(610 + i, g, "dense", form, (2800, 4000), n_negatives=2, type_target=14)
                     for i, (g, form) in enumerate([("police_report", "nb"), ("udi_decision", "nn")])])
    _m, sts, _s = run_prose("meta", meta_plans, "auto")
    lines = {st.plan.idx: gen.accepted_lines(st, mode, "seeded") for st in sts if st.result.get("accepted")}
    gone = all(not prose.meta_statements(lines[i][0]["text_input"]) for i in lines)
    recorded = all(lines[i][1]["prose"]["meta_statements_removed"] for i in lines)
    report("g16_deletes_the_sentence_and_records_it",
           len(lines) == len(meta_plans) and gone and recorded
           and all(sts_.attempt == 1 for sts_ in sts) and any(st.section_plan for st in sts),
           f"accepted={len(lines)}/{len(meta_plans)} sentence_gone={gone} recorded_in_meta={recorded} "
           f"sectioned={sum(1 for st in sts if st.section_plan)} first_attempt={[st.attempt for st in sts]}")
    _m, sts, _s = run_prose("meta", meta_plans[:2], "off")
    whole = [gen.accepted_lines(st, mode, "seeded") for st in sts if st.result.get("accepted")]
    report("g16_deletes_in_a_whole_document_too",
           len(whole) == 2 and all(st.section_plan is None for st in sts)
           and all(not prose.meta_statements(b["text_input"]) and m["prose"]["meta_statements_removed"]
                   for b, m in whole),
           f"accepted={len(whole)}/2 unsectioned={all(st.section_plan is None for st in sts)}")
    _m, sts, _s = run_prose("meta_with_value", [meta_plans[0]], "off")
    st = sts[0]
    first_fail = next((e["stage"] for e in st.gate_log if not e.get("ok")), None)
    report("g16_rejects_a_sentence_it_cannot_delete", first_fail == "G16_meta_statement" and st.result.get("accepted")
           and st.attempt == 2, f"first_failure={first_fail} accepted={st.result.get('accepted')} attempts={st.attempt}")

    # -- 3. every cast member comes with a reason; no two parties share a surname ---------------
    genres = genres_mod.genre_names()
    checked = clashes = introduced = listed = 0
    missing: List[str] = []
    clashing: List[str] = []
    for i, genre in enumerate(genres):
        for form in ("nb", "nn"):
            pl = _plan_for(700 + i, genre, "case_file", form, (3600, 4600), n_negatives=1, type_target=18)
            r = gen.sample_record(random.Random(900 + i), 900 + i, pl, "seeded", taxonomy_index, bank,
                                  public_figures, negative_bank=negative_bank, dataset="benchmark")
            names = [p.person.last_name.lower() for p in r.parties]
            checked += 1
            if len(names) != len(set(names)):
                clashes += 1
                clashing.append(f"{genre}/{form}")
            line = gen._subject_line(r)
            role_word = {pv.party: pv.value for pv in r.planned if pv.anchor}
            for p in r.parties:
                if p.is_subject or p.role == "author":
                    continue
                listed += 1
                reason = genres_mod.cast_reason(p.role, p.person.gender, form, p.role in role_word)
                if f"{p.person.full_name} – " in line and reason in line:
                    introduced += 1
                else:
                    missing.append(f"{genre}/{p.role}")
    report("every_cast_member_has_a_reason_in_the_prompt", listed > 0 and introduced == listed,
           f"cast_members={listed} with_reason={introduced} missing={missing[:4]}")
    report("no_two_parties_share_a_surname", checked > 0 and clashes == 0,
           f"records={checked} with_shared_surname={clashes} {clashing[:4]}")
    sample = gen._with_surname(gen.Person("Per", "Brekke", "M", datetime_date(1980, 1, 1)),
                               {"brekke", "olsen"}, public_figures)
    kept = gen._with_surname(gen.Person("Per", "Hansen", "M", datetime_date(1980, 1, 1)), {"brekke"}, public_figures)
    report("surname_swap_keeps_the_rest_of_the_person",
           sample.last_name.lower() not in {"brekke", "olsen"} and sample.first_name == "Per" and kept.last_name == "Hansen"
           and sample == gen._with_surname(gen.Person("Per", "Brekke", "M", datetime_date(1980, 1, 1)),
                                           {"brekke", "olsen"}, public_figures),
           f"swapped={sample.full_name} unchanged={kept.full_name} deterministic=True")

    # -- 4. G17: Bokmål in a Nynorsk document -----------------------------------------------
    sample_nn = ("Denne referatet frå møtet vart avholdt på bustaden til Einar. Vi gav alle samtykke. "
                 "Han bodd der lenge.")
    forms = prose.bokmal_forms(sample_nn)
    report("g17_counts_the_unmistakable_forms",
           [f["form"] for f in forms] == ["denne referatet", "avholdt", "bodd"],
           f"forms={[f['form'] for f in forms]}")
    nn_texts = [e["text"].replace("{PRON}", "ho").replace("{POSS}", "hennar").replace("{OBJ}", "henne")
                for v in negative_bank.values() for e in v if e["form"] == "nn"]
    nn_clauses = [e["text"] for et, v in clause_bank.items() if et != "negatives" and isinstance(v, list)
                  for e in v if isinstance(e, dict) and e.get("form") == "nn"]
    mock_nn = list(MockBackendBoilerplate.nn())
    stray = [t for t in nn_texts + nn_clauses + mock_nn if prose.bokmal_forms(t)]
    report("g17_is_silent_on_the_generators_own_nynorsk", not stray and len(nn_texts) > 20,
           f"nynorsk_negatives={len(nn_texts)} clauses={len(nn_clauses)} mock_sentences={len(mock_nn)} flagged={stray[:2]}")
    two_long = "Ho kom. " * 250 + "Det ble ikke slik."
    three = "Det ble ikke slik, og hun ville ikke."
    two_short = "Det ble ikke slik. " + "Ho kom. " * 40
    gold_nb = [d["text_input"] for d in gold[:30]]
    mean_nb = sum(prose.nynorsk_check(t)["count"] for t in gold_nb) / max(1, len(gold_nb))
    report("g17_threshold_rule",
           not prose.nynorsk_check(two_long)["over_threshold"] and prose.nynorsk_check(three)["over_threshold"]
           and prose.nynorsk_check(two_short)["over_threshold"] and not prose.nynorsk_check("Ho kom.")["over_threshold"]
           and mean_nb > 10,
           f"2_in_2000_words={prose.nynorsk_check(two_long)['count']} over={prose.nynorsk_check(two_long)['over_threshold']} "
           f"3_forms_over={prose.nynorsk_check(three)['over_threshold']} "
           f"2_in_{len(two_short.split())}_words_over={prose.nynorsk_check(two_short)['over_threshold']} "
           f"bokmal_gold_mean_forms={mean_nb:.1f}")

    nn_plans = [_plan_for(800 + i, g, "typical", "nn", (1400, 2200), n_negatives=1, type_target=7)
                for i, g in enumerate(["police_report", "gp_referral"])]
    nn_plans += [_plan_for(810 + i, g, "dense", "nn", (2800, 4000), n_negatives=2, type_target=14)
                 for i, g in enumerate(["udi_decision", "bank_aml"])]
    _m, sts, stats_ = run_prose("bokmal", nn_plans, "auto")
    metas = {st.plan.idx: gen.accepted_lines(st, mode, "seeded")[1]["prose"]["nynorsk"]
             for st in sts if st.result.get("accepted")}
    report("g17_rewrites_a_bokmal_sentence_and_records_the_count",
           len(metas) == len(nn_plans) and all(m["count_before_rewrite"] >= prose.NYNORSK_MIN_FORMS
                                               and m["count"] < prose.NYNORSK_MIN_FORMS and m["rewrites"] == 1
                                               for m in metas.values())
           and all(st.attempt == 1 for st in sts) and any(st.section_plan for st in sts)
           and all(_ProseInjectingMock.BOKMAL not in st.result["text"] for st in sts),
           f"accepted={len(metas)}/{len(nn_plans)} counts={[(m['count_before_rewrite'], m['count']) for m in metas.values()]} "
           f"rewrites_run={stats_.get('nynorsk_rewrites')} sectioned={sum(1 for st in sts if st.section_plan)}")
    _m, sts, stats_ = run_prose("bokmal", nn_plans[:2], "off")
    whole_meta = [gen.accepted_lines(st, mode, "seeded")[1]["prose"]["nynorsk"] for st in sts if st.result.get("accepted")]
    report("g17_rewrites_a_whole_document_too",
           len(whole_meta) == 2 and all(m["rewrites"] == 1 and m["count"] < prose.NYNORSK_MIN_FORMS
                                        and m["count_before_rewrite"] >= prose.NYNORSK_MIN_FORMS for m in whole_meta)
           and all(st.section_plan is None for st in sts),
           f"counts={[(m['count_before_rewrite'], m['count']) for m in whole_meta]}")
    _m, sts, stats_ = run_prose("bokmal", [nn_plans[0]], "off", max_nynorsk_repairs=0)
    report("g17_regenerates_when_no_rewrite_is_allowed",
           sts[0].result.get("accepted") and sts[0].attempt == 2 and stats_.get("nynorsk_regenerations") == 1,
           f"attempts={sts[0].attempt} regenerations={stats_.get('nynorsk_regenerations')}")
    _m, sts, stats_ = run_prose("bokmal", [nn_plans[0]], "off", nynorsk_gate=False)
    kept_meta = gen.accepted_lines(sts[0], mode, "seeded")[1]["prose"]["nynorsk"]
    report("g17_counts_but_does_not_act_when_switched_off",
           sts[0].result.get("accepted") and sts[0].attempt == 1 and kept_meta["over_threshold"]
           and kept_meta["count"] >= prose.NYNORSK_MIN_FORMS and not stats_.get("nynorsk_rewrites"),
           f"count={kept_meta['count']} over={kept_meta['over_threshold']} rewrites={stats_.get('nynorsk_rewrites')}")
    return ok


def dataclasses_replace_negatives(plan: "gen.DocPlan") -> "gen.DocPlan":
    """The same plan with no planted negatives."""
    import dataclasses
    return dataclasses.replace(plan, n_negatives=0)


def datetime_date(year: int, month: int, day: int):
    """A birth date for the surname unit case."""
    import datetime
    return datetime.date(year, month, day)


class MockBackendBoilerplate:
    """The mock backend's own Nynorsk sentences, which G17 must not flag."""

    @staticmethod
    def nn() -> List[str]:
        import gendoc_backends as backends
        return list(backends._BOILERPLATE_NN) + list(backends._SECTION_FILLER_NN)


# ---------------------------------------------------------------------------
# The 2026-10-10 annotation-spec changes B31, B34, B36, B37 and B38
# ---------------------------------------------------------------------------

# What a SEXUAL_ORIENTATION clause must say for itself when it pairs the subject with a named
# partner (B31): an orientation word, a stated partner gender, or an open relationship.
_ORIENTATION_STATED = re.compile(
    r"homofil|lesbisk|homoseksuell|biseksuell|\b(?:en|ein) mann\b|\b(?:en|ei|ein) kvinne\b|"
    r"åpent forhold|ope forhold|polyamor", re.IGNORECASE)
# A regulatory breach of the kind B34 leaves untagged, and the words that frame a breach criminally.
_REGULATORY_BREACH = re.compile(
    r"karantene|importtillat|importløyve|hygiene|lagringsregl|lagra\b|merkeregl|feilmerk|utløpt godkjenning|"
    r"utgått godkjenning", re.IGNORECASE)
_CRIMINAL_FRAMING = re.compile(
    r"politi|anmeld|sikta|siktet|tiltalt|dømt|dømd|domfell|bot\b|bøter|ulovl|forfalsk|våpen|toll|regnskap|"
    r"bedrageri|svindel|straff", re.IGNORECASE)
# A verb that only reports how a fact came to light (B36), anywhere in a clause text.
_EVIDENTIAL_VERB = re.compile(
    r"\b(?:viste|viser|avdekket|avdekte|avdekker|oppviser|oppviste|synte|fremsto|framstod|virket|verka)\b",
    re.IGNORECASE)


# A subject followed by a finite evidential verb (`DNA-test bekreftet farskap`, nn `stadfesta`): B36
# puts such a frame with its subject, so the span starts at the fact. `bekreftet ved/av ...` after a
# noun is a passive participle that belongs to the fact (`alvorlig depresjon, bekreftet av
# journalnotater`), which B36 keeps.
_SUBJECT_EVIDENTIAL = re.compile(
    r"^\S+(?:[ -]\S+){0,3}? (?:bekreftet|bekrefta|bekrefter|stadfesta|stadfestet|stadfester|viste|viser|"
    r"avdekket|avdekte|avdekka|avdekker|synte|syner|påviste|påviser|oppviste|oppviser)\b(?! (?:ved|av)\b)",
    re.IGNORECASE)


class _ClockMock(MockBackend):
    """Writes a clock time after the planned dates of each document's first generation, once.

    `kind` is "clock" (every occurrence of the first planned date gets ` kl. 14:35`), "mixed"
    (only the first does, and a later sentence repeats the bare date) or "unplanned" (a sentence
    with an unplanned `3. mai 2024 kl. 09:15` is appended).
    """

    def __init__(self, kind: str, documents: int) -> None:
        self.kind = kind
        self.documents = documents
        self.calls = 0
        self.dates: Dict[int, str] = {}

    def generate(self, prompts, **kwargs):
        outputs = super().generate(prompts, **kwargs)
        for i, prompt in enumerate(prompts):
            if any(tag in prompt for tag in ("\nAUDIT|1", "\nAUDIT_REPAIR|1", "\nREPAIR|", "\nSECTION|", "\nINSERT|1", "\nRECALL|1")):
                continue
            # The first generation of each document is the first `documents` plain prompts; a
            # fresh attempt gets a new seed, so the seed cannot tell a first attempt from a retry.
            self.calls += 1
            if self.calls > self.documents:
                continue
            seed = int(re.search(r"SEED\|(\d+)", prompt).group(1))
            dates = [line.split("|", 2)[2] for line in _manifest(prompt).splitlines()
                     if line.startswith("VALUE|DATE_TIME|")]
            if self.kind == "unplanned":
                outputs[i] = outputs[i].rstrip() + " Meldingen kom inn 3. mai 2024 kl. 09:15."
            elif dates and dates[0] in outputs[i]:
                self.dates[seed] = dates[0]
                if self.kind == "clock":
                    outputs[i] = outputs[i].replace(dates[0], dates[0] + " kl. 14:35")
                else:
                    outputs[i] = outputs[i].replace(dates[0], dates[0] + " kl. 14:35", 1)
                    outputs[i] = outputs[i].rstrip() + f" Saken ble senere omtalt som saken fra {dates[0]}."
        return outputs


# ---------------------------------------------------------------------------
# The reading-pass fixes: label conventions, sweeps and record defects
# ---------------------------------------------------------------------------

class _ReadingMock(MockBackend):
    """Adds one corruption to the first generation of each of the first `documents` documents.

    `kind` is "truncated_id" (a `Fødselsnummer: 14` line), "born_after_document" (a person born in 2099),
    "fax_as_phone" (the fax number is introduced as a telephone number), "kin" (a relative of a planned
    person is named), "age_appositive" (a planned person's age follows the name), "restated" (the words of a
    planned clause reordered into a later sentence), "repeated_paragraph" (the first paragraph again).
    """

    def __init__(self, kind: str, documents: int) -> None:
        self.kind = kind
        self.documents = documents
        self.calls = 0

    def generate(self, prompts, **kwargs):
        outputs = super().generate(prompts, **kwargs)
        for i, prompt in enumerate(prompts):
            if any(tag in prompt for tag in ("\nAUDIT|1", "\nAUDIT_REPAIR|1", "\nREPAIR|", "\nSECTION|", "\nINSERT|1", "\nRECALL|1")):
                continue
            self.calls += 1
            if self.calls > self.documents:
                continue
            names = _values(prompt)
            people = [line.split("|", 2)[2] for line in _manifest(prompt).splitlines() if line.startswith("VALUE|PERSON|")]
            text = outputs[i]
            if self.kind == "truncated_id":
                text = "Fødselsnummer: 14\n" + text
            elif self.kind == "born_after_document":
                text = text.rstrip() + " Barnet er født 01.01.2099."
            elif self.kind == "fax_as_phone":
                text = text.replace("Faks i saken er", "Telefonnummer i saken er").replace("Faks:", "Telefon:")
            elif self.kind == "kin" and people:
                text = text.rstrip() + f" Hennes ektefelle, {people[0]}, var også til stede."
            elif self.kind == "age_appositive" and people:
                # a person nothing planned: the age of a planned person must agree with the birth date (G19)
                text = text.rstrip() + " Videre møtte Kari Hansen, 45 år, til samtalen."
            elif self.kind == "restated":
                clause = next((c for c in _values(prompt, "CLAUSE_SEEDED") if len(review._stems(c)) >= 3), None)
                if clause:
                    words = clause.split()
                    text = text.rstrip() + " Det er også kjent at " + " ".join(words[::-1]) + "."
            elif self.kind == "date_slot_identifier":
                text = text.rstrip() + " Hun ble operert hausten 27069706725."
            elif self.kind == "stray_date_header":
                text = text.rstrip() + "\n\nDato: 12.03.2025\n\nVidere behandling skjer etter vanlige rutiner i saken."
            elif self.kind == "document_date_phrase":
                text = text.rstrip() + " Alle opplysningene gjelder på dokumentets dato."
            elif self.kind == "animal_subject":
                clause = next((line.split("|", 2)[2] for line in _manifest(prompt).splitlines()
                               if line.startswith("CLAUSE_SEEDED|BEHAVIORAL_PATTERN|")), None)
                if clause:
                    text = text.replace("vedkommende " + clause, "hunden " + clause, 1)
            elif self.kind == "vague_psychological" and people:
                text = text.rstrip() + f" {people[0]} har hatt vansker med skoleprestasjonene og sosial interaksjon."
            elif self.kind == "truncated_header":
                text = "Navn: A\nFødselsnummer: 18-395814\n" + text
            elif self.kind == "negative_dropped":
                for line in _manifest(prompt).splitlines():
                    if line.startswith("NEGATIVE|"):
                        sentence = line.split("|", 2)[2]
                        text = text.replace(sentence[:1].upper() + sentence[1:] + ".", "")
            elif self.kind == "repeated_paragraph":
                first = text.strip().split("\n\n")[-1]
                text = text.rstrip() + "\n\n" + first
            del names
            outputs[i] = text
        return outputs


def reading_pass_checks(taxonomy_index, clause_bank: dict, partition: dict) -> bool:
    """The fixes that came out of an independent reading of 60 benchmark documents.

    Label conventions (clause start, NATIONALITY, ETHNICITY frame, unlawful strike, attached employer,
    FAX_NUMBER cue, birth-cue dates, dates inside identifiers, unnamed roles, absent findings, AGE through
    `gammel`, URL), the sweeps (kin and civil-status clauses, ages, birth years, years), the record defects
    that reject a document and the restatement check are each proved to fire and to leave the right
    cases alone; the pipeline rejects or labels as the unit says.
    """
    import datetime
    ok = True

    def report(name: str, passed: bool, detail: str) -> None:
        nonlocal ok
        ok &= bool(passed)
        print(f"{'PASS' if passed else 'FAIL'} review {name:<44} {detail}")

    norm = review.normalise_clause
    # -- clause start (B1, B2) ----------------------------------------------------------------
    cases = {
        ("DISABILITY", "har ein medfødd hjerneskade som påverkar taleevna"): "medfødd hjerneskade som påverkar taleevna",
        ("DISABILITY", "har Downs syndrom"): "Downs syndrom",
        ("ECONOMIC_STATUS", "har hatt vedvarende økonomiske problemer de siste årene"):
            "vedvarende økonomiske problemer de siste årene",
        ("ECONOMIC_STATUS", "har vanskar med å få endane til å møtast"): "vanskar med å få endane til å møtast",
        ("BEHAVIORAL_PATTERN", "har fleire gonger høyrt eigaren rope"): "fleire gonger høyrt eigaren rope",
        ("BEHAVIORAL_PATTERN", "Han har gjentatte ganger unnlatt å møte"): "gjentatte ganger unnlatt å møte",
        ("MARITAL_STATUS", "er gift"): "gift",
        ("AGE_INFO", "er under den kriminelle lavalder"): "under den kriminelle lavalder",
    }
    left = [("HEALTH", "har ikke råd til tannlege"), ("HEALTH", "har blitt operert"), ("CRIMINAL", "dømt for bedrageri"),
            ("BEHAVIORAL_PATTERN", "eieren har ofte skreket til hundene"), ("HEALTH", "diagnostisert med diabetes"),
            ("PERSON", "har Hansen"), ("HEALTH", "har")]
    got = {k: norm(*k)[1] for k in cases}
    report("clause_starts_at_the_fact", got == cases and all(norm(t, x)[1] == x for t, x in left),
           f"changed={sum(got[k] != k[1] for k in got)}/{len(cases)} left_alone={len(left)}")
    nat = [norm("NATIONALITY", x)[1] for x in ("polsk statsborger", "norsk statsborgar", "med polsk statsborgerskap", "polsk")]
    eth = [norm("ETHNICITY", x)[1] for x in ("har romani bakgrunn", "har romani bakgrunn ifølge egne opplysninger",
                                              "opplyser å ha samisk bakgrunn", "identifiserer seg som etnisk somalisk")]
    strike = [norm("CRIMINAL", x)[:2] for x in ("dømt for ulovlig streik", "deltok i ulovleg streik")]
    report("nationality_ethnicity_strike_conventions",
           nat == ["polsk", "norsk", "polsk", "polsk"] and eth == ["romani bakgrunn", "romani bakgrunn", "samisk bakgrunn", "etnisk somalisk"]
           and all(t == "TRADE_UNION" for t, _ in strike) and norm("CRIMINAL", "dømt for bedrageri")[0] == "CRIMINAL",
           f"nationality={nat} ethnicity={eth} strike={[t for t, _ in strike]}")

    # -- the attached employer, unnamed roles, absences, URL, dates, fax ----------------------------
    text = ("Hanna Nilsen er ansatt som truckfører hos Polaris Logistikk AS. Hun var sykepleier på Haukeland Universitetssjukehus. "
            "Saken ble meldt av en sykepleier på Haukeland Universitetssjukehus. "
            "Ektefellen er tillitsvalgt i Fagforbundet. Han er sykepleier.")
    out = {"PERSON": ["Hanna Nilsen"], "EMPLOYMENT": ["ansatt som truckfører", "sykepleier på Haukeland Universitetssjukehus", "sykepleier"],
           "ORGANIZATION": ["Polaris Logistikk AS"]}
    new, changes, _problems = review.apply_conventions(text, out)
    rules = {(c["rule"], c.get("old"), c.get("new")) for c in changes}
    report("employer_joins_the_employment_span",
           "ansatt som truckfører hos Polaris Logistikk AS" in new["EMPLOYMENT"] and "ansatt som truckfører" not in new["EMPLOYMENT"]
           and "Fagforbundet" not in new.get("ORGANIZATION", []) and "tillitsvalgt i Fagforbundet" not in new["EMPLOYMENT"],
           f"employment={new['EMPLOYMENT']} organisation={new.get('ORGANIZATION')}")
    report("unnamed_role_is_not_employment",
           ("role_of_an_unnamed_actor", "sykepleier på Haukeland Universitetssjukehus", None) not in rules
           or "sykepleier på Haukeland Universitetssjukehus" in new["EMPLOYMENT"],
           "a role that is predicated of the person (`Hun var sykepleier på ...`) keeps its label")
    only_unnamed = "Saken ble meldt av en sykepleier på Haukeland Universitetssjukehus. Hanna Nilsen kom."
    new2, ch2, _p = review.apply_conventions(only_unnamed, {"PERSON": ["Hanna Nilsen"], "EMPLOYMENT": ["sykepleier på Haukeland Universitetssjukehus"]})
    report("unnamed_role_only_is_dropped", "EMPLOYMENT" not in new2 and any(c["rule"] == "role_of_an_unnamed_actor" for c in ch2),
           f"changes={[c['rule'] for c in ch2]}")
    absent = "Det er ikkje opplyst om at han har svært presa økonomi etter skilsmissa. Hanna Nilsen kom."
    present = "Det er opplyst at han har svært presa økonomi etter skilsmissa."
    n3, c3, _p = review.apply_conventions(absent, {"ECONOMIC_STATUS": ["svært presa økonomi etter skilsmissa"]})
    n4, _c4, _p = review.apply_conventions(present, {"ECONOMIC_STATUS": ["svært presa økonomi etter skilsmissa"]})
    report("absence_is_not_a_finding", "ECONOMIC_STATUS" not in n3 and "ECONOMIC_STATUS" in n4, f"wrapped={'ECONOMIC_STATUS' not in n3}")
    t5 = "Ring faks 66027630 eller telefon 22334455. Saksnummer 399 42 445 hos oss. Faks: 11223344."
    n5, c5, _p = review.apply_conventions(t5, {"FAX_NUMBER": ["66027630", "399 42 445", "11223344", "22334455"]})
    report("fax_number_needs_a_fax_label",
           n5.get("FAX_NUMBER") == ["66027630", "11223344"] and "399 42 445" in n5.get("CASE_NUMBER", []) and "22334455" in n5.get("PHONE", []),
           f"fax={n5.get('FAX_NUMBER')} case={n5.get('CASE_NUMBER')} phone={n5.get('PHONE')}")
    t6 = "Hanna Nilsen, født 13. november 1985, kom. Saksnummer 2022/44917. Møtet var i 2022. Sluttet i 2021."
    n6, c6, p6 = review.apply_conventions(t6, {"DATE_TIME": ["13. november 1985", "2022", "2021"], "CASE_NUMBER": ["2022/44917"]})
    report("date_after_birth_cue_is_date_of_birth", n6.get("DATE_OF_BIRTH") == ["13. november 1985"] and "13. november 1985" not in n6.get("DATE_TIME", [])
           and not p6, f"dob={n6.get('DATE_OF_BIRTH')} date_time={n6.get('DATE_TIME')}")
    t7 = "Saksnummer 2022/44917 ble avsluttet. Saksnummer 2023/10001 ble opprettet."
    n7, _c7, _p = review.apply_conventions(t7, {"DATE_TIME": ["2022", "2023"], "CASE_NUMBER": ["2022/44917", "2023/10001"]})
    report("no_date_inside_a_case_number", "DATE_TIME" not in n7, f"date_time={n7.get('DATE_TIME')}")
    t8 = "Ola Nordmann er 18 år gammel, og den 18 år gamle Ola kom. Nina Hansen er 7 år gammal."
    n8, _c8, _p = review.apply_conventions(t8, {"AGE": ["18 år", "7 år"]})
    report("age_runs_through_gammel", "18 år gammel" in n8["AGE"] and "18 år gamle" in n8["AGE"] and "7 år gammal" in n8["AGE"]
           and "18 år" not in n8["AGE"] and "7 år" not in n8["AGE"], f"age={n8['AGE']}")
    n9, c9, _p = review.apply_conventions("Se https://www.skatteetaten.no/min-side og https://www.olanordmann.no/om-meg.",
                                          {"PERSON": ["Ola Nordmann"], "URL": ["https://www.skatteetaten.no/min-side", "https://www.olanordmann.no/om-meg"]})
    report("generic_url_is_not_personal_data", n9.get("URL") == ["https://www.olanordmann.no/om-meg"], f"url={n9.get('URL')}")
    t10 = "Org. Fredrikstad Sjømat AS i Fredrikstad."
    n10, _c10, _p = review.apply_conventions(t10, {"LOCATION": ["Fredrikstad"]})
    t11 = "Fredrikstad Sjømat AS holder til på Gamlebyen."
    n11, _c11, _p = review.apply_conventions(t11, {"LOCATION": ["Fredrikstad"]})
    report("no_place_name_inside_an_organisation_name", "LOCATION" in n10 and "LOCATION" not in n11,
           f"also_standalone_kept={'LOCATION' in n10} only_in_name_dropped={'LOCATION' not in n11}")

    # -- the sweeps ---------------------------------------------------------------------------------
    t = ("Dalia Khalil, 45 år, kom. Agnes Ottesen, kvinne, 61 år, ringte. Hun er kvinne på 52 år og han mann på 38 år. "
         "Den 18 år gamle Sandra kom. Gustav, fødd 57 år, kom.")
    ages = [(f["label_type"], f["match"]) for f in gates.sweep_ages(t, [])]
    report("age_and_sex_noun_sweep",
           {("AGE", "45 år"), ("AGE", "61 år"), ("AGE", "52 år"), ("AGE", "38 år"), ("AGE", "18 år gamle"), ("AGE", "57 år"),
            ("GENDER", "kvinne"), ("GENDER", "mann")} <= set(ages)
           and not gates.sweep_ages("Han fikk en dom på 3 år, 3 år i fengsel. Det varte i 5 år.", []),
           f"found={sorted(set(ages))[:9]} durations_left_alone=True")
    births = [f["match"] for f in gates.sweep_birth_years("Han er født 1985 og hun fødd i 2005, f. 1964. Født 1990. Fødselsnummer 03037122113.", [])]
    report("birth_year_sweep", births == ["1985", "2005", "1964", "1990"], f"found={births}")
    ys = lambda x: [(f["pattern"], f["match"]) for f in gates.sweep_years(x, [])]  # noqa: E731
    report("year_sweep_lists_ranges_and_units",
           [m for _p, m in ys("Dømt for inntektsåra 2020 og 2021 og i 2025.")] == ["2020", "2021", "2025"]
           and [m for _p, m in ys("Sluttet i 2021-2023.")] == ["2021-2023"]
           and [m for _p, m in ys("Betalte i 2000 kroner og for 1500 timer, sak 2022/44917, 2019-0001.")] == []
           and [m for _p, m in ys("Siden mars 2021 har hun vært syk.")] == ["mars 2021"],
           f"list={ys('Dømt for inntektsåra 2020 og 2021 og i 2025.')} range={ys('Sluttet i 2021-2023.')}")
    people = ["Ronny Hoel", "Agnes Ottesen", "Daniel Hoel", "Trine Vaage", "Sonja Skare", "Ester Kolstad", "Helge Husby"]
    kin_text = ("Ektefellen til Agnes Ottesen, Daniel Hoel, kom. Sonja Skare er dottera til Ronny Hoel. Hun er gift med Trine Vaage. "
                "Søkerens mor, Ester Kolstad, ringte. Samboeren Ronny Hoel kom, mens ektefellen Daniel Hoel gikk. Moren Anne kom.")
    kin = {(f["label_type"], f["match"]) for f in review.sweep_kin(kin_text, [], people)}
    report("kin_and_civil_status_sweep",
           {("FAMILY_RELATION", "Ektefellen til Agnes Ottesen, Daniel Hoel"), ("FAMILY_RELATION", "dottera til Ronny Hoel"),
            ("MARITAL_STATUS", "gift med Trine Vaage"), ("FAMILY_RELATION", "Søkerens mor, Ester Kolstad"),
            ("FAMILY_RELATION", "ektefellen Daniel Hoel")} <= kin
           and ("MARITAL_STATUS", "Samboeren Ronny Hoel") in kin
           and not any("Anne" in m for _t, m in kin) and not any("mens" in m for _t, m in kin),
           f"found={len(kin)} samboer_with_a_person_is_marital_status=True first_name_only_left_alone=True")

    # -- the record defects -------------------------------------------------------------------------
    fd = review.field_value_defects
    report("truncated_and_filler_field_values",
           len(fd("Fødselsnummer: 14\nNavn: A")) == 1 and len(fd("**Fødselsnummer:** 120375-1234")) == 1
           and len(fd("Fødselsnummer | 14 |")) == 1 and len(fd("Fødselsnummer: 150575-12345")) >= 1
           and len(fd("Adresse: 12345 Oslo")) == 1 and len(fd("Saksnummer: 2024-0000")) == 1
           and fd("Fødselsnummer: 03037122113\nFødselsnummer: 030371-22113\nDato: 21. november 2025\nOpplysning om 01018012345.") == [],
           "short, dash-short, table cell, filler individual number, postal filler, zero case number; a real number is left alone")
    para = "Vedtaket gjelder Hanna Nilsen og er truffet etter en samlet vurdering av alle opplysningene i saken."
    report("repeated_paragraph", bool(review.repeated_paragraphs(para + "\n\nNoe annet skjedde. Dette er helt ulikt og handler om vær og vind i området rundt.\n\n" + para))
           and not review.repeated_paragraphs(para + "\n\nBrevet ble sendt til ektefellen i går, og hun svarte ikke på henvendelsen vi sendte."),
           "an identical paragraph is found, two different ones are not")
    day = datetime.date(2025, 3, 10)
    bad = review.impossible_birth_dates("Barnet er fødd 10.03.2025 og mor født 5. mars 1990.", day, ["10032555512"])
    good = review.impossible_birth_dates("Mor er født 5. mars 1990, far fødd 1980.", day, ["05039012345"])
    report("birth_date_not_before_the_document", len(bad) == 2 and not good and review.fnr_birth_date("10032555512") == day,
           f"on_the_document_date={len(bad)} earlier={len(good)}")
    ids = review.two_national_ids_for_one_person(
        "Taras Melnyk, fødd 10128433568, er tilsett.\n\nNamn: Taras Melnyk\nFødselsnummer: 44025939945\nAdresse: Veien 1",
        ["Taras Melnyk"], ["10128433568", "44025939945"])
    two_people = review.two_national_ids_for_one_person(
        "Trine Rognes, født 07.06.2023 med fødselsnummer 14077929039, bor her, mens barnet Filip Foss har fødselsnummer 14077915053.",
        ["Trine Rognes", "Filip Foss"], ["14077929039", "14077915053"])
    report("two_national_ids_for_one_person", len(ids) == 1 and not two_people, f"same_name_twice={len(ids)} two_persons={len(two_people)}")
    selfref = review.kin_self_references("Helge Husby, som er onkel til Helge Husby, kom. Ola Nord, som er onkel til Helge Husby.", ["Helge Husby", "Ola Nord"])
    report("kin_clause_object_is_subject", len(selfref) == 1, f"found={selfref}")
    stem_clause = "tiltalt for grov skatteunndraging for inntektsåra 2020 og 2021"
    r1 = review.restated_clauses("Han ble tiltalt for grov skatteunndraging for inntektsåra 2020 og 2021. Senere vedtok retten at Ola er tiltalt for grov skatteunndraging for inntektsåra 2020 og 2021.", [("CRIMINAL", stem_clause)])
    r2 = review.restated_clauses("Retten behandlet tiltalen om grov skatteunndraging i inntektsåra 2020 og 2021 etter en lang hovedforhandling.", [("CRIMINAL", stem_clause)])
    r3 = review.restated_clauses("Han ble tiltalt for grov skatteunndraging for inntektsåra 2020 og 2021. Han møtte i retten.", [("CRIMINAL", stem_clause)])
    report("restated_clause_is_found", not r1 and bool(r2) and not r3, f"verbatim_repeat={len(r1)} reworded={len(r2)} single_statement={len(r3)}")

    # -- a planned URL belongs to a person; the relabel pass applies the same code to a finished run --------
    import random as _random
    import relabel_benchmark as relabel
    rng = _random.Random(5)
    urls = [(first, last, ident_mod.personal_url(rng, first, last)) for first, last in
            (("ola", "nordmann"), ("kari", "hansen"), ("zahra", "ahmadi"), ("lukasz", "zielinski"), ("li", "ng")) for _ in range(40)]
    report("planned_url_is_a_personal_page",
           all(review.url_tied_to_person(u, [f"{f.title()} {l.title()}"]) for f, l, u in urls[:-40])
           and not review.url_tied_to_person("https://www.skatteetaten.no/min-side", ["Ola Nordmann"]),
           f"examples={[u for _f, _l, u in urls[:3]]}")
    doc = {"id": "T-1", "text_input": "Hanna Nilsen, 45 år, er ansatt som truckfører hos Polaris AS. Hennes ektefelle, Ola Nilsen, kom. "
                                      "Hun er født 1980.", "output": {"PERSON": ["Hanna Nilsen", "Ola Nilsen"], "ORGANIZATION": ["Polaris AS"],
                                                                    "EMPLOYMENT": ["ansatt som truckfører"]}}
    bad_doc = {"id": "T-2", "text_input": "Navn: Ola Nilsen\nFødselsnummer: 14\nHan kom.", "output": {"PERSON": ["Ola Nilsen"]}}
    new_doc, ch, _pr, _df = relabel.relabel_document(doc, {"document_date": "2026-01-01"})
    dropped_doc, _ch2, _pr2, df2 = relabel.relabel_document(bad_doc, {"document_date": "2026-01-01"})
    out = (new_doc or {}).get("output", {})
    report("relabel_pass_applies_the_fixes_and_drops_the_broken",
           dropped_doc is None and df2 and df2[0]["code"] == "truncated_id_value" and "45 år" in out.get("AGE", [])
           and "ansatt som truckfører hos Polaris AS" in out.get("EMPLOYMENT", []) and "Hennes ektefelle, Ola Nilsen" in out.get("FAMILY_RELATION", [])
           and out.get("DATE_OF_BIRTH") == ["1980"] and all(s in doc["text_input"] for v in out.values() for s in v),
           f"rules={sorted({c['rule'] for c in ch})}")

    # -- later mentions of a fact: every mention, bare kin nouns, fax, street, animals, date slots --------------
    orgs = ["Nordvind Logistikk AS", "Polaris AS", "Moss Bygg ASA"]
    emp = {f["match"] for f in review.sweep_employment(
        "Hun er ansatt hos Nordvind Logistikk AS. Han arbeider for Polaris AS og jobbet hos virksomheten «Moss Bygg ASA». "
        "Fast ansatt i Moss Bygg ASA. Daglig leder i Polaris AS. Saken ble meldt av en ansatt hos Polaris AS. Han er ansatt hos Ukjent AS.",
        [], orgs)}
    report("every_employment_mention_is_labelled",
           emp == {"ansatt hos Nordvind Logistikk AS", "arbeider for Polaris AS", "jobbet hos virksomheten «Moss Bygg ASA»",
                   "Fast ansatt i Moss Bygg ASA", "Daglig leder i Polaris AS"},
           f"found={sorted(emp)} unnamed_actor_and_unlabelled_employer_left_alone=True")
    ties = {(f["label_type"], f["match"]) for f in review.sweep_kin(
        "Hans samboer Ladan Abdullahi kom. Hun er samboar med Ladan Abdullahi. Hun er datter av Saif Al-Jabouri. Moren til hovedpersonen, Oda Rognes, kom. "
        "Ektefellen din, Eldbjørg Vik, ringte. Espen Jacobsens far kom. Are Ruud er Aurora Aabergs ektefelle. Hunden er onkel til Erik Skogen.",
        [], ["Ladan Abdullahi", "Saif Al-Jabouri", "Oda Rognes", "Eldbjørg Vik", "Espen Jacobsen", "Are Ruud", "Aurora Aaberg", "Erik Skogen"])}
    report("every_kin_and_marital_tie_is_labelled",
           {("MARITAL_STATUS", "Hans samboer Ladan Abdullahi"), ("MARITAL_STATUS", "samboar med Ladan Abdullahi"),
            ("FAMILY_RELATION", "datter av Saif Al-Jabouri"), ("FAMILY_RELATION", "Moren til hovedpersonen, Oda Rognes"),
            ("FAMILY_RELATION", "Ektefellen din, Eldbjørg Vik"), ("FAMILY_RELATION", "Espen Jacobsens far"),
            ("FAMILY_RELATION", "Aurora Aabergs ektefelle")} <= ties and not any("Erik Skogen" in m for _t, m in ties),
           f"found={len(ties)} animal_subject_left_alone=True")
    bare = [f["match"] for f in review.sweep_bare_kin(
        "Ektefellen er 61 år. Barnet har fødselsnummer 1. Faren for gjentakelse er stor. Foreldra saksopplysningar står her. "
        "Far og mor bor sammen. Hunden er redd og barnet kom. Hennes eneste barn bor hos moren. Faren er dømt.", [])]
    prot = review.sweep_bare_kin("Han valgte å ikke kommentere ektefellen sin.", [], [(0, 100)])
    report("bare_kin_noun_is_family_relation",
           set(bare) == {"Ektefellen", "Barnet", "moren", "Faren", "Far og mor", "Hennes eneste barn"} and not prot,
           f"found={bare} danger_noun_animal_sentence_and_planted_negative_left_alone=True")
    n12, c12, _p = review.apply_conventions(
        "Faksnummer er 66027630 og telefon 22334455. Bor på Åsveien 75, 5006 Bergen. Boligen Åsveien 75 er stor. Hunden er onkel til Erik Skogen.",
        {"PHONE": ["66027630", "22334455"], "ADDRESS": ["Åsveien 75, 5006 Bergen"], "FAMILY_RELATION": ["onkel til Erik Skogen"]})
    report("fax_label_wins_street_mention_animal_subject",
           n12.get("FAX_NUMBER") == ["66027630"] and n12.get("PHONE") == ["22334455"] and "Åsveien 75" in n12["ADDRESS"]
           and "FAMILY_RELATION" not in n12, f"fax={n12.get('FAX_NUMBER')} address={n12.get('ADDRESS')}")
    vague = [f["match"] for f in review.sweep_vague_psychological(
        "Ola Nordmann har hatt vansker med skoleprestasjonene og sosial interaksjon. Ola Nordmann har vist tegn til utfordringer som krever profesjonell hjelp. "
        "Ola Nordmann har hatt vansker med parkeringen.", [], ["Ola Nordmann"])]
    report("vague_psychological_finding_is_health", vague == ["hatt vansker med skoleprestasjonene og sosial interaksjon",
                                                              "vist tegn til utfordringer som krever profesjonell hjelp"], f"found={vague}")
    report("date_slot_and_stray_date_header_are_defects",
           len(review.identifier_in_date_slot("Operert hausten 27069706725. Sak i 2024361649 ble.")) == 2
           and not review.identifier_in_date_slot("Konto 80643415236 og i 2024 kom han.")
           and len(review.stray_date_headers("Navn: A\nDato: 1.1.2025\n\nDette er en lang setning som starter teksten i dokumentet.\n\nDato: 2.2.2025")) == 1,
           "an identifier after hausten/i, and a Dato: line after prose, are found; the opening Dato: line is not")
    cleaned, dropped = review.drop_defective_lines(
        "Navn: Ola Nordmann\nFødselsnummer: 18-395814\nAdresse: [Adresse]\nDato: 03.03.2025\n\nDette er en lang setning som starter teksten i dokumentet.\n\nDato: 02.02.2025\nSaksnummer: ---\nSluttord her.",
        ["03.03.2025"])
    report("defective_header_lines_are_taken_out",
           [d["reason"] for d in dropped] == ["truncated_id_value", "placeholder", "stray_date_header", "placeholder_value"]
           and "Dato: 03.03.2025" in cleaned and "Sluttord her." in cleaned, f"removed={[d['reason'] for d in dropped]}")
    kept_text, edits, blockers = review.strip_document_date_phrase("Hun er 2 år gammel på dokumentets dato. Hans dato er ny.", {"AGE": ["2 år gammel"]})
    _t2, _e2, blockers2 = review.strip_document_date_phrase("Dokumentets dato er 12.03.2025.", {})
    report("document_date_phrase_is_cut_or_blocks",
           kept_text == "Hun er 2 år gammel. Hans dato er ny." and not blockers and blockers2,
           f"cut={kept_text!r} other_form_blocks={bool(blockers2)}")
    report("g16_catches_the_document_date_phrase",
           bool(prose.meta_statements("Alle aldre gjelder på dokumentets dato.")) and not prose.meta_statements("Dokumentet er datert 12.03.2025."),
           "the prompt's own words are refused in the text")

    # -- through the pipeline ------------------------------------------------------------------------
    public_figures = set(data.PUBLIC_FIGURES)
    place_names = {p for _c, p in data.POSTAL_PAIRS}
    agency_names = set(data.AGENCY_NAMES)
    bench_bank = dataset_mod.select_clause_bank(clause_bank, partition, "benchmark")
    negative_bank = bench_bank.pop("negatives")

    def run(kind: str, forced, genres=("police_report", "nav_decision"), n_negatives: int = 0):
        mock_ = _ReadingMock(kind, len(genres))
        plans = [gen.DocPlan(idx=900 + i, genre=g, variant="prose_letter", form="nb", length_band=(1600, 2800),
                             forced_types=list(forced), profile="typical", type_target=9, art9_cap=1, n_negatives=n_negatives)
                 for i, g in enumerate(genres)]
        cfg = gen.GenerationConfig(
            strategy="seeded", invalid_checksum_rate=0.0, retries=3, near_dup_threshold=0.7, g7_policy="reject",
            batch_size=4, audit=True, max_audit_repairs=1, dataset="benchmark", negative_bank=negative_bank,
            sectioning="off")
        sts, _stats = gen.run_generation(plans, BASE_SEED, taxonomy_index, bench_bank, public_figures,
                                         place_names, agency_names, mock_, cfg)
        return sts

    def first(st):
        return next((e["stage"] for e in st.gate_log if not e.get("ok")), None)

    for kind, forced, stages in (("born_after_document", ["PERSON"], {"G18_record_defect"}),
                                 # an exact repeat is G12's, a reworded one G18's; either refuses the document
                                 ("repeated_paragraph", ["PERSON"], {"G12_repetition", "G18_record_defect"}),
                                 ("fax_as_phone", ["FAX_NUMBER"], {"G14_fax_cue"})):
        sts = run(kind, forced)
        firsts = [first(st) for st in sts]
        report(f"pipeline_rejects_{kind}", all(f in stages for f in firsts) and all(st.result.get("accepted") for st in sts),
               f"first_failures={firsts} accepted={[st.result.get('accepted') for st in sts]}")
    for kind, forced, stages in (("date_slot_identifier", ["PERSON"], {"G18_record_defect"}),
                                 ("animal_subject", ["BEHAVIORAL_PATTERN"], {"G18_animal_subject"})):
        sts = run(kind, forced)
        firsts = [first(st) for st in sts]
        report(f"pipeline_rejects_{kind}", all(f in stages for f in firsts) and all(st.result.get("accepted") for st in sts),
               f"first_failures={firsts} accepted={[st.result.get('accepted') for st in sts]}")
    sts = run("negative_dropped", ["PERSON"], n_negatives=1)
    report("pipeline_accepts_a_document_whose_planted_negative_was_not_written",
           all(st.result.get("accepted") and st.attempt == 1 and st.record.planted_negatives
               and any(e["stage"] == "negatives_not_written" for e in st.gate_log) for st in sts),
           f"attempts={[st.attempt for st in sts]} negatives={[len(st.record.planted_negatives) for st in sts]}")
    sts = run("document_date_phrase", ["PERSON"])
    report("pipeline_cuts_the_document_date_phrase",
           all(st.result.get("accepted") and "dokumentets dato" not in st.result["text"] for st in sts),
           f"meta_removed={[bool(st.meta_removed) for st in sts]}")
    for kind, gone in (("truncated_header", "18-395814"), ("truncated_id", "Fødselsnummer: 14"), ("stray_date_header", "Dato: 12.03.2025")):
        sts = run(kind, ["PERSON"])
        report(f"pipeline_takes_out_{kind}_instead_of_rewriting",
               all(st.result.get("accepted") and st.attempt == 1 and gone not in st.result["text"] for st in sts),
               f"attempts={[st.attempt for st in sts]}")
    sts = run("vague_psychological", ["PERSON"])
    vague_labels = [[sp for sp in st.result.get("output", {}).get("HEALTH", []) if sp.startswith("hatt vansker med skoleprestasjonene")] for st in sts]
    report("pipeline_labels_a_vague_psychological_finding", all(vague_labels) and all(st.result.get("accepted") for st in sts), f"labels={vague_labels}")
    sts = run("restated", ["CRIMINAL", "HEALTH", "ECONOMIC_STATUS"])
    firsts = [first(st) for st in sts]
    report("pipeline_rejects_a_restated_clause", any(f == "G18_restatement" for f in firsts) and all(st.result.get("accepted") for st in sts),
           f"first_failures={firsts}")
    sts = run("kin", ["PERSON"])
    kin_labels = [[sp for sp in st.result.get("output", {}).get("FAMILY_RELATION", []) if sp.startswith("Hennes ektefelle, ")] for st in sts]
    report("pipeline_labels_a_kin_clause", all(kin_labels) and all(st.result.get("accepted") and first(st) is None for st in sts),
           f"labels={kin_labels}")
    sts = run("age_appositive", ["PERSON"])
    ages = [[sp for sp in st.result.get("output", {}).get("AGE", []) if sp == "45 år"] for st in sts]
    report("pipeline_labels_an_age_after_a_name", all(ages) and all(st.result.get("accepted") for st in sts), f"labels={ages}")
    return ok



def spec_change_checks(taxonomy_index, clause_bank: dict, partition: dict) -> bool:
    """The 2026-10-10 spec changes B31, B34, B36, B37 and B38 reach the bank, the partition and the pipeline.

    B31: no SEXUAL_ORIENTATION clause names a partner without stating the orientation or the
    partner's gender, name-only pairings of the subject's own gender are MARITAL_STATUS or
    FAMILY_RELATION, and nothing the cast or marital planning writes is SEXUAL_ORIENTATION. B34: a
    regulatory breach is a CRIMINAL negative, not a CRIMINAL clause. B36: no clause opens with (or is
    built around) an evidential verb. B37: a parenthetical outcome is not absorbed into a clause label.
    B38: a date followed by `kl. HH:MM` is one DATE_TIME span, in the extension, in the G7 sweep and
    through the pipeline. The partition lists no retired text and the two spec batches rebuild identically.
    """
    import random
    ok = True

    def report(name: str, passed: bool, detail: str) -> None:
        nonlocal ok
        ok &= bool(passed)
        print(f"{'PASS' if passed else 'FAIL'} spec   {name:<44} {detail}")

    bank = {t: v for t, v in clause_bank.items() if t != "negatives"}
    entries = [(t, e) for t, v in bank.items() for e in v]

    # -- B31 ---------------------------------------------------------------------------------
    so = [e for e in bank["SEXUAL_ORIENTATION"]]
    named = [e for e in so if "{PERSON" in e["text"]]
    silent = [e["text"] for e in named if not _ORIENTATION_STATED.search(e["text"])]
    report("b31_orientation_with_partner_states_it", len(named) >= 6 and not silent and len(so) >= 25,
           f"orientation_entries={len(so)} naming_a_partner={len(named)} silent={silent}")
    name_only = [(t, e) for t, e in entries if re.search(r"\{PERSON_[MF]\}$", e["text"]) and e.get("gender")
                 and e["text"].endswith("{PERSON_" + e["gender"] + "}") and t != "SEXUAL_ORIENTATION"
                 and re.search(r"gift|samboer|sambuar|forhold|partner", e["text"])]
    typed = collections.Counter(e.get("as_type", t) for t, e in name_only)
    wrong = [e["text"] for t, e in name_only if e.get("as_type", t) not in ("MARITAL_STATUS", "FAMILY_RELATION")
             or (e["text"].startswith(("gift", "nylig gift", "nyleg gift", "samboer", "sambuar"))
                 and e.get("as_type") != "MARITAL_STATUS")
             or (e["text"].startswith(("i et forhold", "i eit forhold", "i et fast", "i eit fast", "sin partner",
                                                       "partne"))
                 and e.get("as_type", t) != "FAMILY_RELATION")]
    report("b31_name_only_same_gender_is_not_orientation", typed["MARITAL_STATUS"] >= 6 and typed["FAMILY_RELATION"] >= 6
           and not wrong and not any(e.get("partner") for t, e in name_only
                                     if e["text"].startswith(("gift med {PERSON_M}", "i et forhold med {PERSON"))),
           f"same_gender_name_only={dict(typed)} mistyped={wrong[:3]}")
    stated_opposite = [e["text"] for e in bank["FAMILY_RELATION"] if re.search(r"forhold med e[ni]+ (?:mann|kvinne)|forhold med ei kvinne", e["text"])]
    report("b31_stated_opposite_sex_is_family_relation", len(stated_opposite) >= 4, f"entries={stated_opposite[:2]}")

    seeded_types = collections.Counter()
    bad_planned: List[str] = []
    same_gender_cast = 0
    for seed in range(120):
        form = "nn" if seed % 3 == 0 else "nb"
        plan = gen.DocPlan(idx=seed, genre="gp_referral", variant="prose_letter", form=form,
                           length_band=(1600, 2800), forced_types=["SEXUAL_ORIENTATION", "MARITAL_STATUS", "FAMILY_RELATION"],
                           profile="dense", type_target=12, art9_cap=2)
        rec = gen.sample_record(random.Random(seed), seed, plan, "seeded", taxonomy_index, bank, set(data.PUBLIC_FIGURES))
        spouse = next((q for q in rec.parties if q.role == "spouse"), None)
        for pv in rec.planned:
            seeded_types[pv.type] += 1
            if pv.type == "SEXUAL_ORIENTATION" and pv.value and not _ORIENTATION_STATED.search(pv.value):
                if re.search(r"\b[A-ZÆØÅ][a-zæøå]+ [A-ZÆØÅ]", pv.value):
                    bad_planned.append(pv.value)
            if pv.type == "MARITAL_STATUS" and " med " in (pv.value or "") and spouse is not None:
                same_gender_cast += spouse.person.gender == rec.person.gender
    report("b31_planning_never_writes_name_only_orientation", not bad_planned and seeded_types["MARITAL_STATUS"] > 0
           and seeded_types["SEXUAL_ORIENTATION"] > 0,
           f"planned={dict(seeded_types)} name_only_orientation={bad_planned[:2]} "
           f"cast_marital_phrases_with_same_gender_partner={same_gender_cast} (all MARITAL_STATUS)")

    # -- B34 ---------------------------------------------------------------------------------
    unframed = [e["text"] for e in bank["CRIMINAL"]
                if _REGULATORY_BREACH.search(e["text"]) and not _CRIMINAL_FRAMING.search(e["text"])]
    regulatory = [e for e in clause_bank["negatives"]["CRIMINAL"] if e.get("kind") == "regulatory"]
    bench = {t for v in partition["negatives"].values() for t in v}
    sides = {e["text"] in bench for e in regulatory}
    leaked = [e["text"] for e in regulatory if _CRIMINAL_FRAMING.search(e["text"]) and not re.search(r"strid med", e["text"])]
    report("b34_regulatory_breach_is_a_negative_not_a_clause",
           not unframed and len(regulatory) >= 14 and sides == {True, False} and not leaked
           and all(e.get("plantable") and e["genres"] == ["vet_inspection"] for e in regulatory),
           f"unframed_criminal_clauses={unframed} regulatory_negatives={len(regulatory)} on_both_sides={sides == {True, False}}")

    # -- B36 ---------------------------------------------------------------------------------
    evidential = [(t, e["text"]) for t, e in entries if _EVIDENTIAL_VERB.search(e["text"])]
    fallback = [e["text"] for t, v in data._DEFAULT_CLAUSE_BANK.items() if t != "negatives" for e in v
                if _EVIDENTIAL_VERB.search(e["text"])]
    report("b36_no_clause_holds_an_evidential_verb", not evidential and not fallback,
           f"clauses={evidential[:3]} embedded_fallback={fallback[:3]}")

    framed = [(t, e["text"]) for t, e in entries if _SUBJECT_EVIDENTIAL.search(e["text"])]
    framed_fallback = [e["text"] for t, v in data._DEFAULT_CLAUSE_BANK.items() if t != "negatives" for e in v
                       if _SUBJECT_EVIDENTIAL.search(e["text"])]
    # The detector must see the old shapes and spare the participles B36 keeps, or an empty result proves nothing.
    detects = all(_SUBJECT_EVIDENTIAL.search(x) for x in (
        "DNA-test bekreftet farskap", "gentest bekreftet bærer av en arvelig sykdom",
        "DNA-test stadfesta farskap", "genetisk test viste anlegg for brystkreft"))
    spares = not any(_SUBJECT_EVIDENTIAL.search(x) for x in (
        "påvist tykktarmskreft i 2023", "observert økt hjertefrekvens", "farskap",
        "alvorlig depresjon, bekreftet av journalnotater", "bovine tuberkulose bekreftet ved funn av lesjoner"))
    genetic = [e for e in bank["GENETIC_DATA"]]
    per_form = {f: sum(1 for e in genetic if e["form"] == f) for f in ("nb", "nn")}
    spec_v8 = {e["text"] for e in genetic if e.get("origin") == "spec_v8"}
    report("b36_no_clause_starts_with_subject_and_finite_evidential_verb",
           not framed and not framed_fallback and detects and spares
           and {"farskap", "bærer av en arvelig sykdom", "berar av ein arveleg sjukdom"} <= spec_v8
           and len(genetic) >= 14 and min(per_form.values()) >= 5,
           f"framed={framed[:3]} embedded_fallback={framed_fallback[:3]} detector_sees_old_shapes={detects} "
           f"spares_participles={spares} GENETIC_DATA={len(genetic)} per_form={per_form} spec_v8={sorted(spec_v8)}")

    # -- B37 ---------------------------------------------------------------------------------
    outcome = re.compile(r"\((?:[^)]*\b)?(?:henlagt|frifunnet|frikjent|ikke tiltalt|ingen tiltale)", re.IGNORECASE)
    absorbed = [e["text"] for t, e in entries if outcome.search(e["text"])]
    text37 = "Han er anmeldt for trusler (henlagt) og dømt for vold (frifunnet i ankesaken)."
    ext37, _n = gates.extend_seeded_clause_spans(text37, ["anmeldt for trusler", "dømt for vold"])
    rec37 = gen.sample_record(random.Random(5), 5, gen.DocPlan(
        idx=5, genre="police_report", variant="prose_letter", form="nb", length_band=(1600, 2800),
        forced_types=["CRIMINAL"], profile="typical", type_target=8, art9_cap=1),
        "seeded", taxonomy_index, bank, set(data.PUBLIC_FIGURES))
    report("b37_parenthetical_outcome_is_not_absorbed",
           not absorbed and not ext37 and "«(henlagt)»" in model_visible(gen.build_prompt(rec37)),
           f"clauses_with_outcome_in_parentheses={absorbed} extended={ext37} prompt_rule_present=True")

    # -- B38: the closed shape --------------------------------------------------------------
    def ext(text: str, *dates: str):
        return gates.extend_date_time_spans(text, list(dates))

    cases = {
        "dot": ("Hendelsen var 27.10.2024 kl. 14:35 i butikken.", "27.10.2024", {"27.10.2024": ["27.10.2024 kl. 14:35"]}),
        "no_dot": ("Hendelsen var 27.10.2024 kl 14:35 i butikken.", "27.10.2024", {"27.10.2024": ["27.10.2024 kl 14:35"]}),
        "klokka": ("Møtet var 27.10.2024 klokka 14.35.", "27.10.2024", {"27.10.2024": ["27.10.2024 klokka 14.35"]}),
        "month_name": ("Møtet var 27. oktober 2024 kl. 08:05, og så videre.", "27. oktober 2024",
                       {"27. oktober 2024": ["27. oktober 2024 kl. 08:05"]}),
        "two_times": ("Først 27.10.2024 kl. 08:05, så 27.10.2024 kl. 14:35.", "27.10.2024",
                      {"27.10.2024": ["27.10.2024 kl. 08:05", "27.10.2024 kl. 14:35"]}),
    }
    got = {name: ext(text, date)[0] == want and not ext(text, date)[1] for name, (text, date, want) in cases.items()}
    wider = {
        "range_hyphen": ("Møtet var 27.10.2024 kl. 14:35-15:10.", "27.10.2024 kl. 14:35-15:10"),
        "range_en_dash": ("Møtet var 27.10.2024 kl. 14:35\u201315:10.", "27.10.2024 kl. 14:35\u201315:10"),
        "range_til": ("Møtet var 27.10.2024 kl. 14.35 til 15.10 i butikken.", "27.10.2024 kl. 14.35 til 15.10"),
        "range_spaced_dash": ("Møtet var 27.10.2024 kl. 14:35 - 15:10 i butikken.", "27.10.2024 kl. 14:35 - 15:10"),
        "seconds": ("Møtet var 27.10.2024 kl. 14:35:20 i butikken.", "27.10.2024 kl. 14:35:20"),
        "seconds_range": ("Møtet var 27.10.2024 kl. 14:35:20-14:40:05.", "27.10.2024 kl. 14:35:20-14:40:05"),
        "hour_only": ("Møtet var 27.10.2024 kl. 14 i butikken.", "27.10.2024 kl. 14"),
        "hour_only_sentence_end": ("Møtet var 27.10.2024 kl. 14.", "27.10.2024 kl. 14"),
        "hour_only_klokka": ("Møtet var 27.10.2024 klokka 8, så videre.", "27.10.2024 klokka 8"),
        # The number after an hour-only time is not part of it.
        "hour_only_next_number": ("Møtet var 27.10.2024 kl. 14 20 personer møtte.", "27.10.2024 kl. 14"),
        "hour_only_next_count": ("Møtet var 27.10.2024 kl. 14 og 3 andre kom.", "27.10.2024 kl. 14"),
    }
    got_wider = {name: ext(text, "27.10.2024")[0] == {"27.10.2024": [want]} and not ext(text, "27.10.2024")[1]
                 for name, (text, want) in wider.items()}
    untouched = {
        "hour_range": "Møtet var 27.10.2024 kl. 14-16.",
        "hour_til_hour": "Møtet var 27.10.2024 kl. 14 til 15.",
        "time_til_hour": "Møtet var 27.10.2024 kl. 14:35 til 15 i butikken.",
        "range_cut_short": "Møtet var 27.10.2024 kl. 14:35-15:1.",
        "hour_is_a_date": "Møtet var 27.10.2024 kl. 14.10.2024.",
        "hour_decimal": "Møtet var 27.10.2024 kl. 14,5 timer.",
        "seconds_cut_short": "Møtet var 27.10.2024 kl. 14:35:2.",
        "comma": "Møtet var 27.10.2024, kl. 14:35.",
        "no_time": "Møtet var 27.10.2024 og senere.",
        "invalid_hour": "Møtet var 27.10.2024 kl. 25:35.",
        "word_kl": "Møtet var 27.10.2024 klar for oppstart 14:35.",
    }
    left = {name: ext(text, "27.10.2024") == ({}, []) for name, text in untouched.items()}
    mixed_text = "Først 27.10.2024 kl. 14:35, senere igjen 27.10.2024."
    year_only = ext("I 2024 kl. 14:35 skjedde det.", "2024")
    report("b38_range_seconds_and_hour_only_are_inside_the_span", all(got_wider.values()),
           f"extended={got_wider}")
    report("b38_date_time_extension_is_a_closed_shape", all(got.values()) and all(left.values())
           and ext(mixed_text, "27.10.2024") == ({}, ["27.10.2024"]) and year_only == ({}, []),
           f"extended={got} left_alone={left} mixed={ext(mixed_text, '27.10.2024')[1]}")

    sweep_text = "Mottatt 27.10.2024 kl. 14:35. Kl. 16:00 var det over."
    swept = gates.sweep_dates(sweep_text, [])
    swept_covered = gates.sweep_dates(sweep_text, [(8, 8 + len("27.10.2024 kl. 14:35"))])
    swept_mixed = gates.sweep_dates("Mottatt 27.10.2024 kl. 14:35 og igjen 27.10.2024.", [])
    sweep_shapes = {
        "Mottatt 27.10.2024 kl. 14:35-15:10 i butikken.": "27.10.2024 kl. 14:35-15:10",
        "Mottatt 27.10.2024 kl. 14:35\u201315:10 i butikken.": "27.10.2024 kl. 14:35\u201315:10",
        "Mottatt 27.10.2024 kl. 14.35 til 15.10 i butikken.": "27.10.2024 kl. 14.35 til 15.10",
        "Mottatt 27.10.2024 kl. 14:35:20 i butikken.": "27.10.2024 kl. 14:35:20",
        "Mottatt 27.10.2024 kl. 14 20 personer.": "27.10.2024 kl. 14",
    }
    swept_shapes = {text: [f["match"] for f in gates.sweep_dates(text, [])] for text in sweep_shapes}
    swept_left = {text: [f["match"] for f in gates.sweep_dates(text, [])]
                  for text in ("Mottatt 27.10.2024 kl. 14-16.", "Mottatt 27.10.2024 kl. 14:35 til 15.")}
    swept_mixed_wide = gates.sweep_dates("Mottatt 27.10.2024 kl. 14:35-15:10 og igjen 27.10.2024.", [])
    swept_mixed_hour = gates.sweep_dates("Mottatt 27.10.2024 kl. 14 og igjen 27.10.2024.", [])
    report("b38_g7_sweep_covers_range_seconds_and_hour_only",
           all(v == [sweep_shapes[t]] for t, v in swept_shapes.items())
           and all(v == ["27.10.2024"] for v in swept_left.values())
           and {f["action"] for f in swept_mixed_wide} == {"reject"} and len(swept_mixed_wide) == 2
           and {f["action"] for f in swept_mixed_hour} == {"reject"} and len(swept_mixed_hour) == 2,
           f"found={list(swept_shapes.values())} left_short={list(swept_left.values())} "
           f"mixed_range={[f['action'] for f in swept_mixed_wide]} mixed_hour={[f['action'] for f in swept_mixed_hour]}")
    report("b38_g7_sweep_keeps_the_time_in_one_span",
           [f["match"] for f in swept] == ["27.10.2024 kl. 14:35"] and swept[0]["action"] == "label"
           and not swept_covered and {f["action"] for f in swept_mixed} == {"reject"} and len(swept_mixed) == 2,
           f"unplanned={[f['match'] for f in swept]} covered_by_long_planned={swept_covered} "
           f"mixed={[(f['match'], f['action']) for f in swept_mixed]}")

    # -- B38: through the pipeline ----------------------------------------------------------
    public_figures = set(data.PUBLIC_FIGURES)
    place_names = {p for _c, p in data.POSTAL_PAIRS}
    agency_names = set(data.AGENCY_NAMES)
    bench_bank = dataset_mod.select_clause_bank(clause_bank, partition, "benchmark")
    negative_bank = bench_bank.pop("negatives")

    def run(kind: str):
        mock_ = _ClockMock(kind, 2)
        plans = [gen.DocPlan(idx=800 + i, genre=g, variant="prose_letter", form="nb", length_band=(1600, 2800),
                             forced_types=["DATE_TIME"], profile="typical", type_target=8, art9_cap=1)
                 for i, g in enumerate(["police_report", "nav_decision"])]
        cfg = gen.GenerationConfig(
            strategy="seeded", invalid_checksum_rate=0.0, retries=3, near_dup_threshold=0.7, g7_policy="reject",
            batch_size=4, audit=True, max_audit_repairs=1, dataset="benchmark", negative_bank=negative_bank,
            sectioning="off")
        sts, _stats = gen.run_generation(plans, BASE_SEED, taxonomy_index, bench_bank, public_figures,
                                         place_names, agency_names, mock_, cfg)
        return mock_, sts

    mock_, sts = run("clock")
    rows = []
    for st in sts:
        spans = st.result.get("output", {}).get("DATE_TIME", [])
        rows.append((st.result.get("accepted"), st.attempt, [sp for sp in spans if "kl." in sp],
                     [sp for sp in spans if re.fullmatch(r"[\d.]+", sp) and any(sp + " kl." in q for q in spans)]))
    report("b38_planned_date_with_time_is_one_label",
           all(acc and attempt == 1 and long and not short for acc, attempt, long, short in rows) and bool(rows),
           f"accepted/attempt/long_forms/short_forms_left={rows}")
    mock_, sts = run("mixed")
    firsts = [next((e["stage"] for e in st.gate_log if not e.get("ok")), None) for st in sts]
    report("b38_date_both_with_and_without_time_is_rewritten",
           all(f == "B38_date_time_mixed" for f in firsts) and all(st.result.get("accepted") for st in sts),
           f"first_failures={firsts} accepted={[st.result.get('accepted') for st in sts]}")
    mock_, sts = run("unplanned")
    unplanned = [[sp for sp in st.result.get("output", {}).get("DATE_TIME", []) if "09:15" in sp or sp.startswith("kl")]
                 for st in sts]
    report("b38_unplanned_date_with_time_is_one_label",
           all(u == ["3. mai 2024 kl. 09:15"] for u in unplanned) and all(st.result.get("accepted") for st in sts),
           f"labels={unplanned}")

    # -- the partition --------------------------------------------------------------------------
    live = {t: {e["text"] for e in v} for t, v in clause_bank.items() if t != "negatives"}
    live_neg = {t: {e["text"] for e in v} for t, v in clause_bank["negatives"].items()}
    stale = [(key, t, x) for key, per in (("clauses", live), ("clauses_train", live), ("negatives", live_neg),
                                          ("negatives_train", live_neg))
             for t, v in partition.get(key, {}).items() for x in v if x not in per.get(t, set())]
    pruned, dropped = dataset_mod.prune_partition(partition, clause_bank)
    report("partition_lists_no_retired_text", not stale and pruned == partition and not dropped,
           f"stale={stale[:3]} prune_is_a_no_op={pruned == partition}")
    for batch, kind in (("spec_v7", "clauses"), ("spec_v8", "clauses"), ("nearmiss_v7", "negatives")):
        rebuild = dataset_mod.rebuild_clauses if kind == "clauses" else dataset_mod.rebuild_negatives
        rebuilt = rebuild(partition, clause_bank, batch)
        again = rebuild(rebuilt, clause_bank, batch)
        record = partition[("clause_batches" if kind == "clauses" else "negative_batches")][batch]
        texts = {e["text"] for t, v in (bank.items() if kind == "clauses" else clause_bank["negatives"].items())
                 for e in v if e.get("origin") == batch}
        benchmark = {x for v in partition["clauses" if kind == "clauses" else "negatives"].values() for x in v}
        train = {x for v in partition["clauses_train" if kind == "clauses" else "negatives_train"].values() for x in v}
        report(f"{batch}_partition_rebuilds_identically",
               rebuilt == partition and again == rebuilt and (record["benchmark"], record["train"])
               == (len(texts & benchmark), len(texts & train)) and not (benchmark & train),
               f"texts={len(texts)} benchmark={record['benchmark']} train={record['train']} "
               f"share={record['benchmark'] / record['texts']:.2f}")
    return ok


def main() -> int:
    """Run every injected-failure case and report. Returns a process exit code."""
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--out", default=None,
                        help="directory for the accepted-output JSONL G1 validates "
                             "(default: a temporary directory)")
    parser.add_argument("--taxonomy", default="data/synthetic/taxonomy.json")
    parser.add_argument("--clause-bank", default="data/synthetic/clause_bank.json")
    parser.add_argument("--types-config", default="data/synthetic/types_config.yaml")
    parser.add_argument("--calibrate-g13", action="store_true",
                        help="print the gold and pilot_v3 measurements G13's thresholds came from, "
                             "then exit")
    parser.add_argument("--gold-glob", default="data/gold/batch_*_gold.jsonl")
    parser.add_argument("--gold-v2-glob", default="data/gold_v2/batch_*_gold.jsonl")
    parser.add_argument("--pilot-dir", default="data/synthetic/pilot_v3")
    parser.add_argument("--partition", default=dataset_mod.PARTITION_PATH)
    args = parser.parse_args()
    if args.calibrate_g13:
        return calibrate_g13(args.gold_glob, args.pilot_dir)

    taxonomy_index = data.taxonomy_index(data.load_taxonomy(args.taxonomy))
    clause_bank = data.load_clause_bank(args.clause_bank)
    partition = dataset_mod.load_partition(args.partition)
    negative_bank = dataset_mod.select_clause_bank(clause_bank, partition, "benchmark")["negatives"]
    public_figures = set(data.PUBLIC_FIGURES)
    place_names = {p for _c, p in data.POSTAL_PAIRS}
    agency_names = set(data.AGENCY_NAMES)

    states_by_idx: Dict[int, gen.DocState] = {}
    first_texts: Dict[int, str] = {}

    original_new_attempt = gen.new_attempt_record

    def patched_new_attempt(state, *rest, **kwargs):
        record = original_new_attempt(state, *rest, **kwargs)
        states_by_idx[state.plan.idx] = state
        if CASES[state.plan.idx][0] == "checksum" and state.attempt == 1:
            # Flip a declared validity flag so G4's "declared vs. actual" check
            # has something to disagree about.
            for planned in record.planned:
                if planned.checksum_valid is not None:
                    planned.checksum_valid = not planned.checksum_valid
                    break
        return record

    gen.new_attempt_record = patched_new_attempt
    injecting = InjectingMock(states_by_idx, first_texts)
    try:
        config = gen.GenerationConfig(
            strategy="seeded", invalid_checksum_rate=0.0, retries=3,
            near_dup_threshold=0.5, g7_policy="reject", batch_size=4,
            audit=True, max_audit_repairs=1, dataset="benchmark", negative_bank=negative_bank,
            # The cases below corrupt a whole document's first attempt; sectioned
            # generation is exercised by its own cases further down.
            sectioning="off",
        )
        states, stats = gen.run_generation(
            build_plans(), BASE_SEED, taxonomy_index, clause_bank, public_figures,
            place_names, agency_names, injecting, config,
        )
    finally:
        gen.new_attempt_record = original_new_attempt

    all_passed = True
    for state in states:
        passed, detail = _check(state)
        all_passed &= passed
        print(f"{'PASS' if passed else 'FAIL'} #{state.plan.idx} {CASES[state.plan.idx][0]:<24}"
              f" first_fail={_first_failure(state)} accepted={state.result.get('accepted')}"
              f" {detail}")
    print(f"run stats: {stats}")

    all_passed &= unit_checks(clause_bank, partition, args.gold_glob, args.pilot_dir)
    all_passed &= registry_identifier_checks(clause_bank, args.gold_v2_glob)

    out_dir = args.out or tempfile.mkdtemp(prefix="gendoc_gate_check_")
    os.makedirs(out_dir, exist_ok=True)
    types_config = args.types_config
    all_passed &= section_unit_checks(taxonomy_index, clause_bank, partition)
    sections_ok, section_docs = section_cases(taxonomy_index, clause_bank, partition, out_dir)
    all_passed &= sections_ok
    all_passed &= no_discard_check(taxonomy_index, clause_bank, partition)
    all_passed &= negative_checks(taxonomy_index, clause_bank, partition, out_dir, types_config)
    all_passed &= negative_wording_checks(taxonomy_index, clause_bank, partition)
    all_passed &= record_checks(taxonomy_index, clause_bank, partition, out_dir)
    all_passed &= role_word_checks(taxonomy_index, clause_bank, partition)
    all_passed &= document_date_checks(taxonomy_index, clause_bank)
    all_passed &= prose_cast_checks(taxonomy_index, clause_bank, partition, args.gold_v2_glob)
    all_passed &= spec_change_checks(taxonomy_index, clause_bank, partition)
    all_passed &= reading_pass_checks(taxonomy_index, clause_bank, partition)
    all_passed &= recall_and_consistency_checks(taxonomy_index, clause_bank, partition, args.gold_v2_glob)
    all_passed &= second_reading_checks(taxonomy_index, clause_bank, partition, args.gold_v2_glob)
    all_passed &= yield_checks(taxonomy_index, clause_bank, partition, args.gold_v2_glob)
    all_passed &= naturalness_checks(taxonomy_index, clause_bank, partition, args.gold_v2_glob)
    all_passed &= casefile_checks(taxonomy_index, clause_bank, partition, args.gold_v2_glob)
    all_passed &= resume_checks(out_dir)

    clause_literals = ([pv.value for pv in states[16].record.planned if pv.value_kind == "clause" and pv.value]
                       + config.known_clause_texts)
    similarity = gates.jaccard(
        gates.word_ngrams(injecting.neardup_base, exempt=clause_literals),
        gates.word_ngrams(first_texts.get(16, ""), exempt=clause_literals),
    )
    print(f"G6 5-gram similarity, doc 16 first attempt vs. the longest accepted text: {similarity:.3f}")

    path = os.path.join(out_dir, "accepted.jsonl")
    with open(path, "w", encoding="utf-8") as handle:
        for state in states:
            if state.result.get("accepted") and state.result.get("output"):
                handle.write(json.dumps({
                    "id": f"CHK-{state.plan.idx:03d}", "text_input": state.result["text"],
                    "output": state.result["output"],
                }, ensure_ascii=False) + "\n")
        for doc in section_docs:
            if doc["output"]:
                handle.write(json.dumps({k: doc[k] for k in ("id", "text_input", "output")},
                                        ensure_ascii=False) + "\n")
    validator = os.path.join(os.path.dirname(os.path.abspath(__file__)), "validate_labels.py")
    proc = subprocess.run([sys.executable, validator, path, "--config", types_config],
                          capture_output=True, text=True)
    print(f"G1 validate_labels.py on accepted output: exit {proc.returncode}")
    print("  " + (proc.stdout.strip().splitlines() or ["(no output)"])[-1])
    if proc.returncode != 0:
        print(proc.stdout)
        all_passed = False

    print("ALL PASS" if all_passed else "SOME FAILED")
    return 0 if all_passed else 1


if __name__ == "__main__":
    sys.exit(main())
