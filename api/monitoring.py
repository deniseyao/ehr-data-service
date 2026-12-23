"""Monitoring endpoints for the data manager: ingestion runs and data
quality issues.

The brief makes the data manager responsible for running the pipeline and
monitoring data quality. The pipeline records every run in ingestion_run
and every problem in data_quality_issue; these endpoints expose them,
read-only. Data manager only: issue details can contain patient data
(e.g. a changed value).
"""
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel
from sqlalchemy import bindparam, text

from api.access import Caller, require_roles
from api.common import ERRORS, Limit, Offset
from api.database import engine
from api.types import UTCDateTime

router = APIRouter(prefix="/ingestion-runs", tags=["Monitoring"])

DataManager = Annotated[Caller, Depends(require_roles("data_manager"))]

# The issue types allowed by chk_issue_type in schema.sql
IssueType = Literal["parse_error", "rejected_missing_field", "unexpected_value",
                    "unsupported_shape", "patient_mismatch", "changed_resource",
                    "missing_reference"]


# ---------------------------------------------------------------------
# Response models
# ---------------------------------------------------------------------

class IngestionRun(BaseModel):
    run_id: int
    run_by: str
    run_by_role: str
    source_name: str | None
    started_datetime: UTCDateTime
    finished_datetime: UTCDateTime | None
    status: str
    files_read: int | None
    issues_by_type: dict[str, int]


class IngestionRunPage(BaseModel):
    total: int
    limit: int
    offset: int
    items: list[IngestionRun]


class DataQualityIssue(BaseModel):
    issue_id: int
    source_file: str | None
    resource_type: str | None
    resource_id: str | None
    issue_type: str
    details: str | None
    detected_datetime: UTCDateTime


class DataQualityIssuePage(BaseModel):
    total: int
    limit: int
    offset: int
    items: list[DataQualityIssue]


RUN_COLUMNS = ", ".join(f for f in IngestionRun.model_fields if f != "issues_by_type")
ISSUE_COLUMNS = ", ".join(DataQualityIssue.model_fields)


# ---------------------------------------------------------------------
# Endpoints
# ---------------------------------------------------------------------

@router.get(
    "",
    response_model=IngestionRunPage,
    summary="Ingestion runs",
    description="Every run of the ingestion pipeline, most recent first: who ran it, when, "
                "its outcome, the number of files read, and the number of data quality "
                "issues by type. Allowed role: data_manager.",
    responses=ERRORS,
)
def list_runs(caller: DataManager, limit: Limit = 50, offset: Offset = 0):
    with engine.connect() as conn:
        total = conn.execute(text("SELECT COUNT(*) FROM ingestion_run")).scalar()
        rows = conn.execute(
            text(f"SELECT {RUN_COLUMNS} FROM ingestion_run "
                 "ORDER BY run_id DESC LIMIT :limit OFFSET :offset"),
            {"limit": limit, "offset": offset},
        ).mappings().all()

        # Issue counts for the runs on this page, in one query
        counts = {}
        run_ids = [r["run_id"] for r in rows]
        if run_ids:
            for c in conn.execute(
                text("SELECT run_id, issue_type, COUNT(*) AS n FROM data_quality_issue "
                     "WHERE run_id IN :ids GROUP BY run_id, issue_type"
                     ).bindparams(bindparam("ids", expanding=True)),
                {"ids": run_ids},
            ).mappings():
                counts.setdefault(c["run_id"], {})[c["issue_type"]] = c["n"]

    items = [IngestionRun(**r, issues_by_type=counts.get(r["run_id"], {})) for r in rows]
    return IngestionRunPage(total=total, limit=limit, offset=offset, items=items)


@router.get(
    "/{run_id}/issues",
    response_model=DataQualityIssuePage,
    summary="Data quality issues of a run",
    description="The data quality issues found by one ingestion run, in the order they were "
                "found, optionally filtered by type. Allowed role: data_manager.",
    responses={**ERRORS, 404: {"description": "Ingestion run not found"}},
)
def list_issues(
    run_id: int,
    caller: DataManager,
    issue_type: Annotated[IssueType | None, Query(description="Only issues of this type")] = None,
    limit: Limit = 50,
    offset: Offset = 0,
):
    where = "run_id = :run_id"
    params = {"run_id": run_id}
    if issue_type:
        where += " AND issue_type = :issue_type"
        params["issue_type"] = issue_type

    with engine.connect() as conn:
        found = conn.execute(
            text("SELECT 1 FROM ingestion_run WHERE run_id = :run_id"), {"run_id": run_id}
        ).first()
        if found is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Ingestion run not found")
        total = conn.execute(text(f"SELECT COUNT(*) FROM data_quality_issue WHERE {where}"),
                             params).scalar()
        rows = conn.execute(
            text(f"SELECT {ISSUE_COLUMNS} FROM data_quality_issue WHERE {where} "
                 "ORDER BY issue_id LIMIT :limit OFFSET :offset"),
            {**params, "limit": limit, "offset": offset},
        ).mappings().all()
    return DataQualityIssuePage(total=total, limit=limit, offset=offset,
                                items=[DataQualityIssue(**r) for r in rows])
