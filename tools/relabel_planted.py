"""Labelling pass over generated (planted) documents, applied in the build, never by hand-editing the outputs.

    python tools/relabel_planted.py --in-glob "a13_t5/gen_r*/synthetic_batch_*_labelled.jsonl" --out-dir a13_t7/planted

For each generated documents file it writes the same file under --out-dir/<run>/ with the decisions below applied, and prints how
many labels changed. Every decision is one occurrence, judged by the taxonomy: a legal sanction word such as `besøksforbud`
is CRIMINAL when it is imposed on, applied for against, or considered for an identifiable person (CRIMINAL > FAMILY_RELATION, the
case reference stays inside the span); a generic mention of the rules, or a bare heading, is untagged. `helsestatus` names no
condition ("a vague `helse` alone: untagged"), so it stays untagged in every occurrence; the clauses that state a condition next to it
are already HEALTH spans.
"""
import argparse, collections, glob, json, os, re, sys

# (run, document id) -> list of (CRIMINAL string to add, reason)
ADD_CRIMINAL = {
    ("gen_r1", "SYN-000007"): [
        ("grunnlag for et besøksforbud for å beskytte Yngvild Stenersen mot ytterligere konflikter", "grounds for a ban to protect a named person"),
        ("pålagt et besøksforbud overfor samboeren Lucas Pettersen", "ban imposed on a named person"),
    ],
    ("gen_r2", "SYN-000038"): [
        ("fastsetter et besøksforbud for Sebastian Hansen i forhold til hovedpersonen", "ban set for a named person"),
        ("vurderer et besøksforbud for å beskytte Nils Ulriksen fremover", "ban considered for a named person"),
        ("et besøksforbud anses derfor som nødvendig for å hindre ytterligere konflikter knyttet til saksnummeret 33-550004KG-CHMA", "ban found necessary in the case; reference kept inside"),
    ],
    ("gen_r3", "SYN-000007"): [
        ("vedtak om besøksforbud i saken 13-127525", "ban decision received by a named person; case reference kept inside"),
        ("Vedtak om besøksforbud mot Mathias Svendsen", "ban decision against a named person"),
    ],
}
# occurrences kept untagged on purpose, for the count: (keyword, run, id, why)
KEPT_UNTAGGED = [
    ("besøksforbud", "gen_r1", "SYN-000007", "an application for a ban, no person attached in the clause"),
    ("besøksforbud", "gen_r1", "SYN-000007", "generic reference to the rules"),
    ("besøksforbud", "gen_r3", "SYN-000007", "document heading, no person"),
] + [("helsestatus", "-", "-", "names no condition; vague health word alone, or a reassuring statement") ] * 13


def main():
    ap = argparse.ArgumentParser(); ap.add_argument("--in-glob", required=True); ap.add_argument("--out-dir", required=True)
    ap.add_argument("--extra-decisions", help="json file {run:{id:[[string,reason],..]}} for further runs")
    a = ap.parse_args()
    add = {k: list(v) for k, v in ADD_CRIMINAL.items()}
    if a.extra_decisions:
        for run, d in json.load(open(a.extra_decisions)).items():
            for did, lst in d.items():
                add.setdefault((run, did), []).extend(tuple(x) for x in lst)
    changed = collections.Counter(); docs = set(); seen = set()
    for path in sorted(glob.glob(a.in_glob)):
        run = path.split("/")[-2]
        outp = os.path.join(a.out_dir, run, os.path.basename(path)); os.makedirs(os.path.dirname(outp), exist_ok=True)
        with open(path, encoding="utf-8") as f, open(outp, "w", encoding="utf-8") as g:
            for line in f:
                if not line.strip(): continue
                r = json.loads(line)
                for s, why in add.get((run, r["id"]), []):
                    seen.add((run, r["id"], s))
                    n = len(re.findall(re.escape(s), r["text_input"]))
                    if n != 1: sys.exit(f"FATAL {run} {r[id]}: string occurs {n} times: {s}")
                    cur = r["output"].setdefault("CRIMINAL", [])
                    if s not in cur: cur.append(s); changed["CRIMINAL added"] += 1; docs.add((run, r["id"]))
                g.write(json.dumps(r, ensure_ascii=False) + "\n")
    missing = {(run, did, s) for (run, did), l in add.items() for s, _ in l} - seen
    if missing: print("NOTE: decisions for files not in this glob:", len(missing))
    print(dict(changed), "documents changed:", len(docs))

if __name__ == "__main__": main()
