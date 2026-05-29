"""Write small aggregate result artifacts that downstream consumers (the blog
charts, the README, CI) read. Nothing patient-level leaves the warehouse -- only
counts, rates, and survival curves. Outputs land in exports/data/*.json.
"""

from __future__ import annotations

import json
from pathlib import Path

import duckdb

from rwe.dq import summarize as dq_summarize
from rwe.survival import compute_km

REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_DB = REPO_ROOT / "transform" / "synthea_omop_etl.duckdb"
EXPORT_DIR = REPO_ROOT / "exports" / "data"
RWE = "dbt_synthea_dev_rwe"
RAW = "synthea_raw"


def _write(name: str, payload) -> None:
    EXPORT_DIR.mkdir(parents=True, exist_ok=True)
    (EXPORT_DIR / name).write_text(json.dumps(payload, indent=2))
    print(f"  wrote exports/data/{name}")


def cohort_funnel(con) -> list[dict]:
    pop = con.execute(f"select count(*) from {RAW}.patients").fetchone()[0]
    suspected = con.execute(
        f"select count(distinct patient) from {RAW}.conditions where cast(code as varchar) = '162573006'"
    ).fetchone()[0]
    confirmed = con.execute(f"select count(*) from {RWE}.rwe_cohort_lung_cancer").fetchone()[0]
    treated = con.execute(
        f"select count(*) from {RWE}.rwe_cohort_lung_cancer where has_systemic_therapy"
    ).fetchone()[0]
    analyzable = con.execute(
        f"select count(*) from {RWE}.rwe_survival where survival_days >= 0"
    ).fetchone()[0]
    return [
        {"stage": "Source population", "n": pop},
        {"stage": "Suspected lung cancer", "n": suspected},
        {"stage": "Confirmed lung cancer", "n": confirmed},
        {"stage": "Received systemic therapy", "n": treated},
        {"stage": "Analyzable cohort", "n": analyzable},
    ]


def treatment_patterns(con) -> list[dict]:
    rows = con.execute(
        f"""
        select cancer_subtype, regimen, count(*) n,
               round(median(line_duration_days), 0) median_duration_days
        from {RWE}.rwe_line_of_therapy lot
        join {RWE}.rwe_cohort_lung_cancer c on c.person_id = lot.person_id
        where line_number = 1
        group by 1, 2 order by n desc
        """
    ).fetchall()
    return [
        {"cancer_subtype": r[0], "regimen": r[1], "n": r[2], "median_duration_days": r[3]}
        for r in rows
    ]


def patient_journey(con) -> list[dict]:
    """Tidy flows for a Subtype -> Regimen -> Outcome Sankey."""
    rows = con.execute(
        f"""
        with first_line as (
            select person_id, regimen from {RWE}.rwe_line_of_therapy where line_number = 1
        )
        select c.cancer_subtype, fl.regimen,
               case when c.died then 'Died' else 'Alive (censored)' end as outcome,
               count(*) n
        from {RWE}.rwe_cohort_lung_cancer c
        left join first_line fl on fl.person_id = c.person_id
        group by 1, 2, 3
        """
    ).fetchall()
    return [
        {"subtype": r[0], "regimen": r[1] or "No systemic therapy", "outcome": r[2], "n": r[3]}
        for r in rows
    ]


def prevalence(con) -> list[dict]:
    rows = con.execute(
        f"select cancer_subtype, n_patients, population, per_100k from {RWE}.rwe_prevalence"
    ).fetchall()
    return [
        {"cancer_subtype": r[0], "n_patients": r[1], "population": r[2], "per_100k": r[3]}
        for r in rows
    ]


def line_of_therapy_distribution(con) -> dict:
    rows = con.execute(
        f"""
        select n_lines, count(*) patients from (
            select person_id, max(line_number) n_lines from {RWE}.rwe_line_of_therapy group by 1
        ) group by 1 order by 1
        """
    ).fetchall()
    return {"distribution": [{"n_lines": r[0], "patients": r[1]} for r in rows]}


def run_all(db_path: Path = DEFAULT_DB) -> None:
    con = duckdb.connect(str(db_path), read_only=True)
    _write("cohort_funnel.json", cohort_funnel(con))
    _write("treatment_patterns.json", treatment_patterns(con))
    _write("patient_journey.json", patient_journey(con))
    _write("prevalence.json", prevalence(con))
    _write("line_of_therapy.json", line_of_therapy_distribution(con))
    con.close()
    _write("km_survival.json", compute_km(db_path))
    _write("dq_results.json", dq_summarize())


if __name__ == "__main__":
    run_all()
