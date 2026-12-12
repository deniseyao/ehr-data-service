# Decision log

## Pipeline: ETL in Python

- Date: 12/12/2026
- Choice: ETL (flatten JSON in Python, then load clean tables)
- Alternative: ELT (load raw JSON, transform with SQL)
- Why: FHIR resources have varied structures (4 observation value shapes,
  patient link stored as either `subject` or `patient`), which are easier to
  handle in Python than in SQL. Traceability is kept because the original
  JSON files are never modified.

## Database: MySQL 8.0

- Date: 12/12/2026
- Choice: MySQL
- Alternative: PostgreSQL
- Why: ETL does not need PostgreSQL's advanced JSON storage. Timestamps are
  converted to UTC in Python before loading (MySQL DATETIME has no timezone).

## Data findings (from exploration scripts)

- 1,180 patient files, 0 parsing errors
- Observations: 259,929 total, 4 value shapes:
  valueQuantity 223,503 / valueCodeableConcept 23,137 /
  component 12,842 / valueString 447
- Condition coverage: 1,153 of 1,180 patients (chosen as 2nd fact type)
- Practitioners: 1,036 distinct out of 2,980 entries (duplicated across files)

## Scope

- Excluded: Claim, ExplanationOfBenefit (billing, not clinical),
  Practitioner, Organization (not required, heavily duplicated)
