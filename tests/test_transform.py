"""Unit tests for the pipeline's FHIR transformations (pipeline/transform.py).

The real data never triggered a data quality issue, so the error paths
(rejected records, unexpected values, unsupported shapes) never ran during
ingestion. These tests feed small hand-made FHIR resources, valid and
broken, to prove each rule in docs/pipeline_spec.md. No database is used.
"""
from datetime import date, datetime

import pytest

from pipeline.transform import (bundle_resources, first_coding, strip_reference, to_utc,
                                transform_components, transform_condition,
                                transform_encounter, transform_observation,
                                transform_patient)


def issue_types(issues):
    return [issue_type for issue_type, _ in issues]


# ---------------------------------------------------------------------
# Common helpers
# ---------------------------------------------------------------------

def test_strip_reference():
    assert strip_reference("urn:uuid:5cbc121b") == "5cbc121b"
    assert strip_reference("Patient/5cbc121b") == "Patient/5cbc121b"  # other formats kept as received
    assert strip_reference(None) is None


def test_first_coding():
    concept = {"coding": [{"code": "a", "system": "s1", "display": "A"}, {"code": "b"}]}
    assert first_coding(concept) == ("a", "s1", "A")
    assert first_coding(None) == (None, None, None)
    assert first_coding({"coding": []}) == (None, None, None)


@pytest.mark.parametrize("value, expected", [
    ("2019-04-22T07:22:41-04:00", datetime(2019, 4, 22, 11, 22, 41)),
    ("1965-11-15T06:22:41-05:00", datetime(1965, 11, 15, 11, 22, 41)),
    ("2020-01-01T10:00:00Z", datetime(2020, 1, 1, 10, 0, 0)),
    ("2020-01-01T23:30:00-02:00", datetime(2020, 1, 2, 1, 30, 0)),
    ("2010-03-01T06:22:41.399-05:00", datetime(2010, 3, 1, 11, 22, 41, 399000)),
    ("2020-01-01T00:00:00.123499+00:00", datetime(2020, 1, 1, 0, 0, 0, 123000)),
    ("2020-01-01T00:00:00.123500+00:00", datetime(2020, 1, 1, 0, 0, 0, 124000)),
    ("2020-01-01T00:00:59.999600+00:00", datetime(2020, 1, 1, 0, 1, 0)),
], ids=["summer time", "winter time", "Z suffix", "crosses midnight", "milliseconds kept",
        "rounds down", "rounds up", "rounding carries into next minute"])
def test_to_utc_converts_and_rounds(value, expected):
    issues = []
    result = to_utc(value, "field", issues)
    assert result == expected
    assert result.tzinfo is None  # stored without timezone, as DATETIME(3)
    assert issues == []


def test_to_utc_empty_value():
    issues = []
    assert to_utc(None, "field", issues) is None
    assert to_utc("", "field", issues) is None
    assert issues == []


def test_to_utc_without_offset_read_as_utc_and_logged():
    issues = []
    assert to_utc("2020-01-01T10:00:00", "effectiveDateTime", issues) == datetime(2020, 1, 1, 10, 0, 0)
    assert issue_types(issues) == ["unexpected_value"]


def test_to_utc_unreadable_value_left_empty_and_logged():
    issues = []
    assert to_utc("yesterday", "issued", issues) is None
    assert issue_types(issues) == ["unexpected_value"]


# ---------------------------------------------------------------------
# Patient
# ---------------------------------------------------------------------

def make_patient(**changes):
    resource = {
        "resourceType": "Patient",
        "id": "p1",
        "name": [{"use": "official", "family": "Doe", "given": ["Jane", "Marie"]}],
        "gender": "female",
        "birthDate": "1980-02-03",
    }
    resource.update(changes)
    return resource


def test_patient_valid():
    row, issues = transform_patient(make_patient())
    assert issues == []
    assert row["patient_id"] == "p1"
    assert row["family_name"] == "Doe"
    assert row["given_name"] == "Jane Marie"  # all given names joined
    assert row["birth_date"] == date(1980, 2, 3)
    assert row["middle_name"] is None
    assert row["source"] == "fhir"


def test_patient_official_name_chosen_over_maiden():
    row, _ = transform_patient(make_patient(name=[
        {"use": "maiden", "family": "Smith", "given": ["Jane"]},
        {"use": "official", "family": "Doe", "given": ["Jane"]},
    ]))
    assert row["family_name"] == "Doe"


def test_patient_home_address_chosen():
    row, _ = transform_patient(make_patient(address=[
        {"use": "work", "city": "Roubaix"},
        {"use": "home", "city": "Lille", "line": ["1 rue Nationale", "Apt 2"]},
    ]))
    assert row["city"] == "Lille"
    assert row["street"] == "1 rue Nationale Apt 2"


def test_patient_first_address_when_no_home():
    row, _ = transform_patient(make_patient(address=[{"use": "work", "city": "Roubaix"}]))
    assert row["city"] == "Roubaix"


def test_patient_first_phone_chosen():
    row, _ = transform_patient(make_patient(telecom=[
        {"system": "email", "value": "jane@example.org"},
        {"system": "phone", "value": "555-0101"},
    ]))
    assert row["phone"] == "555-0101"


def test_patient_mrn_matched_on_code_not_label():
    row, _ = transform_patient(make_patient(identifier=[
        {"type": {"coding": [{"code": "SS"}], "text": "Social Security Number"}, "value": "999"},
        {"type": {"coding": [{"system": "http://terminology.hl7.org/CodeSystem/v2-0203", "code": "MR"}],
                  "text": "Hospital number"}, "value": "MRN-42"},
    ]))
    assert row["mrn"] == "MRN-42"


@pytest.mark.parametrize("field", ["id", "name", "gender", "birthDate"])
def test_patient_missing_required_field_rejected(field):
    resource = make_patient()
    del resource[field]
    row, issues = transform_patient(resource)
    assert row is None
    assert "rejected_missing_field" in issue_types(issues)


def test_patient_without_official_name_rejected():
    row, issues = transform_patient(make_patient(name=[{"use": "maiden", "family": "Smith", "given": ["Jane"]}]))
    assert row is None
    assert "rejected_missing_field" in issue_types(issues)


def test_patient_without_given_name_rejected():
    row, issues = transform_patient(make_patient(name=[{"use": "official", "family": "Doe", "given": []}]))
    assert row is None
    assert "rejected_missing_field" in issue_types(issues)


def test_patient_unreadable_birth_date_logged_then_rejected():
    row, issues = transform_patient(make_patient(birthDate="03/02/1980"))
    assert row is None
    assert issue_types(issues) == ["unexpected_value", "rejected_missing_field"]


def test_patient_unexpected_gender_stored_as_received_and_logged():
    row, issues = transform_patient(make_patient(gender="F"))
    assert row["gender"] == "F"
    assert issue_types(issues) == ["unexpected_value"]


def test_patient_deceased_boolean_unsupported_but_loaded():
    row, issues = transform_patient(make_patient(deceasedBoolean=True))
    assert row is not None
    assert row["deceased_datetime"] is None
    assert issue_types(issues) == ["unsupported_shape"]


def test_patient_deceased_datetime_converted():
    row, _ = transform_patient(make_patient(deceasedDateTime="2020-06-01T08:00:00+02:00"))
    assert row["deceased_datetime"] == datetime(2020, 6, 1, 6, 0, 0)


# ---------------------------------------------------------------------
# Encounter
# ---------------------------------------------------------------------

def make_encounter(**changes):
    resource = {
        "resourceType": "Encounter",
        "id": "e1",
        "status": "finished",
        "class": {"system": "http://terminology.hl7.org/CodeSystem/v3-ActCode", "code": "AMB"},
        "type": [{"coding": [{"system": "http://snomed.info/sct", "code": "185345009",
                              "display": "Encounter for symptom"}]}],
        "subject": {"reference": "urn:uuid:p1"},
        "period": {"start": "2019-04-22T07:22:41-04:00", "end": "2019-04-22T07:52:41-04:00"},
    }
    resource.update(changes)
    return resource


def test_encounter_valid():
    row, issues = transform_encounter(make_encounter())
    assert issues == []
    assert row["patient_id"] == "p1"  # urn:uuid: stripped
    assert row["class_code"] == "AMB"
    assert row["type_code"] == "185345009"
    assert row["start_datetime"] == datetime(2019, 4, 22, 11, 22, 41)
    assert row["end_datetime"] == datetime(2019, 4, 22, 11, 52, 41)
    assert row["reason_code"] is None
    assert row["discharge_code"] is None


def test_encounter_discharge_disposition_read():
    row, _ = transform_encounter(make_encounter(hospitalization={"dischargeDisposition": {
        "coding": [{"system": "http://www.nubc.org/patient-discharge", "code": "01",
                    "display": "Discharged to home care or self care (routine discharge)"}]}}))
    assert row["discharge_code"] == "01"


@pytest.mark.parametrize("field", ["id", "subject", "status", "class"])
def test_encounter_missing_required_field_rejected(field):
    resource = make_encounter()
    del resource[field]
    row, issues = transform_encounter(resource)
    assert row is None
    assert "rejected_missing_field" in issue_types(issues)


def test_encounter_unexpected_status_stored_and_logged():
    row, issues = transform_encounter(make_encounter(status="done"))
    assert row["status"] == "done"
    assert issue_types(issues) == ["unexpected_value"]


def test_encounter_unreadable_start_left_empty_and_logged():
    row, issues = transform_encounter(make_encounter(period={"start": "soon"}))
    assert row is not None
    assert row["start_datetime"] is None
    assert issue_types(issues) == ["unexpected_value"]


# ---------------------------------------------------------------------
# Observation
# ---------------------------------------------------------------------

QUANTITY = {"valueQuantity": {"value": 173.9, "unit": "cm",
                              "system": "http://unitsofmeasure.org", "code": "cm"}}


def make_observation(value=QUANTITY, **changes):
    resource = {
        "resourceType": "Observation",
        "id": "o1",
        "status": "final",
        "category": [{"coding": [{"system": "http://terminology.hl7.org/CodeSystem/observation-category",
                                  "code": "vital-signs", "display": "vital-signs"}]}],
        "code": {"coding": [{"system": "http://loinc.org", "code": "8302-2", "display": "Body Height"}]},
        "subject": {"reference": "urn:uuid:p1"},
        "encounter": {"reference": "urn:uuid:e1"},
        "effectiveDateTime": "2019-04-22T07:22:41-04:00",
        "issued": "2019-04-22T07:22:41.399-04:00",
    }
    resource.update(value)
    resource.update(changes)
    return resource


def test_observation_quantity():
    row, issues = transform_observation(make_observation())
    assert issues == []
    assert row["value_type"] == "quantity"
    assert row["value_numeric"] == 173.9
    assert row["value_unit"] == "cm"
    assert row["encounter_id"] == "e1"
    assert row["issued_datetime"] == datetime(2019, 4, 22, 11, 22, 41, 399000)


def test_observation_integer_value_stored_as_float():
    """84 and 84.0 must compare equal on re-runs, so every number becomes a float."""
    row, _ = transform_observation(make_observation(value={"valueQuantity": {"value": 84, "unit": "kg"}}))
    assert isinstance(row["value_numeric"], float)


def test_observation_codeable_concept():
    row, issues = transform_observation(make_observation(value={"valueCodeableConcept": {
        "coding": [{"system": "http://snomed.info/sct", "code": "8517006", "display": "Former smoker"}]}}))
    assert issues == []
    assert row["value_type"] == "codeable_concept"
    assert row["value_code"] == "8517006"
    assert row["value_numeric"] is None


def test_observation_string():
    row, _ = transform_observation(make_observation(value={"valueString": "less than 1.8"}))
    assert row["value_type"] == "string"
    assert row["value_string"] == "less than 1.8"


def test_observation_with_components():
    row, issues = transform_observation(make_observation(value={"component": []}))
    assert issues == []
    assert row["value_type"] == "component"
    assert row["value_numeric"] is None


def test_observation_without_value_loaded_as_other():
    row, issues = transform_observation(make_observation(value={}))
    assert row["value_type"] == "other"
    assert issue_types(issues) == ["unsupported_shape"]


def test_observation_unsupported_value_shape_loaded_as_other():
    row, issues = transform_observation(make_observation(value={"valueBoolean": True}))
    assert row["value_type"] == "other"
    assert issue_types(issues) == ["unsupported_shape"]
    assert "valueBoolean" in issues[0][1]


def test_observation_effective_period_unsupported_but_loaded():
    resource = make_observation(effectivePeriod={"start": "2019-04-22T07:22:41-04:00"})
    del resource["effectiveDateTime"]
    row, issues = transform_observation(resource)
    assert row is not None
    assert row["effective_datetime"] is None
    assert issue_types(issues) == ["unsupported_shape"]


@pytest.mark.parametrize("field", ["id", "subject", "status", "code"])
def test_observation_missing_required_field_rejected(field):
    resource = make_observation()
    del resource[field]
    row, issues = transform_observation(resource)
    assert row is None
    assert "rejected_missing_field" in issue_types(issues)


def test_observation_code_without_system_rejected():
    row, issues = transform_observation(make_observation(code={"coding": [{"code": "8302-2"}]}))
    assert row is None
    assert "rejected_missing_field" in issue_types(issues)


def test_observation_unexpected_status_stored_and_logged():
    row, issues = transform_observation(make_observation(status="done"))
    assert row["status"] == "done"
    assert issue_types(issues) == ["unexpected_value"]


# ---------------------------------------------------------------------
# Components
# ---------------------------------------------------------------------

def bp_component(code, value):
    return {"code": {"coding": [{"system": "http://loinc.org", "code": code}]},
            "valueQuantity": {"value": value, "unit": "mm[Hg]",
                              "system": "http://unitsofmeasure.org", "code": "mm[Hg]"}}


def test_components_one_row_each():
    resource = {"component": [bp_component("8462-4", 87.6), bp_component("8480-6", 132.5)]}
    rows, issues = transform_components(resource, "o1")
    assert issues == []
    assert [r["component_code"] for r in rows] == ["8462-4", "8480-6"]
    assert all(r["observation_id"] == "o1" for r in rows)
    assert rows[1]["value_numeric"] == 132.5


def test_component_duplicate_code_loaded_once_and_logged():
    resource = {"component": [bp_component("8480-6", 132.5), bp_component("8480-6", 140.0)]}
    rows, issues = transform_components(resource, "o1")
    assert len(rows) == 1
    assert rows[0]["value_numeric"] == 132.5  # the first one is kept
    assert issue_types(issues) == ["unexpected_value"]


def test_component_without_code_skipped_and_logged():
    resource = {"component": [{"valueQuantity": {"value": 1}}, bp_component("8480-6", 132.5)]}
    rows, issues = transform_components(resource, "o1")
    assert [r["component_code"] for r in rows] == ["8480-6"]
    assert issue_types(issues) == ["rejected_missing_field"]


def test_component_unsupported_value_loaded_without_value():
    resource = {"component": [{"code": {"coding": [{"system": "http://loinc.org", "code": "x-1"}]},
                               "valueString": "high"}]}
    rows, issues = transform_components(resource, "o1")
    assert len(rows) == 1
    assert rows[0]["value_numeric"] is None
    assert issue_types(issues) == ["unsupported_shape"]


def test_no_components():
    assert transform_components({}, "o1") == ([], [])


# ---------------------------------------------------------------------
# Condition
# ---------------------------------------------------------------------

def make_condition(**changes):
    resource = {
        "resourceType": "Condition",
        "id": "c1",
        "clinicalStatus": {"coding": [{"system": "http://terminology.hl7.org/CodeSystem/condition-clinical",
                                       "code": "active"}]},
        "verificationStatus": {"coding": [{"system": "http://terminology.hl7.org/CodeSystem/condition-ver-status",
                                           "code": "confirmed"}]},
        "code": {"coding": [{"system": "http://snomed.info/sct", "code": "15777000", "display": "Prediabetes"}]},
        "subject": {"reference": "urn:uuid:p1"},
        "encounter": {"reference": "urn:uuid:e1"},
        "onsetDateTime": "1987-12-21T06:22:41-05:00",
        "recordedDate": "1987-12-21T06:22:41-05:00",
    }
    resource.update(changes)
    return resource


def test_condition_active():
    row, issues = transform_condition(make_condition())
    assert issues == []
    assert row["clinical_status"] == "active"
    assert row["verification_status"] == "confirmed"
    assert row["onset_datetime"] == datetime(1987, 12, 21, 11, 22, 41)
    assert row["abatement_datetime"] is None


def test_condition_resolved_with_end_date():
    row, _ = transform_condition(make_condition(
        clinicalStatus={"coding": [{"code": "resolved"}]},
        abatementDateTime="1988-01-10T06:22:41-05:00"))
    assert row["clinical_status"] == "resolved"
    assert row["abatement_datetime"] == datetime(1988, 1, 10, 11, 22, 41)


def test_condition_onset_age_unsupported_but_loaded():
    resource = make_condition(onsetAge={"value": 42, "unit": "a"})
    del resource["onsetDateTime"]
    row, issues = transform_condition(resource)
    assert row is not None
    assert row["onset_datetime"] is None
    assert issue_types(issues) == ["unsupported_shape"]


def test_condition_abatement_string_unsupported_but_loaded():
    row, issues = transform_condition(make_condition(abatementString="in childhood"))
    assert row is not None
    assert issue_types(issues) == ["unsupported_shape"]


def test_condition_unexpected_clinical_status_logged():
    row, issues = transform_condition(make_condition(clinicalStatus={"coding": [{"code": "cured"}]}))
    assert row["clinical_status"] == "cured"
    assert issue_types(issues) == ["unexpected_value"]


def test_condition_unexpected_verification_status_logged():
    row, issues = transform_condition(make_condition(verificationStatus={"coding": [{"code": "maybe"}]}))
    assert row["verification_status"] == "maybe"
    assert issue_types(issues) == ["unexpected_value"]


@pytest.mark.parametrize("field", ["id", "subject", "code"])
def test_condition_missing_required_field_rejected(field):
    resource = make_condition()
    del resource[field]
    row, issues = transform_condition(resource)
    assert row is None
    assert "rejected_missing_field" in issue_types(issues)


# ---------------------------------------------------------------------
# Bundle structure
# ---------------------------------------------------------------------

def test_bundle_resources_valid():
    bundle = {"resourceType": "Bundle", "type": "transaction",
              "entry": [{"resource": make_patient()}, {"resource": make_encounter()}]}
    resources, issues, readable = bundle_resources(bundle)
    assert readable
    assert issues == []
    assert [r["resourceType"] for r in resources] == ["Patient", "Encounter"]


@pytest.mark.parametrize("bundle", [
    [],
    "text",
    {"resourceType": "Patient", "id": "p1"},
    {"resourceType": "Bundle", "entry": {"resource": {}}},
], ids=["a list", "a string", "a resource, not a Bundle", "entry not a list"])
def test_not_a_bundle_skipped_and_logged(bundle):
    resources, issues, readable = bundle_resources(bundle)
    assert not readable
    assert resources == []
    assert issue_types(issues) == ["parse_error"]


def test_bundle_without_entries_is_readable_but_empty():
    resources, issues, readable = bundle_resources({"resourceType": "Bundle", "type": "transaction"})
    assert readable
    assert resources == []
    assert issues == []


@pytest.mark.parametrize("entry", [
    {"request": {"method": "DELETE", "url": "Observation/o1"}},
    {"resource": "text"},
    {"resource": {"id": "x1"}},
    "text",
], ids=["request without resource (valid FHIR)", "resource not an object",
        "resource without resourceType", "entry not an object"])
def test_entry_without_usable_resource_skipped_rest_loaded(entry):
    bundle = {"resourceType": "Bundle", "entry": [entry, {"resource": make_patient()}]}
    resources, issues, readable = bundle_resources(bundle)
    assert readable
    assert [r["resourceType"] for r in resources] == ["Patient"]
    assert issue_types(issues) == ["unsupported_shape"]
