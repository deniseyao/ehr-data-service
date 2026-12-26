"""Research endpoints for the data analyst (Phase 2): the anonymized extract.

Connects as ehr_analyst, which has SELECT on ehr_research only, never on the
clinical database: the code and MySQL both keep the analyst away from
identified data. Allowed role: data_analyst only. Rules:
docs/anonymization_spec.md, section 9.
"""
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field
from sqlalchemy import bindparam, text

from api.access import Caller, require_roles
from api.common import ERRORS, Limit, Offset
from api.database import research_engine
from api.types import UTCDateTime

router = APIRouter(prefix="/research", tags=["Research (anonymized extract)"])

Analyst = Annotated[Caller, Depends(require_roles("data_analyst"))]

# The two filters: one patient's history, and one code
PatientPid = Annotated[str | None, Query(max_length=36, description="Pseudonym of one patient")]
Code = Annotated[str | None, Query(max_length=50,
                                   description="Code; 'withheld' finds the rare codes")]


# ---------------------------------------------------------------------
# Response models
# ---------------------------------------------------------------------

class Missingness(BaseModel):
    table_name: str
    column_name: str
    missing_count: int
    total_count: int


class ExtractSummary(BaseModel):
    """The latest completed extract. Who ran it is not shown: the analyst
    does not need staff names (data minimization)."""
    extract_id: int
    started_datetime: UTCDateTime
    finished_datetime: UTCDateTime
    patients: int
    encounters: int
    observations: int
    components: int
    conditions: int
    k_anonymity: int = Field(description="Smallest class (age band, gender, deceased)")
    l_diversity: int = Field(description="Smallest number of distinct conditions in a class")
    l_entropy: float | None = Field(description="Entropy l-diversity of conditions")
    alpha_max: float = Field(description="Largest share of a class's patients with one condition")
    alpha_records: float | None = Field(
        description="Largest share of one condition among a class's records (course definition)")
    t_closeness: float = Field(description="Largest distance to the overall condition distribution")
    suppressed_cell_share: float | None = Field(description="Share of count cells shown as fewer than 5")
    withheld_codes: int = Field(description="Rare codes withheld, counted per field")
    missingness: list[Missingness]


class Patient(BaseModel):
    patient_pid: str
    gender: str
    age_band: str
    deceased: bool


class Encounter(BaseModel):
    encounter_pid: str
    patient_pid: str
    status: str
    class_code: str
    class_system: str | None
    type_code: str | None
    type_system: str | None
    type_display: str | None
    start_datetime: UTCDateTime | None
    end_datetime: UTCDateTime | None
    duration_minutes: int | None
    reason_code: str | None
    reason_system: str | None
    reason_display: str | None
    discharge_code: str | None
    discharge_system: str | None
    discharge_display: str | None


class Component(BaseModel):
    component_code: str
    component_system: str
    component_display: str | None
    value_numeric: float | None
    value_unit: str | None
    value_unit_code: str | None
    value_unit_system: str | None


class Observation(BaseModel):
    observation_pid: str
    patient_pid: str
    encounter_pid: str | None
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
    components: list[Component] = []


class Condition(BaseModel):
    condition_pid: str
    patient_pid: str
    encounter_pid: str | None
    code: str
    code_system: str
    code_display: str | None
    clinical_status: str | None
    verification_status: str | None
    onset_datetime: UTCDateTime | None
    abatement_datetime: UTCDateTime | None
    recorded_datetime: UTCDateTime | None
    duration_days: int | None


class EncounterCount(BaseModel):
    month: str
    class_code: str
    encounter_count: int | None
    suppressed: bool


class DiagnosisCount(BaseModel):
    year: int
    code: str
    code_system: str
    code_display: str | None
    diagnosis_count: int | None
    suppressed: bool


class PatientPage(BaseModel):
    total: int
    limit: int
    offset: int
    items: list[Patient]


class EncounterPage(BaseModel):
    total: int
    limit: int
    offset: int
    items: list[Encounter]


class ObservationPage(BaseModel):
    total: int
    limit: int
    offset: int
    items: list[Observation]


class ConditionPage(BaseModel):
    total: int
    limit: int
    offset: int
    items: list[Condition]


class EncounterCountPage(BaseModel):
    total: int
    limit: int
    offset: int
    items: list[EncounterCount]


class DiagnosisCountPage(BaseModel):
    total: int
    limit: int
    offset: int
    items: list[DiagnosisCount]


def columns(model, exclude=()):
    return ", ".join(f for f in model.model_fields if f not in exclude)


def read_page(conn, table, model, where, params, order_by, limit, offset, exclude=()):
    """Total and rows of one page of a research table."""
    clause = f" WHERE {' AND '.join(where)}" if where else ""
    total = conn.execute(text(f"SELECT COUNT(*) FROM {table}{clause}"), params).scalar()
    rows = conn.execute(
        text(f"SELECT {columns(model, exclude)} FROM {table}{clause} "
             f"ORDER BY {order_by} LIMIT :limit OFFSET :offset"),
        {**params, "limit": limit, "offset": offset},
    ).mappings().all()
    return total, rows


# ---------------------------------------------------------------------
# Endpoints
# ---------------------------------------------------------------------

@router.get(
    "/extract",
    response_model=ExtractSummary,
    summary="Latest extract and its privacy measures",
    description="When the latest completed extract was built, its row counts, its privacy "
                "measures (k-anonymity, l-diversity, alpha, t-closeness, suppressed cells, "
                "withheld codes) and how many values are missing in each column. "
                "Allowed role: data_analyst.",
    responses={**ERRORS, 404: {"description": "No completed extract yet"}},
)
def get_extract(caller: Analyst):
    with research_engine.connect() as conn:
        run = conn.execute(
            text(f"SELECT {columns(ExtractSummary, exclude=('missingness',))} FROM extract_run "
                 "WHERE status = 'completed' ORDER BY extract_id DESC LIMIT 1")
        ).mappings().first()
        if run is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "No completed extract yet")
        missing = conn.execute(
            text("SELECT table_name, column_name, missing_count, total_count "
                 "FROM extract_missingness WHERE extract_id = :id "
                 "ORDER BY table_name, column_name"),
            {"id": run["extract_id"]},
        ).mappings().all()
    return ExtractSummary(**run, missingness=[Missingness(**m) for m in missing])


@router.get(
    "/patients",
    response_model=PatientPage,
    summary="Pseudonymized patients",
    description="One row per patient: random pseudonym, gender, age band at last contact "
                "(merged bands such as 20-49 keep at least 5 patients per class) and death "
                "status. Allowed role: data_analyst.",
    responses=ERRORS,
)
def list_patients(caller: Analyst, limit: Limit = 50, offset: Offset = 0):
    with research_engine.connect() as conn:
        total, rows = read_page(conn, "research_patient", Patient, [], {},
                                "patient_pid", limit, offset)
    return PatientPage(total=total, limit=limit, offset=offset, items=[Patient(**r) for r in rows])


@router.get(
    "/encounters",
    response_model=EncounterPage,
    summary="Encounters (shifted dates)",
    description="Visits and stays, ordered by patient then start. Dates are shifted per "
                "patient by a random whole number of weeks; durations are exact. "
                "Allowed role: data_analyst.",
    responses=ERRORS,
)
def list_encounters(caller: Analyst, patient_pid: PatientPid = None,
                    limit: Limit = 50, offset: Offset = 0):
    where, params = ([], {}) if not patient_pid else (["patient_pid = :pid"], {"pid": patient_pid})
    with research_engine.connect() as conn:
        total, rows = read_page(conn, "research_encounter", Encounter, where, params,
                                "patient_pid, start_datetime, encounter_pid", limit, offset)
    return EncounterPage(total=total, limit=limit, offset=offset,
                         items=[Encounter(**r) for r in rows])


@router.get(
    "/observations",
    response_model=ObservationPage,
    summary="Observations (rounded values, shifted dates)",
    description="Measurements and results, each with its components, ordered by patient, "
                "code and date. Values are rounded to 3 significant digits (never below whole "
                "units). The code filter matches the observation code or any component code "
                "(8480-6 finds blood pressure readings), as in Phase 1. Social-history "
                "observations and free text are not in the extract. Allowed role: data_analyst.",
    responses=ERRORS,
)
def list_observations(caller: Analyst, patient_pid: PatientPid = None, code: Code = None,
                      limit: Limit = 50, offset: Offset = 0):
    where, params = [], {}
    if patient_pid:
        where.append("patient_pid = :pid")
        params["pid"] = patient_pid
    if code:
        where.append("(code = :code OR observation_pid IN (SELECT observation_pid FROM "
                     "research_observation_component WHERE component_code = :code))")
        params["code"] = code
    with research_engine.connect() as conn:
        total, rows = read_page(conn, "research_observation", Observation, where, params,
                                "patient_pid, code, effective_datetime, observation_pid",
                                limit, offset, exclude=("components",))
        # Components of the observations on this page, in one query
        ids = [r["observation_pid"] for r in rows if r["value_type"] == "component"]
        by_observation = {}
        if ids:
            for c in conn.execute(
                text(f"SELECT observation_pid, {columns(Component)} "
                     "FROM research_observation_component WHERE observation_pid IN :ids "
                     "ORDER BY component_code, component_id"
                     ).bindparams(bindparam("ids", expanding=True)),
                {"ids": ids},
            ).mappings():
                by_observation.setdefault(c["observation_pid"], []).append(
                    Component(**{k: v for k, v in c.items() if k != "observation_pid"}))
    items = [Observation(**r, components=by_observation.get(r["observation_pid"], []))
             for r in rows]
    return ObservationPage(total=total, limit=limit, offset=offset, items=items)


@router.get(
    "/conditions",
    response_model=ConditionPage,
    summary="Conditions (shifted dates)",
    description="Diagnoses, findings and situations, ordered by patient then onset. Codes "
                "held by fewer than 5 patients are withheld (code 'withheld'). "
                "Allowed role: data_analyst.",
    responses=ERRORS,
)
def list_conditions(caller: Analyst, patient_pid: PatientPid = None, code: Code = None,
                    limit: Limit = 50, offset: Offset = 0):
    where, params = [], {}
    if patient_pid:
        where.append("patient_pid = :pid")
        params["pid"] = patient_pid
    if code:
        where.append("code = :code")
        params["code"] = code
    with research_engine.connect() as conn:
        total, rows = read_page(conn, "research_condition", Condition, where, params,
                                "patient_pid, onset_datetime, condition_pid", limit, offset)
    return ConditionPage(total=total, limit=limit, offset=offset,
                         items=[Condition(**r) for r in rows])


@router.get(
    "/counts/encounters-by-month",
    response_model=EncounterCountPage,
    summary="Encounters per month and class (real calendar)",
    description="Counts on real dates, for seasons and trends. A count under 5 is shown as "
                "suppressed (count empty). total is the number of cells, not a number of "
                "encounters: no totals are published. Allowed role: data_analyst.",
    responses=ERRORS,
)
def list_encounter_counts(caller: Analyst, limit: Limit = 50, offset: Offset = 0):
    with research_engine.connect() as conn:
        total, rows = read_page(conn, "count_encounters_by_month", EncounterCount, [], {},
                                "month, class_code", limit, offset)
    return EncounterCountPage(total=total, limit=limit, offset=offset,
                              items=[EncounterCount(**r) for r in rows])


@router.get(
    "/counts/diagnoses-by-year",
    response_model=DiagnosisCountPage,
    summary="Diagnoses per year and condition (real calendar)",
    description="Counts on real onset years. A count under 5 is shown as suppressed; rare "
                "codes are grouped into one 'withheld' row per year. total is the number of "
                "cells, not a number of diagnoses: no totals are published. "
                "Allowed role: data_analyst.",
    responses=ERRORS,
)
def list_diagnosis_counts(caller: Analyst, limit: Limit = 50, offset: Offset = 0):
    with research_engine.connect() as conn:
        total, rows = read_page(conn, "count_diagnoses_by_year", DiagnosisCount, [], {},
                                "year, code_system, code", limit, offset)
    return DiagnosisCountPage(total=total, limit=limit, offset=offset,
                              items=[DiagnosisCount(**r) for r in rows])
