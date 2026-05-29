"""Load the raw Synthea CSV export into a DuckDB `synthea_raw` schema.

This is the source for the at-scale RWE analytics (the larger generated
population). It is deliberately separate from the dbt-synthea OMOP ETL, which
runs on the bundled sample + vocabulary subset. Here we keep Synthea's own
SNOMED / RxNorm source codes, which is all the cohort + line-of-therapy logic
needs (see rwe/README and the concept-set seeds).

Usage:
    uv run python -m rwe.load_raw \
        --csv-dir synthea/output/csv \
        --db transform/synthea_omop_etl.duckdb
"""

from __future__ import annotations

import argparse
from pathlib import Path

import duckdb

# Only the tables the oncology RWE analytics needs.
TABLES = ["patients", "conditions", "medications", "encounters", "procedures"]

REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_CSV_DIR = REPO_ROOT / "synthea" / "output" / "csv"
DEFAULT_DB = REPO_ROOT / "transform" / "synthea_omop_etl.duckdb"
SCHEMA = "synthea_raw"


def load(csv_dir: Path, db_path: Path) -> dict[str, int]:
    con = duckdb.connect(str(db_path))
    con.execute(f"create schema if not exists {SCHEMA}")
    counts: dict[str, int] = {}
    for table in TABLES:
        csv = csv_dir / f"{table}.csv"
        if not csv.exists():
            raise FileNotFoundError(f"Missing Synthea export: {csv}")
        con.execute(
            f"create or replace table {SCHEMA}.{table} as "
            f"select * from read_csv_auto('{csv}', header=true, sample_size=-1)"
        )
        counts[table] = con.execute(f"select count(*) from {SCHEMA}.{table}").fetchone()[0]
    con.close()
    return counts


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--csv-dir", type=Path, default=DEFAULT_CSV_DIR)
    ap.add_argument("--db", type=Path, default=DEFAULT_DB)
    args = ap.parse_args()
    counts = load(args.csv_dir, args.db)
    for table, n in counts.items():
        print(f"  {SCHEMA}.{table}: {n:,} rows")


if __name__ == "__main__":
    main()
