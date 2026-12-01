from typing import TYPE_CHECKING, Any, NamedTuple

import pytest

if TYPE_CHECKING:
    from services.common.database import DatabaseConnection

pytestmark = pytest.mark.database

ROLE_A = "test-role-a"
ROLE_B = "test-role-b"


class Base(NamedTuple):
    company_id: str
    source_id: str
    role_a_id: str
    role_b_id: str


def insert_id(database: "DatabaseConnection", sql: str, params: tuple[Any, ...]) -> str:
    row = database.execute(sql, params).fetchone()
    assert row is not None
    return str(row["id"])


def make_role(database: "DatabaseConnection", slug: str) -> str:
    return insert_id(
        database,
        "insert into vantage.job_roles (slug, name, category) values (%s, %s, 'test') returning id",
        (slug, slug),
    )


def make_skill(database: "DatabaseConnection", slug: str, name: str) -> str:
    return insert_id(
        database,
        "insert into vantage.skills (slug, name, category) values (%s, %s, 'test') returning id",
        (slug, name),
    )


def make_base(database: "DatabaseConnection") -> Base:
    company_id = insert_id(
        database,
        "insert into vantage.companies (name, slug) values ('Test Co', 'test-co') returning id",
        (),
    )
    source_id = insert_id(
        database,
        "insert into vantage.job_sources "
        "(company_id, source_type, base_url, adapter_key, is_synthetic) "
        "values (%s, 'custom_api', 'https://test.example/jobs', 'test', true) returning id",
        (company_id,),
    )
    return Base(
        company_id=company_id,
        source_id=source_id,
        role_a_id=make_role(database, ROLE_A),
        role_b_id=make_role(database, ROLE_B),
    )


def add_job(
    database: "DatabaseConnection",
    base: Base,
    role_id: str,
    key: str,
    *,
    status: str = "active",
    province: str | None = None,
    salary_raw: str | None = None,
    salary_min: int | None = None,
    skills: tuple[str, ...] = (),
) -> None:
    job_id = insert_id(
        database,
        "insert into vantage.jobs (source_id, company_id, source_key, title, source_url, "
        "role_id, status, province, salary_raw, salary_min) "
        "values (%s, %s, %s, 'Test job', %s, %s, %s, %s, %s, %s) returning id",
        (
            base.source_id,
            base.company_id,
            key,
            "https://test.example/jobs/" + key,
            role_id,
            status,
            province,
            salary_raw,
            salary_min,
        ),
    )
    for skill_id in skills:
        database.execute(
            "insert into vantage.job_skills (job_id, skill_id, extraction_version) "
            "values (%s, %s, 'test')",
            (job_id, skill_id),
        )


def test_inactive_postings_are_excluded(database: "DatabaseConnection") -> None:
    from services.api.app.queries.compare import compare

    base = make_base(database)
    sql = make_skill(database, "test-sql", "Test SQL")
    rust = make_skill(database, "test-rust", "Test Rust")
    add_job(database, base, base.role_a_id, "a1", province="Ontario", skills=(sql,))
    add_job(database, base, base.role_a_id, "a2", province="Ontario", skills=(sql,))
    add_job(
        database, base, base.role_a_id, "a3", status="inactive", province="Ontario", skills=(rust,)
    )
    add_job(database, base, base.role_b_id, "b1", province="Ontario", skills=(sql,))

    cohort = compare(database, ROLE_A, ROLE_B, "synthetic").role_a

    assert cohort.posting_count == 2
    assert sum(p.posting_count for p in cohort.provinces) == cohort.posting_count
    assert [s.name for s in cohort.skills] == ["Test SQL"]


def test_role_with_only_inactive_postings_is_empty(database: "DatabaseConnection") -> None:
    from services.api.app.queries.compare import compare

    base = make_base(database)
    add_job(database, base, base.role_a_id, "a1", status="inactive", province="Ontario")
    add_job(database, base, base.role_b_id, "b1", province="Ontario")

    cohort = compare(database, ROLE_A, ROLE_B, "synthetic").role_a

    assert cohort.posting_count == 0
    assert cohort.skills == []
    assert cohort.provinces == []
    assert cohort.salary.coverage_percent is None


def test_missing_skill_province_and_salary_data(database: "DatabaseConnection") -> None:
    from services.api.app.queries.compare import compare

    base = make_base(database)
    sql = make_skill(database, "test-sql", "Test SQL")
    # Has everything.
    add_job(
        database,
        base,
        base.role_a_id,
        "a1",
        province="Ontario",
        salary_min=50000,
        skills=(sql,),
    )
    # Missing skills, province, and salary.
    add_job(database, base, base.role_a_id, "a2")
    # Blank province and blank salary text count as missing.
    add_job(
        database,
        base,
        base.role_a_id,
        "a3",
        province="  ",
        salary_raw="",
        skills=(sql,),
    )
    # Salary text only counts as reported; no skills.
    add_job(database, base, base.role_a_id, "a4", province="Ontario", salary_raw="$60k")
    add_job(database, base, base.role_b_id, "b1")

    cohort = compare(database, ROLE_A, ROLE_B, "synthetic").role_a

    assert cohort.posting_count == 4
    assert [(p.province, p.posting_count) for p in cohort.provinces] == [
        ("Ontario", 2),
        (None, 2),
    ]
    assert cohort.salary.reported_count == 2
    assert cohort.salary.missing_count == 2
    assert cohort.salary.coverage_percent == 50.0
    assert [(s.name, s.posting_count, s.percent) for s in cohort.skills] == [("Test SQL", 2, 50.0)]
