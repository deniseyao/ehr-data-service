"""Tests for the data analyst's endpoints (/research/, Phase 2).

They read the real anonymized extract (run pipeline/anonymize.py first;
skipped while none is completed). The API connects as ehr_analyst, which
has SELECT only: no test can write to the extract.
"""
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from api.database import research_engine
from api.main import app

client = TestClient(app)

ANALYST = {"X-User-Id": "analyst_test", "X-User-Role": "data_analyst"}
OTHER_ROLES = [
    {"X-User-Id": "dr_test", "X-User-Role": "clinician"},
    {"X-User-Id": "5cbc121b-cd71-4428-b8b7-31e53eba8184", "X-User-Role": "patient"},
    {"X-User-Id": "dm_test", "X-User-Role": "data_manager"},
]
ENDPOINTS = ["/research/extract", "/research/patients", "/research/encounters",
             "/research/observations", "/research/conditions",
             "/research/counts/encounters-by-month", "/research/counts/diagnoses-by-year"]

# Fields that would identify a patient or a staff member (spec section 10)
IDENTIFYING = {"patient_id", "encounter_id", "observation_id", "condition_id", "family_name",
               "given_name", "middle_name", "suffix", "birth_date", "deceased_datetime",
               "language_code", "street", "city", "state", "postal_code", "country", "phone",
               "mrn", "source", "creator", "creator_role", "creation_datetime",
               "ingestion_run_id", "value_string", "run_by"}


@pytest.fixture(scope="module", autouse=True)
def extract_exists():
    try:
        with research_engine.connect() as conn:
            found = conn.execute(text(
                "SELECT COUNT(*) FROM extract_run WHERE status = 'completed'")).scalar()
    except Exception as exc:
        pytest.skip(f"research database not reachable ({type(exc).__name__})")
    if not found:
        pytest.skip("no completed extract yet: run pipeline/anonymize.py first")


def get(url):
    response = client.get(url, headers=ANALYST)
    assert response.status_code == 200, response.text
    return response.json()


def field_names(value):
    """Every field name in a response, at any depth."""
    if isinstance(value, dict):
        for key, inner in value.items():
            yield key
            yield from field_names(inner)
    elif isinstance(value, list):
        for inner in value:
            yield from field_names(inner)


# ---------------------------------------------------------------------
# Permissions: the analyst only, and only here
# ---------------------------------------------------------------------

@pytest.mark.parametrize("url", ENDPOINTS)
def test_permissions(url):
    assert client.get(url).status_code == 401                    # no identity
    for headers in OTHER_ROLES:
        assert client.get(url, headers=headers).status_code == 403
    assert client.get(url, headers=ANALYST).status_code == 200


# ---------------------------------------------------------------------
# No identifying field in any response
# ---------------------------------------------------------------------

@pytest.mark.parametrize("url", ENDPOINTS)
def test_no_identifying_field(url):
    assert not set(field_names(get(url))) & IDENTIFYING


def test_components_carry_no_identifier():
    body = get("/research/observations?code=8480-6&limit=5")
    assert body["items"], "no blood pressure reading found"
    for item in body["items"]:
        assert item["components"]
        assert not set(field_names(item["components"])) & IDENTIFYING


# ---------------------------------------------------------------------
# Contents
# ---------------------------------------------------------------------

def test_extract_summary():
    body = get("/research/extract")
    assert body["k_anonymity"] >= 5
    assert {m["table_name"] for m in body["missingness"]} == {
        "research_patient", "research_encounter", "research_observation",
        "research_observation_component", "research_condition"}


def test_pages_do_not_overlap():
    first = get("/research/patients?limit=3&offset=0")
    second = get("/research/patients?limit=3&offset=3")
    assert len(first["items"]) == 3
    assert not ({p["patient_pid"] for p in first["items"]}
                & {p["patient_pid"] for p in second["items"]})


def test_one_patients_history():
    pid = get("/research/encounters?limit=1")["items"][0]["patient_pid"]
    for url in ["/research/encounters", "/research/observations", "/research/conditions"]:
        body = get(f"{url}?patient_pid={pid}&limit=500")
        assert body["items"] and all(item["patient_pid"] == pid for item in body["items"])


def test_observation_code_matches_components():
    body = get("/research/observations?code=8480-6&limit=50")
    for item in body["items"]:
        assert "8480-6" in {item["code"]} | {c["component_code"] for c in item["components"]}


def test_withheld_codes():
    for item in get("/research/conditions?code=withheld&limit=50")["items"]:
        assert item["code_display"] == "Rare code (detail withheld)"


def test_counts_never_show_a_value_under_five():
    for url, field in [("/research/counts/encounters-by-month", "encounter_count"),
                       ("/research/counts/diagnoses-by-year", "diagnosis_count")]:
        offset, total = 0, 1
        while offset < total:
            body = get(f"{url}?limit=500&offset={offset}")
            total = body["total"]
            for cell in body["items"]:
                if cell["suppressed"]:
                    assert cell[field] is None
                else:
                    assert cell[field] >= 5
            offset += 500


@pytest.mark.parametrize("url, field", [
    ("/research/patients?limit=0", "limit"),
    ("/research/encounters?patient_pid=" + "x" * 37, "patient_pid"),
], ids=["limit 0", "pseudonym too long"])
def test_invalid_request_gets_422(url, field):
    response = client.get(url, headers=ANALYST)
    assert response.status_code == 422
    assert any(error["loc"][-1] == field for error in response.json()["detail"])
