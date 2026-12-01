from collections.abc import Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

pytestmark = pytest.mark.database

ANALYST = "data-analyst"  # replace with your analyst role slug
DEVELOPER = "software-developer"
URL = "/api/v1/analytics/compare"


@pytest.fixture
def client(isolated_database_url: str) -> Iterator[TestClient]:
    from services.api.app.main import create_app
    from services.common.settings import Settings

    settings = Settings.model_construct(
        database_url=SecretStr(isolated_database_url), app_env="test"
    )
    with TestClient(create_app(settings)) as session:
        yield session


def get_compare(client: TestClient, role_a: str, role_b: str, dataset: str = "synthetic") -> Any:
    return client.get(URL, params={"role_a": role_a, "role_b": role_b, "dataset": dataset})


def skill_percent(cohort: dict[str, Any], name: str) -> float | None:
    for skill in cohort["skills"]:
        if skill["name"] == name:
            return float(skill["percent"])
    return None


def test_demo_counts(client: TestClient) -> None:
    response = get_compare(client, ANALYST, DEVELOPER)
    assert response.status_code == 200
    body = response.json()
    assert body["is_synthetic"] is True
    assert body["role_a"]["posting_count"] == 2
    assert body["role_b"]["posting_count"] == 2
    assert skill_percent(body["role_a"], "SQL") == 100.0
    assert skill_percent(body["role_b"], "SQL") == 50.0


def test_province_counts_match_total(client: TestClient) -> None:
    body = get_compare(client, ANALYST, DEVELOPER).json()
    for key in ("role_a", "role_b"):
        cohort = body[key]
        provinces = cohort["provinces"]
        assert sum(p["posting_count"] for p in provinces) == cohort["posting_count"]


@pytest.mark.parametrize(
    ("role_a", "role_b", "dataset"),
    [
        (DEVELOPER, DEVELOPER, "synthetic"),
        (DEVELOPER, "not-a-real-role", "synthetic"),
        (DEVELOPER, ANALYST, "teleportation"),
    ],
)
def test_invalid_selections_are_rejected(
    client: TestClient, role_a: str, role_b: str, dataset: str
) -> None:
    assert get_compare(client, role_a, role_b, dataset).status_code == 422


def test_missing_role_is_rejected(client: TestClient) -> None:
    assert client.get(URL, params={"role_a": DEVELOPER}).status_code == 422


def test_dataset_without_postings_returns_empty_cohorts(client: TestClient) -> None:
    response = get_compare(client, ANALYST, DEVELOPER, "observed")
    assert response.status_code == 200
    body = response.json()
    for key in ("role_a", "role_b"):
        cohort = body[key]
        assert cohort["posting_count"] == 0
        assert cohort["skills"] == []
        assert cohort["provinces"] == []
        assert cohort["salary"]["coverage_percent"] is None
    assert body["shared_skills"] == []


def test_synthetic_postings_do_not_leak_into_observed(client: TestClient) -> None:
    synthetic = get_compare(client, ANALYST, DEVELOPER, "synthetic").json()
    observed = get_compare(client, ANALYST, DEVELOPER, "observed").json()
    assert synthetic["role_a"]["posting_count"] > 0
    assert observed["role_a"]["posting_count"] == 0
