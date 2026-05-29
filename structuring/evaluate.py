"""Evaluate LLM concept-linking vs a deterministic baseline on realistic free text.

The hard part of structuring real RWD is not the terms that match the dictionary
verbatim -- it's the abbreviations, brand names, lay phrasing and typos that share
*few or no tokens* with the canonical concept name. Those are exactly where a lexical
baseline collapses and a language model earns its place.

We curate free-text phrases whose intended concept is a real Synthea term (so the
held-out code is genuine ground truth), present the full Synthea concept dictionary as
candidates, and measure top-1 linking accuracy for both arms, by domain. Writes
exports/data/llm_accuracy.json.

No Anthropic key -> the LLM arm is skipped and any cached real result is preserved, so
the pipeline and CI still run without secrets.
"""

from __future__ import annotations

import json
from pathlib import Path

import duckdb

from structuring.map_terms import Concept, baseline_map, llm_map, load_api_key

REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_DB = REPO_ROOT / "transform" / "synthea_omop_etl.duckdb"
EXPORT = REPO_ROOT / "exports" / "data" / "llm_accuracy.json"
RAW = "synthea_raw"

# Curated free-text -> canonical Synthea concept name. The phrase is what an LLM would
# face in a referral note / intake form / data feed; the canonical name is resolved to
# its real code at runtime so ground truth comes from the data, not from us.
CASES: list[tuple[str, str, str]] = [
    # Conditions: lay terms, abbreviations, typos.
    ("high blood pressure", "Hypertension", "Condition"),
    ("htn", "Hypertension", "Condition"),
    ("hypertensoin", "Hypertension", "Condition"),  # typo
    ("borderline diabetes", "Prediabetes", "Condition"),
    ("pre-diabetic", "Prediabetes", "Condition"),
    ("obese, bmi over 30", "Body mass index 30+ - obesity (finding)", "Condition"),
    ("strep throat", "Streptococcal sore throat (disorder)", "Condition"),
    ("low red blood cell count", "Anemia (disorder)", "Condition"),
    ("long-running sinus infection", "Chronic sinusitis (disorder)", "Condition"),
    ("twisted my ankle", "Sprain of ankle", "Condition"),
    ("broken collarbone", "Fracture of clavicle", "Condition"),
    ("broken forearm", "Fracture of forearm", "Condition"),
    ("whiplash", "Whiplash injury to neck", "Condition"),
    ("ongoing lower back pain", "Chronic low back pain (finding)", "Condition"),
    ("panic attacks", "Severe anxiety (panic) (finding", "Condition"),
    ("ear infection", "Otitis media", "Condition"),
    ("chest cold", "Acute bronchitis (disorder)", "Condition"),
    ("mild concussion, no blackout", "Concussion with no loss of consciousness", "Condition"),
    ("nsclc", "Non-small cell lung cancer (disorder)", "Condition"),
    ("small cell lung ca", "Small cell carcinoma of lung (disorder)", "Condition"),
    ("drinks too much alcohol", "Unhealthy alcohol drinking behavior (finding)", "Condition"),
    ("acute sore throat from a virus", "Acute viral pharyngitis (disorder)", "Condition"),
    # Drugs: brand names, abbreviations, lay phrasing (dose kept for unambiguous truth).
    ("tylenol 325", "Acetaminophen 325 MG Oral Tablet", "Drug"),
    ("baby aspirin 81mg", "Aspirin 81 MG Oral Tablet", "Drug"),
    ("augmentin 250", "Amoxicillin 250 MG / Clavulanate 125 MG Oral Tablet", "Drug"),
    ("lisinopril bp pill 10mg", "lisinopril 10 MG Oral Tablet", "Drug"),
    ("hctz water pill 25mg", "Hydrochlorothiazide 25 MG Oral Tablet", "Drug"),
    ("motrin 200", "Ibuprofen 200 MG Oral Tablet", "Drug"),
    ("aleve 220", "Naproxen sodium 220 MG Oral Tablet", "Drug"),
    ("amox 500 antibiotic", "Amoxicillin 500 MG Oral Tablet", "Drug"),
    ("demerol 50mg pain pill", "Meperidine Hydrochloride 50 MG Oral Tablet", "Drug"),  # brand name
]


def _candidate_dictionary(con, targets: set[str], top_n: int = 250) -> list[Concept]:
    cond = con.execute(
        f"""
        select cast(code as varchar) code, description, count(distinct patient) p
        from {RAW}.conditions where description is not null group by 1,2
        order by p desc limit {top_n}
        """
    ).fetchall()
    drug = con.execute(
        f"""
        select cast(code as varchar) code, description, count(distinct patient) p
        from {RAW}.medications where description is not null group by 1,2
        order by p desc limit {top_n}
        """
    ).fetchall()
    concepts = [Concept(c[0], c[1], "Condition") for c in cond]
    concepts += [Concept(d[0], d[1], "Drug") for d in drug]
    have = {c.name for c in concepts}
    # Guarantee every curated target is present in the candidate set.
    missing = targets - have
    if missing:
        rows = con.execute(
            f"""
            select cast(code as varchar) code, description, 'Condition' dom from {RAW}.conditions
              where description in ({','.join('?' for _ in missing)})
            union all
            select cast(code as varchar) code, description, 'Drug' dom from {RAW}.medications
              where description in ({','.join('?' for _ in missing)})
            """,
            list(missing) + list(missing),
        ).fetchall()
        for r in rows:
            concepts.append(Concept(r[0], r[1], r[2]))
    return concepts


def evaluate(db_path: Path = DEFAULT_DB) -> dict:
    con = duckdb.connect(str(db_path), read_only=True)
    targets = {canon for _, canon, _ in CASES}
    candidates = _candidate_dictionary(con, targets)
    con.close()

    name_to_code = {c.name: c.code for c in candidates}
    items = []
    for phrase, canon, domain in CASES:
        truth = name_to_code.get(canon)
        if truth is None:
            print(f"  WARNING: canonical concept not found, skipping: {canon!r}")
            continue
        items.append({"term": phrase, "canonical": canon, "truth": truth, "domain": domain})

    for it in items:
        it["baseline"] = baseline_map(it["term"], candidates)

    api_key = load_api_key()
    llm_available = api_key is not None
    if llm_available:
        terms = [it["term"] for it in items]
        preds = llm_map(terms, candidates, api_key)
        for it in items:
            it["llm"] = preds.get(it["term"])

    def accuracy(arm: str) -> dict:
        out = {}
        for domain in ("Condition", "Drug"):
            d = [it for it in items if it["domain"] == domain]
            correct = sum(1 for it in d if it.get(arm) == it["truth"])
            out[domain] = {"n": len(d), "correct": correct,
                           "accuracy": round(correct / len(d), 4) if d else None}
        c = sum(1 for it in items if it.get(arm) == it["truth"])
        out["Overall"] = {"n": len(items), "correct": c,
                          "accuracy": round(c / len(items), 4) if items else None}
        return out

    return {
        "model": "claude-haiku-4-5-20251001" if llm_available else None,
        "llm_available": llm_available,
        "n_candidates": len(candidates),
        "n_cases": len(items),
        "baseline_accuracy": accuracy("baseline"),
        "llm_accuracy": accuracy("llm") if llm_available else None,
        "examples": [
            {
                "term": it["term"], "canonical": it["canonical"], "domain": it["domain"],
                "baseline_correct": it.get("baseline") == it["truth"],
                **({"llm_correct": it.get("llm") == it["truth"]} if llm_available else {}),
            }
            for it in items
        ],
    }


def run(db_path: Path = DEFAULT_DB) -> dict:
    result = evaluate(db_path)
    if not result["llm_available"] and EXPORT.exists():
        cached = json.loads(EXPORT.read_text())
        if cached.get("llm_available"):
            print("  no API key; preserving cached llm_accuracy.json")
            return cached
    EXPORT.parent.mkdir(parents=True, exist_ok=True)
    EXPORT.write_text(json.dumps(result, indent=2))
    print(f"  wrote exports/data/llm_accuracy.json (llm_available={result['llm_available']})")
    return result


if __name__ == "__main__":
    r = run()
    print(json.dumps({"baseline": r["baseline_accuracy"], "llm": r["llm_accuracy"]}, indent=2))
