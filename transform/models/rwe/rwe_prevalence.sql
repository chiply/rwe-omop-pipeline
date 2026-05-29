-- Disease epidemiology context: confirmed lung-cancer prevalence in the source
-- population, by subtype, expressed per 100,000 persons.
with population as (
    select count(*) as n_persons from {{ source('synthea_raw', 'patients') }}
),

cases as (
    select
        cs.subtype,
        count(distinct c.patient) as n_patients
    from {{ source('synthea_raw', 'conditions') }} c
    inner join {{ ref('concept_set_lung_cancer') }} cs
        on cast(c.code as varchar) = cs.snomed_code
    where cs.is_confirmed = true
    group by cs.subtype
)

select
    cases.subtype as cancer_subtype,
    cases.n_patients,
    population.n_persons as population,
    round(100000.0 * cases.n_patients / population.n_persons, 1) as per_100k
from cases
cross join population
order by cases.n_patients desc
