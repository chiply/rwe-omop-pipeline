-- One row per patient with a *confirmed* lung-cancer diagnosis.
-- Index date = first confirmed diagnosis. A patient with any small-cell code is
-- classified SCLC (more aggressive), otherwise NSCLC.
with dx as (
    select
        c.patient as person_id,
        cs.subtype,
        cast(c.start as date) as dx_date
    from {{ source('synthea_raw', 'conditions') }} c
    inner join {{ ref('concept_set_lung_cancer') }} cs
        on cast(c.code as varchar) = cs.snomed_code
    where cs.is_confirmed = true
)

select
    person_id,
    min(dx_date) as index_date,
    case when bool_or(subtype = 'SCLC') then 'SCLC' else 'NSCLC' end as cancer_subtype
from dx
group by person_id
