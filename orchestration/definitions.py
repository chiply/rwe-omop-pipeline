"""Dagster orchestration for the RWE OMOP pipeline.

Lineage (one materializable graph):

    synthea_raw_tables ──► [dbt: seeds ─► OMOP CDM ─► RWE marts ─► tests]
                                                         │
    llm_structuring ─────────────────────────────────►  ├──► rwe_exports
                                                         │
                              (dbt tests surface as Dagster asset checks)

The dbt project (OMOP ETL + DQ tests + RWE marts) is loaded with dagster-dbt, so
every dbt model is a Dagster asset and every dbt test becomes a Dagster *asset check*
-- the data-quality observability layer, visible in the Dagster UI for free.
"""

from __future__ import annotations

import sys
from pathlib import Path

# Ensure the repo root is importable (rwe.*, structuring.*) in every executor process.
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from dagster import (
    AssetKey,
    AssetSpec,
    Definitions,
    MaterializeResult,
    asset,
    in_process_executor,
    multi_asset,
)
from dagster_dbt import (
    DagsterDbtTranslator,
    DbtCliResource,
    DbtProject,
    dbt_assets,
)

REPO_ROOT = Path(__file__).resolve().parents[1]
TRANSFORM_DIR = REPO_ROOT / "transform"
SYNTHEA_CSV_DIR = REPO_ROOT / "synthea" / "output" / "csv"

# The raw Synthea tables are an external source for the dbt RWE models. We surface each
# as its own Dagster asset (key ["synthea_raw", <table>]) and have the dbt build depend
# on them, so the load always runs before the RWE marts.
SOURCE_TABLES = ["patients", "conditions", "medications", "encounters", "procedures"]


class Translator(DagsterDbtTranslator):
    def get_asset_key(self, dbt_resource_props: dict) -> AssetKey:
        if (
            dbt_resource_props.get("resource_type") == "source"
            and dbt_resource_props.get("source_name") == "synthea_raw"
        ):
            return AssetKey(["synthea_raw", dbt_resource_props["name"]])
        return super().get_asset_key(dbt_resource_props)


dbt_project = DbtProject(project_dir=TRANSFORM_DIR, profiles_dir=TRANSFORM_DIR)
dbt_project.prepare_if_dev()
dbt_resource = DbtCliResource(project_dir=dbt_project, profiles_dir=str(TRANSFORM_DIR))


@multi_asset(
    specs=[AssetSpec(AssetKey(["synthea_raw", t])) for t in SOURCE_TABLES],
    compute_kind="duckdb",
    group_name="ingest",
)
def synthea_raw_tables(context):
    """Load the at-scale Synthea CSV export into the DuckDB `synthea_raw` schema."""
    from rwe.load_raw import load

    if not SYNTHEA_CSV_DIR.exists():
        raise FileNotFoundError(
            f"{SYNTHEA_CSV_DIR} not found. Generate a population first: "
            "`bash synthea/run_synthea.sh`."
        )
    counts = load(SYNTHEA_CSV_DIR, dbt_project.project_dir / "synthea_omop_etl.duckdb")
    for t in SOURCE_TABLES:
        yield MaterializeResult(
            asset_key=AssetKey(["synthea_raw", t]),
            metadata={"rows": counts.get(t)},
        )


@dbt_assets(manifest=dbt_project.manifest_path, dagster_dbt_translator=Translator())
def dbt_models(context, dbt: DbtCliResource):
    """OMOP CDM ETL + DQ tests + RWE marts. `dbt build` runs seeds, models and tests
    in dependency order; tests are emitted as Dagster asset checks."""
    yield from dbt.cli(["build"], context=context).stream()


@asset(
    compute_kind="anthropic",
    group_name="structuring",
)
def llm_structuring(context) -> None:
    """Generative-AI concept linking vs a lexical baseline (writes llm_accuracy.json)."""
    from structuring.evaluate import run

    result = run()
    context.add_output_metadata(
        {
            "llm_available": result["llm_available"],
            "n_cases": result.get("n_cases"),
            "baseline_overall": result["baseline_accuracy"]["Overall"]["accuracy"],
            "llm_overall": (result["llm_accuracy"] or {}).get("Overall", {}).get("accuracy")
            if result["llm_accuracy"] else None,
        }
    )


@asset(
    deps=[dbt_models, llm_structuring],
    compute_kind="python",
    group_name="publish",
)
def rwe_exports(context) -> None:
    """Aggregate result artifacts (cohort funnel, treatment patterns, KM survival,
    prevalence, DQ summary) consumed by the blog and README."""
    from rwe.export import run_all

    run_all(dbt_project.project_dir / "synthea_omop_etl.duckdb")


defs = Definitions(
    assets=[synthea_raw_tables, dbt_models, llm_structuring, rwe_exports],
    resources={"dbt": dbt_resource},
    # In-process: the whole graph shares one DuckDB file, so we serialize access
    # rather than risk a multiprocess write lock.
    executor=in_process_executor,
)
