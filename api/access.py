"""Role-based access control (RBAC).

Authentication is out of scope: callers state who they are in two headers,
X-User-Id and X-User-Role. Error codes:
- 401: identity missing or role unknown. As RFC 9110 requires, every 401
  carries a WWW-Authenticate header naming how to identify (the two headers).
- 403: role not allowed, or a patient asking for another patient's record
Every data endpoint lists the roles it allows (require_roles): a role is
never allowed by default, so adding a role cannot open an endpoint by
mistake.
"""
from dataclasses import dataclass
from typing import Annotated

from fastapi import Depends, Header, HTTPException, status

# data_analyst (Phase 2) reads the anonymized extract only (/research/)
ROLES = ("clinician", "patient", "data_manager", "data_analyst")

# Roles that may read one patient's record (the patient: own record only)
RECORD_READERS = ("clinician", "patient", "data_manager")

# RFC 9110: a 401 response must say how to identify
WWW_AUTHENTICATE = {"WWW-Authenticate": 'X-User-Headers realm="ehr", headers="X-User-Id X-User-Role"'}


@dataclass(frozen=True)
class Caller:
    user_id: str
    role: str


def get_caller(
    x_user_id: Annotated[str | None, Header(
        description="Who is calling: a staff identifier, or the patient's own patient_id for the patient role")] = None,
    x_user_role: Annotated[str | None, Header(
        description="Role of the caller: clinician, patient, data_manager or data_analyst")] = None,
) -> Caller:
    """Read the caller's identity from the request headers."""
    if not x_user_id or not x_user_id.strip() or not x_user_role:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED,
                            "Missing X-User-Id or X-User-Role header",
                            headers=WWW_AUTHENTICATE)
    if x_user_role not in ROLES:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED,
                            f"Unknown role '{x_user_role}'. Expected one of: {', '.join(ROLES)}",
                            headers=WWW_AUTHENTICATE)
    return Caller(user_id=x_user_id.strip(), role=x_user_role)


def require_roles(*allowed):
    """Endpoint dependency: only the listed roles may call the endpoint."""
    def checker(caller: Annotated[Caller, Depends(get_caller)]) -> Caller:
        if caller.role not in allowed:
            raise HTTPException(status.HTTP_403_FORBIDDEN,
                                f"Role '{caller.role}' is not allowed to do this")
        return caller
    return checker


def check_own_record(caller: Caller, patient_id: str):
    """Patients may only access their own record. Checked before existence,
    so a patient cannot discover which other patient ids exist."""
    if caller.role == "patient" and caller.user_id != patient_id:
        raise HTTPException(status.HTTP_403_FORBIDDEN,
                            "Patients can only access their own record")