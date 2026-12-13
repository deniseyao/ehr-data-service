"""Hospital EHR data service: REST API.

Start from the project root:
    uvicorn api.main:app --reload

Connects to the database as ehr_api (SELECT, plus INSERT on patient and
comment only). Interactive documentation: http://127.0.0.1:8000/docs
"""
from fastapi import FastAPI
from sqlalchemy import text

from pipeline.db import get_engine

engine = get_engine("api")

app = FastAPI(
    title="Hospital EHR Data Service",
    description=(
        "REST API serving patient records loaded from FHIR R4 bundles. "
        "Clinical data is read-only: records can only be added to "
        "(new patients, append-only comments), never modified or deleted."
    ),
    version="0.1.0",
)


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