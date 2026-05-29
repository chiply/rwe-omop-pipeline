-- Line-of-therapy derivation via the standard gap-based rule: consecutive
-- antineoplastic administrations belong to the same line until a gap of >= 90 days,
-- which opens a new line. The regimen is the set of distinct ingredients in the line.
--
-- NOTE on synthetic data: Synthea models lung-cancer treatment as a single
-- continuous regimen, so in practice almost every patient resolves to one line here.
-- The logic below is the real machinery you would run on EHR/claims data, where
-- 2L/3L switching is common; this model is what surfaces that the *synthetic* cohort
-- collapses to 1L. See the project README.
{% set gap_days = 90 %}

with admin as (
    select
        m.patient as person_id,
        cast(m.start as date) as admin_date,
        a.ingredient
    from {{ source('synthea_raw', 'medications') }} m
    inner join {{ ref('concept_set_antineoplastic') }} a
        on cast(m.code as varchar) = a.rxnorm_code
    where cast(m.reasoncode as varchar) in (select snomed_code from {{ ref('concept_set_lung_cancer') }})
),

gapped as (
    select
        person_id,
        admin_date,
        ingredient,
        date_diff(
            'day',
            lag(admin_date) over (partition by person_id order by admin_date),
            admin_date
        ) as gap_days
    from admin
),

lined as (
    select
        person_id,
        admin_date,
        ingredient,
        sum(case when gap_days is null or gap_days >= {{ gap_days }} then 1 else 0 end)
            over (partition by person_id order by admin_date
                  rows between unbounded preceding and current row) as line_number
    from gapped
),

line_window as (
    select
        person_id,
        line_number,
        min(admin_date) as line_start,
        max(admin_date) as line_end,
        count(*) as n_admin
    from lined
    group by person_id, line_number
),

line_regimen as (
    select
        person_id,
        line_number,
        string_agg(ingredient, ' + ' order by ingredient) as regimen
    from (select distinct person_id, line_number, ingredient from lined)
    group by person_id, line_number
)

select
    w.person_id,
    w.line_number,
    r.regimen,
    w.line_start,
    w.line_end,
    date_diff('day', w.line_start, w.line_end) as line_duration_days,
    w.n_admin
from line_window w
inner join line_regimen r
    on w.person_id = r.person_id and w.line_number = r.line_number
