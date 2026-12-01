from typing import Annotated

from fastapi import APIRouter, Depends, Query

from services.api.app.queries import compare as queries
from services.api.app.schemas.compare import Comparison, Dataset
from services.common.database import DatabaseConnection, get_connection

router = APIRouter()
DB = Annotated[DatabaseConnection, Depends(get_connection)]


@router.get("/api/v1/analytics/compare", response_model=Comparison)
def compare_roles(
    connection: DB,
    role_a: Annotated[str, Query(min_length=1, max_length=100)],
    role_b: Annotated[str, Query(min_length=1, max_length=100)],
    dataset: Dataset = "observed",
) -> Comparison:
    return queries.compare(connection, role_a, role_b, dataset)
