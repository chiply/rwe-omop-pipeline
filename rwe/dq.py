"""Turn dbt test results into a data-quality observability summary.

dbt-synthea already implements the OHDSI DataQualityDashboard (DQD) checks as dbt
tests (unique / not_null / relationships / dbt_expectations / custom DQD macros).
This module reads the artifacts dbt emits after `dbt test` -- manifest.json (which
test attaches to which model) and run_results.json (pass/fail) -- and rolls them up
into a per-OMOP-table x check-category matrix. That matrix is the "quality dashboard"
the blog visualizes, and the same numbers back the Dagster asset checks.
"""

from __future__ import annotations

import json
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_TARGET = REPO_ROOT / "transform" / "target"

# The OMOP CDM clinical/standardized tables we report quality on.
OMOP_TABLES = [
    "person", "observation_period", "visit_occurrence", "visit_detail",
    "condition_occurrence", "drug_exposure", "procedure_occurrence",
    "measurement", "observation", "death", "condition_era", "drug_era",
    "cost", "payer_plan_period", "provider", "care_site", "location",
    "cdm_source", "device_exposure",
]

# Map the dbt test "kind" to a DQD-style category.
CATEGORY_BY_TEST = {
    "not_null": "completeness",
    "unique": "conformance",
    "relationships": "conformance",
    "relationships_where": "conformance",
    "accepted_values": "conformance",
}


def _category(test_name: str) -> str:
    name = test_name.lower()
    for key, cat in CATEGORY_BY_TEST.items():
        if key in name:
            return cat
    if "expect_column_to_exist" in name or "type" in name:
        return "conformance"
    if "completeness" in name or "recordcompleteness" in name:
        return "completeness"
    if "standard" in name or "valid" in name or "domain" in name or "class" in name:
        return "plausibility"
    return "plausibility"


def _omop_table_for(unique_id: str, manifest: dict) -> str | None:
    """Resolve which OMOP table a test attaches to via manifest depends_on."""
    node = manifest.get("nodes", {}).get(unique_id, {})
    attached = node.get("attached_node")  # newer dbt: direct attached model
    deps = node.get("depends_on", {}).get("nodes", [])
    candidates = [attached] if attached else []
    candidates += deps
    for dep in candidates:
        if not dep:
            continue
        model = dep.split(".")[-1]
        if model in OMOP_TABLES:
            return model
    return None


def summarize(target_dir: Path = DEFAULT_TARGET) -> dict:
    manifest = json.loads((target_dir / "manifest.json").read_text())
    run_results = json.loads((target_dir / "run_results.json").read_text())

    # table -> category -> {pass, fail, total}
    matrix: dict[str, dict[str, dict[str, int]]] = {}
    totals = {"pass": 0, "fail": 0, "total": 0}

    for result in run_results.get("results", []):
        uid = result.get("unique_id", "")
        if not uid.startswith("test."):
            continue
        table = _omop_table_for(uid, manifest)
        if table is None:
            continue
        node = manifest["nodes"].get(uid, {})
        test_kind = (node.get("test_metadata", {}) or {}).get("name") or uid.split(".")[2]
        category = _category(test_kind)
        status = result.get("status", "")
        passed = status == "pass"

        cell = matrix.setdefault(table, {}).setdefault(
            category, {"pass": 0, "fail": 0, "total": 0}
        )
        cell["total"] += 1
        totals["total"] += 1
        if passed:
            cell["pass"] += 1
            totals["pass"] += 1
        else:
            cell["fail"] += 1
            totals["fail"] += 1

    categories = ["completeness", "conformance", "plausibility"]
    tables = [t for t in OMOP_TABLES if t in matrix]
    return {
        "tables": tables,
        "categories": categories,
        "matrix": matrix,
        "totals": totals,
        "pass_rate": round(totals["pass"] / totals["total"], 4) if totals["total"] else None,
    }


if __name__ == "__main__":
    print(json.dumps(summarize(), indent=2)[:1500])
