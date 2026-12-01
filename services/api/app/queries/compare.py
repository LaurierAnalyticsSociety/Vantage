from typing import Any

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

SALARY_REPORTED = (
    "(coalesce(btrim(j.salary_raw), '') <> '' "
    "or j.salary_min is not null or j.salary_max is not null)"
)

# One query returns every active posting for both roles, with its skills attached,
# so all counts below are computed from the same snapshot.
POSTINGS_SQL = f"""select r.slug as role_slug, j.id, j.source_id,
nullif(btrim(j.province), '') as province,
{SALARY_REPORTED} as salary_reported,
j.first_seen_at, j.last_seen_at, j.posted_at,
coalesce(
    (select json_agg(json_build_object(
        'slug', sk.slug, 'name', sk.name, 'category', sk.category))
     from vantage.job_skills js
     join vantage.skills sk on sk.id = js.skill_id
     where js.job_id = j.id),
    '[]'::json
) as skills
from vantage.jobs j
join vantage.job_sources s on s.id = j.source_id
join vantage.job_roles r on r.id = j.role_id
where j.status = 'active' and s.is_synthetic = %s and r.slug in (%s, %s)"""


def percent(count: int, denominator: int) -> float | None:
    return round(100 * count / denominator, 1) if denominator else None


def earliest(values: list[Any]) -> Any:
    present = [v for v in values if v is not None]
    return min(present) if present else None


def latest(values: list[Any]) -> Any:
    present = [v for v in values if v is not None]
    return max(present) if present else None


def get_role(connection: DatabaseConnection, slug: str) -> RoleRef:
    row = connection.execute(
        "select slug, name from vantage.job_roles where slug = %s", (slug,)
    ).fetchone()
    if row is None:
        raise HTTPException(422, "Unknown role selection.")
    return RoleRef.model_validate(row)


def build_cohort(role: RoleRef, rows: list[dict[str, Any]]) -> RoleCohort:
    total = len(rows)
    reported = sum(1 for row in rows if row["salary_reported"])
    skill_counts: dict[str, dict[str, Any]] = {}
    province_counts: dict[str | None, int] = {}
    for row in rows:
        province_counts[row["province"]] = province_counts.get(row["province"], 0) + 1
        seen: set[str] = set()
        for skill in row["skills"]:
            if skill["slug"] in seen:
                continue
            seen.add(skill["slug"])
            entry = skill_counts.setdefault(skill["slug"], {**skill, "posting_count": 0})
            entry["posting_count"] += 1
    skills = sorted(skill_counts.values(), key=lambda s: (-s["posting_count"], s["name"]))
    provinces = sorted(province_counts.items(), key=lambda p: (-p[1], p[0] is None, p[0] or ""))
    return RoleCohort(
        role=role,
        posting_count=total,
        source_count=len({row["source_id"] for row in rows}),
        skills=[SkillStat(**s, percent=percent(s["posting_count"], total)) for s in skills],
        provinces=[
            ProvinceStat(province=name, posting_count=count, percent=percent(count, total))
            for name, count in provinces
        ],
        salary=SalaryCoverage(
            reported_count=reported,
            missing_count=total - reported,
            coverage_percent=percent(reported, total),
        ),
        first_seen_at=earliest([row["first_seen_at"] for row in rows]),
        last_seen_at=latest([row["last_seen_at"] for row in rows]),
        earliest_posted_at=earliest([row["posted_at"] for row in rows]),
        latest_posted_at=latest([row["posted_at"] for row in rows]),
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
    rows = connection.execute(POSTINGS_SQL, (synthetic, ref_a.slug, ref_b.slug)).fetchall()
    a = build_cohort(ref_a, [row for row in rows if row["role_slug"] == ref_a.slug])
    b = build_cohort(ref_b, [row for row in rows if row["role_slug"] == ref_b.slug])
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
