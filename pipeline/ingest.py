"""Ingestion pipeline: load the FHIR bundles into the database.

Usage:
    python pipeline/ingest.py --run-by <name> [--limit N]

Rules: docs/pipeline_spec.md. Connects as ehr_pipeline (least privilege).
Currently loads: Patient.
"""
import argparse
import json
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

from sqlalchemy import text

from db import get_engine
from transform import transform_patient

DATA_DIR = Path(__file__).resolve().parent.parent / "data" / "fhir"
SOURCE_NAME = "synthea_fhir_r4_sep2019"
DEPENDENT_TYPES = {"Encounter", "Observation", "Condition"}


def now_utc():
    """Current time in UTC, without timezone, to the millisecond."""
    dt = datetime.now(timezone.utc).replace(tzinfo=None)
    return dt.replace(microsecond=(dt.microsecond // 1000) * 1000)


def insert_row(conn, table, row):
    columns = ", ".join(row)
    placeholders = ", ".join(f":{c}" for c in row)
    conn.execute(text(f"INSERT INTO {table} ({columns}) VALUES ({placeholders})"), row)


def find_differences(conn, table, key_column, row, ignore):
    """Compare an incoming row with the stored one.
    Returns None if no stored row exists, otherwise the list of differences
    (empty list = identical). Columns in `ignore` are not compared."""
    columns = [c for c in row if c not in ignore]
    stored = conn.execute(
        text(f"SELECT {', '.join(columns)} FROM {table} WHERE {key_column} = :key"),
        {"key": row[key_column]},
    ).mappings().first()
    if stored is None:
        return None
    return [f"{c} ({stored[c]!r} -> {row[c]!r})" for c in columns if stored[c] != row[c]]


def process_file(conn, file_name, bundle, run_id, stats, issues):
    """Load one bundle. Runs inside the file's transaction."""
    resources = [e["resource"] for e in bundle.get("entry", [])]

    def add_issue(resource_type, resource_id, issue_type, details):
        issues.append({
            "source_file": file_name,
            "resource_type": resource_type,
            "resource_id": resource_id,
            "issue_type": issue_type,
            "details": details,
        })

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
        stats["patients rejected"] += 1
        return

    row["ingestion_run_id"] = run_id
    differences = find_differences(conn, "patient", "patient_id", row,
                                   ignore={"source", "ingestion_run_id"})
    if differences is None:
        insert_row(conn, "patient", row)
        stats["patients inserted"] += 1
    elif not differences:
        stats["patients identical (skipped)"] += 1
    else:
        add_issue("Patient", row["patient_id"], "changed_resource",
                  "changed fields: " + "; ".join(differences))
        stats["patients changed (logged, not overwritten)"] += 1


def log_issues(engine, run_id, issues):
    """Save issues in their own transaction, so they are kept even if the
    file's data was not loaded."""
    with engine.begin() as conn:
        for issue in issues:
            insert_row(conn, "data_quality_issue",
                       {"run_id": run_id, "detected_datetime": now_utc(), **issue})


def main():
    parser = argparse.ArgumentParser(description="Load FHIR bundles into the EHR database.")
    parser.add_argument("--run-by", required=True, help="Name of the data manager running the pipeline")
    parser.add_argument("--limit", type=int, help="Only process the first N files (for testing)")
    args = parser.parse_args()

    engine = get_engine("pipeline")
    files = sorted(DATA_DIR.glob("*.json"))
    if args.limit:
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