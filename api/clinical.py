"""Clinical data endpoints: encounters, observations, conditions.

Allowed roles: clinician, data_manager, and patient (own record only).
Records are returned most recent first, paginated with limit and offset.
"""
from typing import Annotated

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel
from sqlalchemy import bindparam, text

from api.access import RECORD_READERS, Caller, check_own_record, require_roles
from api.common import ERRORS_WITH_404, Limit, Offset, ensure_patient_exists
from api.database import engine
from api.types import UTCDateTime

router = APIRouter(prefix="/patients", tags=["Clinical data"])


# ---------------------------------------------------------------------
# Response models
# ---------------------------------------------------------------------

class Encounter(BaseModel):
    encounter_id: str
    status: str
    class_code: str
    class_system: str | None
    type_code: str | None
    type_system: str | None
    type_display: str | None
    start_datetime: UTCDateTime | None
    end_datetime: UTCDateTime | None
    reason_code: str | None
    reason_system: str | None
    reason_display: str | None
    discharge_code: str | None
    discharge_system: str | None
    discharge_display: str | None


class EncounterPage(BaseModel):
    total: int
    limit: int
    offset: int
    items: list[Encounter]


class Component(BaseModel):
    component_code: str
    component_system: str
    component_display: str | None
    value_numeric: float | None
    value_unit: str | None
    value_unit_code: str | None
    value_unit_system: str | None


class Observation(BaseModel):
    observation_id: str
    encounter_id: str | None
    status: str
    category_code: str | None
    category_system: str | None
    category_display: str | None
    code: str
    code_system: str
    code_display: str | None
    effective_datetime: UTCDateTime | None
    issued_datetime: UTCDateTime | None
    value_type: str
    value_numeric: float | None
    value_unit: str | None
    value_unit_code: str | None
    value_unit_system: str | None
    value_code: str | None
    value_system: str | None
    value_display: str | None
    value_string: str | None
    components: list[Component] = []


class ObservationPage(BaseModel):
    total: int
    limit: int
    offset: int
    items: list[Observation]


class Condition(BaseModel):
    condition_id: str
    encounter_id: str | None
    code: str
    code_system: str
    code_display: str | None
    clinical_status: str | None
    verification_status: str | None
    onset_datetime: UTCDateTime | None
    abatement_datetime: UTCDateTime | None
    recorded_datetime: UTCDateTime | None


class ConditionPage(BaseModel):
    total: int
    limit: int
    offset: int
    items: list[Condition]


# ---------------------------------------------------------------------
# Endpoints
# ---------------------------------------------------------------------

ENCOUNTER_COLUMNS = ", ".join(Encounter.model_fields)
CONDITION_COLUMNS = ", ".join(Condition.model_fields)
OBSERVATION_COLUMNS = ", ".join(f for f in Observation.model_fields if f != "components")
COMPONENT_COLUMNS = ", ".join(Component.model_fields)


@router.get(
    "/{patient_id}/encounters",
    response_model=EncounterPage,
    summary="Encounters of a patient",
    description="Visits and stays of one patient, most recent first. "
                "Allowed roles: clinician, data_manager, and patient (own record only).",
    responses=ERRORS_WITH_404,
)
def list_encounters(
    patient_id: str,
    caller: Annotated[Caller, Depends(require_roles(*RECORD_READERS))],
    limit: Limit = 50,
    offset: Offset = 0,
):
    check_own_record(caller, patient_id)
    with engine.connect() as conn:
        ensure_patient_exists(conn, patient_id)
        total = conn.execute(
            text("SELECT COUNT(*) FROM encounter WHERE patient_id = :pid"), {"pid": patient_id}
        ).scalar()
        rows = conn.execute(
            text(f"SELECT {ENCOUNTER_COLUMNS} FROM encounter WHERE patient_id = :pid "
                 "ORDER BY start_datetime DESC, encounter_id LIMIT :limit OFFSET :offset"),
            {"pid": patient_id, "limit": limit, "offset": offset},
        ).mappings().all()
    return EncounterPage(total=total, limit=limit, offset=offset,
                         items=[Encounter(**r) for r in rows])


@router.get(
    "/{patient_id}/observations",
    response_model=ObservationPage,
    summary="Observations of a patient",
    description="Measurements and results of one patient, most recent first, each with its "
                "components (e.g. systolic and diastolic blood pressure). "
                "Optional filter by LOINC code: matches the observation code or any of its "
                "component codes (e.g. 8480-6 finds blood pressure readings by their systolic "
                "component). Allowed roles: clinician, data_manager, and patient (own record only).",
    responses=ERRORS_WITH_404,
)
def list_observations(
    patient_id: str,
    caller: Annotated[Caller, Depends(require_roles(*RECORD_READERS))],
    code: Annotated[str | None, Query(description="LOINC code, e.g. 8302-2 (body height)")] = None,
    limit: Limit = 50,
    offset: Offset = 0,
):
    check_own_record(caller, patient_id)

    where = "patient_id = :pid"
    params = {"pid": patient_id}
    if code:
        where += (" AND (code = :code OR observation_id IN "
                  "(SELECT observation_id FROM observation_component WHERE component_code = :code))")
        params["code"] = code

    with engine.connect() as conn:
        ensure_patient_exists(conn, patient_id)
        total = conn.execute(text(f"SELECT COUNT(*) FROM observation WHERE {where}"), params).scalar()
        rows = conn.execute(
            text(f"SELECT {OBSERVATION_COLUMNS} FROM observation WHERE {where} "
                 "ORDER BY effective_datetime DESC, observation_id LIMIT :limit OFFSET :offset"),
            {**params, "limit": limit, "offset": offset},
        ).mappings().all()

        # Components of the observations on this page, fetched in one query
        component_ids = [r["observation_id"] for r in rows if r["value_type"] == "component"]
        components_by_observation = {}
        if component_ids:
            component_rows = conn.execute(
                text(f"SELECT observation_id, {COMPONENT_COLUMNS} FROM observation_component "
                     "WHERE observation_id IN :ids ORDER BY component_code"
                     ).bindparams(bindparam("ids", expanding=True)),
                {"ids": component_ids},
            ).mappings().all()
            for c in component_rows:
                components_by_observation.setdefault(c["observation_id"], []).append(
                    Component(**{k: v for k, v in c.items() if k != "observation_id"}))

    items = [Observation(**r, components=components_by_observation.get(r["observation_id"], []))
             for r in rows]
    return ObservationPage(total=total, limit=limit, offset=offset, items=items)


@router.get(
    "/{patient_id}/conditions",
    response_model=ConditionPage,
    summary="Conditions of a patient",
    description="Diagnoses, findings and situations of one patient (active and resolved), "
                "most recent first. Allowed roles: clinician, data_manager, and patient "
                "(own record only).",
    responses=ERRORS_WITH_404,
)
def list_conditions(
    patient_id: str,
    caller: Annotated[Caller, Depends(require_roles(*RECORD_READERS))],
    limit: Limit = 50,
    offset: Offset = 0,
):
    check_own_record(caller, patient_id)
    with engine.connect() as conn:
        ensure_patient_exists(conn, patient_id)
        total = conn.execute(
            text("SELECT COUNT(*) FROM patient_condition WHERE patient_id = :pid"), {"pid": patient_id}
        ).scalar()
        rows = conn.execute(
            text(f"SELECT {CONDITION_COLUMNS} FROM patient_condition WHERE patient_id = :pid "
                 "ORDER BY onset_datetime DESC, condition_id LIMIT :limit OFFSET :offset"),
            {"pid": patient_id, "limit": limit, "offset": offset},
        ).mappings().all()
    return ConditionPage(total=total, limit=limit, offset=offset,
                         items=[Condition(**r) for r in rows])