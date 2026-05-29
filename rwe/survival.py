"""Kaplan-Meier survival from the rwe_survival mart, stratified by cancer subtype.

Censoring and the at-risk bookkeeping are exactly what makes time-to-event analysis
more than a GROUP BY, so this lives in Python (lifelines) rather than SQL.
Returns a tidy structure ready to serialize for the blog's survival chart.
"""

from __future__ import annotations

from pathlib import Path

import duckdb
from lifelines import KaplanMeierFitter
from lifelines.statistics import logrank_test

REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_DB = REPO_ROOT / "transform" / "synthea_omop_etl.duckdb"
RWE_SCHEMA = "dbt_synthea_dev_rwe"


def compute_km(db_path: Path = DEFAULT_DB) -> dict:
    con = duckdb.connect(str(db_path), read_only=True)
    df = con.execute(
        f"""
        select cancer_subtype, survival_days, event_observed
        from {RWE_SCHEMA}.rwe_survival
        where survival_days >= 0
        """
    ).df()
    con.close()

    curves = []
    for subtype in sorted(df["cancer_subtype"].unique()):
        sub = df[df["cancer_subtype"] == subtype]
        kmf = KaplanMeierFitter()
        kmf.fit(sub["survival_days"], event_observed=sub["event_observed"], label=subtype)
        sf = kmf.survival_function_
        ci = kmf.confidence_interval_
        # Survival in years reads better than days on a lung-cancer timescale.
        times_years = [round(t / 365.25, 4) for t in sf.index.tolist()]
        curves.append(
            {
                "subtype": subtype,
                "n": int(len(sub)),
                "events": int(sub["event_observed"].sum()),
                "median_survival_days": _median_survival(kmf),
                "time_years": times_years,
                "survival": [round(float(v), 4) for v in sf[subtype].tolist()],
                "ci_lower": [round(float(v), 4) for v in ci.iloc[:, 0].tolist()],
                "ci_upper": [round(float(v), 4) for v in ci.iloc[:, 1].tolist()],
            }
        )

    # Log-rank test between the two subtypes (if both present).
    logrank_p = None
    subtypes = sorted(df["cancer_subtype"].unique())
    if len(subtypes) == 2:
        a = df[df["cancer_subtype"] == subtypes[0]]
        b = df[df["cancer_subtype"] == subtypes[1]]
        res = logrank_test(
            a["survival_days"], b["survival_days"],
            event_observed_A=a["event_observed"], event_observed_B=b["event_observed"],
        )
        logrank_p = round(float(res.p_value), 6)

    return {"curves": curves, "logrank_p": logrank_p}


def _median_survival(kmf: KaplanMeierFitter) -> float | None:
    m = kmf.median_survival_time_
    if m != m or m == float("inf"):  # NaN or inf -> not reached
        return None
    return round(float(m), 1)


if __name__ == "__main__":
    import json

    print(json.dumps(compute_km(), indent=2)[:1200])
