# rwe-omop-pipeline

[![ci](https://github.com/chiply/rwe-omop-pipeline/actions/workflows/ci.yml/badge.svg)](https://github.com/chiply/rwe-omop-pipeline/actions/workflows/ci.yml)
[![license](https://img.shields.io/badge/license-Apache--2.0-blue.svg)](LICENSE)

A reproducible **Real-World-Data pipeline** that takes synthetic electronic health
records, models them into the **OMOP Common Data Model** with dbt, checks their quality
with the OHDSI DataQualityDashboard rules, orchestrates the whole thing with **Dagster**,
and then answers real epidemiological questions — an oncology cohort, treatment patterns,
line-of-therapy, and Kaplan-Meier survival — plus an **LLM concept-linking** step for
structuring messy free text.

It runs end-to-end on **DuckDB** with no accounts, no PHI, and no manual downloads, and
the same dbt project points at **Snowflake** by flipping one environment variable.

> **Why synthetic data?** Real EHR/claims data can't be published. [Synthea](https://github.com/synthetichealth/synthea)
> generates realistic synthetic patients; DuckDB stands in for a cloud warehouse. dbt and
> Dagster behave identically against either, so the engineering is real even though the
> patients are not.

```
 Synthea (synthetic EHR)                          ┌─ dbt: DQD data-quality tests ─► Dagster asset checks
   │  raw CSV                                      │
   ▼                          dbt (staging→OMOP)   │
 DuckDB ──────────────────────────────────────────┼─► OMOP CDM ──► RWE marts ──┐
   ▲  synthea_raw schema                           │   (37 tables)  cohort /     │
   │                                               │                LoT / survival│
 rwe.load_raw  (at-scale population)               └─ lifelines KM ◄─────────────┘
                                                                                  │
 structuring/ : Claude concept-linking vs lexical baseline ──────────────────────┼─► exports/data/*.json
                                                          orchestrated by Dagster ┘
```

## What this demonstrates

| Capability | Where |
|---|---|
| EHR → **OMOP CDM** modeling in **dbt** (SQL) | `transform/models/` (built on [OHDSI/dbt-synthea](https://github.com/OHDSI/dbt-synthea)) |
| **Data validation & observability** (OHDSI DQD: completeness / conformance / plausibility) | `transform` dbt tests + `rwe/dq.py` |
| **Dagster** orchestration; dbt tests as **asset checks** | `orchestration/definitions.py` |
| Longitudinal **cohort** construction + index dates | `models/rwe/rwe_cohort_lung_cancer.sql` |
| **Treatment patterns** & **line-of-therapy** (gap-based) | `models/rwe/rwe_line_of_therapy.sql` |
| **Time-to-event** (Kaplan-Meier, log-rank) | `rwe/survival.py` |
| Disease **epidemiology** (prevalence) | `models/rwe/rwe_prevalence.sql` |
| **Generative-AI** data structuring + evaluation | `structuring/` |
| **Snowflake** parity | `transform/profiles.yml` + below |

## Quickstart

```bash
uv sync                       # Python 3.12 env + editable install
cd transform && uv run dbt deps --profiles-dir . && cd ..

# Reproducible core (no Java, no network): OMOP CDM + 1,600+ data-quality tests
make etl test

# Analytics half: generate a population, then build cohort / LoT / survival marts
make synthea POP=20000        # needs JDK 17 (`brew install openjdk@17`)
make load analyze

# LLM concept-linking (optional; reads ANTHROPIC_API_KEY or ~/.authinfo)
make structuring

# The whole thing as a Dagster asset graph
make dagster                  # open http://localhost:3000
```

`make pipeline` materializes the entire graph headlessly.

## Results (20,000-patient population, seed 20250528)

- **Cohort:** 205 confirmed lung-cancer patients (173 NSCLC, 32 SCLC), mean age ~61.
- **Treatment patterns:** NSCLC → **Cisplatin + Paclitaxel**; SCLC → **Cisplatin + Etoposide**
  (textbook platinum doublets), derived purely from RxNorm codes scoped by diagnosis.
- **Line of therapy:** the gap-based (≥90-day) line logic resolves to a single line for
  ~100% of patients — Synthea models one continuous regimen, so there is no 2L/3L switching
  to find. The logic is the real machinery you'd run on EHR/claims; here it honestly reports
  that the *synthetic* cohort collapses to 1L.
- **Survival:** median overall survival ~1,330–1,390 days; the SCLC/NSCLC log-rank difference
  is not significant (synthetic mortality doesn't reproduce the real prognostic gap).
- **Data quality:** 1,601 dbt tests pass (969 attached to OMOP clinical tables across
  completeness / conformance / plausibility).
- **Concept linking:** on 31 curated free-text phrases (abbreviations, brand names, typos),
  the lexical baseline gets **42%**; Claude Haiku 4.5 gets **100%**.

> These are **synthetic** results. The point is the pipeline and the methods, not clinical
> findings — and naming where synthetic data falls short (no line switching, no survival gap)
> is itself part of doing RWE responsibly.

## Data sourcing & reproducibility

- The **OMOP ETL + data-quality** layer uses dbt-synthea's bundled 27-patient sample and a
  vocabulary subset — it runs anywhere with zero downloads (this is what CI exercises).
- The **RWE analytics** run on a larger population you generate locally with Synthea (seeded,
  so it's reproducible). The cohort logic works off Synthea's own SNOMED/RxNorm **source
  codes** via auditable concept-set seeds (`transform/seeds/rwe/`), so the full OMOP standard
  vocabulary (Athena) is not required. On real EHR/claims you'd map to standard concepts using
  the full vocabulary; the concept-set pattern shown here is the same idea at source-code level.
- Only small **aggregate** artifacts are committed (`exports/data/`); no patient-level data.

## Running on Snowflake

The pipeline is warehouse-agnostic. DuckDB is the default; to target Snowflake:

```bash
uv pip install dbt-snowflake
export DBT_TARGET=snowflake
export SNOWFLAKE_ACCOUNT=... SNOWFLAKE_USER=... SNOWFLAKE_PASSWORD=... \
       SNOWFLAKE_ROLE=TRANSFORMER SNOWFLAKE_WAREHOUSE=TRANSFORMING SNOWFLAKE_DATABASE=OMOP
cd transform && uv run dbt build --profiles-dir .
```

The dbt models are standard SQL; `transform/profiles.yml` already defines both targets and
Dagster reads `DBT_TARGET`. (The Snowflake target is documented but not exercised in CI — no
live account is needed to run this repo.) A couple of dbt-synthea macros are DuckDB/Postgres
flavored and may need small tweaks on Snowflake.

## Layout

```
synthea/        Synthea generation (run_synthea.sh) — jar/output not committed
transform/      dbt project: OMOP ETL (vendored from OHDSI/dbt-synthea) + models/rwe/ marts
rwe/            load_raw, survival (lifelines KM), dq (DQD rollup), export
structuring/    LLM concept-linking + evaluation harness
orchestration/  Dagster definitions (assets, dbt assets, asset checks)
exports/data/   committed aggregate results consumed by the blog/README
tests/          pytest smoke tests
```

## Credits

The OMOP ETL (`transform/models/{staging,intermediate,omop}`, macros, vocabulary seeds) is
vendored from [**OHDSI/dbt-synthea**](https://github.com/OHDSI/dbt-synthea) (Apache-2.0); see
`transform/UPSTREAM.md`. This repository adds the Dagster orchestration, the data-quality
observability rollup, the oncology RWE marts and analyses, and the generative-AI structuring
step. Licensed under Apache-2.0.
