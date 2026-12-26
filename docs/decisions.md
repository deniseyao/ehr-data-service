# Decision log

## Pipeline: ETL in Python

- Date: 12/12/2026
- Choice: ETL (flatten JSON in Python, then load clean tables)
- Alternative: ELT (load raw JSON, transform with SQL)
- Why: FHIR resources have varied structures that are easier to handle
  in Python than in SQL: 4 observation value shapes plus components,
  lists selected by meaning (official name, phone, home address, MRN),
  `urn:uuid:` prefixes stripped from references, and timezone offsets
  converted to UTC. Traceability is kept because the original JSON
  files are never modified.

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
  and code; Condition subject.
- Required by the model: the patient link (patient_id). FHIR makes
  subject optional for Encounter and Observation, but every endpoint
  is organized by patient, so a record without a patient could never
  be served. Such records are rejected by the pipeline and logged,
  not silently loaded.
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

## Consistency review (13/12/2026)

All tables were checked against each other and against the rules
above. Fixes applied:

### Patient: required identity fields

- family_name, given_name, gender and birth_date stay NOT NULL,
  although FHIR makes them optional: the model requires every patient
  to be identifiable.
- Unidentified patients (e.g. unconscious emergency arrivals) get a
  provisional identity (placeholder name, estimated birth date), as
  in hospital identity vigilance practice, corrected later.
- FHIR patients missing these fields are rejected and logged.

### Patient: list selection by meaning, not position

- Like the name (selected by use = official), phone and address are
  selected by meaning: phone = first telecom entry with
  system = phone; address = the entry with use = home, otherwise the
  first one.
- Reason: telecom can hold several phones and emails, and address can
  hold home, work and old addresses; position is not guaranteed.

### Patient: other shapes of deceased

- Only deceasedDateTime is supported. FHIR also allows
  deceasedBoolean (true without a date); these cases are logged.

### Patient: language system

- The language code is assumed to be BCP-47 (always the case in
  this data). FHIR only prefers this system, so a feed using another
  one would need a language_system column.

### Naming

- Coded values follow the pattern X_code, X_system, X_display.
  value_code_system was renamed value_system to match.
- All datetime columns are stored in UTC, including patient's
  deceased_datetime and creation_datetime.

### Open point

- Several rules say records are "rejected and logged". Where logs
  are stored (log file per run or log table) is decided with the
  pipeline design; it also supports the data manager's
  "monitor data quality" role.

## Condition table: name

- Date: 13/12/2026
- Table named patient_condition, not condition: CONDITION is a
  reserved word in MySQL, and every query would need backticks.
- Not named diagnosis: FHIR Conditions include disorders, findings
  and situations (SNOMED semantic tags), not only diagnoses.

## Condition table: design for real feeds

- verification_status is kept although always "confirmed" here:
  real feeds include provisional, refuted and entered-in-error.
  A wrong diagnosis is marked refuted, never deleted (legal record).
- recorded_datetime is kept although always equal to onset here:
  in reality conditions are often recorded long after they begin.
- Only onsetDateTime and abatementDateTime are supported; other FHIR
  shapes (age, period, range, string) are logged.
- Status codes are stored without their system: FHIR requires a
  single code system for each, and the codes are readable words.

## Condition table: episodes

- The same condition can appear several times for one patient (e.g.
  three separate viral sinusitis entries), each with its own id and
  dates. Each row is an episode, not a duplicate.

## API: conditions endpoint

- The brief's endpoint list has no endpoint for conditions, so the
  second fact type would be loaded but never visible.
- Added GET /patients/{id}/conditions, with the same permissions as
  /observations (clinician: yes, patient: own only, data manager:
  yes). The brief's list is a minimum, so this is allowed.

## Data quality findings (Condition)

- End date and clinical status are fully consistent: all 4,598
  resolved conditions have an end date, none of the 4,168 active
  ones do.
- Every end date is after or at its onset.
- recordedDate always equals onsetDateTime (Synthea simplification).
- Every condition is confirmed and coded with exactly one SNOMED CT
  code.

## Comment table

- Date: 13/12/2026
- Not from FHIR: designed from the brief ("append-only; who, which
  role, when, and what they refer to").
- Primary key: auto-increment. The brief only requires a
  server-generated id; comments all come from the API (no FHIR id
  format to match, unlike API-registered patients, which use UUIDs
  to match ingested patient ids), and auto-increment keeps them
  naturally ordered.
- Traceability columns: author, author_role, comment_datetime.
  Domain-specific names ("author" of a note) are used rather than
  the generic creator columns of patient. They are NOT NULL, since
  every comment is written through the API.
- comment_datetime is set by the server in UTC, never by the client,
  so it cannot be faked.
- What a comment refers to: the patient (always), plus optionally one
  specific encounter, observation or condition, through nullable
  foreign keys. The database rejects references to items that do not
  exist; the API checks that they belong to the same patient and
  that at most one is filled.
- Corrections: append-only means a mistaken comment cannot be edited
  or deleted. A correction is a new comment with corrects_comment_id
  pointing to the original, so both stay visible and linked.
  Corrections can chain.
- Append-only is enforced at two levels: the API has no update or
  delete route for comments, and the database user used by the API
  will only have SELECT and INSERT rights on this table.
- COMMENT is a non-reserved MySQL keyword, so the table name works
  without backticks (unlike CONDITION).

## Database checks (two levels of protection)

- Fixed value lists are enforced by CHECK constraints in the database
  as well as by the API: patient.source, patient.creator_role,
  observation.value_type, comment.author_role. Even a bug in the code
  cannot store an invalid value.
- Same "two levels" logic as append-only.
- Scope refined on 13/12/2026: only project-defined lists get a
  CHECK; see "Schema draft review".

## Limitations (comments)

- The author cannot be verified: authentication is out of scope, so
  the API takes the caller's identity and role from the request.
  In a real hospital, author would come from a verified login.

## Consequences for later steps

- Pipeline: comments have foreign keys to ingested rows, so MySQL
  refuses to delete those rows once comments exist (good for the
  legal record). Re-running ingestion must therefore skip existing
  rows, never delete and reload the ingested tables.
- Phase 2: comment content is free text and may contain identifying
  details (names, addresses, family information). It cannot be
  reliably anonymized, so the analyst's extract excludes comment
  content (counts at most).

## Full model review (13/12/2026)

### Code filter includes component codes

- /observations?code= searches observation codes and component codes.
- Reason: values like systolic blood pressure (8480-6) exist only as
  components of blood pressure observations (55284-4). Searching
  observation codes only would return nothing for them, although
  there are 12,840 systolic values.
- The parent observation is returned with all its components.
- An index on observation_component(component_code) supports this.

### Patient consistency check in the pipeline

- An observation or condition links to both a patient and an
  encounter. The pipeline checks that the encounter belongs to the
  same patient, and logs any mismatch (data quality monitoring).

### language_code widened to VARCHAR(35)

- BCP-47 codes can exceed 10 characters with regional variants; the
  standard recommends allowing up to 35.

### Carried forward to later steps

- Pipeline: skip existing rows, never delete and reload (comments
  lock ingested rows); decide where logs go; patient consistency
  check.
- API: reject blank comments; order comments by comment_datetime
  then comment_id; search component codes in ?code=; decide patient
  summary contents; pagination for list endpoints.
- Report limitations: author not verified; first entry only for
  some lists; other FHIR shapes (effective, onset, abatement,
  deceased) not supported; language assumed BCP-47.
- Phase 2: exclude comment content, sensitive observation values and
  identifying patient fields (name, street, phone, MRN).
- Optional extension: practitioner and organization tables.

## Schema draft review (13/12/2026)

- CHECK scope: CHECK constraints only cover value lists defined by
  the project (source, creator_role, value_type, author_role).
  FHIR-coded values (gender, statuses) are stored as received and
  validated by the pipeline, which logs unexpected values. A CHECK
  on them would make MySQL reject the insert with an error, taking
  the decision away from the pipeline, which should store the value
  as received and log it.
- class_system made nullable: FHIR requires the encounter's class but
  not the system inside it, and the brief's code + system requirement
  applies to clinical facts, which a visit category is not.
  class_code stays NOT NULL (a class without a code means nothing).
- category_display widened to VARCHAR(512), like every other
  \_display column.
- A conventions section was added at the top of schema_draft.md,
  gathering the rules that apply to every table.

## Re-analysis against the brief (13/12/2026)

### Changed resources are logged, never overwritten or skipped silently

- The brief says the data manager must not "overwrite clinical
  observations silently". Skipping an existing row without checking
  is silent too.
- On a re-run, the pipeline compares an incoming resource with the
  stored row: identical rows are skipped; rows whose content differs
  are not overwritten and are logged as changed_resource.

### Ingestion traceability and data quality tables

- New tables ingestion_run (one row per pipeline run: who, role,
  when, outcome) and data_quality_issue (one row per problem found).
- New column ingestion_run_id on patient, encounter, observation and
  patient_condition: the run that loaded each row. Components inherit
  it from their observation; API patients have their own
  traceability columns, so it stays empty for them.
- Why: the brief makes the data manager responsible for running the
  pipeline and monitoring data quality, and requires additions to be
  traceable (who, which role, when). Ingestion adds most of the data,
  so it must be traceable too.
- Why tables rather than a log file: tables can be queried (e.g. all
  issues from the last run), so data quality can actually be
  monitored, and later exposed to the data manager.
- This resolves the open point "where are logs stored".

### API database user: no UPDATE or DELETE anywhere

- The API connects as a separate database user with SELECT on all
  tables and INSERT only on patient and comment. No UPDATE or DELETE
  on any table.
- Extends the earlier comment-only rule to the whole database, since
  the brief forbids any endpoint from modifying or deleting clinical
  data. The pipeline loads data as ehr_admin.
- Superseded on 13/12/2026 by "Database users: least privilege":
  SELECT is granted table by table (not on all tables), and the
  pipeline loads data as ehr_pipeline, not ehr_admin.

## Limitations (versioning)

- One version is stored per FHIR id. In FHIR, an amended or corrected
  result often keeps the same id, so the new version cannot be stored
  without overwriting the original. It is logged as changed_resource
  for review instead of being lost silently. A full version history
  (one row per version) is beyond the brief.

## Schema review after ingestion tables (13/12/2026)

- CHECK list extended to the new project-defined lists: run_by_role,
  ingestion_run status, issue_type.
- The pipeline updates its own ingestion_run row at the end of a run
  (status, finished_datetime, files_read). This is the only UPDATE in
  the system; it concerns operational metadata, never clinical data.
- New CHECK on patient: every row is traceable by its origin.
  source = 'fhir' requires ingestion_run_id; source = 'api' requires
  creator, creator_role and creation_datetime.
- Load order: ingestion_run first, then patient, encounter,
  observation, observation_component, patient_condition.

## Patient mismatch handling (13/12/2026)

- An observation or condition whose encounter belongs to another
  patient is loaded with its patient link (from subject), with
  encounter_id left empty, and logged as patient_mismatch.
- Rejecting it would lose a valid measurement; loading the wrong
  link would store data known to be inconsistent.

## schema.sql review (13/12/2026)

### DATETIME(3) for all datetime columns

- FHIR timestamps can include milliseconds (e.g. issued
  "06:22:41.399"). Plain DATETIME stores whole seconds and rounds the
  fraction, so stored values would differ from the source.
- It would also break change detection: on a re-run, every
  observation would differ from its stored row by the lost
  milliseconds and be logged as changed_resource.
- DATETIME(3) keeps milliseconds, at one extra byte per value.

### DATETIME rather than TIMESTAMP

- TIMESTAMP only covers 1970 to 2038; the data has encounters and
  conditions from 1965, and clinical records are kept for decades.
- TIMESTAMP converts values using the connection's timezone setting,
  so the same stored value can read back differently depending on
  configuration. DATETIME stores exactly what it receives; the
  pipeline converts every timestamp to UTC before loading.

### Collation utf8mb4_bin

- utf8mb4_unicode_ci compares case-insensitively and
  accent-insensitively. FHIR ids are case-sensitive by specification,
  so "abc" and "ABC" would wrongly collide as the same key.
- utf8mb4_bin compares exactly, consistent with storing values as
  received. Set on every table, since foreign keys require both sides
  to share the same collation.
- Side effect: sorting by text puts uppercase before lowercase; no
  endpoint depends on alphabetical order.

### Next step: database users

- schema.sql creates tables only. The API user (SELECT on all tables,
  INSERT only on patient and comment) is created in a separate
  users.sql, run once by root, since ehr_admin cannot create users.
- Superseded on 13/12/2026 by "Database users: least privilege":
  the API's SELECT is granted table by table, and a separate
  ehr_pipeline user was added.

## Tables created (13/12/2026)

- schema.sql run as ehr_admin on the empty ehr database: 8 tables
  and 9 CHECK constraints created.
- MySQL accepted the two CHECKs on foreign key columns
  (chk_comment_single_target, chk_patient_traceability). This is
  allowed because no foreign key has a cascading action. Both rules
  are therefore enforced at database level as well as in the API.

## Database users: least privilege (13/12/2026)

- Each user gets exactly the rights it needs (pipeline/users.sql):
  - ehr_admin: schema setup only.
  - ehr_pipeline: SELECT and INSERT on the pipeline and clinical
    tables; UPDATE only on status, finished_datetime and files_read
    of ingestion_run (closing a run); no DELETE; no access to comment.
  - ehr_api: SELECT on the clinical tables and comment; INSERT on
    patient and comment only; no UPDATE or DELETE; no access to the
    pipeline tables.
- Grants are table by table, not on `ehr.*`: `ehr.*` would also cover
  any future table (e.g. a Phase 2 extract) without a deliberate
  decision.
- The pipeline's "never overwrite, never delete" rule is now enforced
  by the database as well as by its code (two levels, as for the API).
- Column-level INSERT on patient for ehr_api excludes
  ingestion_run_id: an API-registered patient can never pass as an
  ingested one, since chk_patient_traceability then requires
  source = 'api' with creator, creator_role and creation_datetime.
- Column-level INSERT on comment for ehr_api excludes comment_id:
  comment ids are always generated by the database ("the server
  generates identifiers").
- Placeholder passwords are created with PASSWORD EXPIRE: an account
  cannot run any query until root sets its real password, so the
  placeholder can never stay in use by accident. Real passwords live
  only in .env.
- Users accept local connections only ('localhost'). The Docker
  deployment (Step 3) needs its own version: containers connect from
  another host.
- Superseded on 23/12/2026 by "API: monitoring endpoints for the data
  manager": ehr_api can now read (SELECT only) ingestion_run and
  data_quality_issue.

## Full re-check before creating users (13/12/2026)

- Database default collation changed from utf8mb4_unicode_ci to
  utf8mb4_bin, matching the tables: a future table created without
  an explicit collation would otherwise get unicode_ci, and a foreign
  key between it and an existing table would fail.
- requirements.txt added: records the exact package versions, so the
  environment can be recreated (by others, and by Docker in Step 3).
- Outdated statements about "SELECT on all tables" and "pipeline as
  ehr_admin" now point to "Database users: least privilege".
- Still to do: connect the pipeline as ehr_pipeline and the API as
  ehr_api (.env and db.py), once their real passwords are set.
- Later: a README (setup and run instructions) and a documented reset
  procedure (dropping the database and users to start fresh).

## Users created and privileges verified (13/12/2026)

- users.sql run as root; real passwords set with ALTER USER (stored
  only in .env, which git ignores). Setting them also removed the
  expired status.
- .env now holds one set of credentials per user (admin, pipeline,
  api). db.py's get_engine(role) connects as the chosen user, so each
  part of the project uses its own rights.
- Verified with pipeline/db.py: all three users connect, and MySQL
  refuses every forbidden operation tested:
  - ehr_api: UPDATE on patient, DELETE on comment, SELECT on
    data_quality_issue
  - ehr_pipeline: UPDATE and DELETE on observation, SELECT on comment
- The tests use "WHERE 1 = 0", so no row could change even if a
  privilege were wrongly granted.
- Superseded on 23/12/2026 by "API: monitoring endpoints for the data
  manager": ehr_api may now read data_quality_issue; db.py checks
  instead that it cannot update ingestion_run or delete from
  data_quality_issue.

## Pre-pipeline review (13/12/2026)

### New issue type: missing_reference

- A record pointing to a rejected patient cannot be loaded (foreign
  key). A record pointing to a rejected encounter keeps its valid
  patient link and is loaded with encounter_id left empty.
- Both cases are logged as missing_reference. The CHECK on
  data_quality_issue.issue_type was extended (in schema.sql and in
  the existing database with ALTER TABLE).

### Character set of connections

- mysql.exe uses the Windows console's character set (cp850) unless
  told otherwise: the extended CHECK was recorded with cp850 literals.
  Harmless for ASCII values, but text with accents or non-Latin
  characters typed through mysql.exe could be stored wrongly.
- From now on, mysql.exe is started with
  --default-character-set=utf8mb4.
- db.py sets charset=utf8mb4 explicitly on every connection, so the
  pipeline and the API never depend on a driver default.
- The existing CHECK constraints (probably also recorded as cp850)
  were kept: all their values are ASCII and behave identically.

## Pipeline specification (13/12/2026)

- All pipeline rules are gathered in docs/pipeline_spec.md: run
  lifecycle, one transaction per file, transformation rules,
  validation, rejected parents, change detection, logging format.
- New details decided while writing it: MRN selected by identifier
  type code MR rather than its label; a datetime without a timezone
  offset is read as UTC and logged as unexpected_value; run_by comes
  from a --run-by argument, with the role fixed to data_manager.

## Pipeline: patients loaded (13/12/2026)

- pipeline/ingest.py created: run lifecycle, one transaction per
  file, change detection, issues logged in their own transaction.
  Connects as ehr_pipeline. Currently loads patients only.
- Tested on 3 files: run 1 inserted 3 patients; run 2 on the same
  files found all 3 identical and skipped them (no duplicates, no
  false changes, although ingestion_run_id differs between runs).
- Each patient keeps the ingestion_run_id of the run that loaded it
  (run 1), confirming that re-runs never modify stored rows.

## Pipeline: encounters loaded (13/12/2026)

- Encounters are loaded after their patient, in the same file
  transaction.
- A shared store_row function applies the insert / skip if identical /
  log if changed rule to every table, so the rule is written once.
- New rule: an encounter whose subject is not the file's patient is
  rejected and logged as missing_reference (one patient per file).
  Added to pipeline_spec.md.
- Tested on 3 files: run 3 inserted 65 encounters; run 4 found all 65
  identical. Their datetimes (UTC conversion, millisecond rounding)
  match exactly between storing and comparing.

## Pipeline: observations loaded (13/12/2026)

- Observations are loaded after the encounters, in the same file
  transaction, with their components.
- An observation and its components are compared together, as a set:
  if the observation or any component differs, the whole observation
  is logged as changed_resource and nothing is overwritten.
- Encounter link checks: a link to another patient's encounter is
  emptied and logged as patient_mismatch; a link to a rejected or
  unknown encounter is emptied and logged as missing_reference.
- The "subject is not the file's patient" rule now applies to
  observations (and will apply to conditions) as well as encounters.
- Tested on 3 files: run 5 inserted 653 observations and 64
  components; run 6 found all 653 identical, so decimal values and
  components round-trip exactly between Python and MySQL.

## Pipeline: conditions loaded, pipeline complete (13/12/2026)

- Conditions are loaded last in each file transaction, with the same
  checks as observations: subject must be the file's patient, and the
  encounter link must point to a loaded encounter of that patient.
- Transformation checked on all files: 8,766 conditions, none
  rejected, no issues; abatement_datetime empty for exactly the 4,168
  active conditions.
- Tested on 3 files: run 7 inserted 18 conditions; run 8 found all
  records of all four types identical.
- The pipeline now loads all four resource types: Patient, Encounter,
  Observation (with components), Condition.

## Pre-run check: text lengths (13/12/2026)

- Before the full run, check_transform.py measured the longest text
  value of every column, so a "data too long" error could not stop
  the run halfway.
- Every value fits with a wide margin: labels at most 82 characters
  (limit 512), code system URLs at most 58 (limit 255), ids always 36
  (UUIDs, limit 64). The closest is value_type (16 of 20), a fixed
  value chosen by the project.

## Full run (13/12/2026)

- Run 9 by denise loaded all 1,180 files in 6 min 03 s, with no
  rejected records and no data quality issues.
- Stored totals match the exploration exactly: 1,180 patients,
  46,868 encounters, 259,929 observations, 25,684 components,
  8,766 conditions.
- The 3 patients loaded by test run 1 were found identical and
  skipped; they keep ingestion_run_id = 1, the other 1,177 have
  ingestion_run_id = 9. Test runs 1 to 8 remain in ingestion_run as
  a record of how the pipeline was developed and tested.

## Full re-run test (13/12/2026)

- Run 10 re-processed all 1,180 files after the full load (run 9).
- Every record was found identical and skipped: 1,180 patients,
  46,868 encounters, 259,929 observations (with their components),
  8,766 conditions. Nothing inserted, nothing changed, no issues.
- This proves at full scale that re-running the pipeline never
  duplicates or overwrites data, and that every stored value matches
  its source exactly (datetimes, decimals, empty values, components).

## API: first endpoint (13/12/2026)

- api/main.py created: FastAPI app connecting as ehr_api, with a
  GET /health endpoint checking that the database is reachable.
- The API imports get_engine from pipeline/db.py instead of copying
  it, so the connection logic exists in one place. The API is started
  from the project root (uvicorn api.main:app), where both folders
  are visible.
- Title, description and per-endpoint summaries feed the /docs page
  (the brief's documentation requirement).

## API: caller identity and error codes (13/12/2026)

- Authentication is out of scope, so callers state their identity in
  two headers: X-User-Id (who; for patients, their own patient_id)
  and X-User-Role (clinician, patient or data_manager). Headers keep
  identity separate from URLs and bodies, and are where a real login
  token would go later.
- Access rules live in api/access.py: get_caller reads the headers,
  require_roles restricts an endpoint to some roles, and
  check_own_record limits patients to their own record.
- Error codes, used consistently by every endpoint:
  - 401: identity missing or role unknown
  - 403: role not allowed, or a patient asking for another record
  - 404: unknown patient id (clinicians and data managers)
  - 422: malformed request (invalid body or parameters)
- A patient asking for another patient's record always gets 403, even
  if that id does not exist: ownership is checked before existence,
  so a patient cannot probe ids to learn which ones exist.
- Tested with GET /whoami: 200 with valid headers, 401 for missing
  headers, 401 for an unknown role.
- Extended on 23/12/2026: 404 also answers an unknown ingestion run
  (monitoring endpoints). In every case it means "this does not exist".

## API: patient endpoints (13/12/2026)

- GET /patients (clinician, data_manager): paginated with limit
  (default 50, max 500) and offset; returns total so clients can page.
- GET /patients/{id} (clinician, data_manager, patient for own record):
  identity and contact details plus active conditions, the summary a
  clinician needs at a glance. Encounters and observations have their
  own endpoints.
- Response models declare the exact shape of every answer: FastAPI
  validates the output and shows it in /docs.
- Code organized by concern: api/database.py (connection as ehr_api),
  api/access.py (identity and roles), api/patients.py (endpoints),
  api/types.py (shared field types).
- Tested: 200 for clinicians, 403 for a patient listing patients,
  200 for a patient's own record, 403 for another patient's record,
  404 for an unknown id. Aaron's active conditions match his source
  file, and his onset time (06:22:41-05:00) is returned as 11:22:41
  UTC, confirming the conversion.

## API: datetimes marked as UTC (13/12/2026)

- The database stores UTC without a timezone. Returned as is, a time
  like "1965-11-15T11:22:41" is ambiguous: a client could read it as
  local time.
- Every datetime the API returns is now marked as UTC with the
  standard ISO 8601 suffix Z (e.g. "1965-11-15T11:22:41Z"), through a
  shared UTCDateTime type in api/types.py.

## API: clinical data endpoints (13/12/2026)

- GET /patients/{id}/encounters, /observations and /conditions,
  allowed for clinician, data_manager and patient (own record only).
  Ownership is checked before existence (403 before 404), as for the
  summary.
- Paginated (limit, offset) and ordered most recent first.
- /observations?code= matches the observation code or any component
  code; each observation is returned with its components, fetched in
  one query per page.
- Query columns are derived from the response models, so each query
  selects exactly what its response returns.
- Shared pieces (error descriptions, existence check, pagination
  parameters) live in api/common.py.
- Tested on Aaron's record: 21 encounters, most recent first; height
  readings via ?code=8302-2; ?code=8480-6 (systolic) returns his
  blood pressure readings with both components, values matching the
  source file; 10 conditions, active and resolved; same result for
  the patient himself; 403 for another patient's record; 404 for an
  unknown id.
- Times converted across daylight saving time (-04:00 in summer,
  -05:00 in winter) all come out as the same UTC time, as they should.

## API: comment endpoints (13/12/2026)

- GET /patients/{id}/comments (clinician, data_manager, patient for
  own record) and POST /patients/{id}/comments (clinician only).
- The client sends only the content and optional references. The
  server sets author and author_role from the headers,
  comment_datetime from its clock (UTC), and comment_id from the
  database. Extra fields (e.g. author, comment_datetime) are refused,
  so a comment can never be backdated or attributed to someone else.
- 422 for: blank content, more than one reference, unknown fields,
  and a reference (encounter, observation, condition or corrected
  comment) not found for this patient. "Does not exist" and "belongs
  to another patient" share one message, so nothing is revealed about
  other records.
- A successful POST returns 201 Created with the stored comment.
- Comments are listed most recent first (comment_datetime, then
  comment_id), like the clinical data. This settles the direction
  left open in "Carried forward".
- 422 bodies come in two shapes: a list with field locations for
  FastAPI's own validation errors, a single message for checks done
  in the code. Both are standard FastAPI behaviour.
- Tested: 201 for a general comment, a comment on an observation and
  a correction; 403 for a patient posting; 422 for blank content,
  two references, an unknown observation and an extra author field;
  200 for the patient reading his comments, most recent first. The
  corrected comment stays unchanged next to its correction
  (append-only).

## API: data_analyst role (13/12/2026)

- The API accepts clinician, patient and data_manager only; a request
  with the data_analyst role gets 401 (unknown role). The analyst
  belongs to Phase 2 (anonymized data) and will be added then, with
  its own access rules.
- Superseded on 24/12/2026: see "Phase 2: data analyst endpoints".

## API: patient registration (14/12/2026)

- POST /patients (data_manager only). The client sends only the
  patient's details; the server sets patient_id (new UUID, same
  format as FHIR ids), source = 'api', and creator, creator_role and
  creation_datetime from the headers and its clock (UTC). Extra
  fields are refused, so a client cannot pass a patient off as
  ingested (the database would also refuse: ehr_api cannot write
  ingestion_run_id).
- 422 for: missing or blank family or given name, gender outside the
  FHIR value set, birth date in the future, unknown fields, and text
  longer than its column. Matching the column sizes gives a clear 422
  instead of a database error (500).
- Gender is enforced here, unlike ingested data (stored as received
  and logged): API patients are entered by hand, so the value set can
  be required at entry.
- No deceased_datetime at registration: a living patient is
  registered; a death is recorded later as a comment (no update
  endpoint).
- Returns 201 with the patient summary, read back from the database.
- Tested: 201 for a registration (Maria Clara Santos, legal middle
  name Reyes kept separate); 403 for a clinician; 422 for an invalid
  gender, a future birth date, a blank family name and an extra
  source field; 200 when a clinician reads the new patient. In the
  database: creator denise, role data_manager, creation time in UTC,
  ingestion_run_id empty.
- All seven endpoints required by the brief now exist, plus
  GET /patients/{id}/conditions.

## Cleanup: shared now_utc (14/12/2026)

- now_utc existed in pipeline/ingest.py and api/comments.py
  (patients.py borrowed the second). Identical today, but a change to
  one copy could make the pipeline and the API record times
  differently.
- It now lives once in pipeline/timeutil.py, used by the pipeline
  and the API (like get_engine in pipeline/db.py).

## Review after the API endpoints (14/12/2026)

- Comment order in schema_draft.md updated: most recent first, as in
  the API.
- Test records created while testing the API remain in the database:
  3 comments on patient 5cbc121b-... (Aaron, including a correction)
  and 1 API patient (Maria Clara Santos). They are append-only and
  are kept as test records; a reset before submission will be decided
  once the reset procedure is documented.
- SQL safety: request values always go through query parameters;
  only column and table names from the code's own constants are
  written into queries, never user input.

## Patient identifiers: patient_id and MRN (14/12/2026)

- patient_id is the unique identifier: it is the primary key (MySQL
  refuses duplicates), every link between tables uses it, and every
  API URL uses it. FHIR id for ingested patients, new UUID for
  registered ones.
- The MRN is the hospital's own number, used by staff (wristbands,
  documents). It is displayed in the patient summary; nothing links
  or searches by it.
- MRN uniqueness is not enforced. An MRN is only unique within the
  organization that issued it (FHIR identifier.system), which is not
  stored, so a UNIQUE rule on the value alone could wrongly reject a
  valid patient from another source.
- In this data, every MRN is different: 1,180 patients with an MRN,
  1,180 distinct values (checked in the database).

## Limitations (patient registration)

- No duplicate check: the same person can be registered twice
  (identity vigilance is out of scope).
- MRN uniqueness is not enforced (see "Patient identifiers").
- language_code is limited in length but not validated as BCP-47.

## Git tags for milestones (23/12/2026)

- Annotated tags mark the end of each major part, so the history can
  be navigated by milestone:
  - v0.1-database (0546a0e): schema, least-privilege users and
    connections, tested
  - v0.2-pipeline (1d0ceb1): all 1,180 patients loaded, verified and
    safe to re-run
  - v0.3-api (a06da09): all required endpoints with role-based
    access, tested
- Annotated tags (git tag -a) record who created them, when, and a
  message, unlike lightweight tags.

## Remote repository (23/12/2026)

- The project is on a private GitHub repository
  (github.com/deniseyao/ehr-data-service), as a backup and for
  submission if a repository link is expected.
- Before the first push, the history was checked for passwords
  (git log -S1234): none was ever committed.
- Checked online: code, docs, history and the three tags are present;
  .env, data/ and .venv/ are not (git-ignored).
- Submission format not stated in the brief; asked the teacher.

## Automated tests (23/12/2026)

- 163 tests (pytest), run with "pytest" from the project root in
  under 2 seconds. pytest.ini sets the project root as import path
  and tests/ as the test folder.
- Prerequisites for the API tests: MySQL running, .env filled in, and
  the full dataset loaded (they check exact counts on Aaron's record,
  e.g. 21 encounters, 10 conditions). The transformation tests need
  nothing.

### API tests (tests/test_api.py, 98 tests)

- The brief's full permission table: every read endpoint x every
  caller situation, including ownership checked before existence.
- Identity: 401 on every endpoint without headers (even with a valid
  body), and for a blank id, an unknown role or data_analyst (Phase 2).
- Pagination limits; data checked against Aaron's source file (UTC
  conversion, exact blood pressure value, search by component code).
- Refused writes for comments and patient registration (403, 422,
  404): blank content, several references, unknown or other-patient
  references, extra fields, invalid gender and dates, missing,
  blank and too-long names; role checked before the body.
- Each 422 test also checks its reason (the refused field, or the
  message for checks done in the code), so it cannot pass because of
  an unrelated error.
- The tests run against the real database. Comments and patients are
  append-only, so no test creates one; successful creation was tested
  by hand and verified in the database. A safeguard counts every
  patient and comment directly in the database before and after the
  tests, and fails if anything changed.
- test_correcting_another_patients_comment skips itself (shown as
  "s") if Aaron's record has no comment, e.g. after a reset.

### Transformation tests (tests/test_transform.py, 65 tests)

- The real data triggered no data quality issue, so the pipeline's
  error paths never ran during ingestion. These tests use small
  hand-made FHIR resources, valid and broken, to prove the rules of
  pipeline_spec.md: UTC conversion (daylight saving time, crossing
  midnight), millisecond rounding (including a carry into the next
  minute), rejection when required fields are missing, unexpected
  values stored and logged, unsupported shapes loaded with the field
  empty and logged, official name, home address, MRN by code,
  duplicate and incomplete components, whole numbers stored as floats.
- No database is used.

### Limitations

- Rules that need the database (change detection, patient_mismatch,
  missing_reference, one transaction per file) have no automated
  tests: they were verified by the real runs (runs 1 to 10, including
  the full re-run). Testing them automatically would need a separate
  test database.
- A Starlette deprecation warning (httpx2 instead of httpx in its
  test client) does not affect results; left as is.

### Purpose

- Re-check every rule in seconds after any change, in particular
  Phase 2 (new data_analyst role in access.py) and the Docker
  deployment.

## Limitations found while writing the tests (23/12/2026)

- References: only the urn:uuid: form used by Synthea is stripped.
  FHIR also allows relative references (e.g. Patient/5cbc...), common
  in hospital feeds; they would not match the file's patient, so
  every record of the file would be rejected and logged as
  missing_reference. Nothing would be lost silently, but nothing
  would load.
- Partial dates: FHIR allows a dateTime with only a date
  (2019-04-22) or a month (2019-04), without timezone. The pipeline
  logs the first as unexpected_value (missing offset) although it is
  valid, and cannot read the second (field left empty, logged).
  Supporting them properly would require storing the precision of
  each date. Synthea always gives full timestamps, so this data is
  not affected.

## Pipeline: files that are not FHIR Bundles (23/12/2026)

- Found in a full review: a file that was valid JSON but not a Bundle
  (or a bundle entry without a resource) made the pipeline crash. The
  run stopped as failed, and since files are read in the same order,
  every re-run crashed on the same file: the files after it could
  never be loaded. The spec promised that unreadable files are
  skipped; it was only true for invalid JSON.
- Now each file's structure is checked first (bundle_resources in
  transform.py):
  - not a Bundle (wrong resourceType) or Bundle.entry not a list:
    logged as parse_error, file skipped, the run goes on;
  - an entry without a usable resource (no resource, or no
    resourceType): logged as unsupported_shape, entry skipped, the
    rest of the file is loaded.
- Why entries are skipped rather than the file rejected: in FHIR R4,
  Bundle.entry.resource is optional (0..1). An entry holds either a
  resource or information about one; a transaction bundle (the type
  Synthea produces) can hold a request without a resource, such as a
  delete. Such an entry is valid FHIR, not a broken file.
- Database errors are not caught: they still stop the run as failed,
  as the spec says for a crash of the pipeline itself.
- Verified: 10 new tests (173 in total, all passing); the check run on
  the 1,180 real files finds no issue (527,113 resources); run 11 on 3
  files finds every record identical, no issue.

## API: monitoring endpoints for the data manager (23/12/2026)

- The brief gives the data manager two jobs: run the pipeline and
  monitor data quality. The pipeline records every run in
  ingestion_run and every problem in data_quality_issue, but nothing
  exposed them: monitoring required direct SQL access.
- New read-only endpoints, data manager only (api/monitoring.py):
  - GET /ingestion-runs: every run, most recent first (who, when,
    outcome, files read) with its number of issues by type;
  - GET /ingestion-runs/{run_id}/issues?issue_type=: the issues of
    one run, in the order found, optionally filtered by type.
    Paginated; 404 for an unknown run; 422 for an unknown issue type.
- Data manager only: issue details can contain patient data (e.g. a
  changed value), and monitoring is the data manager's role.
- Alternative considered: SQL queries documented in the README.
  Rejected: monitoring would happen outside the API and its access
  rules, with the admin account.
- Privilege change: ehr_api gets SELECT (only) on ingestion_run and
  data_quality_issue, in users.sql and in the existing database. It
  still cannot write to them. This supersedes "no access to the
  pipeline tables" in "Database users: least privilege".
- db.py's privilege check was updated accordingly: instead of
  checking that ehr_api cannot read data_quality_issue, it checks
  that ehr_api cannot update ingestion_run or delete from
  data_quality_issue.
- 15 new API tests: permissions, identity, order, the full run
  (run 9: completed, 1,180 files, no issue), filter, 404 and 422.

## Small fixes after the full review (23/12/2026)

- ingest.py --limit: 0 was read as "no limit" and loaded every file,
  and negative numbers were accepted silently. Now 0 means no file,
  and a negative number is refused by argparse before any run is
  recorded.
- GET /patients now uses the shared Limit and Offset parameters from
  api/common.py, like every other list endpoint. Same limits (1 to
  500, default 50); only the /docs wording is aligned.

## README and .env.example (23/12/2026)

- README.md: what the project does, the permission table (including
  the monitoring endpoints), project structure, setup from scratch
  (environment, data, database, users, .env), running the pipeline,
  the API and the tests, monitoring data quality, and a reset
  procedure. Reviewed against the actual scripts before committing.
- .env.example: the variables .env needs, with placeholder passwords,
  so anyone cloning the repository knows what to fill in. Safe to
  commit; .env itself stays git-ignored.
- DB_NAME must stay "ehr": users.sql grants rights on ehr tables by
  name. Stated in both files.
- The reset warns that it deletes everything, including comments,
  registered patients and the whole history of ingestion runs and
  data quality issues.
- Not yet tested: the reset procedure. Running it deletes the test
  comments, the registered test patient and runs 1 to 11, and needs
  the data to be reloaded. It will be tested if a reset is decided
  before submission; that run will be its test.

## Phase 2: anonymization specification (24/12/2026)

- No guided session took place: the method comes from the course
  (slides pages 90 to 105, anonymization and missing data tutorials)
  and CNIL guidance. Full rules: docs/anonymization_spec.md.
- Designed over 12 rounds of analysis on the real data, kept in a
  separate analysis record (requirements, measured facts, decisions,
  reanalysis log, checklist).
- Main decisions:
  - Separate research database rebuilt by a script, read only by a new
    data_analyst role through its own database user; the anonymizer
    user cannot read names, addresses, phones or MRNs.
  - Two parts: patient-level tables (random pseudonyms, dates shifted
    backward by 0 to 52 whole weeks per patient, 10-year age bands at
    last contact merged until 5 per class, rare codes withheld,
    values rounded to 3 significant digits) and counts by real month
    or year (counts below 5 suppressed, no totals).
  - Suppressed: identifiers, comments, free text, the social-history
    category. Kept: clinical values (true), sensitive diagnoses.
  - Not applied: winsorization, perturbation of values, swapping,
    microaggregation (truthfulness, anomaly detection); imputation.
  - k >= 5 enforced on age band, gender and deceased (measured k = 5);
    l-diversity, alpha and t-closeness reported. Measures computed in
    the project's code, cross-checked once with pyCANON, which cannot
    install on Python 3.14 for Windows.
- Anonymization level: the analyst works on an anonymized extract, but
  patient-level medical histories stay unique (1,170 of 1,180 patients
  by visit months; 382 by demographics plus one diagnosis), so it is
  legally pseudonymized data, protected accordingly. Claiming full
  anonymity would be inaccurate.
- Corrections made during the analysis, kept for the record: a
  birth-decade proposal replaced by age bands at death; homogeneity
  first measured per record (alpha 0.37) instead of per patient (0.98);
  k-anonymity's coverage first overstated; one-decimal rounding and
  age at the extract date rejected after measurement.

## Phase 2: research database and users (24/12/2026)

- pipeline/research_schema.sql: the view ehr.v_anonymizer_observation
  and the database ehr_research (extract history, missingness summary,
  five patient-level tables, two count tables). Phase 1 conventions on
  every table: InnoDB, utf8mb4_bin, named constraints, DATETIME(3),
  indexes for the analyst's filters (patient, code).
- pipeline/research_users.sql, separate from users.sql so that each
  script runs exactly once: ehr_anonymizer and ehr_analyst.
- Least privilege and minimization at the source (GDPR articles 5 and
  25): the anonymizer reads observations only through the view, which
  excludes the social-history rows and the free text, and has
  column-level grants elsewhere (no names, addresses, phones, MRNs,
  ingestion_run_id, no source since test records go with the reset).
  The analyst reads the research database only.
- Two levels, as in Phase 1: a CHECK constraint refuses any visible
  count under 5.
- Found while writing the tables: components need their own id (two
  rare components of one observation both become withheld), and rare
  codes must be withheld in the counts too (even "fewer than 5"
  reveals that a rare diagnosis occurred). Both added to the spec.
- extract_run is written once per run, completed or failed (failures
  recorded from the script's finally block), so the anonymizer needs no
  UPDATE right. Limitation: a run stopped from outside can go
  unrecorded.
- Limitation: the API process holds both the ehr_api and the
  ehr_analyst credentials.
- No change to the clinical database except the view: every Phase 2
  value is computed from columns Phase 1 already stores (checked: 19
  cause of death observations, 528 social-history, 180 deceased
  patients, 447 free-text values).
- db.py: roles anonymizer and analyst (connected to RESEARCH_DB_NAME);
  seven new forbidden operations checked.
- Verified: research_schema.sql and research_users.sql run as root
  without error; 9 research tables, the view, 5 CHECK constraints;
  259,401 observations visible through the view (259,929 minus the
  528 social-history ones); SHOW GRANTS as designed (no grant on
  ehr.observation or ehr.comment for the anonymizer, nothing on ehr
  for the analyst); db.py: 5 users connect, 14 forbidden operations
  refused; 188 tests still pass.

## Phase 2: anonymization script (24/12/2026)

- Two files, like transform.py and ingest.py: pipeline/anonymize_rules.py
  holds every rule as a pure function, plus build_extract() which applies
  them to rows already read (testable without a database);
  pipeline/anonymize.py reads, writes and records the run.
- Refinements from the checklist (analysis record, round 14), added to
  the spec before coding: rounding never below whole units (35
  NT-proBNP values would have lost their units: 1771.07 to 1770);
  encounter class under the rare-code rule; the source read in one
  REPEATABLE READ transaction (one snapshot); failure_reason holds only
  the error type or the privacy-check message.
- Found while coding: the oldest bands left under 5 join the group
  before them (the merge rule only said "next older"); the withheld
  row of the diagnosis counts is per year and code system (the primary
  key includes the system); --show-errors prints the full error on
  screen only; "one shift per patient" is tested on the build, since
  the real extract keeps no mapping to check it against.
- Components are read through a join with the view, so components of
  hidden observations are never read.
- Checked before handing over, on the real files in a separate
  environment (same transformation, social-history removed as the view
  does): build in 4 to 5 seconds; 1,180 patients, 46,868 encounters,
  259,401 observations, 25,684 components, 8,766 conditions; k = 5,
  l = 19, alpha = 1.0, t = 0.68, 85 withheld codes; 43 rule tests pass.
- Findings from those measures, reported, not enforced (section 8):
  alpha = 1.0 comes from Normal pregnancy (58 of 59 women aged 30-39
  alive, 5 of 5 deceased women 20-39) and Viral sinusitis (8 of 8
  deceased girls 0-19): common conditions of the group, which the
  analyst could guess from age and gender alone. The suppressed cell
  share (71%) is driven by the sparse old years (records go back to
  birth); since 2010, 16 of 351 encounter cells are suppressed.
- Verified on the project machine: 231 tests passed and 7 skipped
  before the first run; extract 1 completed (1,181 patients including
  the API test patient, the same row counts and measures as above);
  then 238 tests passed, including the 7 on the real extract.

## Phase 2: pyCANON cross-check (24/12/2026)

- pipeline/export_crosscheck.py exports extract 1 as ehr_analyst, without
  pseudonyms, to data/ (git-ignored): 1,181 patients and 7,527 distinct
  patient-condition pairs.
- pyCANON 1.3.7, run on Python 3.10 in a separate environment (it cannot
  install on Python 3.14 for Windows), on these files, with age band,
  gender and deceased as quasi-identifiers and the condition code as
  sensitive attribute:
  - k-anonymity (patients): 5, the same as the script;
  - l-diversity: 19, the same;
  - t-closeness: 0.6792, the same to 4 decimals.
- alpha differs by definition, not by error: pyCANON divides by the rows
  of a class (patient-condition pairs, 0.2209), the script by its
  patients (1.0). Recomputed per row from the same files, the script's
  rule also gives 0.2209. The patient-level alpha is kept: a patient has
  several conditions, and the attack question is what share of a class's
  patients have a condition (round 11 of the analysis record).

## Fixes from the whole-project cross-check (24/12/2026)

Cross-check of every file against the brief, the course slides (chapter
3), RFC 9110, the OWASP API Security Top 10 (2023), the GDPR and CNIL.
Recorded in the project record (findings F1 to F15).

- Role checks (F1): five GET endpoints (summary, encounters,
  observations, conditions, comments) checked only that a patient asked
  for their own record. Any other known role passed, so adding the
  data_analyst role would have given it identified records (OWASP
  API5:2023, broken function level authorization). Each now lists its
  roles (RECORD_READERS: clinician, patient, data_manager). A test adds
  a new role and checks it gets 403 on all 10 endpoints. Supersedes
  nothing; the 13/12 entry "API: data_analyst role" still holds until
  part 3 adds the role.
- 401 responses (F13): RFC 9110 requires a WWW-Authenticate header on
  every 401. It now names the two identity headers; tested on all 10
  endpoints.
- Privacy measures (F14): the course defines entropy l-diversity and
  (alpha, k) per record. Both are now computed and recorded in
  extract_run (l_entropy, alpha_records) next to the distinct l and the
  patient-level alpha. Measured on the real files: entropy l 12.56
  (pyCANON: 12, its whole part), alpha per record 0.2209 (pyCANON
  0.2209), alpha per patient 1.0.
- Missing test (F15): "ehr_analyst is refused on ehr" was checked by
  db.py only; now an automated test too.
- research_schema.sql: header corrected (run before research_users.sql);
  two new extract_run columns. The existing database needs one ALTER
  TABLE (README part 4 will cover setup from scratch).
- Verified on the project machine: ALTER TABLE added l_entropy and
  alpha_records to extract_run; 249 tests passed; extract 2 completed
  with the same row counts as extract 1 and l_entropy 12.5583,
  alpha_records 0.2209 (k 5, l 19, alpha per patient 1.0, t 0.6792,
  85 withheld codes, unchanged).

## Phase 2: data analyst endpoints (24/12/2026)

- Role data_analyst added. It reads only the anonymized extract, through
  seven endpoints in api/research.py, connecting as ehr_analyst (SELECT
  on ehr_research only): the code and MySQL both keep it away from
  identified data. Every other role gets 403 on /research/; the analyst
  gets 403 on the 10 existing data endpoints (role lists added the same
  day, F1).
- Data minimization in responses: /research/extract does not show who
  ran the extract (a staff name) and shows no failed run.
- Kept simple, to what the brief needs (decided with Denise): two
  filters only, one patient's history by pseudonym (anomaly detection)
  and a code (observations also match component codes, as in Phase 1).
  Other subsets (by gender, year...) are made in the dashboard tool. A
  first draft had 11 filters and an extract id on every page; dropped
  as more than needed and harder to explain.
- Limitation: if the extract is rebuilt while the analyst is paging,
  pages can come from two extracts; /research/extract shows when the
  latest one was built.
- Count pages: total is the number of cells, stated in /docs, since no
  totals of counts are published.
- tests/test_research.py (23 tests): 401, 403 for every other role and
  200 for the analyst on the 7 endpoints; no identifying field in any
  response (patient, staff or pipeline columns, free text); the extract
  summary, pagination, the two filters, withheld codes, no visible
  count under 5 across all count pages, and 422s.
- Also: the API tests find the full load by its content (completed,
  1,180 files) instead of run 9, so they survive the planned reset (F5);
  ingest.py checks --run-by like anonymize.py (same 5-line function, no
  new file) (F12); spec section 11 homogeneity example
  updated to extract 1's measured case (F10).
- Verified on the project machine: 281 tests passed (132 API, 23
  research, 51 anonymization, 75 transformation), on extract 2.

## README for Phase 2 and full reset (26/12/2026)

- README: Phase 2 in the introduction, the data_analyst column and the
  /research/ endpoints in the permissions table, setup step 6 (research
  database, view and users), five passwords in .env, building the
  extract, 281 tests.
- Reset (F6): the earlier procedure left ehr_research, ehr_anonymizer and
  ehr_analyst in place, so research_users.sql would have failed on the
  existing users. The reset now drops both databases and all four
  application users, then repeats setup steps 4 to 6. Still untested: it
  will be run before submission, and that run will be its test.
- Spec section 11 (F7): the view leaves out social-history by the first
  category only, since Phase 1 stores only the first. Checked: all
  259,929 observations have exactly one category.

## Reset and final load (26/12/2026)

- The full reset of the README was run for the first time, as planned
  (A11 in the Phase 2 record): both databases and the four application
  users dropped, setup steps 4 to 6 repeated. It worked as written. The
  test records (comments, the patient registered while testing, runs 1
  to 11, extracts 1 and 2) are gone; their results stay recorded above.
- db.py: 5 users connect, 14 forbidden operations refused.
- Run 1 (full load): 1,180 files, 1,180 patients, 46,868 encounters,
  259,929 observations, 25,684 components, 8,766 conditions, no data
  quality issue.
- Extract 1 (final): 1,180 patients, 46,868 encounters, 259,401
  observations, 25,684 components, 8,766 conditions; k 5, l 19, entropy
  l 12.5583, alpha per patient 1.0, alpha per record 0.2209, t 0.6792,
  suppressed cell share 0.7147, 85 withheld codes.
- Tests: 280 passed, 1 skipped (it needs an existing comment, and the
  reset removed them all). The tests found the full load as run 1, so
  they survive a reset (F5).
