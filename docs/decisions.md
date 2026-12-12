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

## Data quality findings (Patient)

- Language labels are inconsistent ("French" vs "French (France)"),
  so the language code is stored instead, and not the label.
- Marital status text mixes short codes ("M", "S") and full
  descriptions ("Never Married"). In the HL7 v3 MaritalStatus code
  system used by the data, "S" officially means "Never Married", so
  the two labels likely refer to the same status. Marital status is
  not loaded (see schema_draft.md), so this does not affect the model.
- 329 patients have both an official and a maiden name; only the
  official name is loaded, selected by `use`, not by list position.
- MRN always equals the Synthea identifier, never the FHIR id.
  The FHIR id is the primary key; the MRN is kept as a staff identifier.

## Interpretation: "clinicians read full records"

- Read as the full clinical record (encounters, observations,
  conditions, comments), not every administrative FHIR field.

## Patient table: data minimization

- Date: 12/12/2026
- Only fields needed by a user or requirement are loaded.
- Full keep/drop list with reasons: see docs/schema_draft.md.
- The raw FHIR files are kept untouched, so nothing is lost.
- Anonymization is separate (Phase 2, analyst only); the main
  database keeps identities for clinicians, patients and data manager.

## Patient table: nullable contact fields

- Date: 12/12/2026
- Choice: phone and address fields are nullable.
- Why: real patients can arrive without contact details (emergencies,
  no fixed address, no phone, visitors from abroad). Requiring them
  would block registration or push staff to enter fake values, which
  is worse data quality than NULL.
- Known limitation: the API has no endpoint to update a patient, so
  missing details can only be added later as a comment.

## Patient table: traceability

- Columns source, creator, creator_role, creation_datetime record
  where each patient came from and, for API registrations, who
  registered them, with which role, and when (UTC).

## Patient table: middle name

- Date: 12/12/2026
- Choice: nullable column middle_name, separate from given_name.
- Definition: the legal middle name as it appears on identity
  documents (e.g. Filipino middle name). Additional given names
  (e.g. Anne in "Mary Anne") stay in given_name, as FHIR recommends.
- Why: the name must be recorded exactly as on identity documents;
  dropping or merging the middle name creates identity mismatches
  between documents.
- Why not "mother's family name" (FHIR extension
  humanname-mothers-family): the origin of a middle name varies with
  family situations (e.g. a child given the mother's middle name), so
  the column stores the name as documented, not its origin.
- Limitation: empty for all ingested patients (not in Synthea data);
  only filled through POST /patients.

## Patient table: birthplace not kept

- Date: 12/12/2026
- Considered for identity vigilance: birthplace is stable and helps
  tell apart patients with the same name and birth date.
- Not kept: the project does not implement identity vigilance, no
  requirement needs it, and it increases re-identification risk.
- Note for a real French deployment: the national health identity
  (INS) relies on birth name, given names, birth date, sex and
  birthplace (as official place codes), so birthplace would be needed.
