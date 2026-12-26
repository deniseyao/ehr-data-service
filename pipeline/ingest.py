"""Ingestion pipeline: load the FHIR bundles into the database.

Usage:
    python pipeline/ingest.py --run-by <name> [--limit N]

Rules: docs/pipeline_spec.md. Connects as ehr_pipeline (least privilege).
Loads: Patient, Encounter, Observation (with components), Condition.
"""
import argparse
import json
from collections import Counter
from pathlib import Path

from sqlalchemy import text

from db import get_engine
from transform import (bundle_resources, transform_components, transform_condition,
                       transform_encounter, transform_observation, transform_patient)
from timeutil import now_utc

DATA_DIR = Path(__file__).resolve().parent.parent / "data" / "fhir"
SOURCE_NAME = "synthea_fhir_r4_sep2019"
DEPENDENT_TYPES = {"Encounter", "Observation", "Condition"}

# Columns never compared on re-runs: they always differ between runs
PIPELINE_COLUMNS = {"source", "ingestion_run_id"}

COMPONENT_COLUMNS = ["component_code", "component_system", "component_display",
                     "value_numeric", "value_unit", "value_unit_code", "value_unit_system"]


def insert_row(conn, table, row):
    columns = ", ".join(row)
    placeholders = ", ".join(f":{c}" for c in row)
    conn.execute(text(f"INSERT INTO {table} ({columns}) VALUES ({placeholders})"), row)


def find_differences(conn, table, key_column, row):
    """Compare an incoming row with the stored one.
    Returns None if no stored row exists, otherwise the list of differences
    (empty list = identical). Pipeline columns are not compared."""
    columns = [c for c in row if c not in PIPELINE_COLUMNS]
    stored = conn.execute(
        text(f"SELECT {', '.join(columns)} FROM {table} WHERE {key_column} = :key"),
        {"key": row[key_column]},
    ).mappings().first()
    if stored is None:
        return None
    return [f"{c} ({stored[c]!r} -> {row[c]!r})" for c in columns if stored[c] != row[c]]


def store_row(conn, table, key_column, row, resource_type, add_issue, stats):
    """Insert a new row, skip an identical one, or log a changed one.
    Never overwrites a stored row (legal record)."""
    differences = find_differences(conn, table, key_column, row)
    if differences is None:
        insert_row(conn, table, row)
        stats[f"{table}: inserted"] += 1
    elif not differences:
        stats[f"{table}: identical (skipped)"] += 1
    else:
        add_issue(resource_type, row[key_column], "changed_resource",
                  "changed fields: " + "; ".join(differences))
        stats[f"{table}: changed (logged, not overwritten)"] += 1


def store_observation(conn, row, components, add_issue, stats):
    """Like store_row, but the observation and its components are compared
    together, as a set: if anything differs, nothing is overwritten."""
    differences = find_differences(conn, "observation", "observation_id", row)
    if differences is None:
        insert_row(conn, "observation", row)
        for component in components:
            insert_row(conn, "observation_component", component)
        stats["observation: inserted"] += 1
        stats["observation_component: inserted"] += len(components)
        return

    # Compare components, matched by their code
    stored = conn.execute(
        text(f"SELECT {', '.join(COMPONENT_COLUMNS)} FROM observation_component "
             "WHERE observation_id = :key"),
        {"key": row["observation_id"]},
    ).mappings().all()
    stored_by_code = {c["component_code"]: dict(c) for c in stored}
    incoming_by_code = {c["component_code"]: {k: c[k] for k in COMPONENT_COLUMNS} for c in components}
    for code in sorted(set(stored_by_code) | set(incoming_by_code)):
        if stored_by_code.get(code) != incoming_by_code.get(code):
            differences.append(f"component {code} differs")

    if not differences:
        stats["observation: identical (skipped)"] += 1
    else:
        add_issue("Observation", row["observation_id"], "changed_resource",
                  "changed fields: " + "; ".join(differences))
        stats["observation: changed (logged, not overwritten)"] += 1


def check_encounter_link(conn, row, valid_encounters, resource_type, id_column, add_issue):
    """Keep the encounter link only if it points to a loaded encounter of the
    same patient; otherwise empty it and log why."""
    encounter_id = row["encounter_id"]
    if encounter_id is None or encounter_id in valid_encounters:
        return
    owner = conn.execute(
        text("SELECT patient_id FROM encounter WHERE encounter_id = :id"), {"id": encounter_id}
    ).scalar()
    if owner is not None and owner != row["patient_id"]:
        add_issue(resource_type, row[id_column], "patient_mismatch",
                  f"encounter {encounter_id} belongs to patient {owner}; encounter_id left empty")
    else:
        add_issue(resource_type, row[id_column], "missing_reference",
                  f"encounter {encounter_id} was rejected or not found; encounter_id left empty")
    row["encounter_id"] = None


def process_file(conn, file_name, bundle, run_id, stats, issues):
    """Load one bundle. Runs inside the file's transaction."""

    def add_issue(resource_type, resource_id, issue_type, details):
        issues.append({
            "source_file": file_name,
            "resource_type": resource_type,
            "resource_id": resource_id,
            "issue_type": issue_type,
            "details": details,
        })

    # --- Bundle structure: a file that is not a Bundle is skipped, never a crash
    resources, bundle_issues, readable = bundle_resources(bundle)
    for issue_type, details in bundle_issues:
        add_issue("Bundle", None, issue_type, details)
    if not readable:
        stats["files not readable as a FHIR Bundle"] += 1
        return

    # --- Patient: exactly one per file
    patients = [r for r in resources if r["resourceType"] == "Patient"]
    if len(patients) != 1:
        add_issue("Patient", None, "rejected_missing_field",
                  f"expected exactly 1 Patient resource, found {len(patients)}")
        stats["files without a usable patient"] += 1
        return

    patient = patients[0]
    row, patient_issues = transform_patient(patient)
    for issue_type, details in patient_issues:
        add_issue("Patient", patient.get("id"), issue_type, details)

    if row is None:
        # Patient rejected: nothing else in the file can be loaded
        dependents = sum(1 for r in resources if r["resourceType"] in DEPENDENT_TYPES)
        add_issue("Patient", patient.get("id"), "missing_reference",
                  f"patient rejected: {dependents} dependent records not loaded")
        stats["patient: rejected"] += 1
        return

    patient_id = row["patient_id"]
    row["ingestion_run_id"] = run_id
    store_row(conn, "patient", "patient_id", row, "Patient", add_issue, stats)

    # --- Encounters
    valid_encounters = set()  # encounters observations and conditions may point to
    for resource in (r for r in resources if r["resourceType"] == "Encounter"):
        row, encounter_issues = transform_encounter(resource)
        for issue_type, details in encounter_issues:
            add_issue("Encounter", resource.get("id"), issue_type, details)
        if row is None:
            stats["encounter: rejected"] += 1
            continue
        if row["patient_id"] != patient_id:
            # One patient per file: an encounter of another patient is an anomaly
            add_issue("Encounter", row["encounter_id"], "missing_reference",
                      f"subject {row['patient_id']} is not this file's patient {patient_id}")
            stats["encounter: rejected"] += 1
            continue
        row["ingestion_run_id"] = run_id
        store_row(conn, "encounter", "encounter_id", row, "Encounter", add_issue, stats)
        valid_encounters.add(row["encounter_id"])

    # --- Observations (with their components)
    for resource in (r for r in resources if r["resourceType"] == "Observation"):
        row, observation_issues = transform_observation(resource)
        for issue_type, details in observation_issues:
            add_issue("Observation", resource.get("id"), issue_type, details)
        if row is None:
            stats["observation: rejected"] += 1
            continue
        if row["patient_id"] != patient_id:
            add_issue("Observation", row["observation_id"], "missing_reference",
                      f"subject {row['patient_id']} is not this file's patient {patient_id}")
            stats["observation: rejected"] += 1
            continue
        check_encounter_link(conn, row, valid_encounters, "Observation", "observation_id", add_issue)

        components, component_issues = transform_components(resource, row["observation_id"])
        for issue_type, details in component_issues:
            add_issue("Observation", row["observation_id"], issue_type, details)

        row["ingestion_run_id"] = run_id
        store_observation(conn, row, components, add_issue, stats)

    # --- Conditions
    for resource in (r for r in resources if r["resourceType"] == "Condition"):
        row, condition_issues = transform_condition(resource)
        for issue_type, details in condition_issues:
            add_issue("Condition", resource.get("id"), issue_type, details)
        if row is None:
            stats["patient_condition: rejected"] += 1
            continue
        if row["patient_id"] != patient_id:
            add_issue("Condition", row["condition_id"], "missing_reference",
                      f"subject {row['patient_id']} is not this file's patient {patient_id}")
            stats["patient_condition: rejected"] += 1
            continue
        check_encounter_link(conn, row, valid_encounters, "Condition", "condition_id", add_issue)
        row["ingestion_run_id"] = run_id
        store_row(conn, "patient_condition", "condition_id", row, "Condition", add_issue, stats)


def log_issues(engine, run_id, issues):
    """Save issues in their own transaction, so they are kept even if the
    file's data was not loaded."""
    with engine.begin() as conn:
        for issue in issues:
            insert_row(conn, "data_quality_issue",
                       {"run_id": run_id, "detected_datetime": now_utc(), **issue})


def run_by_name(value):
    """--run-by: 1 to 100 characters (the run_by column)."""
    value = value.strip()
    if not 1 <= len(value) <= 100:
        raise argparse.ArgumentTypeError("must be 1 to 100 characters")
    return value


def non_negative(value):
    """--limit must be a whole number, 0 or more."""
    number = int(value)
    if number < 0:
        raise argparse.ArgumentTypeError("must be 0 or more")
    return number


def main():
    parser = argparse.ArgumentParser(description="Load FHIR bundles into the EHR database.")
    parser.add_argument("--run-by", type=run_by_name, required=True,
                        help="Name of the data manager running the pipeline")
    parser.add_argument("--limit", type=non_negative, help="Only process the first N files (for testing)")
    args = parser.parse_args()

    engine = get_engine("pipeline")
    files = sorted(DATA_DIR.glob("*.json"))
    if args.limit is not None:
        files = files[:args.limit]

    # 1. Open the run
    with engine.begin() as conn:
        result = conn.execute(
            text("INSERT INTO ingestion_run (run_by, run_by_role, source_name, started_datetime, status) "
                 "VALUES (:run_by, 'data_manager', :source, :started, 'running')"),
            {"run_by": args.run_by, "source": SOURCE_NAME, "started": now_utc()},
        )
        run_id = result.lastrowid
    print(f"Run {run_id} started by {args.run_by} on {len(files)} files")

    stats = Counter()
    issue_counts = Counter()
    files_read = 0
    status = "failed"

    # 2. Process each file; 3. close the run, even if something crashes
    try:
        for f in files:
            issues = []
            try:
                bundle = json.loads(f.read_text(encoding="utf-8"))
            except (json.JSONDecodeError, UnicodeDecodeError) as e:
                issues.append({"source_file": f.name, "resource_type": None, "resource_id": None,
                               "issue_type": "parse_error", "details": str(e)})
            else:
                with engine.begin() as conn:  # one transaction per file
                    process_file(conn, f.name, bundle, run_id, stats, issues)
            files_read += 1
            if issues:
                log_issues(engine, run_id, issues)
                issue_counts.update(i["issue_type"] for i in issues)
        status = "completed"
    finally:
        with engine.begin() as conn:
            conn.execute(
                text("UPDATE ingestion_run SET status = :status, finished_datetime = :finished, "
                     "files_read = :files WHERE run_id = :run_id"),
                {"status": status, "finished": now_utc(), "files": files_read, "run_id": run_id},
            )

    # 4. Summary
    print(f"Run {run_id} {status}: {files_read} files read")
    for label, n in sorted(stats.items()):
        print(f"  {label}: {n}")
    print("Issues:", dict(issue_counts) if issue_counts else "none")


if __name__ == "__main__":
    main()