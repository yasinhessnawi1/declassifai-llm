"""Product entity labels -> the 59 types, as comparison groups. DRAFT: not yet ruled on.

A group is the finest set of the 59 types that every compared engine can tell apart. A product label
may point to several types (one-to-many) and several labels may point to one group. Gold and predictions
are both collapsed to groups before scoring, so a merged group is scored as one class.

GROUPS[name] = {"types": [59-type names], "labels": {engine: [native labels]}}
A group is named after its primary 59-type so the scorer's tier lookup works unchanged.
Engines: spacy (raw NER labels), fast, standard, advanced (the product's _A labels).
"""

from __future__ import annotations

import json
import os
from typing import Dict, List, Optional

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def g(types, spacy=(), fast=(), standard=(), advanced=()):
    return {"types": list(types), "labels": {"spacy": list(spacy), "fast": list(fast), "standard": list(standard), "advanced": list(advanced)}}


GROUPS: Dict[str, dict] = {
    # --- tier A: identifiers ---
    "NATIONAL_ID": g(["NATIONAL_ID"], ["GOV_ID"], ["NO_FODSELSNUMMER_F"], ["GOV_ID_S", "national id number"], ["NATIONAL_ID_A", "GOV_ID_A"]),
    "ORG_NUMBER": g(["ORG_NUMBER"], [], ["NO_COMPANY_NUMBER_F"], ["organization number"], ["ORG_NUMBER_A"]),
    "PHONE": g(["PHONE"], ["NO_PHONE_NUMBER"], ["NO_PHONE_NUMBER_F"], ["NO_PHONE_NUMBER_S"], ["PHONE_A"]),
    "EMAIL": g(["EMAIL"], ["EMAIL_ADDRESS"], ["EMAIL_ADDRESS_F"], ["EMAIL_ADDRESS_S"], ["EMAIL_A"]),
    "BANK_ACCOUNT": g(["BANK_ACCOUNT"], [], ["NO_BANK_ACCOUNT_F"], ["bank account number"], ["BANK_ACCOUNT_A"]),
    "IBAN": g(["IBAN"], [], ["IBAN_CODE_F"], ["iban"], ["IBAN_A"]),
    "CREDIT_CARD": g(["CREDIT_CARD"], [], [], ["credit card number", "credit card expiration date"], ["CREDIT_CARD_A"]),
    "CRYPTO": g(["CRYPTO"], [], ["CRYPTO_F"], ["crypto wallet"], ["CRYPTO_A"]),
    "LICENSE_PLATE": g(["LICENSE_PLATE", "VESSEL_REGISTRATION"], [], ["NO_LICENSE_PLATE_F"], ["license plate number", "vehicle registration number", "registration number"], ["LICENSE_PLATE_A", "VEHICLE_REG_A"]),
    "IP_ADDRESS": g(["IP_ADDRESS"], [], ["IP_ADDRESS_F"], ["ip address"], ["IP_ADDRESS_A"]),
    "URL": g(["URL"], [], ["URL_F"], ["url"], ["URL_A"]),
    "MEDICAL_LICENSE": g(["MEDICAL_LICENSE"], [], ["MEDICAL_LICENSE_F"], [], []),
    "FIREARMS_LICENSE": g(["FIREARMS_LICENSE"]),  # no label in any engine: not comparable everywhere
    "PASSPORT": g(["PASSPORT"], [], [], ["passport number"], ["PASSPORT_A"]),
    "DRIVER_LICENSE": g(["DRIVER_LICENSE"], [], [], ["driver license number"], ["DRIVER_LICENSE_A"]),
    "IDENTITY_CARD": g(["IDENTITY_CARD"], [], [], ["identity card number"], ["IDENTITY_CARD_A"]),
    "TAX_ID": g(["TAX_ID"], [], [], ["tax identification number"], ["TAX_ID_A"]),
    "INSURANCE_NUMBER": g(["INSURANCE_NUMBER"], [], [], ["insurance number"], ["INSURANCE_NUMBER_A"]),
    "MILITARY_ID": g(["MILITARY_ID"], [], [], ["military id"], ["MILITARY_ID_A"]),
    "VISA_NUMBER": g(["VISA_NUMBER"], [], [], ["visa number"], ["VISA_NUMBER_A"]),
    "STUDENT_ID": g(["STUDENT_ID"], [], [], ["student id number"], ["STUDENT_ID_A"]),
    "FAX_NUMBER": g(["FAX_NUMBER"], [], [], ["fax number"], ["FAX_NUMBER_A"]),
    "USERNAME": g(["USERNAME"], [], [], ["username"], ["USERNAME_A"]),
    "SOCIAL_MEDIA": g(["SOCIAL_MEDIA"], [], [], ["social media handle"], ["SOCIAL_MEDIA_A"]),
    "PASSWORD": g(["PASSWORD"], [], [], ["password"], ["PASSWORD_A"]),
    "DEVICE_ID": g(["DEVICE_ID"], [], [], ["device id"], ["DEVICE_ID_A"]),
    "CASE_NUMBER": g(["CASE_NUMBER"], [], [], ["CASE_NUMBER_S"], ["CASE_NUMBER_A"]),
    # merged: fast has one date label (no birth-date label); one address label (no postal-code label)
    "DATE_TIME": g(["DATE_TIME", "DATE_OF_BIRTH"], ["DATE_TIME"], ["DATE_TIME_F"], ["DATE_TIME_S", "date", "date of birth"], ["DATE_A", "DATE_OF_BIRTH_A"]),
    "ADDRESS": g(["ADDRESS", "POSTAL_CODE"], ["NO_ADDRESS", "POSTAL_CODE"], ["NO_ADDRESS_F"], ["NO_ADDRESS_S", "POSTAL_CODE_S", "address", "postal code"], ["ADDRESS_A", "POSTAL_CODE_A"]),
    # --- tier B ---
    "PERSON": g(["PERSON"], ["PERSON"], ["PERSON_F"], ["PERSON_S"], ["PERSON_A"]),
    "ORGANIZATION": g(["ORGANIZATION"], ["ORG"], ["ORGANIZATION_F"], ["organization"], ["ORGANIZATION_A"]),
    "LOCATION": g(["LOCATION"], ["LOC"], ["LOCATION_F"], ["location"], ["LOCATION_A"]),
    "AGE": g(["AGE"], [], [], ["AGE_S"], ["AGE_A"]),
    "EMPLOYMENT": g(["EMPLOYMENT"], ["EMPLOYMENT_INFO"], ["EMPLOYMENT_INFO_F"], ["EMPLOYMENT_INFO_S"], ["EMPLOYMENT_A"]),
    "FAMILY_RELATION": g(["FAMILY_RELATION"], ["FAMILY_RELATION"], ["FAMILY_RELATION_F"], ["FAMILY_RELATION_S"], ["FAMILY_A"]),
    "MARITAL_STATUS": g(["MARITAL_STATUS"], [], [], ["MARITAL_STATUS_S"], ["MARITAL_STATUS_A"]),
    "ETHNICITY": g(["ETHNICITY"], [], [], ["ETHNICITY_S"], ["ETHNICITY_A"]),
    "NATIONALITY": g(["NATIONALITY"], [], [], ["NATIONALITY_S"], ["NATIONALITY_A"]),
    "DISABILITY": g(["DISABILITY"], [], [], ["DISABILITY_S"], ["DISABILITY_A"]),
    "GENDER": g(["GENDER"], [], [], ["GENDER_S"], ["GENDER_A"]),
    "ACADEMIC_RECORD": g(["ACADEMIC_RECORD"], [], [], ["ACADEMIC_RECORD_S"], ["ACADEMIC_RECORD_A"]),
    "ANIMAL_INFO": g(["ANIMAL_INFO"], [], [], ["ANIMAL_INFO_S"], ["ANIMAL_INFO_A"]),
    # --- tier C ---
    "HEALTH": g(["HEALTH", "MEDICATION"], ["HEALTH_INFO"], ["HEALTH_INFO_F"], ["HEALTH_INFO_S", "medical condition", "medication"], ["HEALTH_A", "MEDICAL_CONDITION_A", "MEDICATION_A"]),
    "CRIMINAL": g(["CRIMINAL"], ["CRIMINAL_RECORD"], ["CRIMINAL_RECORD_F"], ["CRIMINAL_RECORD_S"], ["CRIMINAL_A"]),
    "ECONOMIC_STATUS": g(["ECONOMIC_STATUS"], [], [], ["ECONOMIC_STATUS_S"], ["ECONOMIC_STATUS_A"]),
    "FINANCIAL": g(["FINANCIAL"], ["FINANCIAL_INFO"], ["FINANCIAL_INFO_F"], ["FINANCIAL_INFO_S"], ["FINANCIAL_INFO_A"]),
    "POLITICAL": g(["POLITICAL"], ["POLITICAL_CASE"], ["POLITICAL_CASE_F"], ["POLITICAL_CASE_S"], ["POLITICAL_AFFILIATION_A"]),
    "SEXUAL_ORIENTATION": g(["SEXUAL_ORIENTATION"], ["SEXUAL_ORIENTATION"], ["SEXUAL_ORIENTATION_F"], ["SEXUAL_ORIENTATION_S"], ["SEXUAL_A"]),
    "RELIGIOUS_BELIEF": g(["RELIGIOUS_BELIEF"], [], [], ["RELIGIOUS_BELIEF_S"], ["RELIGIOUS_BELIEF_A"]),
    "TRADE_UNION": g(["TRADE_UNION"], [], [], ["TRADE_UNION_S"], ["TRADE_UNION_A"]),
    "BIOMETRIC_DATA": g(["BIOMETRIC_DATA"], [], [], ["BIOMETRIC_DATA_S"], ["BIOMETRIC_DATA_A"]),
    "GENETIC_DATA": g(["GENETIC_DATA"], [], [], ["GENETIC_DATA_S"], ["GENETIC_DATA_A"]),
    "IMMIGRATION_STATUS": g(["IMMIGRATION_STATUS"], [], [], ["IMMIGRATION_STATUS_S"], ["IMMIGRATION_STATUS_A"]),
    "BEHAVIORAL_PATTERN": g(["BEHAVIORAL_PATTERN"], [], [], ["BEHAVIORAL_PATTERN_S"], ["BEHAVIORAL_PATTERN_A"]),
    "AGE_INFO": g(["AGE_INFO"], [], [], ["AGE_INFO_S"], ["AGE_INFO_A"]),
}

# Product labels with no home in the 59 types. Their predictions are left out of the scoring (counted and
# reported per run), not scored as errors. See the mapping note for why.
NO_EQUIVALENT_LABELS: Dict[str, List[str]] = {
    "spacy": ["CONTEXT_SENSITIVE", "IDENTIFIABLE_IMAGE", "MISC", "EVENT", "PRODUCT"],
    "fast": ["CONTEXT_SENSITIVE_F", "IDENTIFIABLE_IMAGE_F", "MISC_F"],
    "standard": ["CONTEXT_SENSITIVE_S", "IDENTIFIABLE_IMAGE_S"],
    "advanced": [],
}


# Where an engine has distinct labels, the merged groups are split again (merges apply only to the
# engines whose label set forces them: spaCy and FAST). Each entry: group -> [(new group, its 59-types,
# {engine: labels})]; labels of the merged group not listed stay in the first part.
SPLITS = {
    "DATE_TIME": [("DATE_TIME", ["DATE_TIME"], {}), ("DATE_OF_BIRTH", ["DATE_OF_BIRTH"],
                  {"standard": ["date of birth"], "advanced": ["DATE_OF_BIRTH_A"]})],
    "ADDRESS": [("ADDRESS", ["ADDRESS"], {}), ("POSTAL_CODE", ["POSTAL_CODE"],
                {"standard": ["POSTAL_CODE_S", "postal code"], "advanced": ["POSTAL_CODE_A"]})],
    "HEALTH": [("HEALTH", ["HEALTH"], {}), ("MEDICATION", ["MEDICATION"],
               {"standard": ["medication"], "advanced": ["MEDICATION_A"]})],
    # the standard engine has no vessel label: the merge stays for it; the advanced engine has no vessel type
    "LICENSE_PLATE": [("LICENSE_PLATE", ["LICENSE_PLATE"], {}), ("VESSEL_REGISTRATION", ["VESSEL_REGISTRATION"], {})],
}
SPLIT_ENGINES = ("standard", "advanced")


# Plain-English labels per group, for models that are not trained on the product's label names (GLiNER2.5, and the
# untuned GLiNER when the product's labels confuse it). Engine "plain" = the STANDARD grouping with these labels.
PLAIN = {
    "NATIONAL_ID": "national identity number", "ORG_NUMBER": "organization number", "PHONE": "phone number",
    "EMAIL": "email address", "BANK_ACCOUNT": "bank account number", "IBAN": "iban", "CREDIT_CARD": "credit card number",
    "CRYPTO": "crypto wallet address", "LICENSE_PLATE": "vehicle license plate", "IP_ADDRESS": "ip address", "URL": "url",
    "PASSPORT": "passport number", "DRIVER_LICENSE": "driver license number", "IDENTITY_CARD": "identity card number",
    "TAX_ID": "tax identification number", "INSURANCE_NUMBER": "insurance number", "MILITARY_ID": "military id",
    "VISA_NUMBER": "visa number", "STUDENT_ID": "student id number", "FAX_NUMBER": "fax number", "USERNAME": "username",
    "SOCIAL_MEDIA": "social media handle", "PASSWORD": "password", "DEVICE_ID": "device id", "CASE_NUMBER": "case number",
    "DATE_TIME": "date", "DATE_OF_BIRTH": "date of birth", "ADDRESS": "street address", "POSTAL_CODE": "postal code",
    "PERSON": "person name", "ORGANIZATION": "organization", "LOCATION": "location", "AGE": "age",
    "EMPLOYMENT": "job title or employer", "FAMILY_RELATION": "family relationship", "MARITAL_STATUS": "marital status",
    "ETHNICITY": "ethnicity", "NATIONALITY": "nationality", "DISABILITY": "disability", "GENDER": "gender",
    "ACADEMIC_RECORD": "education or degree", "ANIMAL_INFO": "animal", "HEALTH": "medical condition or diagnosis",
    "MEDICATION": "medication", "CRIMINAL": "criminal offence or charge", "ECONOMIC_STATUS": "economic situation",
    "FINANCIAL": "financial information", "POLITICAL": "political affiliation", "SEXUAL_ORIENTATION": "sexual orientation",
    "RELIGIOUS_BELIEF": "religious belief", "TRADE_UNION": "trade union membership", "BIOMETRIC_DATA": "biometric data",
    "GENETIC_DATA": "genetic data", "IMMIGRATION_STATUS": "immigration status", "BEHAVIORAL_PATTERN": "behavioral pattern",
    "AGE_INFO": "age-related vulnerability",
}


def engine_groups(engine: str) -> Dict[str, dict]:
    """The groups used for one engine: {name: {"types": [...], "labels": [...]}}. engine "types" = the 59 types themselves."""
    if engine == "plain":
        return {n: {"types": g["types"], "labels": [PLAIN[n]] if n in PLAIN else []} for n, g in engine_groups("standard").items()}
    if engine == "types":
        names = [t for grp in GROUPS.values() for t in grp["types"]]
        return {t: {"types": [t], "labels": [t]} for t in names}
    out: Dict[str, dict] = {}
    for name, grp in GROUPS.items():
        labels = list(grp["labels"][engine])
        if engine in SPLIT_ENGINES and name in SPLITS and not (engine == "standard" and name == "LICENSE_PLATE"):
            moved = set()
            parts = SPLITS[name]
            for new, types, per in parts[1:]:
                lab = [l for l in per.get(engine, []) if l in labels]
                moved.update(lab)
                if lab:  # a split part only exists if the engine has a label for it
                    out[new] = {"types": types, "labels": lab}
                else:
                    out[new] = {"types": types, "labels": []}
            first = parts[0]
            rest = [l for l in labels if l not in moved]
            if engine == "advanced" and name == "LICENSE_PLATE":
                pass
            out[first[0]] = {"types": first[1], "labels": rest}
        else:
            out[name] = {"types": list(grp["types"]), "labels": labels}
    return out


def label_to_group(engine: str) -> Dict[str, str]:
    out: Dict[str, str] = {}
    for name, grp in engine_groups(engine).items():
        for label in grp["labels"]:
            if label in out:
                raise ValueError(f"{engine}: label {label!r} in two groups ({out[label]}, {name})")
            out[label] = name
    return out


def type_to_group(engine: Optional[str] = None) -> Dict[str, str]:
    out: Dict[str, str] = {}
    src = engine_groups(engine) if engine else GROUPS
    for name, grp in src.items():
        for t in grp["types"]:
            if t in out:
                raise ValueError(f"type {t} in two groups")
            out[t] = name
    return out


def groups_for(engine: str) -> List[str]:
    """Groups the engine has at least one label for."""
    return [n for n, grp in engine_groups(engine).items() if grp["labels"]]


def check() -> None:
    taxo = [t["name"] for t in json.load(open(os.path.join(REPO, "data/synthetic/taxonomy.json"), encoding="utf-8"))["types"]]
    t2g = type_to_group()
    missing = [t for t in taxo if t not in t2g]
    extra = [t for t in t2g if t not in taxo]
    assert not missing, f"types in no group: {missing}"
    assert not extra, f"unknown types: {extra}"
    for e in ("spacy", "fast", "standard", "advanced", "types", "plain"):
        label_to_group(e)
        missing = [t for t in taxo if t not in type_to_group(e)]
        assert not missing, (e, missing)


if __name__ == "__main__":
    check()
    print(f"{len(GROUPS)} groups, {len(type_to_group())} types, mapping consistent")
