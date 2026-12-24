"""Export the research extract for the one-time pyCANON cross-check.

Usage:  python pipeline/export_crosscheck.py

Reads ehr_research as ehr_analyst (pseudonymized data only) and writes two
CSV files to data/ (git-ignored):
  crosscheck_patients.csv    one row per patient: age_band, gender, deceased
  crosscheck_conditions.csv  one row per patient and condition code
                             (a code counts once per patient), with the
                             patient's quasi-identifiers
No pseudonym is written: the cross-check only needs the classes and codes.
pyCANON cannot install on Python 3.14 for Windows, so the measures are
recomputed with it in a separate environment (docs/anonymization_spec.md,
section 8).
"""
import csv

from sqlalchemy import text

from db import PROJECT_ROOT, get_engine

QUERIES = {
    "crosscheck_patients.csv":
        "SELECT age_band, gender, deceased FROM research_patient",
    "crosscheck_conditions.csv":
        "SELECT DISTINCT p.patient_pid, p.age_band, p.gender, p.deceased, "
        "c.code_system, c.code "
        "FROM research_patient p JOIN research_condition c ON c.patient_pid = p.patient_pid",
}


def main():
    out_dir = PROJECT_ROOT / "data"
    with get_engine("analyst").connect() as conn:
        extract_id = conn.execute(text(
            "SELECT MAX(extract_id) FROM extract_run WHERE status = 'completed'")).scalar()
        for name, query in QUERIES.items():
            result = conn.execute(text(query))
            columns = [c for c in result.keys() if c != "patient_pid"]
            rows = [[row[c] for c in columns] for row in result.mappings()]
            with open(out_dir / name, "w", newline="", encoding="utf-8") as f:
                writer = csv.writer(f)
                writer.writerow(columns)
                writer.writerows(rows)
            print(f"{name}: {len(rows)} rows")
    print(f"Exported from extract {extract_id}.")


if __name__ == "__main__":
    main()
