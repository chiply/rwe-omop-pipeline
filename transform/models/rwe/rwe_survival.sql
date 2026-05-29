-- Survival analysis input: time from index (first confirmed diagnosis) to death,
-- right-censored at last healthcare activity for patients still alive.
-- Consumed by rwe.survival (lifelines Kaplan-Meier).
select
    person_id,
    cancer_subtype,
    index_date,
    observation_end_date,
    died as event_observed,
    date_diff('day', index_date, observation_end_date) as survival_days,
    has_systemic_therapy
from {{ ref('rwe_cohort_lung_cancer') }}
where observation_end_date >= index_date
