"""Patient endpoints: list and summary."""
import uuid
from datetime import date
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import text

from api.access import Caller, check_own_record, get_caller, require_roles
from pipeline.timeutil import now_utc
from api.common import ERRORS
from api.database import engine
from api.types import UTCDateTime

router = APIRouter(prefix="/patients", tags=["Patients"])


# ---------------------------------------------------------------------
# Response models
# ---------------------------------------------------------------------

class PatientListItem(BaseModel):
    patient_id: str
    family_name: str
    given_name: str
    middle_name: str | None
    gender: str
    birth_date: date
    deceased: bool


class PatientList(BaseModel):
    total: int
    limit: int
    offset: int
    items: list[PatientListItem]


class ActiveCondition(BaseModel):
    condition_id: str
    code: str
    code_system: str
    code_display: str | None
    onset_datetime: UTCDateTime | None


class PatientSummary(BaseModel):
    patient_id: str
    family_name: str
    given_name: str
    middle_name: str | None
    suffix: str | None
    gender: str
    birth_date: date
    deceased_datetime: UTCDateTime | None
    language_code: str | None
    street: str | None
    city: str | None
    state: str | None
    postal_code: str | None
    country: str | None
    phone: str | None
    mrn: str | None
    source: str
    active_conditions: list[ActiveCondition]

class PatientCreate(BaseModel):
    """What a data manager sends to register a patient. The id, source and
    traceability columns are set by the server."""
    model_config = ConfigDict(
        extra="forbid",  # refuse patient_id, source, creator... sent by the client
        json_schema_extra={"examples": [{
            "family_name": "Santos",
            "given_name": "Maria Clara",
            "middle_name": "Reyes",
            "gender": "female",
            "birth_date": "1990-05-14",
            "language_code": "tl",
            "city": "Lille",
            "country": "FR",
        }]},
    )

    # Required identity fields; maximum lengths match the database columns
    family_name: str = Field(max_length=100)
    given_name: str = Field(max_length=200, description="All given names, separated by spaces")
    middle_name: str | None = Field(None, max_length=100,
                                    description="Legal middle name, as on identity documents")
    suffix: str | None = Field(None, max_length=20)
    gender: Literal["male", "female", "other", "unknown"] = Field(
        description="Administrative gender (FHIR value set)")
    birth_date: date

    # Optional contact and administrative details
    language_code: str | None = Field(None, max_length=35, description="BCP-47 code, e.g. fr, en-US")
    street: str | None = Field(None, max_length=255)
    city: str | None = Field(None, max_length=100)
    state: str | None = Field(None, max_length=100)
    postal_code: str | None = Field(None, max_length=20)
    country: str | None = Field(None, max_length=10)
    phone: str | None = Field(None, max_length=30)
    mrn: str | None = Field(None, max_length=64, description="Medical record number")

    @field_validator("family_name", "given_name")
    @classmethod
    def not_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("must not be empty or blank")
        return value

    @field_validator("birth_date")
    @classmethod
    def not_in_future(cls, value: date) -> date:
        if value > date.today():
            raise ValueError("birth date cannot be in the future")
        return value

# ---------------------------------------------------------------------
# Endpoints
# ---------------------------------------------------------------------

@router.get(
    "",
    response_model=PatientList,
    summary="List patients",
    description="Paginated list of patients, ordered by name. "
                "Allowed roles: clinician, data_manager.",
    responses=ERRORS,
)
def list_patients(
    caller: Annotated[Caller, Depends(require_roles("clinician", "data_manager"))],
    limit: Annotated[int, Query(ge=1, le=500, description="Number of patients per page (1 to 500)")] = 50,
    offset: Annotated[int, Query(ge=0, description="Number of patients to skip")] = 0,
):
    with engine.connect() as conn:
        total = conn.execute(text("SELECT COUNT(*) FROM patient")).scalar()
        rows = conn.execute(
            text("SELECT patient_id, family_name, given_name, middle_name, gender, birth_date, "
                 "deceased_datetime FROM patient "
                 "ORDER BY family_name, given_name, patient_id LIMIT :limit OFFSET :offset"),
            {"limit": limit, "offset": offset},
        ).mappings().all()

    items = [
        PatientListItem(
            patient_id=r["patient_id"], family_name=r["family_name"], given_name=r["given_name"],
            middle_name=r["middle_name"], gender=r["gender"], birth_date=r["birth_date"],
            deceased=r["deceased_datetime"] is not None,
        )
        for r in rows
    ]
    return PatientList(total=total, limit=limit, offset=offset, items=items)


@router.get(
    "/{patient_id}",
    response_model=PatientSummary,
    summary="Patient summary",
    description="Identity, contact details and active conditions of one patient. "
                "Allowed roles: clinician, data_manager, and patient (own record only).",
    responses={**ERRORS, 404: {"description": "Patient not found"}},
)
def get_patient(
    patient_id: str,
    caller: Annotated[Caller, Depends(get_caller)],
):
    check_own_record(caller, patient_id)  # before existence: patients cannot probe ids

    with engine.connect() as conn:
        patient = conn.execute(
            text("SELECT patient_id, family_name, given_name, middle_name, suffix, gender, birth_date, "
                 "deceased_datetime, language_code, street, city, state, postal_code, country, "
                 "phone, mrn, source FROM patient WHERE patient_id = :id"),
            {"id": patient_id},
        ).mappings().first()
        if patient is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Patient not found")

        conditions = conn.execute(
            text("SELECT condition_id, code, code_system, code_display, onset_datetime "
                 "FROM patient_condition "
                 "WHERE patient_id = :id AND clinical_status = 'active' ORDER BY onset_datetime"),
            {"id": patient_id},
        ).mappings().all()

    return PatientSummary(
        **patient,
        active_conditions=[ActiveCondition(**c) for c in conditions],
    )

@router.post(
    "",
    response_model=PatientSummary,
    status_code=status.HTTP_201_CREATED,
    summary="Register a patient",
    description="Registers a new patient. The server generates the patient_id (UUID) and records "
                "source 'api', who registered the patient, with which role, and when (UTC). "
                "Allowed role: data_manager.",
    responses={**ERRORS,
               422: {"description": "Invalid patient: missing or blank required field, gender "
                                    "outside the FHIR value set, birth date in the future, value "
                                    "too long, or unknown fields"}},
)
def create_patient(
    body: PatientCreate,
    caller: Annotated[Caller, Depends(require_roles("data_manager"))],
):
    patient_id = str(uuid.uuid4())
    row = {
        "patient_id": patient_id,
        **body.model_dump(),
        "source": "api",
        "creator": caller.user_id,
        "creator_role": caller.role,
        "creation_datetime": now_utc(),
    }
    with engine.begin() as conn:
        conn.execute(
            text(f"INSERT INTO patient ({', '.join(row)}) VALUES ({', '.join(':' + c for c in row)})"),
            row,
        )
    # Return the stored record, read back from the database
    return get_patient(patient_id, caller)