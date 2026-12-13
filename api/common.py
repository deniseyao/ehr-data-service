"""Pieces shared by the API endpoints."""
from typing import Annotated

from fastapi import HTTPException, Query, status
from sqlalchemy import text

# Error responses shown in /docs
ERRORS = {
    401: {"description": "Missing X-User-Id or X-User-Role header, or unknown role"},
    403: {"description": "Role not allowed, or a patient asking for another patient's record"},
}
ERRORS_WITH_404 = {**ERRORS, 404: {"description": "Patient not found"}}

# Pagination parameters
Limit = Annotated[int, Query(ge=1, le=500, description="Number of records per page (1 to 500)")]
Offset = Annotated[int, Query(ge=0, description="Number of records to skip")]


def ensure_patient_exists(conn, patient_id: str):
    """404 if the patient does not exist."""
    found = conn.execute(
        text("SELECT 1 FROM patient WHERE patient_id = :id"), {"id": patient_id}
    ).first()
    if found is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Patient not found")