from fastapi import HTTPException

from services.api.app.schemas.compare import (
    Comparison,
    Dataset,
    ProvinceStat,
    RoleCohort,
    RoleRef,
    SalaryCoverage,
    SharedSkill,
    SkillStat,
)
from services.common.database import DatabaseConnection

COHORT = """
from vantage.jobs j
join vantage.job_sources s on s.id = j.source_id
join vantage.job_roles r on r.id = j.role_id
where j.status = 'active' and s.is_synthetic = %s and r.slug = %s
"""
SALARY_REPORTED = (
    "(coalesce(btrim(j.salary_raw), '') <> '' "
    "or j.salary_min is not null or j.salary_max is not null)"
)


def percent(count: int, denominator: int) -> float | None:
    return round(100 * count / denominator, 1) if denominator else None


def get_role(connection: DatabaseConnection, slug: str) -> RoleRef:
    row = connection.execute(
        "select slug, name from vantage.job_roles where slug = %s", (slug,)
    ).fetchone()
    if row is None:
        raise HTTPException(422, "Unknown role selection.")
    return RoleRef.model_validate(row)


def cohort(connection: DatabaseConnection, role: RoleRef, synthetic: bool) -> RoleCohort:
    params = (synthetic, role.slug)
    totals = connection.execute(
        f"""select count(distinct j.id) as posting_count,
        count(distinct j.id) filter (where {SALARY_REPORTED}) as reported,
        count(distinct j.source_id) as source_count,
        min(j.first_seen_at) as first_seen_at, max(j.last_seen_at) as last_seen_at,
        min(j.posted_at) as earliest_posted_at, max(j.posted_at) as latest_posted_at
        {COHORT}""",
        params,
    ).fetchone()
    assert totals is not None
    total = totals["posting_count"]
    skill_rows = connection.execute(
        """select sk.slug, sk.name, sk.category,
        count(distinct js.job_id) as posting_count
        from vantage.job_skills js
        join vantage.skills sk on sk.id = js.skill_id
        join vantage.jobs j on j.id = js.job_id
        join vantage.job_sources s on s.id = j.source_id
        join vantage.job_roles r on r.id = j.role_id
        where j.status = 'active' and s.is_synthetic = %s and r.slug = %s
        group by sk.id, sk.slug, sk.name, sk.category
        order by posting_count desc, sk.name""",
        params,
    ).fetchall()
    province_rows = connection.execute(
        f"""select nullif(btrim(j.province), '') as province,
        count(distinct j.id) as posting_count
        {COHORT}
        group by 1 order by posting_count desc, province nulls last""",
        params,
    ).fetchall()
    return RoleCohort(
        role=role,
        posting_count=total,
        source_count=totals["source_count"],
        skills=[
            SkillStat(**row, percent=percent(row["posting_count"], total)) for row in skill_rows
        ],
        provinces=[
            ProvinceStat(**row, percent=percent(row["posting_count"], total))
            for row in province_rows
        ],
        salary=SalaryCoverage(
            reported_count=totals["reported"],
            missing_count=total - totals["reported"],
            coverage_percent=percent(totals["reported"], total),
        ),
        first_seen_at=totals["first_seen_at"],
        last_seen_at=totals["last_seen_at"],
        earliest_posted_at=totals["earliest_posted_at"],
        latest_posted_at=totals["latest_posted_at"],
    )


def compare(
    connection: DatabaseConnection, role_a: str, role_b: str, dataset: Dataset
) -> Comparison:
    if role_a == role_b:
        raise HTTPException(422, "Choose two different roles.")
    ref_a = get_role(connection, role_a)
    ref_b = get_role(connection, role_b)
    synthetic = dataset == "synthetic"
    meta = connection.execute(
        """select count(*) as source_count, max(last_success_at) as latest_refresh,
        now() as as_of from vantage.job_sources where is_synthetic = %s""",
        (synthetic,),
    ).fetchone()
    assert meta is not None
    a = cohort(connection, ref_a, synthetic)
    b = cohort(connection, ref_b, synthetic)
    # Shared/unique use each role's COMPLETE skill set (no top-N truncation).
    by_a = {s.slug: s for s in a.skills}
    by_b = {s.slug: s for s in b.skills}
    shared = [
        SharedSkill(
            slug=slug,
            name=by_a[slug].name,
            category=by_a[slug].category,
            role_a_count=by_a[slug].posting_count,
            role_a_percent=by_a[slug].percent,
            role_b_count=by_b[slug].posting_count,
            role_b_percent=by_b[slug].percent,
        )
        for slug in by_a
        if slug in by_b
    ]
    notice = (
        "Synthetic demonstration data. Not real postings or market evidence."
        if synthetic
        else "Observed source coverage only. Percentages use each role's full posting count."
    )
    return Comparison(
        dataset=dataset,
        is_synthetic=synthetic,
        as_of=meta["as_of"],
        dataset_source_count=meta["source_count"],
        latest_source_refresh=meta["latest_refresh"],
        role_a=a,
        role_b=b,
        shared_skills=sorted(shared, key=lambda s: (-s.role_a_count - s.role_b_count, s.name)),
        unique_to_a=[s for s in a.skills if s.slug not in by_b],
        unique_to_b=[s for s in b.skills if s.slug not in by_a],
        notice=notice,
    )
