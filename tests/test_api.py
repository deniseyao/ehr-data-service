"""Automated tests for the REST API.

Run from the project root:
    pytest

The tests run against the real database (connected as ehr_api, like the
API). Comments and patients are append-only, so no test creates one:
reads are checked, and writes the API must refuse (401, 403, 404, 422).
Successful creation was tested by hand and verified in the database (see
docs/decisions.md). A safeguard checks at the end that the tests wrote
nothing.
"""
from datetime import date, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from api.database import engine
from api.main import app

client = TestClient(app)

# Known records (Aaron's values were checked against his source file)
AARON = "5cbc121b-cd71-4428-b8b7-31e53eba8184"
OTHER = "adccf2c3-9dc4-4067-ba23-98982c4875da"
UNKNOWN = "does-not-exist"
AARON_OBSERVATION = "6c8ce179-a360-44c2-b561-70a6b3e94f46"
AARON_ENCOUNTER = "c316e436-8a86-43ab-a1d1-e9805c2e383d"


def find_full_run():
    """The first completed run that read all 1,180 files. Found by content, not
    by number, so the tests still pass after a reset (run ids start again)."""
    with engine.connect() as conn:
        return conn.execute(text(
            "SELECT MIN(run_id) FROM ingestion_run "
            "WHERE status = 'completed' AND files_read = 1180")).scalar()


FULL_RUN = find_full_run()

CLINICIAN = {"X-User-Id": "dr_test", "X-User-Role": "clinician"}
DATA_MANAGER = {"X-User-Id": "dm_test", "X-User-Role": "data_manager"}
AARON_AS_PATIENT = {"X-User-Id": AARON, "X-User-Role": "patient"}

VALID_PATIENT = {
    "family_name": "Test",
    "given_name": "Never Created",
    "gender": "female",
    "birth_date": "1990-05-14",
}


def parse(value):
    """ISO 8601 datetime from a response (Z = UTC)."""
    return datetime.fromisoformat(value)


def assert_422(response, expected):
    """422, for the expected reason. Validation errors are listed as
    'field: message'; checks done in the code give a single message."""
    assert response.status_code == 422
    detail = response.json()["detail"]
    if isinstance(detail, str):
        messages = [detail]
    else:
        messages = [f"{error['loc'][-1]}: {error['msg']}" for error in detail]
    assert any(expected in m for m in messages), messages


# ---------------------------------------------------------------------
# Safeguard: the tests must not write anything
# ---------------------------------------------------------------------

def count_records():
    """Count every patient and every comment directly in the database, so a
    write anywhere (not only on the patients the tests use) is detected."""
    with engine.connect() as conn:
        patients = conn.execute(text("SELECT COUNT(*) FROM patient")).scalar()
        comments = conn.execute(text("SELECT COUNT(*) FROM comment")).scalar()
    return patients, comments


@pytest.fixture(scope="module", autouse=True)
def nothing_written():
    before = count_records()
    yield
    assert count_records() == before, "a test wrote to the database"


# ---------------------------------------------------------------------
# System
# ---------------------------------------------------------------------

def test_health():
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok", "database": "reachable"}


def test_docs_available():
    assert client.get("/docs").status_code == 200
    assert client.get("/openapi.json").status_code == 200


# ---------------------------------------------------------------------
# Identity: 401 when the caller is unknown
# ---------------------------------------------------------------------

@pytest.mark.parametrize("headers", [
    {},
    {"X-User-Id": "dr_test"},
    {"X-User-Role": "clinician"},
    {"X-User-Id": "   ", "X-User-Role": "clinician"},
    {"X-User-Id": "dr_test", "X-User-Role": "doctor"},
], ids=["no headers", "no role", "no id", "blank id", "unknown role"])
def test_unknown_caller_gets_401(headers):
    assert client.get("/patients", headers=headers).status_code == 401


@pytest.mark.parametrize("method, url, body", [
    ("GET", "/patients", None),
    ("GET", f"/patients/{AARON}", None),
    ("GET", f"/patients/{AARON}/encounters", None),
    ("GET", f"/patients/{AARON}/observations", None),
    ("GET", f"/patients/{AARON}/conditions", None),
    ("GET", f"/patients/{AARON}/comments", None),
    ("POST", "/patients", VALID_PATIENT),
    ("POST", f"/patients/{AARON}/comments", {"content": "should be refused"}),
    ("GET", "/ingestion-runs", None),
    ("GET", f"/ingestion-runs/{FULL_RUN}/issues", None),
], ids=["list patients", "summary", "encounters", "observations", "conditions",
        "comments", "register patient", "add comment", "ingestion runs", "run issues"])
def test_every_endpoint_requires_identity(method, url, body):
    """Without identity headers, every endpoint answers 401, even with a valid body,
    with the WWW-Authenticate header RFC 9110 requires on a 401."""
    response = client.request(method, url, json=body)
    assert response.status_code == 401
    assert "X-User-Id" in response.headers["WWW-Authenticate"]


@pytest.mark.parametrize("method, url, body", [
    ("GET", "/patients", None),
    ("GET", f"/patients/{AARON}", None),
    ("GET", f"/patients/{AARON}/encounters", None),
    ("GET", f"/patients/{AARON}/observations", None),
    ("GET", f"/patients/{AARON}/conditions", None),
    ("GET", f"/patients/{AARON}/comments", None),
    ("POST", "/patients", VALID_PATIENT),
    ("POST", f"/patients/{AARON}/comments", {"content": "should be refused"}),
    ("GET", "/ingestion-runs", None),
    ("GET", f"/ingestion-runs/{FULL_RUN}/issues", None),
], ids=["list patients", "summary", "encounters", "observations", "conditions",
        "comments", "register patient", "add comment", "ingestion runs", "run issues"])
def test_a_new_role_is_allowed_nowhere_by_default(monkeypatch, method, url, body):
    """A role added to the API (e.g. data_analyst) gets 403 on every existing
    endpoint until an endpoint lists it: no role is allowed by default
    (OWASP API5:2023, broken function level authorization)."""
    from api import access
    monkeypatch.setattr(access, "ROLES", access.ROLES + ("new_role",))
    response = client.request(method, url, json=body,
                              headers={"X-User-Id": "someone", "X-User-Role": "new_role"})
    assert response.status_code == 403


@pytest.mark.parametrize("method, url, body", [
    ("GET", "/patients", None),
    ("GET", f"/patients/{AARON}", None),
    ("GET", f"/patients/{AARON}/encounters", None),
    ("GET", f"/patients/{AARON}/observations", None),
    ("GET", f"/patients/{AARON}/conditions", None),
    ("GET", f"/patients/{AARON}/comments", None),
    ("POST", "/patients", VALID_PATIENT),
    ("POST", f"/patients/{AARON}/comments", {"content": "should be refused"}),
    ("GET", "/ingestion-runs", None),
    ("GET", f"/ingestion-runs/{FULL_RUN}/issues", None),
], ids=["list patients", "summary", "encounters", "observations", "conditions",
        "comments", "register patient", "add comment", "ingestion runs", "run issues"])
def test_data_analyst_gets_403_on_identified_data(method, url, body):
    """The data analyst never reaches the clinical database through the API."""
    response = client.request(method, url, json=body,
                              headers={"X-User-Id": "analyst_test", "X-User-Role": "data_analyst"})
    assert response.status_code == 403


# ---------------------------------------------------------------------
# Permission table from the brief (section 4.2)
# ---------------------------------------------------------------------

@pytest.mark.parametrize("headers, expected", [
    (CLINICIAN, 200),
    (DATA_MANAGER, 200),
    (AARON_AS_PATIENT, 403),
], ids=["clinician", "data_manager", "patient"])
def test_list_patients_permissions(headers, expected):
    assert client.get("/patients", headers=headers).status_code == expected


@pytest.mark.parametrize("suffix", ["", "/encounters", "/observations", "/conditions", "/comments"],
                         ids=["summary", "encounters", "observations", "conditions", "comments"])
@pytest.mark.parametrize("headers, path_id, expected", [
    (CLINICIAN, AARON, 200),
    (DATA_MANAGER, AARON, 200),
    (AARON_AS_PATIENT, AARON, 200),
    (AARON_AS_PATIENT, OTHER, 403),
    (AARON_AS_PATIENT, UNKNOWN, 403),  # ownership checked before existence
    (CLINICIAN, UNKNOWN, 404),
    (DATA_MANAGER, UNKNOWN, 404),
], ids=["clinician", "data_manager", "patient own", "patient other",
        "patient unknown id", "clinician unknown id", "data_manager unknown id"])
def test_patient_record_permissions(suffix, headers, path_id, expected):
    response = client.get(f"/patients/{path_id}{suffix}", headers=headers)
    assert response.status_code == expected


@pytest.mark.parametrize("headers", [DATA_MANAGER, AARON_AS_PATIENT],
                         ids=["data_manager", "patient"])
def test_only_clinicians_add_comments(headers):
    response = client.post(f"/patients/{AARON}/comments", headers=headers,
                           json={"content": "should be refused"})
    assert response.status_code == 403


@pytest.mark.parametrize("headers", [CLINICIAN, AARON_AS_PATIENT],
                         ids=["clinician", "patient"])
def test_only_data_managers_register_patients(headers):
    response = client.post("/patients", headers=headers, json=VALID_PATIENT)
    assert response.status_code == 403


def test_role_checked_before_body():
    """A patient with an invalid body gets 403, not a hint about the body."""
    response = client.post(f"/patients/{AARON}/comments", headers=AARON_AS_PATIENT,
                           json={"content": "   "})
    assert response.status_code == 403


# ---------------------------------------------------------------------
# Patient list and summary
# ---------------------------------------------------------------------

def test_list_patients_pagination():
    body = client.get("/patients?limit=3&offset=0", headers=CLINICIAN).json()
    assert body["total"] >= 1180
    assert len(body["items"]) == 3
    next_page = client.get("/patients?limit=3&offset=3", headers=CLINICIAN).json()
    first_ids = {p["patient_id"] for p in body["items"]}
    assert not first_ids & {p["patient_id"] for p in next_page["items"]}


@pytest.mark.parametrize("query, expected", [
    ("limit=0", "limit:"),
    ("limit=501", "limit:"),
    ("offset=-1", "offset:"),
    ("limit=abc", "limit:"),
], ids=["limit=0", "limit=501", "offset=-1", "limit=abc"])
def test_invalid_pagination_gets_422(query, expected):
    assert_422(client.get(f"/patients?{query}", headers=CLINICIAN), expected)


def test_patient_summary():
    body = client.get(f"/patients/{AARON}", headers=CLINICIAN).json()
    assert body["family_name"] == "Brekke496"
    assert body["birth_date"] == "1945-12-10"
    assert body["source"] == "fhir"
    assert len(body["active_conditions"]) == 5
    # 1965-11-15T06:22:41-05:00 in the source file, returned in UTC
    assert "1965-11-15T11:22:41Z" in [c["onset_datetime"] for c in body["active_conditions"]]


# ---------------------------------------------------------------------
# Clinical data
# ---------------------------------------------------------------------

def test_encounters_most_recent_first():
    body = client.get(f"/patients/{AARON}/encounters?limit=500", headers=CLINICIAN).json()
    assert body["total"] == 21
    starts = [parse(e["start_datetime"]) for e in body["items"]]
    assert starts == sorted(starts, reverse=True)
    assert all(e["start_datetime"].endswith("Z") for e in body["items"])


def test_observations_filtered_by_code():
    body = client.get(f"/patients/{AARON}/observations?code=8302-2&limit=500", headers=CLINICIAN).json()
    assert body["total"] == 10
    for item in body["items"]:
        assert item["code"] == "8302-2"
        assert item["value_type"] == "quantity"
        assert item["value_unit"] == "cm"
        assert item["components"] == []


def test_observations_found_by_component_code():
    """?code=8480-6 (systolic) returns blood pressure observations with both components."""
    body = client.get(f"/patients/{AARON}/observations?code=8480-6&limit=500", headers=CLINICIAN).json()
    assert body["total"] == 10
    for item in body["items"]:
        assert item["code"] == "55284-4"
        assert item["value_type"] == "component"
        assert {c["component_code"] for c in item["components"]} == {"8462-4", "8480-6"}


def test_observation_value_matches_source():
    body = client.get(f"/patients/{AARON}/observations?code=8480-6&limit=1", headers=CLINICIAN).json()
    systolic = next(c for c in body["items"][0]["components"] if c["component_code"] == "8480-6")
    assert systolic["value_numeric"] == 132.47190550909062  # 22 April 2019, exact value from the file


def test_unknown_code_returns_empty_page():
    body = client.get(f"/patients/{AARON}/observations?code=0000-0", headers=CLINICIAN).json()
    assert body["total"] == 0
    assert body["items"] == []


def test_conditions_active_and_resolved():
    body = client.get(f"/patients/{AARON}/conditions?limit=500", headers=CLINICIAN).json()
    assert body["total"] == 10
    for item in body["items"]:
        if item["clinical_status"] == "active":
            assert item["abatement_datetime"] is None
        else:
            assert item["abatement_datetime"] is not None


def test_patient_sees_same_record_as_clinician():
    as_clinician = client.get(f"/patients/{AARON}/conditions", headers=CLINICIAN).json()
    as_patient = client.get(f"/patients/{AARON}/conditions", headers=AARON_AS_PATIENT).json()
    assert as_clinician == as_patient


# ---------------------------------------------------------------------
# Comments: reading
# ---------------------------------------------------------------------

def test_comments_most_recent_first():
    body = client.get(f"/patients/{AARON}/comments?limit=500", headers=CLINICIAN).json()
    times = [parse(c["comment_datetime"]) for c in body["items"]]
    assert times == sorted(times, reverse=True)


# ---------------------------------------------------------------------
# Comments: refused writes (422 or 404), nothing is created
# ---------------------------------------------------------------------

@pytest.mark.parametrize("body, expected", [
    ({"content": ""}, "content:"),
    ({"content": "   "}, "content:"),
    ({}, "content:"),
    ({"content": "test", "encounter_id": AARON_ENCOUNTER, "observation_id": AARON_OBSERVATION},
     "at most one"),
    ({"content": "test", "observation_id": "not-a-real-id"},
     "observation_id not-a-real-id not found for this patient"),
    ({"content": "test", "author": "someone_else"}, "author:"),
    ({"content": "test", "comment_datetime": "2000-01-01T00:00:00Z"}, "comment_datetime:"),
    ({"content": "test", "comment_id": 999}, "comment_id:"),
], ids=["empty", "blank", "no content", "two references", "unknown observation",
        "extra author", "extra datetime", "extra id"])
def test_invalid_comment_gets_422(body, expected):
    response = client.post(f"/patients/{AARON}/comments", headers=CLINICIAN, json=body)
    assert_422(response, expected)


def test_comment_on_another_patients_encounter_gets_422():
    other_encounter = client.get(f"/patients/{OTHER}/encounters?limit=1",
                                 headers=CLINICIAN).json()["items"][0]["encounter_id"]
    response = client.post(f"/patients/{AARON}/comments", headers=CLINICIAN,
                           json={"content": "test", "encounter_id": other_encounter})
    # Same message as for an id that does not exist: nothing is revealed
    assert_422(response, f"encounter_id {other_encounter} not found for this patient")


def test_correcting_another_patients_comment_gets_422():
    comments = client.get(f"/patients/{AARON}/comments?limit=1", headers=CLINICIAN).json()["items"]
    if not comments:
        pytest.skip("no comment on Aaron's record to refer to")
    comment_id = comments[0]["comment_id"]
    response = client.post(f"/patients/{OTHER}/comments", headers=CLINICIAN,
                           json={"content": "test", "corrects_comment_id": comment_id})
    assert_422(response, f"corrects_comment_id {comment_id} not found for this patient")


def test_comment_on_unknown_patient_gets_404():
    response = client.post(f"/patients/{UNKNOWN}/comments", headers=CLINICIAN,
                           json={"content": "test"})
    assert response.status_code == 404


# ---------------------------------------------------------------------
# Patient registration: refused writes (422), nothing is created
# ---------------------------------------------------------------------

FUTURE = (date.today() + timedelta(days=365)).isoformat()


@pytest.mark.parametrize("changes, expected", [
    ({"gender": "F"}, "gender:"),
    ({"birth_date": FUTURE}, "birth date cannot be in the future"),
    ({"birth_date": "not-a-date"}, "birth_date:"),
    ({"family_name": "   "}, "family_name:"),
    ({"given_name": ""}, "given_name:"),
    ({"family_name": "x" * 101}, "family_name:"),
    ({"source": "fhir"}, "source:"),
    ({"patient_id": "chosen-by-client"}, "patient_id:"),
    ({"creator": "someone_else"}, "creator:"),
    ({"deceased_datetime": "2020-01-01T00:00:00Z"}, "deceased_datetime:"),
], ids=["invalid gender", "future birth date", "unreadable birth date", "blank family name",
        "empty given name", "family name too long", "extra source", "extra patient_id",
        "extra creator", "extra deceased_datetime"])
def test_invalid_patient_gets_422(changes, expected):
    response = client.post("/patients", headers=DATA_MANAGER, json={**VALID_PATIENT, **changes})
    assert_422(response, expected)


@pytest.mark.parametrize("missing", ["family_name", "given_name", "gender", "birth_date"])
def test_patient_missing_required_field_gets_422(missing):
    body = {k: v for k, v in VALID_PATIENT.items() if k != missing}
    assert_422(client.post("/patients", headers=DATA_MANAGER, json=body), f"{missing}:")


# ---------------------------------------------------------------------
# Monitoring: ingestion runs and data quality issues (data manager only)
# ---------------------------------------------------------------------

@pytest.mark.parametrize("url", ["/ingestion-runs", f"/ingestion-runs/{FULL_RUN}/issues"],
                         ids=["ingestion runs", "run issues"])
@pytest.mark.parametrize("headers, expected", [
    (DATA_MANAGER, 200),
    (CLINICIAN, 403),
    (AARON_AS_PATIENT, 403),
], ids=["data_manager", "clinician", "patient"])
def test_monitoring_permissions(url, headers, expected):
    assert client.get(url, headers=headers).status_code == expected


def test_ingestion_runs_most_recent_first():
    body = client.get("/ingestion-runs?limit=500", headers=DATA_MANAGER).json()
    run_ids = [r["run_id"] for r in body["items"]]
    assert body["total"] >= 1
    assert run_ids == sorted(run_ids, reverse=True)
    assert all(r["started_datetime"].endswith("Z") for r in body["items"])


def test_full_run_recorded():
    body = client.get("/ingestion-runs?limit=500", headers=DATA_MANAGER).json()
    run = next(r for r in body["items"] if r["run_id"] == FULL_RUN)
    assert run["status"] == "completed"
    assert run["files_read"] == 1180
    assert run["run_by_role"] == "data_manager"
    assert run["issues_by_type"] == {}  # the full load found no data quality issue


def test_run_issues_filtered_by_type():
    body = client.get(f"/ingestion-runs/{FULL_RUN}/issues?issue_type=parse_error",
                      headers=DATA_MANAGER).json()
    assert body["total"] == 0
    assert body["items"] == []


def test_unknown_run_gets_404():
    response = client.get("/ingestion-runs/999999/issues", headers=DATA_MANAGER)
    assert response.status_code == 404


@pytest.mark.parametrize("url, expected", [
    (f"/ingestion-runs/{FULL_RUN}/issues?issue_type=typo", "issue_type:"),
    ("/ingestion-runs/abc/issues", "run_id:"),
    ("/ingestion-runs?limit=0", "limit:"),
], ids=["unknown issue type", "run id not a number", "invalid limit"])
def test_invalid_monitoring_request_gets_422(url, expected):
    assert_422(client.get(url, headers=DATA_MANAGER), expected)
