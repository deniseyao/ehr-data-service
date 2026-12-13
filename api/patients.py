"""Patient endpoints: list and summary."""
from datetime import date
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel
from sqlalchemy import text

from api.access import Caller, check_own_record, get_caller, require_roles
from api.database import engine
from api.types import UTCDateTime

router = APIRouter(prefix="/patients", tags=["Patients"])

# Error responses shown in /docs
ERRORS = {
    401: {"description": "Missing X-User-Id or X-User-Role header, or unknown role"},
    403: {"description": "Role not allowed, or a patient asking for another patient's record"},
}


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