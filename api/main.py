"""Hospital EHR data service: REST API.

Start from the project root:
    uvicorn api.main:app --reload

Connects to the clinical database as ehr_api (SELECT, plus INSERT on
patient and comment only), and to the anonymized extract as ehr_analyst. Interactive documentation: http://127.0.0.1:8000/docs
"""
from typing import Annotated

from fastapi import Depends, FastAPI
from sqlalchemy import text

from api import clinical, comments, monitoring, patients, research
from api.access import Caller, get_caller
from api.database import engine

app = FastAPI(
    title="Hospital EHR Data Service",
    description=(
        "REST API serving patient records loaded from FHIR R4 bundles. "
        "Clinical data is read-only: records can only be added to "
        "(new patients, append-only comments), never modified or deleted. "
        "The data analyst reads only an anonymized extract, under /research/. "
        "Every request states its caller in the X-User-Id and X-User-Role headers."
    ),
    version="0.1.0",
)

app.include_router(patients.router)
app.include_router(clinical.router)
app.include_router(comments.router)
app.include_router(monitoring.router)
app.include_router(research.router)


@app.get(
    "/health",
    tags=["System"],
    summary="Check that the service is running",
    description="Returns ok if the API is running and can reach the database.",
)
def health():
    with engine.connect() as conn:
        conn.execute(text("SELECT 1"))
    return {"status": "ok", "database": "reachable"}


@app.get(
    "/whoami",
    tags=["System"],
    summary="Show who the API thinks is calling",
    description="Returns the caller identity read from the X-User-Id and X-User-Role headers. "
                "Useful to check the headers before calling other endpoints.",
)
def whoami(caller: Annotated[Caller, Depends(get_caller)]):
    return {"user_id": caller.user_id, "role": caller.role}