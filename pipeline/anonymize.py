"""Build the anonymized research extract (Phase 2).

Usage:  python pipeline/anonymize.py --run-by <name> [--show-errors]

Reads the clinical database as ehr_anonymizer, in one consistent snapshot;
builds the extract in memory (anonymize_rules.build_extract); then replaces
the research database ehr_research in one transaction. Every run, completed
or failed, writes one extract_run row. Prints counts and measures only,
never ids or values. Rules: docs/anonymization_spec.md.
"""
import argparse
import sys
import traceback

from sqlalchemy import text

from anonymize_rules import (TABLE_COLUMNS, PrivacyCheckFailed, SecretsSource,
                             build_extract, missingness)
from db import get_engine
from timeutil import now_utc

RUN_BY_ROLE = "data_manager"   # only the data manager runs the extract
BATCH_SIZE = 5000

OBSERVATION_COLUMNS = (
    "observation_id, patient_id, encounter_id, status, category_code, category_system, "
    "category_display, code, code_system, code_display, effective_datetime, "
    "issued_datetime, value_type, value_numeric, value_unit, value_unit_code, "
    "value_unit_system, value_code, value_system, value_display")

# Only the columns the anonymizer is granted (pipeline/research_users.sql)
SOURCE_QUERIES = {
    "patients": "SELECT patient_id, gender, birth_date, deceased_datetime, creation_datetime "
                "FROM ehr.patient ORDER BY patient_id",
    "encounters": "SELECT encounter_id, patient_id, status, class_code, class_system, "
                  "type_code, type_system, type_display, start_datetime, end_datetime, "
                  "reason_code, reason_system, reason_display, "
                  "discharge_code, discharge_system, discharge_display "
                  "FROM ehr.encounter ORDER BY encounter_id",
    "observations": f"SELECT {OBSERVATION_COLUMNS} FROM ehr.v_anonymizer_observation "
                    "ORDER BY observation_id",
    # Components of the observations visible through the view only
    "components": "SELECT c.observation_id, c.component_code, c.component_system, "
                  "c.component_display, c.value_numeric, c.value_unit, c.value_unit_code, "
                  "c.value_unit_system "
                  "FROM ehr.observation_component c "
                  "JOIN ehr.v_anonymizer_observation o ON o.observation_id = c.observation_id "
                  "ORDER BY c.observation_id, c.component_code",
    "conditions": "SELECT condition_id, patient_id, encounter_id, code, code_system, "
                  "code_display, clinical_status, verification_status, "
                  "onset_datetime, abatement_datetime, recorded_datetime "
                  "FROM ehr.patient_condition ORDER BY condition_id",
}

# Parents before children; deleted in the reverse order
TABLE_ORDER = list(TABLE_COLUMNS)

RUN_COLUMNS = ["run_by", "run_by_role", "started_datetime", "finished_datetime", "status",
               "failure_reason", "patients", "encounters", "observations", "components",
               "conditions", "k_anonymity", "l_diversity", "l_entropy", "alpha_max",
               "alpha_records", "t_closeness",
               "suppressed_cell_share", "withheld_codes"]


def read_source(engine):
    """Read everything in one REPEATABLE READ transaction: all queries see
    the same snapshot, even if the pipeline loads data meanwhile."""
    with engine.connect() as conn:
        conn = conn.execution_options(isolation_level="REPEATABLE READ")
        with conn.begin():
            return {name: [dict(row) for row in conn.execute(text(query)).mappings()]
                    for name, query in SOURCE_QUERIES.items()}


def insert_rows(conn, table, rows):
    columns = TABLE_COLUMNS[table]
    sql = text(f"INSERT INTO {table} ({', '.join(columns)}) "
               f"VALUES ({', '.join(':' + c for c in columns)})")
    for i in range(0, len(rows), BATCH_SIZE):
        conn.execute(sql, rows[i:i + BATCH_SIZE])


def insert_run(conn, run):
    sql = text(f"INSERT INTO extract_run ({', '.join(RUN_COLUMNS)}) "
               f"VALUES ({', '.join(':' + c for c in RUN_COLUMNS)})")
    return conn.execute(sql, run).lastrowid


def write_extract(engine, result, run):
    """Replace the extract and record the run, in one transaction: the
    analyst sees the old extract or the new one, never a half-built one."""
    tables = result["tables"]
    with engine.begin() as conn:
        for table in reversed(TABLE_ORDER):
            conn.execute(text(f"DELETE FROM {table}"))
        for table in TABLE_ORDER:
            insert_rows(conn, table, tables[table])
        run["finished_datetime"] = now_utc()
        extract_id = insert_run(conn, run)
        conn.execute(
            text("INSERT INTO extract_missingness "
                 "(extract_id, table_name, column_name, missing_count, total_count) "
                 "VALUES (:extract_id, :table_name, :column_name, :missing, :total)"),
            [{"extract_id": extract_id, "table_name": t, "column_name": c,
              "missing": m, "total": n} for t, c, m, n in missingness(tables)])
    return extract_id


def run_by_name(value):
    """--run-by: 1 to 100 characters (the run_by column)."""
    value = value.strip()
    if not 1 <= len(value) <= 100:
        raise argparse.ArgumentTypeError("must be 1 to 100 characters")
    return value


def main():
    parser = argparse.ArgumentParser(description="Build the anonymized research extract.")
    parser.add_argument("--run-by", type=run_by_name, required=True,
                        help="name of the data manager running the extract")
    parser.add_argument("--show-errors", action="store_true",
                        help="print the full error on screen (it can quote clinical "
                             "values; never stored in extract_run)")
    args = parser.parse_args()

    started = now_utc()
    run = {column: None for column in RUN_COLUMNS}
    run.update(run_by=args.run_by, run_by_role=RUN_BY_ROLE, started_datetime=started)
    engine = get_engine("anonymizer")
    completed = False
    try:
        print("Reading the clinical database (one snapshot)...")
        source = read_source(engine)
        print("Read: " + ", ".join(f"{len(rows)} {name}" for name, rows in source.items()))

        print("Building the extract...")
        result = build_extract(source, extract_date=started, rng=SecretsSource())
        tables, measures = result["tables"], result["measures"]
        run.update(measures)
        run.update(status="completed",
                   patients=len(tables["research_patient"]),
                   encounters=len(tables["research_encounter"]),
                   observations=len(tables["research_observation"]),
                   components=len(tables["research_observation_component"]),
                   conditions=len(tables["research_condition"]))

        print("Writing the extract (one transaction)...")
        extract_id = write_extract(engine, result, run)
        completed = True
        print(f"Extract {extract_id} completed.")
        for table, rows in tables.items():
            print(f"  {table}: {len(rows)} rows")
        for name, value in measures.items():
            print(f"  {name}: {value}")
        return 0
    except PrivacyCheckFailed as exc:
        run["failure_reason"] = str(exc)
        print(f"Extract refused: {exc}")
    except Exception as exc:
        # Only the error type: a database error can quote an id or a value
        run["failure_reason"] = type(exc).__name__
        print(f"Extract failed: {type(exc).__name__}"
              + ("" if args.show_errors else " (run again with --show-errors for details)"))
        if args.show_errors:
            traceback.print_exc()
    finally:
        if not completed:
            if run["failure_reason"] is None:
                run["failure_reason"] = "Interrupted"
            failed = {column: None for column in RUN_COLUMNS}
            failed.update(run_by=run["run_by"], run_by_role=RUN_BY_ROLE,
                          started_datetime=started, finished_datetime=now_utc(),
                          status="failed", failure_reason=run["failure_reason"])
            try:
                with engine.begin() as conn:
                    print(f"Failed run recorded as extract {insert_run(conn, failed)}; "
                          "the previous extract is unchanged.")
            except Exception as exc:
                print(f"The failed run could not be recorded ({type(exc).__name__}).")
    return 1


if __name__ == "__main__":
    sys.exit(main())
