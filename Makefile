# RWE OMOP pipeline -- one-command targets. DuckDB is the default warehouse.
# Requires: uv (Python 3.12), and a JDK 17 only if you (re)generate Synthea data.

export DBT_TARGET ?= duckdb
DBT := cd transform && uv run dbt
PROFILES := --profiles-dir .

.PHONY: help install synthea load etl test dq analyze structuring exports dagster all clean

help:
	@grep -E '^[a-zA-Z_-]+:.*?## .*$$' $(MAKEFILE_LIST) | \
	  awk 'BEGIN{FS=":.*?## "}{printf "  \033[36m%-12s\033[0m %s\n", $$1, $$2}'

install:  ## Create the venv and install dependencies (editable package)
	uv sync

synthea:  ## Generate the at-scale synthetic population (needs JDK 17). POP=20000 SEED=20250528
	bash synthea/run_synthea.sh $(POP) $(SEED)

load:  ## Load the raw Synthea CSVs into DuckDB (synthea_raw schema)
	uv run python -m rwe.load_raw

etl:  ## Build the OMOP CDM + RWE marts (dbt seed + run)
	$(DBT) seed $(PROFILES)
	$(DBT) run $(PROFILES)

test:  ## Run the OMOP data-quality test suite (DQD-based dbt tests)
	$(DBT) test $(PROFILES)

structuring:  ## LLM concept-linking vs lexical baseline (needs ANTHROPIC_API_KEY or ~/.authinfo)
	uv run python -m structuring.evaluate

exports:  ## Write aggregate result artifacts to exports/data/
	uv run python -m rwe.export

analyze: etl test exports  ## ETL + tests + exports (the analytics half)

dagster:  ## Launch the Dagster UI (full pipeline as an asset graph)
	DAGSTER_HOME=$(PWD)/.dagster_home uv run dagster dev -m orchestration.definitions

all: load etl test structuring exports  ## Full local pipeline, end to end

pipeline:  ## Materialize the entire pipeline via Dagster (headless)
	DAGSTER_HOME=$(PWD)/.dagster_home uv run dagster asset materialize --select '*' -m orchestration.definitions

clean:  ## Remove the DuckDB warehouse and dbt artifacts
	rm -f transform/synthea_omop_etl.duckdb transform/synthea_omop_etl.duckdb.wal
	rm -rf transform/target transform/dbt_packages transform/logs
