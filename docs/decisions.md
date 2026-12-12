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

## Nullable rule (from encounter onwards)

- A column is NOT NULL where FHIR makes the field mandatory, or where
  the project's model or requirements need it. Other fields are
  nullable even if 100% present in the Synthea sample, because real
  feeds may omit them (e.g. a planned encounter has no period yet).
- Mandatory in FHIR: Encounter status and class; Observation status
  and code.
- Required by the model: the patient link (patient_id). FHIR makes
  subject optional, but every endpoint is organized by patient, so a
  record without a patient could never be served. Such records are
  rejected by the pipeline and logged, not silently loaded.
- Required by the brief: code and code system for clinical facts
  ("code, coding system, human-readable label"). Records without
  them are rejected and logged. The label stays nullable because it
  can be recovered from the code system; the code cannot.
- Correction (13/12/2026): an earlier version of this rule said FHIR
  makes the Encounter subject mandatory. It is optional in FHIR R4.

## Encounter table: design for real feeds, not only the sample

- Date: 12/12/2026
- status is kept although always "finished" here: real feeds contain
  planned, in-progress, cancelled and entered-in-error encounters.
  entered-in-error records are flagged, never deleted (legal record).
- end_datetime is nullable: in-progress encounters have no end yet.
- discharge disposition is kept although sparse (158 of 2,108
  inpatient stays): real inpatient stays almost always have one.

## Encounter table: lists reduced to their first entry

- type, reasonCode and their coding lists always contain exactly one
  entry in this data. Only the first entry is loaded.
- Limitation: if a future feed has several types, several reasons,
  or several codings of the same concept, only the first is kept.

## Encounter table: practitioner and organization

- Not loaded in the core model: not required, heavily duplicated
  across files (1,036 distinct practitioners out of 2,980 entries).
- Can be added later as tables with foreign keys from encounter;
  the raw files are kept and ingestion is repeatable.

## Data quality findings (Encounter)

- Every encounter ends after or at its start (no invalid periods).
- class has no human-readable label in the source (code and system
  only), so labels must come from the HL7 ActCode code system.
- Discharge disposition is recorded for only 7.5% of inpatient stays.

## Observation table: values

- Date: 13/12/2026
- One set of columns per value shape (quantity, coded, string), plus
  value_type saying which one is filled. Each row fills only the
  columns for its shape.
- Components (several sub-values, no single value) go in a separate
  table, observation_component, linked by observation_id.
- Unexpected value shapes (FHIR allows boolean, integer, range,
  ratio...) get value_type = "other" and are logged, so no value is
  lost silently.
- Units: both the readable unit and the UCUM code are stored. They
  are identical in this data but can differ in real feeds.

## Observation table: design for real feeds

- status is kept although always "final" here: real feeds include
  preliminary, amended, corrected and entered-in-error results.
- issued is kept although always within one minute of the
  measurement here: real lab results are often issued hours or days
  later, and when a result entered the record matters for a legal
  record.
- Only effectiveDateTime is supported; other FHIR shapes
  (effectivePeriod, effectiveInstant...) are logged.

## Observation table: sensitive values

- valueString contains special-category data: sexual orientation
  ("heterosexual"), HIV status, social situation ("Patient is
  homeless").
- Kept in the main database: they are part of the clinical record
  and clinicians need them (e.g. HIV status).
- Flagged for Phase 2: these observations must be excluded or
  generalized in the analyst's anonymized extract.

## Data quality findings (Observation)

- Category "vital-signs" (77,124) vs "vital-sign" (107): same concept,
  inconsistent codes. Stored as received; the pipeline does not
  rewrite source data.
- Some numeric results are stored as text ("less than 1.8",
  "greater than 2.2"), so they cannot be compared numerically.
- issued is always within one minute of effectiveDateTime (a Synthea
  simplification).
- Components appear on blood pressure (12,840) and PROMIS
  questionnaires (2), always with exactly 2 components.
- Every observation has exactly one category and one LOINC coding.
