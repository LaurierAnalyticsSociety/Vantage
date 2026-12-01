from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict

Dataset = Literal["observed", "synthetic"]


class Model(BaseModel):
    model_config = ConfigDict(extra="ignore")


class RoleRef(Model):
    slug: str
    name: str


class SkillStat(Model):
    slug: str
    name: str
    category: str
    posting_count: int
    percent: float | None


class SharedSkill(Model):
    slug: str
    name: str
    category: str
    role_a_count: int
    role_a_percent: float | None
    role_b_count: int
    role_b_percent: float | None


class ProvinceStat(Model):
    province: str | None  # None means unknown
    posting_count: int
    percent: float | None


class SalaryCoverage(Model):
    reported_count: int
    missing_count: int
    coverage_percent: float | None


class RoleCohort(Model):
    role: RoleRef
    posting_count: int
    source_count: int
    skills: list[SkillStat]
    provinces: list[ProvinceStat]
    salary: SalaryCoverage
    first_seen_at: datetime | None
    last_seen_at: datetime | None
    earliest_posted_at: datetime | None
    latest_posted_at: datetime | None


class Comparison(Model):
    dataset: Dataset
    is_synthetic: bool
    as_of: datetime
    dataset_source_count: int
    latest_source_refresh: datetime | None
    role_a: RoleCohort
    role_b: RoleCohort
    shared_skills: list[SharedSkill]
    unique_to_a: list[SkillStat]
    unique_to_b: list[SkillStat]
    notice: str
