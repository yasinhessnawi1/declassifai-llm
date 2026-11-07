"""Self-check for tools/field_labels.py: the three forms of B45 on small documents.

Run `python tools/check_field_labels.py`. It exits 1 on the first failed case and prints it. It
checks that each form is found, that the look-alikes of the rule are not, that the teacher mode
still marks a closed-list label before an unlabelled value, and that the tagger projection
(`project_labels`) marks the same spans on these documents.
"""

from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import field_labels as F  # noqa: E402

CASES = [
    # (name, text, output, labels expected as strings, any_value)
    ("closed label, colon", "Telefon: 97512483 Navn: Lars Olsen",
     {"PHONE": ["97512483"], "PERSON": ["Lars Olsen"]}, ["Telefon", "Navn"], False),
    ("closed label, masked value", "Fødselsnummer: [sladdet]", {}, ["Fødselsnummer"], False),
    ("open label, colon", "Kontaktperson hos Mattilsynet: Kari Nordmann, tlf: 555 55 555",
     {"PERSON": ["Kari Nordmann"], "PHONE": ["555 55 555"]}, ["Kontaktperson hos Mattilsynet", "tlf"], False),
    ("open label, line break", "Kundenummer hos banken\nPer Hansen\n", {"PERSON": ["Per Hansen"]},
     ["Kundenummer hos banken"], False),
    ("discourse word is not a label", "Oppsummering: Per Hansen har gjeld", {"PERSON": ["Per Hansen"]}, [], False),
    ("a clause is not a label", "Han sa: Per Hansen kom.", {"PERSON": ["Per Hansen"]}, [], False),
    ("a name is not a label", "Thomas Hansen: 050590-34567", {"PERSON": ["Thomas Hansen"], "NATIONAL_ID": ["050590-34567"]},
     [], False),
    ("headers with colon", "Fra: Lars Olsen\nTil: Kari Nilsen\nEmne: Betalingsavtale\n",
     {"PERSON": ["Lars Olsen", "Kari Nilsen"]}, ["Fra", "Til", "Emne"], False),
    ("headers without colon", "Fra Lars Olsen Til Kari Nilsen Sendt per e-post til lars@x.no Dato 27.10.2024",
     {"PERSON": ["Lars Olsen", "Kari Nilsen"], "EMAIL": ["lars@x.no"], "DATE_TIME": ["27.10.2024"]},
     ["Fra", "Til", "Sendt per e-post til", "Dato"], False),
    ("header word in prose", "Fra Oslo til Bergen. Til slutt reiste Per Hansen.", {"PERSON": ["Per Hansen"]}, [], False),
    ("cue before a value",
     "Selskapet har organisasjonsnummer 898358356 og er registrert med 967037354 MVA. Ring telefon 912 34 567.",
     {"ORG_NUMBER": ["898358356"], "TAX_ID": ["967037354 MVA"], "PHONE": ["912 34 567"]},
     ["organisasjonsnummer", "registrert med", "telefon"], False),
    ("cue with nr.", "dømt (sak nr. 2018-12345) og tlf. nr. 98765432",
     {"CASE_NUMBER": ["2018-12345"], "PHONE": ["98765432"]}, ["sak nr.", "tlf. nr."], False),
    ("cue before the wrong kind", "telefon Lars Olsen oppga fødselsnummer 912 34 567",
     {"PERSON": ["Lars Olsen"], "PHONE": ["912 34 567"]}, [], False),
    ("cue with no labelled value", "Hun oppga sin adresse og telefon 912 34 567", {}, [], False),
    ("teacher mode: any value", "Navn: Lars Olsen", {}, ["Navn"], True),
    ("teacher mode: cue before a number", "fødselsnummer 01019912345", {}, ["fødselsnummer"], True),
    ("not teacher mode: unlabelled value", "Navn: Lars Olsen", {}, [], False),
]


def main() -> int:
    failed = 0
    for name, text, out, want, any_value in CASES:
        found = F.find_labels(text, out, any_value)
        got = list(dict.fromkeys(text[s:e] for s, e, _ in found))
        proj = [text[a:b] for a, b in F.project_labels(text, got)]
        ok = got == want and proj == [text[s:e] for s, e, _ in found]
        print(("ok   " if ok else "FAIL ") + name + ("" if ok else f"\n     got {got}, projected {proj}, want {want}"))
        failed += not ok
    print(f"{len(CASES) - failed}/{len(CASES)} cases pass")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
