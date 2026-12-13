"""Comment endpoints: read and add (append-only).

Comments are the only way to "update" a record. They can never be
modified or deleted: there is no route for it, and the ehr_api database
user has no UPDATE or DELETE right.
"""
from datetime import datetime, timezone
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from sqlalchemy import text

from api.access import Caller, check_own_record, get_caller, require_roles
from api.common import ERRORS_WITH_404, Limit, Offset, ensure_patient_exists
from api.database import engine
from api.types import UTCDateTime

router = APIRouter(prefix="/patients", tags=["Comments"])


# ---------------------------------------------------------------------
# Models
# ---------------------------------------------------------------------

class CommentCreate(BaseModel):
    """What a clinician sends. Author, role, time and id are set by the server."""
    model_config = ConfigDict(
        extra="forbid",  # refuse author, comment_datetime... sent by the client
        json_schema_extra={"examples": [
            {"content": "Patient reports feeling better since the last visit."},
            {"content": "Measured after breakfast, not a fasting value.",
             "observation_id": "6c8ce179-a360-44c2-b561-70a6b3e94f46"},
        ]},
    )

    content: str = Field(description="The comment text; must not be blank")
    encounter_id: str | None = Field(None, description="Optional: the encounter this comment is about")
    observation_id: str | None = Field(None, description="Optional: the observation this comment is about")
    condition_id: str | None = Field(None, description="Optional: the condition this comment is about")
    corrects_comment_id: int | None = Field(None, description="Optional: an earlier comment this one corrects")

    @field_validator("content")
    @classmethod
    def not_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("content must not be empty or blank")
        return value

    @model_validator(mode="after")
    def at_most_one_target(self):
        targets = [self.encounter_id, self.observation_id, self.condition_id]
        if sum(t is not None for t in targets) > 1:
            raise ValueError("a comment can refer to at most one of encounter_id, observation_id, condition_id")
        return self


class Comment(BaseModel):
    comment_id: int
    patient_id: str
    encounter_id: str | None
    observation_id: str | None
    condition_id: str | None
    corrects_comment_id: int | None
    author: str
    author_role: str
    comment_datetime: UTCDateTime
    content: str


class CommentPage(BaseModel):
    total: int
    limit: int
    offset: int
    items: list[Comment]


COMMENT_COLUMNS = ", ".join(Comment.model_fields)

# Tables to check each optional reference against
REFERENCES = {
    "encounter_id": ("encounter", "encounter_id"),
    "observation_id": ("observation", "observation_id"),
    "condition_id": ("patient_condition", "condition_id"),
    "corrects_comment_id": ("comment", "comment_id"),
}


def now_utc():
    """Current time in UTC, without timezone, to the millisecond."""
    dt = datetime.now(timezone.utc).replace(tzinfo=None)
    return dt.replace(microsecond=(dt.microsecond // 1000) * 1000)


# ---------------------------------------------------------------------
# Endpoints
# ---------------------------------------------------------------------

@router.get(
    "/{patient_id}/comments",
    response_model=CommentPage,
    summary="Comments on a record",
    description="Comments added to one patient's record, most recent first. "
                "Allowed roles: clinician, data_manager, and patient (own record only).",
    responses=ERRORS_WITH_404,
)
def list_comments(
    patient_id: str,
    caller: Annotated[Caller, Depends(get_caller)],
    limit: Limit = 50,
    offset: Offset = 0,
):
    check_own_record(caller, patient_id)
    with engine.connect() as conn:
        ensure_patient_exists(conn, patient_id)
        total = conn.execute(
            text("SELECT COUNT(*) FROM comment WHERE patient_id = :pid"), {"pid": patient_id}
        ).scalar()
        rows = conn.execute(
            text(f"SELECT {COMMENT_COLUMNS} FROM comment WHERE patient_id = :pid "
                 "ORDER BY comment_datetime DESC, comment_id DESC LIMIT :limit OFFSET :offset"),
            {"pid": patient_id, "limit": limit, "offset": offset},
        ).mappings().all()
    return CommentPage(total=total, limit=limit, offset=offset, items=[Comment(**r) for r in rows])


@router.post(
    "/{patient_id}/comments",
    response_model=Comment,
    status_code=status.HTTP_201_CREATED,
    summary="Add a comment (append-only)",
    description="Adds a comment to one patient's record. The author and role come from the "
                "request headers; the time and id are set by the server. A comment can refer to "
                "at most one encounter, observation or condition of the same patient, and can "
                "correct an earlier comment of the same patient. Comments can never be modified "
                "or deleted. Allowed role: clinician.",
    responses={**ERRORS_WITH_404,
               422: {"description": "Invalid comment: blank content, several references, "
                                    "unknown fields, or a reference not found for this patient"}},
)
def add_comment(
    patient_id: str,
    body: CommentCreate,
    caller: Annotated[Caller, Depends(require_roles("clinician"))],
):
    with engine.begin() as conn:
        ensure_patient_exists(conn, patient_id)

        # Every reference must exist AND belong to this patient. The same message is
        # used in both cases, so the API never reveals what exists in other records.
        for field, (table, key) in REFERENCES.items():
            value = getattr(body, field)
            if value is None:
                continue
            owner = conn.execute(
                text(f"SELECT patient_id FROM {table} WHERE {key} = :value"), {"value": value}
            ).scalar()
            if owner != patient_id:
                raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT,
                                    f"{field} {value} not found for this patient")

        row = {
            "patient_id": patient_id,
            "encounter_id": body.encounter_id,
            "observation_id": body.observation_id,
            "condition_id": body.condition_id,
            "corrects_comment_id": body.corrects_comment_id,
            "author": caller.user_id,
            "author_role": caller.role,
            "comment_datetime": now_utc(),
            "content": body.content,
        }
        result = conn.execute(
            text(f"INSERT INTO comment ({', '.join(row)}) VALUES ({', '.join(':' + c for c in row)})"),
            row,
        )
        created = conn.execute(
            text(f"SELECT {COMMENT_COLUMNS} FROM comment WHERE comment_id = :id"),
            {"id": result.lastrowid},
        ).mappings().first()
    return Comment(**created)