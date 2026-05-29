"""Smoke tests for the RWE marts and the structuring baseline.

These assume the pipeline has been built (make load etl). CI runs the build first.
"""

from pathlib import Path

import duckdb
import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
DB = REPO_ROOT / "transform" / "synthea_omop_etl.duckdb"
RWE = "dbt_synthea_dev_rwe"

pytestmark = pytest.mark.skipif(not DB.exists(), reason="pipeline not built yet")


@pytest.fixture(scope="module")
def con():
    c = duckdb.connect(str(DB), read_only=True)
    yield c
    c.close()


def test_cohort_nonempty_and_subtypes(con):
    rows = con.execute(
        f"select distinct cancer_subtype from {RWE}.rwe_cohort_lung_cancer"
    ).fetchall()
    subtypes = {r[0] for r in rows}
    assert subtypes <= {"NSCLC", "SCLC"}
    n = con.execute(f"select count(*) from {RWE}.rwe_cohort_lung_cancer").fetchone()[0]
    assert n > 0


def test_every_cohort_patient_has_index_date(con):
    nulls = con.execute(
        f"select count(*) from {RWE}.rwe_cohort_lung_cancer where index_date is null"
    ).fetchone()[0]
    assert nulls == 0


def test_line_of_therapy_regimens(con):
    regimens = {
        r[0]
        for r in con.execute(
            f"select distinct regimen from {RWE}.rwe_line_of_therapy where line_number = 1"
        ).fetchall()
    }
    # Synthea's platinum doublets should appear.
    assert any("Cisplatin" in r for r in regimens)


def test_survival_days_non_negative(con):
    bad = con.execute(
        f"select count(*) from {RWE}.rwe_survival where survival_days < 0"
    ).fetchone()[0]
    assert bad == 0


def test_prevalence_per_100k_positive(con):
    rows = con.execute(f"select per_100k from {RWE}.rwe_prevalence").fetchall()
    assert rows and all(r[0] > 0 for r in rows)


def test_baseline_matches_exact_name():
    from structuring.map_terms import Concept, baseline_map

    candidates = [
        Concept("59621000", "Hypertension", "Condition"),
        Concept("271737000", "Anemia (disorder)", "Condition"),
    ]
    # An exact (normalized) name should map to its own code via the lexical baseline.
    assert baseline_map("hypertension", candidates) == "59621000"
