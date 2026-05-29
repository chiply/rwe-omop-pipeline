-- Longitudinal lung-cancer cohort: one row per patient with demographics, the
-- index (first confirmed diagnosis) date, first-line systemic therapy, mortality,
-- and the observation window used for time-to-event analysis.
with dx as (
    select * from {{ ref('stg_rwe__cohort_dx') }}
),

pat as (
    select
        id,
        cast(birthdate as date) as birth_date,
        cast(deathdate as date) as death_date,
        gender,
        race,
        ethnicity
    from {{ source('synthea_raw', 'patients') }}
),

-- Antineoplastic therapy given *for* lung cancer (scoped by the diagnosis on the
-- prescription's REASONCODE), so we don't pick up the same agents used for other
-- cancers in the population.
tx as (
    select
        m.patient as person_id,
        min(cast(m.start as date)) as first_tx_date,
        count(*) as n_antineoplastic_admin
    from {{ source('synthea_raw', 'medications') }} m
    inner join {{ ref('concept_set_antineoplastic') }} a
        on cast(m.code as varchar) = a.rxnorm_code
    where cast(m.reasoncode as varchar) in (select snomed_code from {{ ref('concept_set_lung_cancer') }})
    group by m.patient
),

-- Last recorded healthcare activity, used to right-censor patients who are alive.
last_activity as (
    select
        patient as person_id,
        max(cast(start as date)) as last_seen_date
    from {{ source('synthea_raw', 'encounters') }}
    group by patient
)

select
    dx.person_id,
    dx.cancer_subtype,
    dx.index_date,
    p.gender,
    p.race,
    p.ethnicity,
    date_diff('year', p.birth_date, dx.index_date) as age_at_dx,
    p.death_date,
    (p.death_date is not null) as died,
    coalesce(p.death_date, la.last_seen_date) as observation_end_date,
    (tx.person_id is not null) as has_systemic_therapy,
    tx.first_tx_date,
    date_diff('day', dx.index_date, tx.first_tx_date) as days_dx_to_treatment,
    coalesce(tx.n_antineoplastic_admin, 0) as n_antineoplastic_admin
from dx
inner join pat p on p.id = dx.person_id
left join tx on tx.person_id = dx.person_id
left join last_activity la on la.person_id = dx.person_id
