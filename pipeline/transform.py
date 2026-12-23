"""Transform FHIR R4 resources into rows for the relational model.

Each transform function returns (row, issues):
- row: a dict of column -> value, or None if the record is rejected
- issues: a list of (issue_type, details) to log in data_quality_issue
Rules: docs/pipeline_spec.md
"""
from datetime import date, datetime, timedelta, timezone

GENDERS = {"male", "female", "other", "unknown"}
ENCOUNTER_STATUSES = {
    "planned", "arrived", "triaged", "in-progress", "onleave",
    "finished", "cancelled", "entered-in-error", "unknown",
}
OBSERVATION_STATUSES = {
    "registered", "preliminary", "final", "amended", "corrected",
    "cancelled", "entered-in-error", "unknown",
}
CLINICAL_STATUSES = {"active", "recurrence", "relapse", "inactive", "remission", "resolved"}
VERIFICATION_STATUSES = {"unconfirmed", "provisional", "differential", "confirmed", "refuted", "entered-in-error"}


# ---------------------------------------------------------------------
# Common helpers
# ---------------------------------------------------------------------

def strip_reference(ref):
    """'urn:uuid:5cbc...' -> '5cbc...'"""
    if ref and ref.startswith("urn:uuid:"):
        return ref[len("urn:uuid:"):]
    return ref


def to_utc(value, field, issues):
    """Parse a FHIR datetime, convert it to UTC, round to milliseconds.
    Returns a timezone-free datetime (stored as DATETIME(3)), or None."""
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(value)
    except ValueError:
        issues.append(("unexpected_value", f'field {field}: unreadable datetime "{value}"'))
        return None
    if dt.tzinfo is None:
        issues.append(("unexpected_value", f"field {field}: no timezone offset, read as UTC"))
        dt = dt.replace(tzinfo=timezone.utc)
    dt = dt.astimezone(timezone.utc).replace(tzinfo=None)
    # Round to milliseconds, as MySQL DATETIME(3) stores them
    dt = dt + timedelta(microseconds=500)
    return dt.replace(microsecond=(dt.microsecond // 1000) * 1000)

def first_coding(concept):
    """First coding of a CodeableConcept -> (code, system, display)."""
    codings = (concept or {}).get("coding", [])
    coding = codings[0] if codings else {}
    return coding.get("code"), coding.get("system"), coding.get("display")


def bundle_resources(bundle):
    """Resources of a FHIR Bundle -> (resources, issues, readable).

    readable is False when the file is not a FHIR Bundle at all: logged as
    parse_error, nothing in the file is loaded. In FHIR R4, an entry's
    resource is optional (0..1): a transaction bundle can hold a request
    without a resource, e.g. a delete. Such entries, and entries whose
    resource has no resourceType, are skipped and logged as
    unsupported_shape; the rest of the file is still loaded."""
    issues = []
    if not isinstance(bundle, dict) or bundle.get("resourceType") != "Bundle":
        issues.append(("parse_error", "not a FHIR Bundle (resourceType must be Bundle)"))
        return [], issues, False
    entries = bundle.get("entry", [])
    if not isinstance(entries, list):
        issues.append(("parse_error", "Bundle.entry is not a list"))
        return [], issues, False

    resources = []
    for position, entry in enumerate(entries):
        resource = entry.get("resource") if isinstance(entry, dict) else None
        if not isinstance(resource, dict) or not isinstance(resource.get("resourceType"), str):
            issues.append(("unsupported_shape", f"entry {position}: no resource with a resourceType, skipped"))
            continue
        resources.append(resource)
    return resources, issues, True

# ---------------------------------------------------------------------
# Patient
# ---------------------------------------------------------------------

def transform_patient(resource):
    issues = []

    # Name: the official one, selected by meaning, not position
    official = next((n for n in resource.get("name", []) if n.get("use") == "official"), {})
    family_name = official.get("family")
    given_name = " ".join(official.get("given", [])) or None
    suffix = " ".join(official.get("suffix", [])) or None

    # Address: home, otherwise the first one
    addresses = resource.get("address", [])
    address = next((a for a in addresses if a.get("use") == "home"), addresses[0] if addresses else {})

    # Phone: the first telecom entry that is a phone
    phone = next((t.get("value") for t in resource.get("telecom", []) if t.get("system") == "phone"), None)

    # MRN: the identifier whose type has the code MR (matched on code, not label)
    mrn = None
    for identifier in resource.get("identifier", []):
        codes = [c.get("code") for c in identifier.get("type", {}).get("coding", [])]
        if "MR" in codes:
            mrn = identifier.get("value")
            break

    # Language: first communication, first coding
    language_code = None
    communication = resource.get("communication", [])
    if communication:
        codings = communication[0].get("language", {}).get("coding", [])
        if codings:
            language_code = codings[0].get("code")

    # Gender: stored as received, logged if outside the FHIR value set
    gender = resource.get("gender")
    if gender and gender not in GENDERS:
        issues.append(("unexpected_value", f'field gender: unexpected value "{gender}"'))

    # Birth date: a date without time, no timezone conversion
    birth_date = None
    if resource.get("birthDate"):
        try:
            birth_date = date.fromisoformat(resource["birthDate"])
        except ValueError:
            issues.append(("unexpected_value", f'field birthDate: unreadable date "{resource["birthDate"]}"'))

    # Deceased: only deceasedDateTime is supported
    deceased_datetime = to_utc(resource.get("deceasedDateTime"), "deceasedDateTime", issues)
    if "deceasedBoolean" in resource:
        issues.append(("unsupported_shape", "field deceasedBoolean: only deceasedDateTime is supported"))

    # Required fields: the record is rejected if any is missing
    required = {
        "id": resource.get("id"),
        "name[use=official].family": family_name,
        "name[use=official].given": given_name,
        "gender": gender,
        "birthDate": birth_date,
    }
    missing = [name for name, value in required.items() if not value]
    if missing:
        issues.append(("rejected_missing_field", "missing field: " + ", ".join(missing)))
        return None, issues

    row = {
        "patient_id": resource["id"],
        "family_name": family_name,
        "given_name": given_name,
        "middle_name": None,          # not in Synthea data
        "suffix": suffix,
        "gender": gender,
        "birth_date": birth_date,
        "deceased_datetime": deceased_datetime,
        "language_code": language_code,
        "street": " ".join(address.get("line", [])) or None,
        "city": address.get("city"),
        "state": address.get("state"),
        "postal_code": address.get("postalCode"),
        "country": address.get("country"),
        "phone": phone,
        "mrn": mrn,
        "source": "fhir",
    }
    return row, issues

# ---------------------------------------------------------------------
# Encounter
# ---------------------------------------------------------------------

def transform_encounter(resource):
    issues = []

    patient_id = strip_reference(resource.get("subject", {}).get("reference"))

    # Status: stored as received, logged if outside the FHIR value set
    status = resource.get("status")
    if status and status not in ENCOUNTER_STATUSES:
        issues.append(("unexpected_value", f'field status: unexpected value "{status}"'))

    # Class is a single Coding (not a list)
    encounter_class = resource.get("class", {})
    class_code = encounter_class.get("code")
    class_system = encounter_class.get("system")

    # Type and reason: first entry, first coding
    types = resource.get("type", [])
    type_code, type_system, type_display = first_coding(types[0] if types else None)
    reasons = resource.get("reasonCode", [])
    reason_code, reason_system, reason_display = first_coding(reasons[0] if reasons else None)

    # Discharge disposition (inpatient stays only)
    discharge_code, discharge_system, discharge_display = first_coding(
        resource.get("hospitalization", {}).get("dischargeDisposition"))

    # Period, converted to UTC
    period = resource.get("period", {})
    start_datetime = to_utc(period.get("start"), "period.start", issues)
    end_datetime = to_utc(period.get("end"), "period.end", issues)

    # Required fields
    required = {
        "id": resource.get("id"),
        "subject": patient_id,
        "status": status,
        "class.code": class_code,
    }
    missing = [name for name, value in required.items() if not value]
    if missing:
        issues.append(("rejected_missing_field", "missing field: " + ", ".join(missing)))
        return None, issues

    row = {
        "encounter_id": resource["id"],
        "patient_id": patient_id,
        "status": status,
        "class_code": class_code,
        "class_system": class_system,
        "type_code": type_code,
        "type_system": type_system,
        "type_display": type_display,
        "start_datetime": start_datetime,
        "end_datetime": end_datetime,
        "reason_code": reason_code,
        "reason_system": reason_system,
        "reason_display": reason_display,
        "discharge_code": discharge_code,
        "discharge_system": discharge_system,
        "discharge_display": discharge_display,
    }
    return row, issues

# ---------------------------------------------------------------------
# Observation
# ---------------------------------------------------------------------

def transform_observation(resource):
    issues = []

    patient_id = strip_reference(resource.get("subject", {}).get("reference"))
    encounter_id = strip_reference(resource.get("encounter", {}).get("reference"))

    status = resource.get("status")
    if status and status not in OBSERVATION_STATUSES:
        issues.append(("unexpected_value", f'field status: unexpected value "{status}"'))

    categories = resource.get("category", [])
    category_code, category_system, category_display = first_coding(categories[0] if categories else None)
    code, code_system, code_display = first_coding(resource.get("code"))

    # When: only effectiveDateTime is supported
    effective_datetime = to_utc(resource.get("effectiveDateTime"), "effectiveDateTime", issues)
    for key in resource:
        if key.startswith("effective") and key != "effectiveDateTime":
            issues.append(("unsupported_shape", f"field {key}: only effectiveDateTime is supported"))
    issued_datetime = to_utc(resource.get("issued"), "issued", issues)

    # Value: one shape per observation, in this order
    value = {
        "value_type": None,
        "value_numeric": None, "value_unit": None,
        "value_unit_code": None, "value_unit_system": None,
        "value_code": None, "value_system": None, "value_display": None,
        "value_string": None,
    }
    if "valueQuantity" in resource:
        quantity = resource["valueQuantity"]
        number = quantity.get("value")
        value.update({
            "value_type": "quantity",
            "value_numeric": float(number) if number is not None else None,
            "value_unit": quantity.get("unit"),
            "value_unit_code": quantity.get("code"),
            "value_unit_system": quantity.get("system"),
        })
    elif "valueCodeableConcept" in resource:
        v_code, v_system, v_display = first_coding(resource["valueCodeableConcept"])
        value.update({"value_type": "codeable_concept", "value_code": v_code,
                      "value_system": v_system, "value_display": v_display})
    elif "valueString" in resource:
        value.update({"value_type": "string", "value_string": resource["valueString"]})
    elif "component" in resource:
        value["value_type"] = "component"
    else:
        value["value_type"] = "other"
        value_keys = [k for k in resource if k.startswith("value")]
        shape = ", ".join(value_keys) if value_keys else "no value"
        issues.append(("unsupported_shape", f"value: {shape} is not supported"))

    required = {
        "id": resource.get("id"),
        "subject": patient_id,
        "status": status,
        "code": code,
        "code system": code_system,
    }
    missing = [name for name, v in required.items() if not v]
    if missing:
        issues.append(("rejected_missing_field", "missing field: " + ", ".join(missing)))
        return None, issues

    row = {
        "observation_id": resource["id"],
        "patient_id": patient_id,
        "encounter_id": encounter_id,
        "status": status,
        "category_code": category_code,
        "category_system": category_system,
        "category_display": category_display,
        "code": code,
        "code_system": code_system,
        "code_display": code_display,
        "effective_datetime": effective_datetime,
        "issued_datetime": issued_datetime,
        **value,
    }
    return row, issues


def transform_components(resource, observation_id):
    """Components of one observation -> (rows, issues)."""
    rows, issues = [], []
    seen_codes = set()
    for component in resource.get("component", []):
        code, system, display = first_coding(component.get("code"))
        if not code or not system:
            issues.append(("rejected_missing_field", "component: missing code or code system"))
            continue
        if code in seen_codes:
            # The primary key (observation_id, component_code) needs unique codes
            issues.append(("unexpected_value", f"component {code}: appears twice, second one not loaded"))
            continue
        seen_codes.add(code)

        row = {
            "observation_id": observation_id,
            "component_code": code,
            "component_system": system,
            "component_display": display,
            "value_numeric": None, "value_unit": None,
            "value_unit_code": None, "value_unit_system": None,
        }
        if "valueQuantity" in component:
            quantity = component["valueQuantity"]
            number = quantity.get("value")
            row.update({
                "value_numeric": float(number) if number is not None else None,
                "value_unit": quantity.get("unit"),
                "value_unit_code": quantity.get("code"),
                "value_unit_system": quantity.get("system"),
            })
        else:
            value_keys = [k for k in component if k.startswith("value")]
            shape = ", ".join(value_keys) if value_keys else "no value"
            issues.append(("unsupported_shape", f"component {code}: {shape} is not supported"))
        rows.append(row)
    return rows, issues

# ---------------------------------------------------------------------
# Condition
# ---------------------------------------------------------------------

def transform_condition(resource):
    issues = []

    patient_id = strip_reference(resource.get("subject", {}).get("reference"))
    encounter_id = strip_reference(resource.get("encounter", {}).get("reference"))
    code, code_system, code_display = first_coding(resource.get("code"))

    # Statuses: code only (FHIR requires a single code system for each)
    clinical_status = first_coding(resource.get("clinicalStatus"))[0]
    if clinical_status and clinical_status not in CLINICAL_STATUSES:
        issues.append(("unexpected_value", f'field clinicalStatus: unexpected value "{clinical_status}"'))
    verification_status = first_coding(resource.get("verificationStatus"))[0]
    if verification_status and verification_status not in VERIFICATION_STATUSES:
        issues.append(("unexpected_value", f'field verificationStatus: unexpected value "{verification_status}"'))

    # Dates: only the DateTime shapes are supported for onset and abatement
    onset_datetime = to_utc(resource.get("onsetDateTime"), "onsetDateTime", issues)
    abatement_datetime = to_utc(resource.get("abatementDateTime"), "abatementDateTime", issues)
    for key in resource:
        if (key.startswith("onset") and key != "onsetDateTime") or \
           (key.startswith("abatement") and key != "abatementDateTime"):
            issues.append(("unsupported_shape", f"field {key}: only the DateTime shape is supported"))
    recorded_datetime = to_utc(resource.get("recordedDate"), "recordedDate", issues)

    required = {
        "id": resource.get("id"),
        "subject": patient_id,
        "code": code,
        "code system": code_system,
    }
    missing = [name for name, v in required.items() if not v]
    if missing:
        issues.append(("rejected_missing_field", "missing field: " + ", ".join(missing)))
        return None, issues

    row = {
        "condition_id": resource["id"],
        "patient_id": patient_id,
        "encounter_id": encounter_id,
        "code": code,
        "code_system": code_system,
        "code_display": code_display,
        "clinical_status": clinical_status,
        "verification_status": verification_status,
        "onset_datetime": onset_datetime,
        "abatement_datetime": abatement_datetime,
        "recorded_datetime": recorded_datetime,
    }
    return row, issues

# ---------------------------------------------------------------------
# Quick check: transform the Patient of the first 3 files (no database)
# ---------------------------------------------------------------------

if __name__ == "__main__":
    import json
    from pathlib import Path
    from pprint import pprint

    data_dir = Path(__file__).resolve().parent.parent / "data" / "fhir"
    for f in sorted(data_dir.glob("*.json"))[:3]:
        bundle = json.loads(f.read_text(encoding="utf-8"))
        patient = next(e["resource"] for e in bundle["entry"] if e["resource"]["resourceType"] == "Patient")
        row, issues = transform_patient(patient)
        print(f"\n=== {f.name}")
        pprint(row, sort_dicts=False)
        print("issues:", issues)