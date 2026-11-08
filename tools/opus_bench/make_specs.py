"""Plan the documents of a held-out benchmark written by a different model family.

Every document gets a spec in the shape of a humanised-writing document card: language, document type,
structure, author persona and reader, the shared context, a length band, the noise to apply, the hard cases
to include, and the exact personal-data values to place. The values are the gold labels: the writer places
them verbatim and adds no other personal data. Everything that varies is drawn per document, under two
rules: no two documents share their (type, structure, persona, language) combination, and no document has
the same type as the one before it.

Values are fresh: names come from Faker (many locales) and short hand lists, and a full name that occurs in
the training corpus is redrawn. Judgement clauses come from a clause bank written for this set only, each
entry used once, and filtered to the subject's age group, sex and the document's sector.

    python tools/opus_bench/make_specs.py --bank clause_bank_opus.json --out specs.jsonl --n 100 --seed 2611
"""

from __future__ import annotations

import argparse
import json
import os
import random
import re
import sys
from collections import Counter
from datetime import date, timedelta

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import gendoc_identifiers as ids  # noqa: E402

from faker import Faker  # noqa: E402

# ---------------------------------------------------------------------------------------------------
# Document types. sector: for clause filtering. structures: the shapes this type takes. types: the
# personal-data types it plausibly carries, with weights. authors/readers: persona keys.
# ---------------------------------------------------------------------------------------------------

DOC_TYPES = [
    dict(key="internal_email", title="internal email between colleagues", sector="employment",
         structures=["single short email", "email thread, 2 messages", "email thread, 3 messages with quoted replies"],
         authors=["middle_manager", "developer", "hr_adviser", "founder"], readers=["colleague"],
         types={"PERSON": 5, "EMAIL": 3, "PHONE": 2, "DATE_TIME": 3, "EMPLOYMENT": 2, "HEALTH": 1, "USERNAME": 1, "PASSWORD": 1, "IP_ADDRESS": 1, "DEVICE_ID": 1, "URL": 1, "ORGANIZATION": 1}),
    dict(key="citizen_email", title="email from a case officer to a citizen", sector="welfare",
         structures=["single email with signature block", "email thread, 3 messages with quoted replies and 'Sendt fra min iPhone'"],
         authors=["case_officer"], readers=["citizen"],
         types={"PERSON": 5, "EMAIL": 3, "CASE_NUMBER": 3, "DATE_TIME": 3, "PHONE": 2, "NATIONAL_ID": 1, "BANK_ACCOUNT": 1, "HEALTH": 1, "ECONOMIC_STATUS": 1, "FAMILY_RELATION": 1}),
    dict(key="nav_vedtak", title="NAV decision letter (vedtak)", sector="welfare",
         structures=["formal letter with letterhead, refs, decision, reasons, appeal rights", "short decision letter with a table of payments"],
         authors=["case_officer"], readers=["citizen"],
         types={"PERSON": 4, "NATIONAL_ID": 3, "ADDRESS": 3, "CASE_NUMBER": 3, "DATE_TIME": 3, "BANK_ACCOUNT": 2, "HEALTH": 2, "FINANCIAL": 2, "ECONOMIC_STATUS": 1, "FAMILY_RELATION": 1, "MARITAL_STATUS": 1, "EMPLOYMENT": 1}),
    dict(key="udi_letter", title="UDI letter about residence or citizenship", sector="immigration",
         structures=["formal letter with letterhead and legal references", "short notice asking for missing documents"],
         authors=["case_officer", "lawyer"], readers=["citizen"],
         types={"PERSON": 4, "VISA_NUMBER": 2, "PASSPORT": 2, "NATIONALITY": 3, "IMMIGRATION_STATUS": 3, "DATE_OF_BIRTH": 2, "ADDRESS": 2, "CASE_NUMBER": 3, "FAMILY_RELATION": 2, "ETHNICITY": 1, "RELIGIOUS_BELIEF": 1, "DATE_TIME": 2}),
    dict(key="case_note", title="case worker's journal entries", sector="family_child",
         structures=["dated journal entries, telegraphic", "one long journal note"],
         authors=["caseworker", "nurse"], readers=["colleague"],
         types={"PERSON": 4, "DATE_TIME": 4, "FAMILY_RELATION": 3, "HEALTH": 2, "BEHAVIORAL_PATTERN": 2, "AGE": 2, "PHONE": 1, "MEDICATION": 1, "ECONOMIC_STATUS": 1, "CRIMINAL": 1, "AGE_INFO": 1}),
    dict(key="barnevern_report", title="child welfare concern report (bekymringsmelding)", sector="family_child",
         structures=["report form with fields then free text", "letter from a school to barnevernet"],
         authors=["teacher", "caseworker"], readers=["agency"],
         types={"PERSON": 4, "AGE": 2, "DATE_OF_BIRTH": 2, "ADDRESS": 2, "FAMILY_RELATION": 3, "BEHAVIORAL_PATTERN": 2, "HEALTH": 2, "AGE_INFO": 2, "PHONE": 1, "DISABILITY": 1, "CRIMINAL": 1, "DATE_TIME": 2}),
    dict(key="police_report", title="police incident report (anmeldelse/rapport)", sector="police_justice",
         structures=["chronological report with times to the minute", "witness statement summary"],
         authors=["officer", "guard"], readers=["agency"],
         types={"PERSON": 4, "DATE_TIME": 4, "LICENSE_PLATE": 2, "ADDRESS": 2, "CRIMINAL": 3, "PHONE": 2, "NATIONAL_ID": 2, "AGE": 1, "BIOMETRIC_DATA": 1, "DEVICE_ID": 1, "FIREARMS_LICENSE": 1, "LOCATION": 2}),
    dict(key="interview_transcript", title="police interview transcript excerpt (avhør)", sector="police_justice",
         structures=["Q/A transcript with speaker tags and times"],
         authors=["officer"], readers=["lawyer"],
         types={"PERSON": 4, "DATE_TIME": 3, "CRIMINAL": 3, "ADDRESS": 1, "PHONE": 1, "FAMILY_RELATION": 1, "HEALTH": 1, "BEHAVIORAL_PATTERN": 1, "EMPLOYMENT": 1}),
    dict(key="court_judgment", title="district court judgment excerpt (dom)", sector="police_justice",
         structures=["judgment with parties block, facts, assessment, conclusion"],
         authors=["judge"], readers=["lawyer"],
         types={"PERSON": 4, "NATIONAL_ID": 2, "CASE_NUMBER": 3, "CRIMINAL": 3, "DATE_TIME": 3, "ADDRESS": 1, "FINANCIAL": 1, "HEALTH": 1, "EMPLOYMENT": 1}),
    dict(key="gp_note", title="GP journal note or referral (henvisning)", sector="health",
         structures=["clinical note with abbreviations and ICPC-2 codes", "referral letter to the hospital"],
         authors=["gp", "nurse"], readers=["clinician"],
         types={"PERSON": 3, "NATIONAL_ID": 2, "DATE_OF_BIRTH": 2, "HEALTH": 4, "MEDICATION": 3, "GENETIC_DATA": 1, "DISABILITY": 1, "PHONE": 1, "MEDICAL_LICENSE": 1, "AGE": 1, "DATE_TIME": 2}),
    dict(key="discharge_summary", title="hospital discharge summary (epikrise)", sector="health",
         structures=["epikrise with fixed sections"],
         authors=["doctor"], readers=["clinician"],
         types={"PERSON": 3, "NATIONAL_ID": 2, "HEALTH": 4, "MEDICATION": 3, "DATE_TIME": 3, "AGE": 1, "FAMILY_RELATION": 1, "MEDICAL_LICENSE": 1, "GENETIC_DATA": 1}),
    dict(key="psych_note", title="psychologist's session note", sector="health",
         structures=["session note, sparse", "assessment summary"],
         authors=["psychologist"], readers=["clinician"],
         types={"PERSON": 3, "HEALTH": 3, "BEHAVIORAL_PATTERN": 2, "SEXUAL_ORIENTATION": 1, "FAMILY_RELATION": 2, "MEDICATION": 1, "RELIGIOUS_BELIEF": 1, "DATE_TIME": 2, "AGE": 1}),
    dict(key="sick_leave_followup", title="sick-leave follow-up plan (oppfølgingsplan)", sector="employment",
         structures=["form with fields and short answers", "minutes of a dialogue meeting"],
         authors=["hr_adviser", "middle_manager"], readers=["employee"],
         types={"PERSON": 4, "EMPLOYMENT": 3, "HEALTH": 3, "DATE_TIME": 3, "PHONE": 1, "EMAIL": 1, "TRADE_UNION": 1, "DISABILITY": 1, "ORGANIZATION": 2}),
    dict(key="dismissal_letter", title="dismissal or warning letter from an employer", sector="employment",
         structures=["formal letter with legal references", "short written warning"],
         authors=["hr_adviser", "lawyer"], readers=["employee"],
         types={"PERSON": 4, "EMPLOYMENT": 3, "ADDRESS": 2, "DATE_TIME": 3, "BEHAVIORAL_PATTERN": 1, "TRADE_UNION": 1, "ORGANIZATION": 2, "ORG_NUMBER": 1, "FINANCIAL": 1}),
    dict(key="meeting_minutes", title="meeting minutes (referat)", sector="any",
         structures=["minutes with attendee list, numbered points, Ansvar/Frist columns", "board minutes of a housing cooperative"],
         authors=["middle_manager", "board_member"], readers=["colleague"],
         types={"PERSON": 6, "EMPLOYMENT": 3, "DATE_TIME": 3, "EMAIL": 1, "PHONE": 1, "ORGANIZATION": 2, "ADDRESS": 1, "FINANCIAL": 1, "HEALTH": 1}),
    dict(key="inspection_report", title="Mattilsynet or Arbeidstilsynet inspection report", sector="private_business",
         structures=["report with numbered findings and regulation references"],
         authors=["inspector"], readers=["business"],
         types={"PERSON": 3, "ORGANIZATION": 3, "ORG_NUMBER": 3, "ADDRESS": 2, "DATE_TIME": 3, "ANIMAL_INFO": 2, "CASE_NUMBER": 2, "PHONE": 1, "EMAIL": 1, "EMPLOYMENT": 1}),
    dict(key="vet_record", title="veterinary record or animal welfare notice", sector="private_business",
         structures=["clinic record with entries", "notice of an order (vedtak om pålegg)"],
         authors=["vet", "inspector"], readers=["citizen"],
         types={"PERSON": 3, "ANIMAL_INFO": 3, "ADDRESS": 2, "PHONE": 2, "DATE_TIME": 3, "AGE": 1, "HEALTH": 1, "FINANCIAL": 1}),
    dict(key="chat_log", title="Teams or Slack chat log", sector="employment",
         structures=["chat log with timestamps and several people"],
         authors=["developer", "founder"], readers=["colleague"],
         types={"PERSON": 4, "USERNAME": 2, "PASSWORD": 2, "IP_ADDRESS": 2, "URL": 2, "DEVICE_ID": 1, "EMAIL": 1, "PHONE": 1, "HEALTH": 1, "DATE_TIME": 2}),
    dict(key="sms_thread", title="SMS thread between family members or friends", sector="family_child",
         structures=["SMS thread with times"],
         authors=["citizen_young", "citizen_upset"], readers=["family"],
         types={"PERSON": 3, "PHONE": 2, "ADDRESS": 1, "HEALTH": 2, "FAMILY_RELATION": 2, "DATE_TIME": 2, "FINANCIAL": 1, "BEHAVIORAL_PATTERN": 1, "SOCIAL_MEDIA": 1}),
    dict(key="complaint", title="complaint from a member of the public", sector="welfare",
         structures=["long emotional email", "handwritten-style letter scanned with OCR noise"],
         authors=["citizen_upset", "non_native"], readers=["agency"],
         types={"PERSON": 4, "PHONE": 2, "ADDRESS": 2, "NATIONAL_ID": 1, "HEALTH": 2, "FAMILY_RELATION": 2, "ECONOMIC_STATUS": 2, "CASE_NUMBER": 1, "DISABILITY": 1, "EMAIL": 1, "DATE_TIME": 2, "AGE": 1}),
    dict(key="cv", title="CV (curriculum vitae)", sector="employment",
         structures=["CV with sections, dates in columns", "CV in English with references block"],
         authors=["applicant"], readers=["employer"],
         types={"PERSON": 3, "EMAIL": 2, "PHONE": 2, "ADDRESS": 2, "DATE_OF_BIRTH": 1, "ACADEMIC_RECORD": 3, "EMPLOYMENT": 3, "ORGANIZATION": 3, "URL": 1, "SOCIAL_MEDIA": 1, "LOCATION": 2, "DATE_TIME": 2, "NATIONALITY": 1, "DRIVER_LICENSE": 1}),
    dict(key="cover_letter", title="job application letter (søknad)", sector="employment",
         structures=["application letter"],
         authors=["applicant", "non_native"], readers=["employer"],
         types={"PERSON": 2, "EMAIL": 1, "PHONE": 1, "ACADEMIC_RECORD": 2, "EMPLOYMENT": 2, "ORGANIZATION": 2, "DISABILITY": 1, "IMMIGRATION_STATUS": 1, "AGE": 1}),
    dict(key="school_message", title="message from school to parents", sector="school",
         structures=["short message in a school app", "letter about an incident or absence"],
         authors=["teacher"], readers=["parent"],
         types={"PERSON": 4, "AGE": 1, "HEALTH": 1, "BEHAVIORAL_PATTERN": 2, "FAMILY_RELATION": 2, "DISABILITY": 1, "PHONE": 1, "DATE_TIME": 2, "ACADEMIC_RECORD": 1, "RELIGIOUS_BELIEF": 1}),
    dict(key="student_record", title="university letter about exams or admission", sector="school",
         structures=["decision letter with student number", "email from a student adviser"],
         authors=["case_officer", "adviser"], readers=["student"],
         types={"PERSON": 3, "STUDENT_ID": 3, "ACADEMIC_RECORD": 3, "EMAIL": 2, "DATE_TIME": 2, "DISABILITY": 1, "HEALTH": 1, "NATIONALITY": 1}),
    dict(key="bank_letter", title="bank letter or anti-money-laundering inquiry", sector="finance",
         structures=["letter with account table", "email asking for documentation of funds"],
         authors=["bank_adviser"], readers=["customer"],
         types={"PERSON": 3, "BANK_ACCOUNT": 3, "IBAN": 2, "CREDIT_CARD": 1, "FINANCIAL": 3, "ECONOMIC_STATUS": 2, "NATIONAL_ID": 1, "ADDRESS": 1, "CRYPTO": 1, "TAX_ID": 1, "DATE_TIME": 2, "EMPLOYMENT": 1}),
    dict(key="debt_collection", title="debt collection notice (inkassovarsel)", sector="finance",
         structures=["notice with amount table and payment details"],
         authors=["collector"], readers=["customer"],
         types={"PERSON": 2, "ADDRESS": 2, "BANK_ACCOUNT": 2, "FINANCIAL": 3, "CASE_NUMBER": 2, "DATE_TIME": 3, "ORGANIZATION": 1, "ORG_NUMBER": 1, "NATIONAL_ID": 1}),
    dict(key="tax_letter", title="Skatteetaten letter or tax correspondence", sector="finance",
         structures=["letter with references and amounts", "short email reply from an accountant"],
         authors=["case_officer", "accountant"], readers=["citizen"],
         types={"PERSON": 3, "TAX_ID": 2, "NATIONAL_ID": 2, "ORG_NUMBER": 2, "FINANCIAL": 3, "ADDRESS": 1, "DATE_TIME": 2, "ECONOMIC_STATUS": 1, "EMPLOYMENT": 1}),
    dict(key="insurance_claim", title="insurance claim and the insurer's reply", sector="finance",
         structures=["claim form with free text", "email thread with the insurer"],
         authors=["citizen_upset", "claims_handler"], readers=["insurer"],
         types={"PERSON": 3, "INSURANCE_NUMBER": 3, "LICENSE_PLATE": 1, "ADDRESS": 2, "HEALTH": 2, "FINANCIAL": 2, "DATE_TIME": 3, "PHONE": 1, "BANK_ACCOUNT": 1, "VESSEL_REGISTRATION": 1}),
    dict(key="tenancy", title="tenancy dispute or rental contract excerpt", sector="housing",
         structures=["contract excerpt with parties block", "email exchange about deposit and damage"],
         authors=["landlord", "lawyer", "citizen_upset"], readers=["tenant"],
         types={"PERSON": 3, "ADDRESS": 3, "BANK_ACCOUNT": 1, "FINANCIAL": 2, "NATIONAL_ID": 1, "PHONE": 1, "EMAIL": 1, "DATE_TIME": 2, "FAMILY_RELATION": 1, "ECONOMIC_STATUS": 1}),
    dict(key="military_clearance", title="Forsvaret security clearance or service letter", sector="military",
         structures=["clearance assessment", "call-up letter (innkalling)"],
         authors=["case_officer", "officer_mil"], readers=["citizen"],
         types={"PERSON": 3, "MILITARY_ID": 3, "NATIONAL_ID": 2, "POLITICAL": 2, "FINANCIAL": 1, "CRIMINAL": 1, "FAMILY_RELATION": 1, "NATIONALITY": 1, "HEALTH": 1, "DATE_TIME": 2, "ADDRESS": 1}),
    dict(key="it_ticket", title="IT support ticket", sector="private_business",
         structures=["ticket with fields and a comment trail"],
         authors=["developer", "support_agent"], readers=["colleague"],
         types={"PERSON": 3, "USERNAME": 2, "EMAIL": 2, "IP_ADDRESS": 2, "DEVICE_ID": 2, "PASSWORD": 1, "URL": 1, "PHONE": 1, "DATE_TIME": 2}),
    dict(key="customer_support", title="customer service email thread", sector="private_business",
         structures=["email thread, 2–4 messages", "chat transcript with a support agent"],
         authors=["support_agent", "citizen_upset"], readers=["customer"],
         types={"PERSON": 3, "EMAIL": 2, "PHONE": 2, "ADDRESS": 2, "CREDIT_CARD": 1, "INSURANCE_NUMBER": 1, "DATE_TIME": 2, "FINANCIAL": 1, "USERNAME": 1, "HEALTH": 1}),
    dict(key="gdpr_request", title="data subject access request and reply (innsyn)", sector="any",
         structures=["request email and formal reply"],
         authors=["citizen_upset", "lawyer"], readers=["business"],
         types={"PERSON": 3, "EMAIL": 2, "NATIONAL_ID": 1, "ADDRESS": 1, "PHONE": 1, "CASE_NUMBER": 1, "DATE_TIME": 2, "HEALTH": 1, "ORGANIZATION": 1}),
    dict(key="whistleblowing", title="whistleblowing report (varsel)", sector="employment",
         structures=["report form", "anonymous-ish email to the safety representative"],
         authors=["employee", "non_native"], readers=["agency"],
         types={"PERSON": 4, "EMPLOYMENT": 2, "BEHAVIORAL_PATTERN": 2, "CRIMINAL": 1, "HEALTH": 1, "ORGANIZATION": 2, "TRADE_UNION": 1, "DATE_TIME": 2, "SEXUAL_ORIENTATION": 1, "ETHNICITY": 1}),
    dict(key="union_letter", title="letter or email from a trade union", sector="employment",
         structures=["letter to a member", "email to the employer about a member"],
         authors=["union_rep"], readers=["employee"],
         types={"PERSON": 3, "TRADE_UNION": 3, "EMPLOYMENT": 2, "ORGANIZATION": 2, "PHONE": 1, "EMAIL": 1, "DATE_TIME": 2, "HEALTH": 1}),
    dict(key="church_civic", title="parish office or burial letter", sector="church_civic",
         structures=["letter about a baptism, wedding or burial"],
         authors=["parish_clerk"], readers=["citizen"],
         types={"PERSON": 4, "RELIGIOUS_BELIEF": 2, "DATE_OF_BIRTH": 1, "DATE_TIME": 2, "ADDRESS": 1, "FAMILY_RELATION": 2, "MARITAL_STATUS": 1, "PHONE": 1}),
    dict(key="estate_letter", title="probate or estate settlement letter (skifte)", sector="family_child",
         structures=["letter from a lawyer or the court about an estate"],
         authors=["lawyer"], readers=["heirs"],
         types={"PERSON": 4, "NATIONAL_ID": 2, "FAMILY_RELATION": 3, "FINANCIAL": 2, "BANK_ACCOUNT": 1, "ADDRESS": 2, "DATE_TIME": 2, "VESSEL_REGISTRATION": 1, "LICENSE_PLATE": 1, "MARITAL_STATUS": 1}),
    dict(key="firearms_application", title="police firearms licence application or decision", sector="police_justice",
         structures=["application form plus a short decision"],
         authors=["officer", "citizen_hunter"], readers=["citizen"],
         types={"PERSON": 2, "FIREARMS_LICENSE": 3, "NATIONAL_ID": 1, "ADDRESS": 1, "PHONE": 1, "HEALTH": 1, "CRIMINAL": 1, "DATE_TIME": 2, "IDENTITY_CARD": 1}),
    dict(key="vehicle_or_boat", title="vehicle or boat registration or sale correspondence", sector="private_business",
         structures=["sale contract excerpt", "email between buyer and seller"],
         authors=["citizen_young", "dealer"], readers=["citizen"],
         types={"PERSON": 3, "LICENSE_PLATE": 2, "VESSEL_REGISTRATION": 2, "PHONE": 2, "BANK_ACCOUNT": 1, "ADDRESS": 1, "DRIVER_LICENSE": 1, "IDENTITY_CARD": 1, "DATE_TIME": 2, "FINANCIAL": 1}),
    dict(key="kindergarten", title="kindergarten observation or parent meeting note", sector="family_child",
         structures=["observation note", "short note after a parent meeting"],
         authors=["kindergarten_teacher"], readers=["colleague"],
         types={"PERSON": 4, "AGE": 2, "DISABILITY": 1, "HEALTH": 1, "BEHAVIORAL_PATTERN": 2, "FAMILY_RELATION": 2, "ETHNICITY": 1, "RELIGIOUS_BELIEF": 1, "DATE_TIME": 1, "AGE_INFO": 1}),
    dict(key="membership_list", title="club or association membership list", sector="church_civic",
         structures=["table of members with contact details and a short cover note"],
         authors=["board_member"], readers=["colleague"],
         types={"PERSON": 6, "PHONE": 3, "EMAIL": 3, "ADDRESS": 2, "DATE_OF_BIRTH": 2, "AGE": 1, "POLITICAL": 1, "BANK_ACCOUNT": 1}),
    dict(key="travel_booking", title="travel or event booking confirmation and follow-up", sector="private_business",
         structures=["booking confirmation", "email with passenger details"],
         authors=["support_agent"], readers=["customer"],
         types={"PERSON": 3, "PASSPORT": 2, "NATIONALITY": 1, "DATE_OF_BIRTH": 1, "EMAIL": 1, "PHONE": 1, "CREDIT_CARD": 1, "DATE_TIME": 2, "HEALTH": 1, "IDENTITY_CARD": 1}),
    dict(key="biometric_access", title="access-control or biometric enrolment record", sector="private_business",
         structures=["enrolment form", "incident log from the access system"],
         authors=["guard", "developer"], readers=["colleague"],
         types={"PERSON": 3, "BIOMETRIC_DATA": 3, "DEVICE_ID": 1, "IDENTITY_CARD": 1, "EMPLOYMENT": 1, "DATE_TIME": 3, "USERNAME": 1, "PHONE": 1}),
    dict(key="genetic_counselling", title="genetic counselling letter", sector="health",
         structures=["letter after a counselling session"],
         authors=["doctor"], readers=["citizen"],
         types={"PERSON": 3, "GENETIC_DATA": 3, "HEALTH": 2, "FAMILY_RELATION": 2, "NATIONAL_ID": 1, "DATE_TIME": 2, "MEDICAL_LICENSE": 1}),
    dict(key="political_party", title="local party branch email or nomination list", sector="church_civic",
         structures=["email to members", "nomination list with short bios"],
         authors=["board_member"], readers=["members"],
         types={"PERSON": 5, "POLITICAL": 3, "EMPLOYMENT": 2, "AGE": 1, "LOCATION": 2, "EMAIL": 1, "PHONE": 1, "SOCIAL_MEDIA": 1}),
    dict(key="crypto_fraud", title="fraud report about crypto or online trading", sector="police_justice",
         structures=["online police report form", "email to the bank's fraud team"],
         authors=["citizen_upset", "non_native"], readers=["agency"],
         types={"PERSON": 2, "CRYPTO": 3, "BANK_ACCOUNT": 1, "URL": 2, "SOCIAL_MEDIA": 1, "EMAIL": 1, "FINANCIAL": 2, "PHONE": 1, "USERNAME": 1, "DATE_TIME": 2}),
]

PERSONAS = {
    "case_officer": "senior case officer, 55: stock phrases, long formal sentences, perfect spelling, passive voice, never abbreviates. Error rate: almost none",
    "caseworker": "child-welfare caseworker, 38: telegraphic notes, dates first, initials for colleagues. Error rate: low",
    "middle_manager": "busy middle manager, 40: short emails, bullets without full stops, sends half-thoughts. Error rate: low, mostly missing capitals",
    "developer": "young developer, 26: Norwegian–English mix, lowercase, 'btw', bare links. Error rate: medium",
    "founder": "fast technical founder: no greetings, lowercase starts, mixes Norwegian and English mid-sentence, few commas, unfixed typos. Error rate: medium",
    "hr_adviser": "HR adviser, 47: careful and formal, references to arbeidsmiljøloven. Error rate: none",
    "nurse": "nurse on shift, 35: fragments, abbreviations, times, no greetings. Error rate: medium, særskriving",
    "gp": "GP, 52: Latin and abbreviations, ICPC-2 codes, doses, fragments. Error rate: low",
    "doctor": "hospital physician, 44: structured, clinical, terse. Error rate: low",
    "psychologist": "psychologist, 39: careful, observational, first person sparingly. Error rate: none",
    "teacher": "teacher, 31: friendly but hurried, school-app style. Error rate: low",
    "kindergarten_teacher": "kindergarten teacher, 28: warm, concrete, short sentences. Error rate: medium",
    "officer": "police officer, 33: chronological, flat, times to the minute, physical descriptions. Error rate: low",
    "guard": "security guard, 50: plain, some errors, short lines. Error rate: medium",
    "judge": "district court judge, 60: precise legal prose, long sentences, 'jf.', 'herunder'. Error rate: none",
    "lawyer": "lawyer, 45: precise, long sentences, 'for ordens skyld', legal references. Error rate: none",
    "inspector": "inspector, 48: neutral, observation-based, numbered findings, regulation references. Error rate: low",
    "vet": "veterinarian, 41: clinical shorthand about animals, dry. Error rate: low",
    "citizen_upset": "upset citizen, 62: long paragraphs, repeats the grievance, too much personal detail, CAPITALS for emphasis. Error rate: medium to high",
    "citizen_young": "casual private writer, 22: emojis in chat, dialect spellings, lowercase. Error rate: medium",
    "citizen_hunter": "rural hunter, 58: short, practical, a few dialect words. Error rate: medium",
    "non_native": "non-native Norwegian speaker, 30s: correct vocabulary, V2 word-order slips, gender and article slips, very polite. Error rate: medium, grammar-specific",
    "applicant": "job applicant, 29: self-presentation, tidy, slightly too eager. Error rate: low",
    "adviser": "student adviser, 34: friendly, clear, informal-formal. Error rate: low",
    "bank_adviser": "bank compliance adviser, 42: formal, cautious, refers to hvitvaskingsloven. Error rate: none",
    "collector": "debt-collection agency template plus a clerk's note. Error rate: none",
    "accountant": "accountant, 57: terse, numbers first, 'mvh'. Error rate: low",
    "claims_handler": "insurance claims handler, 36: polite stock phrases, refers to vilkår. Error rate: low",
    "landlord": "private landlord, 66: blunt, long sentences, a few typos. Error rate: medium",
    "officer_mil": "Forsvaret personnel officer, 45: formal, abbreviations of units. Error rate: none",
    "support_agent": "customer support agent, 25: template phrases plus a personal line. Error rate: low",
    "employee": "employee, 37: nervous, detailed, careful about names. Error rate: low",
    "union_rep": "union representative, 53: collegial, direct, references to the tariff agreement. Error rate: low",
    "parish_clerk": "parish clerk, 61: courteous, old-fashioned formal Norwegian. Error rate: none",
    "board_member": "volunteer board member, 50: uneven, lists, some inconsistent formatting. Error rate: medium",
    "dealer": "used-car or boat dealer, 44: salesy, short, abbreviations. Error rate: medium",
}
READERS = {
    "colleague": "a colleague who knows the case", "citizen": "a citizen who does not know the procedure",
    "agency": "a public agency that will act on it", "lawyer": "a lawyer who reads every word",
    "clinician": "another clinician", "employee": "the employee concerned", "business": "the business inspected or asked",
    "employer": "a hiring manager", "parent": "the child's parents", "student": "the student",
    "customer": "the customer", "insurer": "the insurer", "tenant": "the tenant or landlord",
    "family": "family or friends", "heirs": "the heirs", "members": "the members",
}

LANG_SHARE = [("nb", 0.68), ("nn", 0.17), ("en", 0.15)]
LENGTHS = [("tiny", (50, 140)), ("short", (120, 300)), ("medium", (300, 650)), ("long", (650, 1300))]
NOISE = ["none", "low", "persona rate", "persona rate", "high (typos, særskriving, a sentence that changes direction)"]
COMMON_WORD_NAMES = {"Liv", "Per", "Sol", "Bjørn", "Ask", "Eik", "Stein", "Siv", "Frode", "Tone", "Ugle"}
ROLE_TITLES = {
    "case_officer": {"nb": "saksbehandler", "nn": "sakshandsamar", "en": "case officer"},
    "caseworker": {"nb": "barnevernskonsulent", "nn": "barnevernskonsulent", "en": "child welfare officer"},
    "middle_manager": {"nb": "avdelingsleder", "nn": "avdelingsleiar", "en": "department manager"},
    "developer": {"nb": "utvikler", "nn": "utviklar", "en": "developer"},
    "founder": {"nb": "daglig leder", "nn": "dagleg leiar", "en": "CEO"},
    "hr_adviser": {"nb": "HR-rådgiver", "nn": "HR-rådgjevar", "en": "HR adviser"},
    "nurse": {"nb": "sykepleier", "nn": "sjukepleiar", "en": "nurse"},
    "gp": {"nb": "fastlege", "nn": "fastlege", "en": "GP"},
    "doctor": {"nb": "overlege", "nn": "overlege", "en": "consultant physician"},
    "psychologist": {"nb": "psykologspesialist", "nn": "psykologspesialist", "en": "clinical psychologist"},
    "teacher": {"nb": "kontaktlærer", "nn": "kontaktlærar", "en": "form teacher"},
    "kindergarten_teacher": {"nb": "pedagogisk leder", "nn": "pedagogisk leiar", "en": "head of unit"},
    "officer": {"nb": "politibetjent", "nn": "politibetjent", "en": "police officer"},
    "guard": {"nb": "vekter", "nn": "vektar", "en": "security officer"},
    "judge": {"nb": "tingrettsdommer", "nn": "tingrettsdommar", "en": "district court judge"},
    "lawyer": {"nb": "advokat", "nn": "advokat", "en": "lawyer"},
    "inspector": {"nb": "seniorinspektør", "nn": "seniorinspektør", "en": "senior inspector"},
    "vet": {"nb": "veterinær", "nn": "veterinær", "en": "veterinarian"},
    "adviser": {"nb": "studieveileder", "nn": "studierettleiar", "en": "student adviser"},
    "bank_adviser": {"nb": "rådgiver i antihvitvasking", "nn": "rådgjevar i antikvitvasking", "en": "AML adviser"},
    "collector": {"nb": "inkassosaksbehandler", "nn": "inkassosakshandsamar", "en": "collections officer"},
    "accountant": {"nb": "autorisert regnskapsfører", "nn": "autorisert rekneskapsførar", "en": "chartered accountant"},
    "claims_handler": {"nb": "skadebehandler", "nn": "skadehandsamar", "en": "claims handler"},
    "landlord": {}, "board_member": {"nb": "styreleder", "nn": "styreleiar", "en": "chair of the board"},
    "officer_mil": {"nb": "personelloffiser", "nn": "personelloffiser", "en": "personnel officer"},
    "support_agent": {"nb": "kundebehandler", "nn": "kundehandsamar", "en": "customer service adviser"},
    "union_rep": {"nb": "forbundssekretær", "nn": "forbundssekretær", "en": "union officer"},
    "parish_clerk": {"nb": "kirkeverge", "nn": "kyrkjeverje", "en": "parish administrator"},
    "dealer": {"nb": "selger", "nn": "seljar", "en": "salesman"},
}
KEY_DOMAINS = {"citizen_email": "nav.no", "nav_vedtak": "nav.no", "udi_letter": "udi.no", "police_report": "politiet.no", "interview_transcript": "politiet.no",
               "court_judgment": "domstol.no", "firearms_application": "politiet.no", "crypto_fraud": "politiet.no", "tax_letter": "skatteetaten.no",
               "insurance_claim": "fjordforsikring.no", "bank_letter": "vestlandsbanken.no", "debt_collection": "nordinkasso.no", "military_clearance": "mil.no",
               "student_record": "uib.no", "school_message": "skolen.no", "kindergarten": "barnehagen.no", "gp_note": "legesenter.no",
               "discharge_summary": "helse-bergen.no", "psych_note": "psykologpraksis.no", "genetic_counselling": "ous-hf.no", "inspection_report": "arbeidstilsynet.no",
               "vet_record": "dyreklinikk.no", "church_civic": "kirken.no", "union_letter": "forbund.no", "customer_support": "kundeservice.no",
               "travel_booking": "reisebyraa.no", "it_ticket": "firma.no", "gdpr_request": "advokatfirma.no", "estate_letter": "advokatfirma.no", "tenancy": "advokatfirma.no"}
AGENCY_DOMAINS = {"welfare": ["nav.no"], "immigration": ["udi.no"], "police_justice": ["politiet.no", "domstol.no"], "health": ["helse-bergen.no", "ahus.no", "legesenter.no"],
                  "school": ["skole.no", "uio.no", "ntnu.no"], "finance": ["skatteetaten.no", "banken.no"], "military": ["mil.no"], "employment": ["firma.no"],
                  "private_business": ["firma.no"], "housing": ["advokatfirma.no"], "church_civic": ["kirken.no"], "any": ["firma.no"]}
REF_TYPES = {"citizen_email", "nav_vedtak", "udi_letter", "barnevern_report", "police_report", "court_judgment", "gp_note", "discharge_summary",
             "dismissal_letter", "inspection_report", "vet_record", "student_record", "bank_letter", "debt_collection", "tax_letter",
             "insurance_claim", "military_clearance", "it_ticket", "gdpr_request", "estate_letter", "firearms_application", "genetic_counselling"}
HARD_CASES = [
    "a name in a quoted reply header (Fra: … Sendt: … Til: …)", "a phone number written with spaces",
    "a birth date written in words", "a value inside a table cell", "a name that is also a common word or place (Liv, Per, Sol, Berg, Strand)",
    "a value in a signature block", "a value in a page footer or letterhead", "the same person named three ways (full name, first name, title and surname)",
    "a personal-data mention in an English sentence quoted inside Norwegian text", "two people with the same surname",
    "a possessive name (Karis søknad)", "a date in two different formats in one document", "an e-mail address that contains the person's name",
    "a value split across a line break", "lookalike numbers that are not personal data (invoice number, product code, regulation number)",
]
TIER_A = ["BANK_ACCOUNT", "CASE_NUMBER", "CREDIT_CARD", "CRYPTO", "DATE_OF_BIRTH", "DEVICE_ID", "DRIVER_LICENSE", "EMAIL", "FAX_NUMBER",
          "FIREARMS_LICENSE", "IBAN", "IDENTITY_CARD", "INSURANCE_NUMBER", "IP_ADDRESS", "LICENSE_PLATE", "MEDICAL_LICENSE", "MILITARY_ID",
          "NATIONAL_ID", "ORG_NUMBER", "PASSPORT", "PASSWORD", "PHONE", "POSTAL_CODE", "SOCIAL_MEDIA", "STUDENT_ID", "TAX_ID", "URL",
          "USERNAME", "VESSEL_REGISTRATION", "VISA_NUMBER"]
UNIVERSAL = ["GENDER", "NATIONALITY", "AGE", "FAX_NUMBER", "MARITAL_STATUS", "IDENTITY_CARD", "ORG_NUMBER"]
CLAUSE_TYPES = ["ACADEMIC_RECORD", "EMPLOYMENT", "FAMILY_RELATION", "MARITAL_STATUS", "AGE_INFO", "BEHAVIORAL_PATTERN", "BIOMETRIC_DATA", "CRIMINAL",
                "DISABILITY", "ECONOMIC_STATUS", "ETHNICITY", "FINANCIAL", "GENETIC_DATA", "HEALTH", "IMMIGRATION_STATUS", "MEDICATION",
                "POLITICAL", "RELIGIOUS_BELIEF", "SEXUAL_ORIENTATION", "TRADE_UNION"]

# ---------------------------------------------------------------------------------------------------
# Names and places
# ---------------------------------------------------------------------------------------------------

HAND_NAMES = {  # first names (female, male), surnames: groups Faker has no Latin locale for
    "somali": (["Hodan", "Faadumo", "Sahra", "Ifrah", "Nasra"], ["Abdirizak", "Mahad", "Liban", "Yusuf", "Bashir"], ["Warsame", "Hersi", "Farah", "Jimale", "Osman"]),
    "eritrean": (["Senait", "Helen", "Mebrat", "Selam", "Rahwa"], ["Tesfay", "Yonas", "Mehari", "Filmon", "Biniam"], ["Gebremedhin", "Tekle", "Haile", "Berhane", "Kidane"]),
    "arabic": (["Rania", "Huda", "Lina", "Amal", "Noor"], ["Khaled", "Omar", "Bilal", "Tarek", "Samir"], ["Haddad", "Al-Sayed", "Nasser", "Khoury", "Darwish"]),
    "ukrainian": (["Olena", "Iryna", "Oksana", "Kateryna", "Yuliia"], ["Andrii", "Taras", "Mykola", "Dmytro", "Bohdan"], ["Shevchenko", "Kovalenko", "Bondarenko", "Tkachenko", "Melnyk"]),
    "afghan": (["Zahra", "Parwana", "Mursal", "Freshta", "Shabnam"], ["Ahmad", "Farid", "Mustafa", "Nasir", "Jawad"], ["Rahimi", "Hosseini", "Karimi", "Sultani", "Noori"]),
    "sami": (["Máret", "Elle", "Sárá", "Ánne", "Risten"], ["Nils Ánte", "Mihkkal", "Áslat", "Jovsset", "Piera"], ["Gaup", "Somby", "Eira", "Sara", "Utsi"]),
}
FAKER_LOCALES = [("no_NO", 0.70), ("sv_SE", 0.05), ("pl_PL", 0.05), ("lt_LT", 0.02), ("de_DE", 0.02), ("en_GB", 0.03), ("ro_RO", 0.02), ("vi_VN", 0.02), ("es_ES", 0.01), ("tr_TR", 0.01), ("hand", 0.07)]
NATIONALITY_OF = {"no_NO": ("norsk", "Norwegian"), "sv_SE": ("svensk", "Swedish"), "pl_PL": ("polsk", "Polish"), "lt_LT": ("litauisk", "Lithuanian"),
                  "de_DE": ("tysk", "German"), "en_GB": ("britisk", "British"), "ro_RO": ("rumensk", "Romanian"), "vi_VN": ("vietnamesisk", "Vietnamese"),
                  "es_ES": ("spansk", "Spanish"), "tr_TR": ("tyrkisk", "Turkish"), "somali": ("somalisk", "Somali"), "eritrean": ("eritreisk", "Eritrean"),
                  "arabic": ("syrisk", "Syrian"), "ukrainian": ("ukrainsk", "Ukrainian"), "afghan": ("afghansk", "Afghan"), "sami": ("norsk", "Norwegian")}
STREETS = ["Skolegata", "Kirkevegen", "Bjørkelia", "Furuveien", "Havnegata", "Strandvegen", "Myrvegen", "Granåsen", "Sagbruksvegen", "Elvebakken",
           "Fjellstuvegen", "Tollbugata", "Prestegårdsvegen", "Lerkeveien", "Nordre gate", "Søndre Ringvei", "Bekkeliveien", "Kvernhusvegen",
           "Industrigata", "Stasjonsbakken", "Jernbanegata", "Mølledammen", "Rosenlundvegen", "Ospeveien", "Holtegata", "Smiebakken", "Kongens gate",
           "Dronningens gate", "Fossveien", "Torggata", "Breidablikk", "Utsiktsveien", "Solbakken", "Lillevegen", "Hagebyveien", "Vestre Strandgate",
           "Fiskerveien", "Nedre Bakklandet", "Øvre Slottsgate", "Grønnegata", "Sjøbodveien", "Kaigata", "Postvegen", "Hjalmar Brantings vei",
           "Ole Bulls gate", "Ivar Aasens veg", "Sinsenveien", "Tårnveien", "Engveien", "Nyveien"]
PLACES = [("0182", "Oslo"), ("0468", "Oslo"), ("0571", "Oslo"), ("0679", "Oslo"), ("0985", "Oslo"), ("1337", "Sandvika"), ("1407", "Vinterbro"),
          ("1606", "Fredrikstad"), ("1712", "Grålum"), ("2004", "Lillestrøm"), ("2318", "Hamar"), ("2609", "Lillehammer"), ("2827", "Hunndalen"),
          ("3015", "Drammen"), ("3212", "Sandefjord"), ("3616", "Kongsberg"), ("3732", "Skien"), ("4021", "Stavanger"), ("4313", "Sandnes"),
          ("4614", "Kristiansand"), ("4790", "Lillesand"), ("4877", "Grimstad"), ("5055", "Bergen"), ("5141", "Fyllingsdalen"), ("5411", "Stord"),
          ("5705", "Voss"), ("6003", "Ålesund"), ("6150", "Ørsta"), ("6413", "Molde"), ("6856", "Sogndal"), ("6900", "Florø"), ("7012", "Trondheim"),
          ("7045", "Trondheim"), ("7500", "Stjørdal"), ("7725", "Steinkjer"), ("8006", "Bodø"), ("8301", "Svolvær"), ("8514", "Narvik"),
          ("9008", "Tromsø"), ("9510", "Alta"), ("9600", "Hammerfest"), ("9730", "Karasjok"), ("9900", "Kirkenes"), ("5915", "Hjelmås"),
          ("6770", "Nordfjordeid"), ("3550", "Gol"), ("2670", "Otta"), ("8800", "Sandnessjøen"), ("1530", "Moss"), ("3263", "Larvik")]
ORG_WORDS = ["Bygg", "Rør", "Elektro", "Regnskap", "Transport", "Eiendom", "Fisk", "Bakeri", "Data", "Maskin", "Tannklinikk", "Frisør",
             "Gårdsbruk", "Hundesenter", "Kafé", "Snekkeri", "Logistikk", "Consulting", "Landhandel", "Verksted"]
MAIL_DOMAINS = ["gmail.com", "hotmail.com", "online.no", "outlook.com", "icloud.com", "live.no", "yahoo.no", "proton.me", "frisurf.no", "altibox.no"]
ANIMALS_NB = ["to shetlandsponnier", "en eldre golden retriever", "sju sauer av rasen spælsau", "en hannkatt", "tre høner og en hane",
              "en dachshund-valp på ti uker", "kalvene i fjøset", "et kjøtt-fe besetning på 40 dyr", "en papegøye", "to kaniner"]
ANIMALS_NN = ["to shetlandsponniar", "ein eldre golden retriever", "sju sauer av rasen spælsau", "ein hannkatt", "tre høner og ein hane",
              "kalvane i fjøset", "ei ku som haltar", "to kaninar"]
ANIMALS_EN = ["two Shetland ponies", "an elderly golden retriever", "seven sheep", "a tomcat", "three hens and a rooster", "a dachshund puppy"]


def fold(v):
    import unicodedata
    v = v.replace("æ", "ae").replace("Æ", "Ae").replace("ø", "o").replace("Ø", "O").replace("å", "a").replace("Å", "A").replace("ł", "l")
    return "".join(c for c in unicodedata.normalize("NFKD", v) if not unicodedata.combining(c))


def pick_weighted(rng, pairs):
    x, acc = rng.random(), 0.0
    for v, w in pairs:
        acc += w
        if x <= acc:
            return v
    return pairs[-1][0]


class Names:
    def __init__(self, rng, training_text):
        self.rng = rng
        self.fakers = {}
        self.used = set()
        self.doc_last = set()
        self.doc_first = set()
        self.training = training_text

    def new_doc(self):
        self.doc_last, self.doc_first = set(), set()

    def person(self, sex, locale=None):
        rng = self.rng
        for _ in range(60):
            loc = locale or pick_weighted(rng, FAKER_LOCALES)
            if loc == "hand" or loc in HAND_NAMES:
                grp = loc if loc in HAND_NAMES else rng.choice(list(HAND_NAMES))
                fem, mal, sur = HAND_NAMES[grp]
                first = rng.choice(fem if sex == "F" else mal)
                last = rng.choice(sur)
                origin = grp
            else:
                f = self.fakers.setdefault(loc, Faker(loc))
                f.seed_instance(rng.randrange(1 << 30))
                first = f.first_name_female() if sex == "F" else f.first_name_male()
                last = f.last_name()
                origin = loc
            if loc == "no_NO" and rng.random() < 0.25:
                f = self.fakers.setdefault("no_NO", Faker("no_NO"))
                second = f.first_name_female() if sex == "F" else f.first_name_male()
                if "-" not in first and second != first:
                    first = f"{first} {second}" if rng.random() < 0.6 else f"{first}-{second}"
            full = f"{first} {last}"
            if not re.fullmatch(r"[\wÀ-ž' .-]+", full) or full in self.used or last[:4] in self.doc_last or first.split()[0] in self.doc_first:
                continue
            if full in self.training:
                continue
            self.used.add(full)
            self.doc_last.add(last[:4])
            self.doc_first.add(first.split()[0])
            return {"first": first, "last": last, "full": full, "origin": origin, "sex": sex}
        raise RuntimeError("no fresh name")


# ---------------------------------------------------------------------------------------------------
# Values
# ---------------------------------------------------------------------------------------------------

MONTHS_NB = ["januar", "februar", "mars", "april", "mai", "juni", "juli", "august", "september", "oktober", "november", "desember"]
MONTHS_EN = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"]


def fmt_date(rng, d, lang, kind="any"):
    m = (MONTHS_EN if lang == "en" else MONTHS_NB)[d.month - 1]
    forms = [f"{d.day:02d}.{d.month:02d}.{d.year}", f"{d.day}.{d.month}.{d.year}", f"{d.day}. {m} {d.year}", f"{d.day:02d}.{d.month:02d}.{d.year % 100:02d}",
             f"{d.day}/{d.month}-{d.year % 100:02d}", f"{d.year}-{d.month:02d}-{d.day:02d}"]
    if lang == "en":
        forms = [f"{d.day} {m} {d.year}", f"{m} {d.day}, {d.year}", f"{d.day:02d}/{d.month:02d}/{d.year}", f"{d.year}-{d.month:02d}-{d.day:02d}"]
    if kind == "short":
        forms = [f"{d.day}.{d.month}", f"{d.day}. {m}", f"{d.day:02d}.{d.month:02d}"] if lang != "en" else [f"{d.day} {m}", f"{d.day}/{d.month}"]
    return rng.choice(forms)


def fmt_bank(rng, digits):
    return rng.choice([f"{digits[:4]}.{digits[4:6]}.{digits[6:]}", digits, f"{digits[:4]} {digits[4:6]} {digits[6:]}"])


def make_value(rng, t, ctx):
    """One value string of type t, consistent with the document context."""
    lang, subj, ddate = ctx["lang"], ctx["subject"], ctx["date"]
    if t == "NATIONAL_ID":
        v = subj["fnr"]
        return rng.choice([v, v, f"{v[:6]} {v[6:]}"])
    if t == "DATE_OF_BIRTH":
        return fmt_date(rng, subj["dob"], lang)
    if t == "PHONE":
        ctx["owner"] = rng.choice(ctx["cast"])
        return ids.phone_number(rng, mobile=rng.random() < 0.8)
    if t == "FAX_NUMBER":
        return ids.phone_number(rng, mobile=False)
    if t == "EMAIL":
        p = ctx["owner"] = rng.choice(ctx["cast"])
        if rng.random() < 0.35 and ctx.get("org"):
            dom = re.sub(r"[^a-z]", "", ctx["org"].lower().replace("æ", "ae").replace("ø", "o").replace("å", "a"))[:14] + ".no"
            return fold(f"{p['first'].split()[0].lower()}.{p['last'].lower()}@{dom}")
        e = ids.email_address(rng, p["first"].split()[0], p["last"])
        return fold(e.split("@")[0]) + "@" + rng.choice(MAIL_DOMAINS)
    if t == "BANK_ACCOUNT":
        return fmt_bank(rng, ids.bank_account(rng).value.replace(".", "").replace(" ", ""))
    if t == "IBAN":
        return ids.format_iban(rng, ids.iban_no(ids.bank_account(rng).value.replace(".", "").replace(" ", "")))
    if t == "ORG_NUMBER":
        v = ids.org_number(rng).value.replace(" ", "")
        return rng.choice([v, f"{v[:3]} {v[3:6]} {v[6:]}"])
    if t == "TAX_ID":
        return ids.tax_id(rng).value
    if t == "CREDIT_CARD":
        v = ids.credit_card(rng).value.replace(" ", "")
        return rng.choice([v, " ".join(v[i:i + 4] for i in range(0, 16, 4))])
    if t == "CASE_NUMBER":
        return ids.case_number(rng, year_hint=ddate.year if rng.random() < 0.7 else max(2018, ddate.year - 1), max_year=ddate.year)
    if t == "PASSPORT":
        return ids.passport_number(rng)
    if t == "DRIVER_LICENSE":
        return ids.driver_license_number(rng)
    if t == "IDENTITY_CARD":
        return ids.identity_card_number(rng)
    if t == "VISA_NUMBER":
        return ids.visa_number(rng)
    if t == "MILITARY_ID":
        return ids.military_id(rng)
    if t == "MEDICAL_LICENSE":
        return ids.medical_license_number(rng)
    if t == "INSURANCE_NUMBER":
        return ids.insurance_number(rng, max_year=ddate.year)
    if t == "STUDENT_ID":
        return ids.student_id(rng)
    if t == "LICENSE_PLATE":
        return ids.vehicle_reg(rng)
    if t == "VESSEL_REGISTRATION":
        return ids.vessel_registration_mark(rng)
    if t == "FIREARMS_LICENSE":
        return ids.firearms_license_number(rng, max_year=ddate.year)
    if t == "IP_ADDRESS":
        return ids.ip_address(rng)
    if t == "DEVICE_ID":
        return ids.device_id(rng)
    if t == "USERNAME":
        p = ctx["owner"] = rng.choice(ctx["cast"])
        return fold(ids.username(rng, p["first"].split()[0], p["last"]))
    if t == "PASSWORD":
        return ids.password_value(rng)
    if t == "SOCIAL_MEDIA":
        p = ctx["owner"] = rng.choice(ctx["cast"])
        return fold(ids.social_media_handle(rng, p["first"].split()[0], p["last"]))
    if t == "URL":
        p = ctx["owner"] = rng.choice(ctx["cast"])
        return fold(ids.personal_url(rng, p["first"].split()[0], p["last"])) if rng.random() < 0.6 else ids.url(rng)
    if t == "CRYPTO":
        return ids.crypto_address(rng)
    if t == "AGE":
        ctx["owner"] = subj if rng.random() < 0.7 else rng.choice(ctx["cast"])
        a = ctx["owner"].get("age", rng.randint(20, 70))
        return rng.choice([f"{a} år", f"{a} år gammel", f"{a}-årig"]) if lang != "en" else rng.choice([f"{a} years old", f"aged {a}", f"{a}-year-old"])
    if t == "GENDER":
        if lang == "en":
            return "female" if subj["sex"] == "F" else "male"
        return rng.choice(["kvinne", "Kvinne", "K"] if subj["sex"] == "F" else ["mann", "Mann", "M"])
    if t == "NATIONALITY":
        nb, en = NATIONALITY_OF.get(subj["origin"], ("norsk", "Norwegian"))
        return en if lang == "en" else nb
    if t == "ANIMAL_INFO":
        return rng.choice(ANIMALS_EN if lang == "en" else ANIMALS_NN if lang == "nn" else ANIMALS_NB)
    raise KeyError(t)


def doc_date(rng):
    return date(2024, 1, 2) + timedelta(days=rng.randrange(0, 1000))


YOUNG_OK = {"case_note": ["child", "teen", "young", "adult"], "gp_note": ["child", "teen", "young", "adult", "elderly"],
            "psych_note": ["teen", "young", "adult", "elderly"], "sms_thread": ["teen", "young", "adult", "elderly"],
            "discharge_summary": ["child", "teen", "young", "adult", "elderly"], "police_report": ["teen", "young", "adult", "elderly"],
            "interview_transcript": ["teen", "young", "adult", "elderly"], "genetic_counselling": ["child", "young", "adult"],
            "travel_booking": ["teen", "young", "adult", "elderly"], "membership_list": ["teen", "young", "adult", "elderly"]}


AUTHOR_IS_SUBJECT = {"citizen_upset", "citizen_young", "citizen_hunter", "non_native", "applicant", "employee"}


def persona_text(author, subj):
    t = PERSONAS[author]
    if author in AUTHOR_IS_SUBJECT:
        t = re.sub(r", \d+s?:", ":", t, count=1).replace(", 30s:", ":")
        t += f". The author is the subject, {subj['age']} years old; age the voice to fit"
    return t


def subject_for(rng, names, ddate, age_group=None, age_range=None):
    sex = rng.choice("FM")
    group = age_group or rng.choices(["child", "teen", "young", "adult", "elderly"], [8, 8, 20, 48, 16])[0]
    lo, hi = age_range or {"child": (3, 12), "teen": (13, 17), "young": (18, 29), "adult": (30, 66), "elderly": (67, 93)}[group]
    age = rng.randint(lo, hi)
    dob = ddate - timedelta(days=age * 365 + rng.randrange(1, 360))
    p = names.person(sex)
    fnr = ids.fodselsnummer(rng, dob, sex, dnummer=p["origin"] not in ("no_NO", "sami") and rng.random() < 0.5).value
    p.update(sex=sex, age=age, age_group=group, dob=dob, fnr=fnr)
    return p


FEMALE_KIN = re.compile(r"\b(?:mor|moren|mora|mother|søster\w*|syster\w*|halvsyster\w*|halvsøster\w*|sister|datter\w*|dotter\w*|daughter|steddatter\w*|stepdaughter|kone\w*|kona|ekskon\w*|hustru\w*|wife|tante\w*|aunt|farmor\w*|mormor\w*|bestemor\w*|grandmother|svigermor\w*|fostermor\w*|niese\w*|niece|kjæreste\w*(?= hennar| hennes)|fiancée|samboer\w*(?= hennar| hennes)|enke)\b", re.I)
MALE_KIN = re.compile(r"\b(?:far|faren|father|bror\w*|halvbror\w*|lillebror\w*|tvillingbror\w*|brother|sønn\w*|son\w*|stesønn\w*|adoptivsønn\w*|mann\w*|ektemann\w*|eksmann\w*|husband|onkel\w*|uncle|farfar\w*|morfar\w*|bestefar\w*|grandfather|svigerfar\w*|svigersønn\w*|stefar\w*|fosterfar\w*|nevø\w*|nephew|morbror\w*|farbror\w*|ex-fiancé|enkemann)\b", re.I)


def kin_sex(text):
    pre = text.split("{NAME}")[0]
    f, m = FEMALE_KIN.search(pre), MALE_KIN.search(pre)
    if f and not m:
        return "F"
    if m and not f:
        return "M"
    if f and m:
        return "F" if f.start() > m.start() else "M"
    return None


FAMILY_WORDS = re.compile(r"\b(?:barn\w*|born\w*|sønn\w*|son\w*|datter\w*|dotter\w*|daughter|children|gift\w*|married|ektemann\w*|kona|kone\w*|wife|husband|fellesbarn|barnebarn\w*|grandchild\w*|skilt|divorced|enke\w*|widow\w*)\b", re.I)
SCHOOL_WORDS = re.compile(r"\b(?:skole\w*|skule\w*|klasse\w*|kontaktlær\w*|school|pupil|elev\w*|eksamen|exam\w*)\b", re.I)


def clause_fits(e, t, subj, ddate):
    txt = e["text"]
    years = [int(y) for y in re.findall(r"\b(19\d\d|20\d\d)\b", txt)]
    if any(y > ddate.year for y in years) or any(y < subj["dob"].year + 3 for y in years):
        return False
    if subj["age"] < 25 and t in ("FAMILY_RELATION", "MARITAL_STATUS", "FINANCIAL", "ECONOMIC_STATUS") and FAMILY_WORDS.search(txt.split("{NAME}")[0]):
        return False
    if t == "EMPLOYMENT" and subj.get("_work_doc") and "{ORG}" not in txt:
        return False
    if t == "EMPLOYMENT" and re.search(r"arbeidsledig|unemployed|uføre|ufør|pensjonert|retired", txt, re.I) and subj.get("_work_doc"):
        return False
    if t == "FAMILY_RELATION" and re.search(r"\b(?:deres|dykkar|their)\b", txt, re.I):
        return False
    if subj["age"] < 6 and SCHOOL_WORDS.search(txt):
        return False
    m = re.search(r"siden (\d{4})|sidan (\d{4})|since (\d{4})", txt)
    if m and int(next(g for g in m.groups() if g)) < subj["dob"].year + 18 and t in ("MARITAL_STATUS", "FAMILY_RELATION", "EMPLOYMENT"):
        return False
    return True


UNION_ROLE = [(r"Tekna", r"ingeniør|engineer|utvikler|developer|IT|forsker|sivil"), (r"El og IT", r"elektriker|electrician|IT|montør|lærling i elektro"),
              (r"Lokomotiv", r"lokfører|tog|train"), (r"Politiets", r"polit|police"), (r"Delta", r"kommune|helsefag|omsorg|care|assistent|renhold"),
              (r"Journalist", r"journalist|redaktør|reporter|fotograf"), (r"bryggeri", r"bryggeri|brewery|lager|produksjon"), (r"Negotia", r"kontor|selger|kasse|butikk|sales|cashier|admin"),
              (r"Musiker", r"musiker|musician|orkester"), (r"Skolenes|Unio", r"lærer|lærar|teacher|sjukepleiar|sykepleier|nurse"),
              (r"Yngre leger", r"lege|doctor|physician"), (r"Seafarers|shipyard", r"sjø|seafarer|matros|maskinist|skip|ship|verft|shipyard|båt")]


def union_fits(text, emp):
    for u, roles in UNION_ROLE:
        if re.search(u, text, re.I):
            return bool(emp) and bool(re.search(roles, emp, re.I))
    return True


ROLE_ORG = [(r"sykepleier|sjukepleiar|nurse|helsefagarbeid|omsorg|care|lege|doctor|jordmor|pleie", ["Omsorgssenter", "Helsehus", "Sykehjem", "Legesenter"]),
            (r"lærer|lærar|teacher|lektor|assistent i barnehage|barnehage", ["Montessoriskole", "Friskole", "Barnehage"]),
            (r"lager|warehouse|sjåfør|driver|transport|truck", ["Logistikk", "Transport", "Lager"]),
            (r"regnskap|rekneskap|account|økonomi|controller", ["Regnskap", "Revisjon"]),
            (r"snekker|tømrer|elektriker|rørlegger|byggearbeid|carpenter|electrician|lærling", ["Bygg", "Elektro", "Rør", "Snekkeri"]),
            (r"kokk|servitør|kafé|cafe|waiter|chef|bakeri|baker", ["Kafé", "Bakeri", "Restaurant"]),
            (r"utvikler|utviklar|developer|IT|programmer|data", ["Data", "IT-Drift", "Systemer"]),
            (r"selger|seljar|butikk|kasse|cashier|sales|shop", ["Landhandel", "Interiør", "Sport"]),
            (r"fisk|fisker|sjømat|fishing|båt|mannskap|seafarer|matros", ["Sjømat", "Fiskeri", "Rederi"])]


def org_for_role(rng, text):
    for pat, words in ROLE_ORG:
        if re.search(pat, text, re.I):
            return f"{rng.choice(PLACES)[1]} {rng.choice(words)} AS"
    return f"{rng.choice(PLACES)[1]} {rng.choice(['Drift', 'Service', 'Gruppen', 'Industri'])} AS"


def fill_clause(text, ctx, rng, names=None, t=None):
    if "{ORG}" in text and ctx.get("work_doc"):
        ctx.setdefault("employers", [])
        if not ctx.get("org_emitted"):
            ctx["org"] = org_for_role(rng, text)
        ctx["employers"].append(ctx["org"])
        return text.replace("{ORG}", ctx["org"])
    if "{NAME}" in text:
        sex = kin_sex(text)
        rel = None
        for r in ctx["relatives"]:
            if sex is None or r["sex"] == sex:
                rel = r
                break
        if rel is None and names is not None:
            subj = ctx["subject"]
            rel = names.person(sex or rng.choice("FM"), locale=subj["origin"] if subj["origin"] in HAND_NAMES or subj["origin"] in dict(FAKER_LOCALES) else None)
            rel["sex"] = sex or rel.get("sex", "F")
            if rng.random() < 0.5:
                rel["last"], rel["full"] = subj["last"], f"{rel['first']} {subj['last']}"
            ctx["cast"].append(rel)
            ctx["new_relatives"].append(rel)
        elif rel is None:
            rel = ctx["cast"][-1]
        if rel in ctx["relatives"]:
            ctx["relatives"].remove(rel)
        text = text.replace("{NAME}", rel["full"])
        rel["relation_text"] = text
    if "{ORG}" in text:
        org = org_for_role(rng, text)
        ctx["org_used_for_employment"] = True
        ctx.setdefault("employers", []).append(org)
        text = text.replace("{ORG}", org)
    return text


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--bank", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--n", type=int, default=100)
    ap.add_argument("--seed", type=int, default=2611)
    ap.add_argument("--replan", default="", help="comma-separated doc ids to replan in --existing, keeping type, structure, author and language")
    ap.add_argument("--existing", default="")
    ap.add_argument("--extend", default="", help="json list of {key, lang, band, force:[types]}: new documents appended to --existing")
    ap.add_argument("--training", default="/home/coder/llm_finetune/data/processed_d2_5/train.jsonl")
    args = ap.parse_args()
    rng = random.Random(args.seed)

    training_text = "\n".join(json.loads(l).get("text_input", "") for l in open(args.training, encoding="utf-8"))
    names = Names(rng, training_text)
    bank = json.load(open(args.bank, encoding="utf-8"))
    for t in bank:
        rng.shuffle(bank[t])

    replan = [x for x in args.replan.split(",") if x]
    existing = [json.loads(l) for l in open(args.existing, encoding="utf-8")] if args.existing else []
    forced = {}
    if replan:
        title_key = {d["title"]: d["key"] for d in DOC_TYPES}
        persona_key = {v: k for k, v in PERSONAS.items()}
        kept = [x for x in existing if x["doc_id"] not in replan]
        kept_text = "\n".join(v["text"] for x in kept for v in x["values"])
        for x in kept:
            for v in x["values"]:
                if v["type"] == "PERSON":
                    names.used.add(v["text"])
        for t in bank:
            for e in bank[t]:
                stem = e["text"].split("{")[0].strip()
                if stem and stem in kept_text:
                    e["_used"] = True
        for x in existing:
            if x["doc_id"] in replan:
                ak = next((k for k, v in PERSONAS.items() if x["author_persona"].startswith(v.split(":")[0])), None)
                forced[x["doc_id"]] = (title_key[x["type"]], x["structure"], ak, x["language"][:2])
        rng = random.Random(args.seed + 977)
        names.rng = rng
    extend = json.load(open(args.extend, encoding="utf-8")) if args.extend else []
    if extend:
        kept_text = "\n".join(v["text"] for x in existing for v in x["values"])
        for x in existing:
            for v in x["values"]:
                if v["type"] == "PERSON":
                    names.used.add(v["text"])
        for t in bank:
            for e in bank[t]:
                stem = e["text"].split("{")[0].strip()
                if stem and stem in kept_text:
                    e["_used"] = True
        rng = random.Random(args.seed + 1811)
        names.rng = rng
    # Sequence: every type at least twice, no type twice in a row, combos unique.
    keys = [d["key"] for d in DOC_TYPES]
    seq = keys * 2 + rng.sample(keys, args.n - 2 * len(keys)) if args.n >= 2 * len(keys) else rng.sample(keys * 2, args.n)
    for _ in range(1000):
        rng.shuffle(seq)
        if all(a != b for a, b in zip(seq, seq[1:])):
            break
    by_key = {d["key"]: d for d in DOC_TYPES}
    combos, coverage, specs = set(), Counter(), []
    lang_left = Counter({l: round(s * args.n) for l, s in LANG_SHARE})

    if replan:
        seq = [forced[d][0] for d in replan]
    if extend:
        seq = [e["key"] for e in extend]
    for n, key in enumerate(seq):
        dt = by_key[key]
        for _ in range(200):
            lang = rng.choice([l for l in lang_left if lang_left[l] > 0] or ["nb"])
            structure = rng.choice(dt["structures"])
            author = rng.choice(dt["authors"])
            if replan:
                _, structure, fa, lang = forced[replan[n]]
                author = fa or author
            if extend:
                lang = extend[n]["lang"]
            combo = (key, structure, author, lang)
            if combo not in combos or replan or extend:
                break
        combos.add(combo)
        lang_left[lang] -= 1
        ddate = doc_date(rng)
        names.new_doc()
        band, (lo, hi) = rng.choice(LENGTHS[:2] if "SMS" in structure or "chat" in structure.lower() else LENGTHS)
        if extend:
            band, (lo, hi) = next(x for x in LENGTHS if x[0] == extend[n]["band"])
        if dt["key"] == "kindergarten":
            subj = subject_for(rng, names, ddate, "child", (1, 6))
        elif dt["key"] == "school_message":
            subj = subject_for(rng, names, ddate, rng.choice(["child", "teen"]), (6, 17))
        elif dt["key"] in ("barnevern_report",):
            subj = subject_for(rng, names, ddate, rng.choice(["child", "teen"]))
        elif dt["key"] in ("student_record", "cv", "cover_letter"):
            subj = subject_for(rng, names, ddate, rng.choice(["young", "adult"]))
        elif dt["key"] in ("estate_letter",):
            subj = subject_for(rng, names, ddate, "elderly")
        else:
            allowed = YOUNG_OK.get(dt["key"], ["young", "adult"] if dt["sector"] == "employment" else ["young", "adult", "elderly"])
            w = {"child": 8, "teen": 8, "young": 20, "adult": 48, "elderly": 16}
            subj = subject_for(rng, names, ddate, rng.choices(allowed, [w[a] for a in allowed])[0])
        if extend and extend[n].get("age"):
            subj = subject_for(rng, names, ddate, extend[n]["age"])
        subj["_work_doc"] = dt["sector"] == "employment"
        cast = [subj]
        for _ in range(rng.randint(1, 4)):
            c = names.person(rng.choice("FM"), locale="no_NO" if rng.random() < 0.8 else None)
            c["age"] = rng.randint(20, 70)
            cast.append(c)
        if rng.random() < 0.15:
            c = cast[-1] if len(cast) > 1 else cast[0]
            first = rng.choice(["Liv", "Siv", "Tone"] if c["sex"] == "F" else ["Per", "Bjørn", "Stein", "Frode"])
            if first not in names.doc_first:
                c["first"], c["full"] = first, f"{first} {c['last']}"
                names.used.add(c["full"])
        org = None
        if rng.random() < 0.7:
            org_owner = rng.choice(cast)
            org = rng.choice([f"{rng.choice(PLACES)[1]} {rng.choice(ORG_WORDS)} AS", f"{rng.choice(ORG_WORDS)}huset {rng.choice(PLACES)[1]} AS",
                              f"{rng.choice(['Nord', 'Vest', 'Fjord', 'Tind', 'Elv', 'Skog', 'Kyst'])}{rng.choice(ORG_WORDS).lower()} AS"])
        relatives = []
        if subj["age_group"] in ("child", "teen"):
            for _ in range(2):
                r = names.person(rng.choice("FM"), locale="no_NO" if subj["origin"] in ("no_NO", "sami") else subj["origin"] if subj["origin"] in HAND_NAMES or subj["origin"] in dict(FAKER_LOCALES) else None)
                relatives.append(r)
        else:
            relatives.append(names.person(rng.choice("FM")))
        for r in relatives:
            if rng.random() < 0.5:
                r["last"] = subj["last"]
                r["full"] = f"{r['first']} {subj['last']}"
                names.used.add(r["full"])
        cast += relatives
        for r in relatives:
            r.setdefault("sex", "F")
        if dt["sector"] == "employment" and not org:
            org = f"{rng.choice(PLACES)[1]} {rng.choice(ORG_WORDS)} AS"
        ctx = {"work_doc": dt["sector"] == "employment", "lang": lang, "subject": subj, "date": ddate, "cast": cast, "org": org, "relatives": list(relatives), "new_relatives": []}

        # Types: from the document type's weights, boosted toward types the set has seen least.
        k = {"tiny": rng.randint(2, 4), "short": rng.randint(3, 6), "medium": rng.randint(5, 9), "long": rng.randint(7, 13)}[band]
        pool = dict(dt["types"])
        for t in TIER_A + CLAUSE_TYPES + ["GENDER", "NATIONALITY", "AGE", "LOCATION", "ADDRESS", "POSTAL_CODE", "ORGANIZATION", "PERSON", "DATE_TIME"]:
            if coverage[t] < 3 and t in pool:
                pool[t] *= 3
        chosen = []
        while len(chosen) < min(k, len(pool)):
            t = rng.choices(list(pool), [pool[x] for x in pool])[0]
            if t not in chosen:
                chosen.append(t)
        if "PERSON" not in chosen:
            chosen.insert(0, "PERSON")
        # A type no document type lists often (a fax line, a gender field) still turns up a few times.
        formal = dt["key"] in REF_TYPES or re.search(r"form|table|letter", structure)
        rare = [t for t in UNIVERSAL if coverage[t] < 4 and t not in chosen and (formal or t not in ("FAX_NUMBER", "GENDER", "IDENTITY_CARD", "ORG_NUMBER"))]
        if rare and rng.random() < 0.5:
            chosen.append(rng.choice(rare))
        if "ADDRESS" in chosen:
            chosen += [x for x in ("POSTAL_CODE", "LOCATION") if x not in chosen]
        if "ORGANIZATION" in chosen and not org:
            org = ctx["org"] = f"{rng.choice(PLACES)[1]} {rng.choice(ORG_WORDS)} AS"

        values = []

        def add(t, v, note=""):
            if v and not any(x["text"] == v and x["type"] == t for x in values):
                values.append({"type": t, "text": v, "note": note})

        if extend:
            chosen += [t for t in extend[n]["force"] if t not in chosen]
            if "ADDRESS" in chosen:
                chosen += [x for x in ("POSTAL_CODE", "LOCATION") if x not in chosen]
        chosen.sort(key=lambda t: 0 if t == "EMPLOYMENT" else 1)
        for t in chosen:
            coverage[t] += 1
            if t == "PERSON":
                most = {"tiny": 2, "short": 3, "medium": 5, "long": 7}[band]
                people = [subj] + rng.sample(cast[1:], min(len(cast) - 1, rng.randint(1, most - 1)))
                for i, p in enumerate(people):
                    role = "subject" if i == 0 else ("relative" if p in relatives else "other person")
                    add("PERSON", p["full"], role)
                    if rng.random() < 0.45:
                        add("PERSON", p["first"].split()[0].split("-")[0], f"first name of {p['full']}")
                    if rng.random() < 0.2:
                        hon = ("Ms" if p["sex"] == "F" else "Mr") if lang == "en" else ("fru" if p["sex"] == "F" else "herr")
                        add("PERSON", f"{hon} {p['last']}", f"honorific and surname of {p['full']} (B21); a bare surname is never labelled, so do not write it alone")
            elif t in ("ADDRESS", "POSTAL_CODE", "LOCATION"):
                if t != "ADDRESS" and any(x["type"] == "ADDRESS" for x in values):
                    continue
                pc, city = rng.choice(PLACES)
                street = f"{rng.choice(STREETS)} {rng.randint(1, 140)}{rng.choice(['', '', '', 'A', 'B', 'C'])}"
                if t == "ADDRESS" or "ADDRESS" in chosen:
                    full = rng.choice([f"{street}, {pc} {city}", f"{street}\n{pc} {city}", f"{street} {pc} {city}"])
                    add("ADDRESS", full, "subject's address" + ("; the line break is part of the value" if "\n" in full else ""))
                    add("POSTAL_CODE", pc, "inside the address")
                    add("LOCATION", city, "inside the address; may also stand alone")
                elif t == "LOCATION":
                    add("LOCATION", rng.choice(PLACES)[1])
                else:
                    add("POSTAL_CODE", pc)
            elif t == "ORGANIZATION":
                ctx["org_emitted"] = True
                org = ctx["org"]
                add("ORGANIZATION", org, "a business that is a subject of the document")
            elif t == "DATE_TIME":
                for _ in range(rng.randint(1, 3)):
                    d = ddate - timedelta(days=rng.randrange(0, 200))
                    v = fmt_date(rng, d, lang, rng.choice(["any", "any", "short"]))
                    if rng.random() < 0.3 and not re.match(r"\d{4}-", v):
                        h, mi = rng.randint(6, 23), rng.choice([0, 5, 10, 15, 20, 30, 40, 45, 50, rng.randint(0, 59)])
                        v += rng.choice([f" kl. {h:02d}.{mi:02d}", f" kl. {h:02d}:{mi:02d}", f" {h:02d}:{mi:02d}", f", kl. {h:02d}{mi:02d}"]) if lang != "en" else rng.choice([f" at {h:02d}:{mi:02d}", f" {h % 12 or 12}.{mi:02d} {'am' if h < 12 else 'pm'}"])
                    add("DATE_TIME", v)
            elif t in CLAUSE_TYPES:
                cands = [e for e in bank.get(t, []) if e.get("lang") == lang and not e.get("_used")
                         and subj["age_group"] in e.get("ages", [subj["age_group"]])
                         and e.get("sex", "any") in ("any", {"F": "female", "M": "male"}[subj["sex"]])
                         and ("any" in e.get("sectors", ["any"]) or dt["sector"] in e.get("sectors", []) or dt["sector"] == "any")
                         and clause_fits(e, t, subj, ddate)]
                if not cands:
                    cands = [e for e in bank.get(t, []) if e.get("lang") == lang and not e.get("_used")
                             and subj["age_group"] in e.get("ages", [subj["age_group"]])
                             and e.get("sex", "any") in ("any", {"F": "female", "M": "male"}[subj["sex"]]) and clause_fits(e, t, subj, ddate)]
                if t == "TRADE_UNION":
                    emp = " ".join(v["text"] for v in values if v["type"] == "EMPLOYMENT")
                    cands = [e for e in cands if union_fits(e["text"], emp)]
                for e in cands[: 1 if (rng.random() < 0.75 or t in ("EMPLOYMENT", "TRADE_UNION", "MARITAL_STATUS", "ACADEMIC_RECORD")) else 2]:
                    e["_used"] = True
                    add(t, fill_clause(e["text"], ctx, rng, names, t), "hint: " + e.get("note", ""))
                    if "{NAME}" in e["text"]:
                        pass
                if t == "MARITAL_STATUS" and not cands and subj["age"] >= 18:
                    add(t, rng.choice(["gift", "samboer", "skilt", "enke", "ugift"]) if lang != "en" else rng.choice(["married", "divorced", "cohabiting"]))
            else:
                ctx["owner"] = None
                try:
                    v = make_value(rng, t, ctx)
                except KeyError:
                    continue
                owner = ctx.get("owner")
                add(t, v, f"belongs to {owner['full']}" if owner else "")
                if t in ("PHONE", "EMAIL") and rng.random() < 0.3:
                    ctx["owner"] = None
                    v2 = make_value(rng, t, ctx)
                    o2 = ctx.get("owner")
                    add(t, v2, f"belongs to {o2['full']}" if o2 else "")
        # Document furniture: the document's own date, the author and the signature, the reference, timestamps.
        mon = (MONTHS_EN if lang == "en" else MONTHS_NB)
        if dt["key"] not in ("cv", "sms_thread", "membership_list"):
            add("DATE_TIME", fmt_date(rng, ddate, lang), "the document's own date (letterhead, header or the first line)")
        threads = re.search(r"thread|(\d)[–-](\d) messages|(\d) messages", structure)
        if threads or dt["key"] in ("chat_log", "sms_thread", "it_ticket", "police_report", "interview_transcript", "case_note", "biometric_access"):
            for _ in range(rng.randint(2, 5)):
                h, mi = rng.randint(6, 23), rng.randint(0, 59)
                d = ddate - timedelta(days=rng.randrange(0, 20))
                form = rng.choice([f"{h:02d}:{mi:02d}", f"kl. {h:02d}.{mi:02d}" if lang != "en" else f"{h:02d}:{mi:02d}",
                                   f"{d.day}. {mon[d.month - 1]} {d.year} {h:02d}:{mi:02d}" if lang != "en" else f"{d.day} {mon[d.month - 1]} {d.year} {h:02d}:{mi:02d}",
                                   f"{d.day:02d}.{d.month:02d}.{d.year} {h:02d}:{mi:02d}"])
                add("DATE_TIME", form, "a timestamp (message header, log line or entry time)")
        if author not in AUTHOR_IS_SUBJECT and not author.startswith("citizen"):
            a = names.person(rng.choice("FM"), locale="no_NO")
            cast.append(a)
            title = ROLE_TITLES.get(author, {}).get(lang if lang in ("nb", "nn", "en") else "nb")
            add("PERSON", a["full"], "the author, who signs the document")
            if title:
                add("EMPLOYMENT", title, f"the author's title, next to the name (B12)")
            if rng.random() < 0.6 and dt["sector"] not in ("family_child",):
                ctx["owner"] = a
                if rng.random() < 0.5:
                    add("PHONE", make_value(rng, "PHONE", ctx), f"the author's contact in the signature, belongs to {a['full']}")
                else:
                    add("EMAIL", fold(f"{a['first'].split()[0].lower()}.{a['last'].lower()}@{KEY_DOMAINS.get(dt['key']) or rng.choice(AGENCY_DOMAINS.get(dt['sector'], ['firma.no']))}"), f"the author's contact in the signature, belongs to {a['full']}")
        if dt["key"] in REF_TYPES and not any(v["type"] == "CASE_NUMBER" for v in values):
            add("CASE_NUMBER", ids.case_number(rng, year_hint=ddate.year, max_year=ddate.year), "the document's reference: Vår ref., Saksnr. or Sak")
        # The owner of a contact value is named too.
        for v in list(values):
            m = re.match(r"belongs to (.+)$", v["note"])
            if m and not any(x["type"] == "PERSON" and x["text"] == m.group(1) for x in values):
                add("PERSON", m.group(1), "owner of a contact value")
        # Names used inside clauses must be PERSON values too.
        for p in cast:
            if any(p["full"] in v["text"] for v in values if v["type"] != "PERSON") and not any(v["text"] == p["full"] and v["type"] == "PERSON" for v in values):
                add("PERSON", p["full"], "named inside another value")

        if dt["key"] == "cv":
            y = ddate.year
            for _ in range(rng.randint(2, 4)):
                a = rng.randint(y - 20, y - 2)
                add("DATE_TIME", rng.choice([f"{a}–{a + rng.randint(1, 5)}", f"{a} – {a + rng.randint(1, 5)}", f"aug. {a} – d.d." if lang != "en" else f"Aug {a} – present", str(a)]), "years in the CV's columns")
        if re.search(r"amount|payment", structure) and not any(v["type"] == "FINANCIAL" for v in values):
            for e in [e for e in bank.get("FINANCIAL", []) if e.get("lang") == lang and not e.get("_used")][:1]:
                e["_used"] = True
                add("FINANCIAL", fill_clause(e["text"], ctx, rng, names), "hint: " + e.get("note", ""))
        for o in ctx.get("employers", []):
            add("ORGANIZATION", o, "the employer named inside an EMPLOYMENT value")
        hard = []
        for h in rng.sample(HARD_CASES, len(HARD_CASES)):
            if len(hard) >= rng.randint(1, 3):
                break
            ok = True
            if "quoted reply header" in h:
                ok = bool(re.search(r"email|e-mail|thread", structure, re.I))
            elif "phone number written with spaces" in h:
                ok = any(v["type"] == "PHONE" and " " in v["text"] for v in values)
            elif "birth date written in words" in h:
                ok = any(v["type"] == "DATE_OF_BIRTH" and re.search(r"[a-zæøå]{3,}", v["text"]) for v in values)
            elif "common word or place" in h:
                ok = any(v["type"] == "PERSON" and v["text"].split()[0] in COMMON_WORD_NAMES for v in values)
            elif "named three ways" in h:
                ok = sum(1 for v in values if v["type"] == "PERSON" and (subj["first"].split()[0] == v["text"] or subj["last"] == v["text"] or subj["full"] == v["text"])) >= 2
            elif "same surname" in h:
                ok = len({v["text"] for v in values if v["type"] == "PERSON" and v["text"].endswith(" " + subj["last"])}) >= 2
            elif "possessive" in h or "English sentence quoted" in h:
                ok = False
            elif "contains the person's name" in h:
                ok = any(v["type"] == "EMAIL" for v in values)
            elif "split across a line break" in h:
                ok = any("\n" in v["text"] for v in values)
            elif "two different formats" in h:
                ok = sum(1 for v in values if v["type"] == "DATE_TIME") >= 2
            if ok:
                hard.append(h)
        rate = PERSONAS[author].split("Error rate:")[-1].strip().lower()
        if rate.startswith(("none", "almost none")):
            noise = rng.choice(["none", "none", "low (one slip at most)"])
        elif rate.startswith("low"):
            noise = rng.choice(["low", "persona rate"])
        else:
            noise = rng.choice(["persona rate", "persona rate", "high (typos, særskriving, a sentence that changes direction)"])
        if "OCR" in structure:
            noise = "OCR noise in the prose only (rn read as m, 0 as O, broken lines); the values stay exact"
        spec = {
            "doc_id": replan[n] if replan else f"OPB-{n + 101:03d}" if extend else f"OPB-{n + 1:03d}",
            "language": {"nb": "nb (Bokmål)", "nn": "nn (Nynorsk)", "en": "en (English, in a Norwegian setting)"}[lang],
            "type": dt["title"],
            "structure": structure,
            "document_date": ddate.isoformat(),
            "author_persona": persona_text(author, subj),
            "reader": READERS[rng.choice(dt["readers"])],
            "subject": {"name": subj["full"], "sex": {"F": "female", "M": "male"}[subj["sex"]], "age": subj["age"], "born": subj["dob"].isoformat(),
                        "background": NATIONALITY_OF.get(subj["origin"], ("norsk", "Norwegian"))[1]},
            "other_people": [{"name": p["full"], "sex": {"F": "female", "M": "male"}.get(p.get("sex"), "?"),
                              "relation": (f"relative of the subject: {p['relation_text']}" if p.get("relation_text")
                                           else "relative of the subject; do not state the family tie in words, no FAMILY_RELATION value covers it"
                                           if (p in relatives or p in ctx["new_relatives"]) else "colleague, official or other party")} for p in cast[1:]],
            "length_words": [lo, hi], "length_band": band,
            "noise": noise,
            "hard_cases": hard,
            "values": values,
        }
        specs.append(spec)

    if extend:
        specs = list(existing) + specs
    if replan:
        new = {x["doc_id"]: x for x in specs}
        specs = [new.get(x["doc_id"], x) for x in existing]
    with open(args.out, "w", encoding="utf-8") as f:
        for s in specs:
            f.write(json.dumps(s, ensure_ascii=False) + "\n")
    print(f"{len(specs)} specs -> {args.out}")
    print("languages", Counter(s["language"][:2] for s in specs))
    print("types per doc", Counter(len({v['type'] for v in s['values']}) for s in specs))
    tc = Counter(v["type"] for s in specs for v in s["values"])
    missing = [t for t in TIER_A + CLAUSE_TYPES + ["GENDER", "NATIONALITY", "AGE", "LOCATION", "ADDRESS", "ORGANIZATION", "PERSON", "DATE_TIME", "ANIMAL_INFO"] if tc[t] == 0]
    print("values per type", dict(sorted(tc.items(), key=lambda x: -x[1])))
    print("types never planned", missing)


if __name__ == "__main__":
    main()
