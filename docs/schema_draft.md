# Schema draft

## Conventions (all tables)

- Character set: utf8mb4 (stores every character in names and labels correctly), with collation utf8mb4_bin: exact, case-sensitive comparisons, since FHIR ids are case-sensitive and values are stored as received.
- All datetimes are stored in UTC (converted from the FHIR timezone offsets during ingestion), as DATETIME(3): millisecond precision, so FHIR timestamps are stored exactly.
- Nullable rule: a column is NOT NULL only where FHIR makes the field mandatory, or where the model or the brief needs it. Otherwise it is nullable, even if 100% present in the Synthea sample.
- Foreign keys: no ON DELETE CASCADE. Deleting a referenced row is blocked by default, since clinical data is never deleted (legal record).
- CHECK constraints only on value lists defined by the project (source, creator_role, value_type, author_role, run_by_role, ingestion_run status, issue_type). FHIR-coded values (gender, statuses) are stored as received and validated by the pipeline, which logs unexpected values. A CHECK on them would make the database reject the insert with an error instead.
- Naming: coded values use X_code, X_system, X_display; date-and-time columns end in \_datetime; dates without time end in \_date.
- Lists: selected by meaning where possible (name by use, phone by system, address by use, MRN by type); otherwise the first entry is taken, and the limitation is documented.
- Database users (least privilege, see pipeline/users.sql): ehr_admin only sets up the schema. ehr_pipeline loads data: SELECT and INSERT on the pipeline and clinical tables, UPDATE only on three columns of ingestion_run, no access to comments. ehr_api serves the API: SELECT on the clinical tables and comments, SELECT on ingestion_run and data_quality_issue (monitoring endpoints, read-only), INSERT on patient (every column except ingestion_run_id) and comment (every column except comment_id). No UPDATE or DELETE on clinical data for any of them, so even a bug in the code cannot change it.
- Ingestion traceability: every ingested row records the pipeline run that loaded it (ingestion_run_id). On a re-run, an existing row is never overwritten: identical rows are skipped, and rows whose content changed are logged in data_quality_issue for review.
- Only one UPDATE exists in the system: the pipeline closes its own ingestion_run row (status, finished_datetime and files_read) at the end of a run. This is operational metadata about the pipeline, not clinical data; clinical rows are never updated.

## Table: patient

| Column            | FHIR path                                                   | MySQL type   | Nullable? | Why keep it                                                                                       |
| ----------------- | ----------------------------------------------------------- | ------------ | --------- | ------------------------------------------------------------------------------------------------- |
| patient_id        | `id`                                                        | VARCHAR(64)  | No        | Primary key (FHIR id, or UUID for API patients)                                                   |
| family_name       | `name[use=official].family`                                 | VARCHAR(100) | No        | Clinician must identify the patient                                                               |
| given_name        | `name[use=official].given` (joined with a space)            | VARCHAR(200) | No        | Same; supports several given names                                                                |
| middle_name       | (not in Synthea data; no exact core FHIR field)             | VARCHAR(100) | Yes       | Legal middle name as on identity documents (e.g. Filipino middle name); distinct from given names |
| suffix            | `name[use=official].suffix`                                 | VARCHAR(20)  | Yes       | Part of legal identity (Jr., III); rare                                                           |
| gender            | `gender`                                                    | VARCHAR(10)  | No        | Administrative gender, core FHIR field                                                            |
| birth_date        | `birthDate`                                                 | DATE         | No        | Identification, age for clinicians and analysts                                                   |
| deceased_datetime | `deceasedDateTime` (UTC)                                    | DATETIME(3)  | Yes       | Clinically important; only 15.3% have it                                                          |
| language_code     | `communication[0].language.coding[0].code` (assumed BCP-47) | VARCHAR(35)  | Yes       | Interpreter needs (19% non-English); code, not label                                              |
| street            | `address[use=home, else first].line` (joined)               | VARCHAR(255) | Yes       | Administrative contact data                                                                       |
| city              | `address[use=home, else first].city`                        | VARCHAR(100) | Yes       | Contact; coarse location for Phase 2                                                              |
| state             | `address[use=home, else first].state`                       | VARCHAR(100) | Yes       | Same                                                                                              |
| postal_code       | `address[use=home, else first].postalCode`                  | VARCHAR(20)  | Yes       | Same; missing for 287 patients                                                                    |
| country           | `address[use=home, else first].country`                     | VARCHAR(10)  | Yes       | Same                                                                                              |
| phone             | `telecom[system=phone, first].value`                        | VARCHAR(30)  | Yes       | Administrative contact data                                                                       |
| mrn               | `identifier[type code=MR].value`                            | VARCHAR(64)  | Yes       | Identifier used by hospital staff; type matched on its code MR; not unique (see decisions.md)     |
| source            | (not from FHIR)                                             | VARCHAR(10)  | No        | `fhir` or `api`: origin of the row                                                                |
| creator           | (not from FHIR)                                             | VARCHAR(100) | Yes       | Who registered the patient (API only)                                                             |
| creator_role      | (not from FHIR)                                             | VARCHAR(30)  | Yes       | Their role (API only)                                                                             |
| creation_datetime | (not from FHIR, UTC)                                        | DATETIME(3)  | Yes       | When the patient was registered (API only)                                                        |
| ingestion_run_id  | (pipeline)                                                  | BIGINT       | Yes       | Foreign key to ingestion_run: run that loaded the row (FHIR patients); empty for API patients     |

Database checks:

- source IN ('fhir', 'api')
- creator_role IN ('clinician', 'patient', 'data_manager', 'data_analyst') when filled
- Traceability by origin: if source = 'fhir', ingestion_run_id is filled; if source = 'api', creator, creator_role and creation_datetime are filled

### Dropped and why

- `resourceType`, `text.div`: technical, no patient information
- DALY, QALY: Synthea simulation statistics, not clinical data
- Prefix: only repeats gender and marital status
- Maiden name: extra identifying data, no endpoint needs it
- Birth sex: US-only extension; administrative gender is kept instead
- Marital status, multiple birth: not needed by any requirement, add re-identification risk
- Race, ethnicity: GDPR special category, US-specific categories, not needed
- Birthplace: useful for identity vigilance (a stable trait that tells apart patients with the same name and birth date), but the project does not implement identity vigilance, no requirement needs it, and it adds re-identification risk. A real French deployment would need it (INS identity traits).
- Mother's maiden name: identifying, not needed; not a middle name in this US data
- GPS coordinates: pinpoints a home, no user needs it
- SSN, driver's license, passport: highly identifying, not needed

## Table: encounter

| Column            | FHIR path                                                | MySQL type   | Nullable? | Why keep it                                                                 |
| ----------------- | -------------------------------------------------------- | ------------ | --------- | --------------------------------------------------------------------------- |
| encounter_id      | `id`                                                     | VARCHAR(64)  | No        | Primary key (FHIR id)                                                       |
| patient_id        | `subject.reference` (without `urn:uuid:`)                | VARCHAR(64)  | No        | Foreign key to patient                                                      |
| status            | `status`                                                 | VARCHAR(20)  | No        | Real feeds include planned, in-progress, cancelled, entered-in-error        |
| class_code        | `class.code`                                             | VARCHAR(20)  | No        | Broad category: AMB, EMER, IMP...                                           |
| class_system      | `class.system`                                           | VARCHAR(255) | Yes       | Code system of the class (no label in source); optional inside FHIR's class |
| type_code         | `type[0].coding[0].code`                                 | VARCHAR(50)  | Yes       | Specific visit type (SNOMED CT)                                             |
| type_system       | `type[0].coding[0].system`                               | VARCHAR(255) | Yes       | Code system of the type                                                     |
| type_display      | `type[0].coding[0].display`                              | VARCHAR(512) | Yes       | Human-readable label                                                        |
| start_datetime    | `period.start` (UTC)                                     | DATETIME(3)  | Yes       | When the encounter started                                                  |
| end_datetime      | `period.end` (UTC)                                       | DATETIME(3)  | Yes       | When it ended; empty for in-progress encounters                             |
| reason_code       | `reasonCode[0].coding[0].code`                           | VARCHAR(50)  | Yes       | Why the patient came (SNOMED CT); 28.6% present                             |
| reason_system     | `reasonCode[0].coding[0].system`                         | VARCHAR(255) | Yes       | Code system of the reason                                                   |
| reason_display    | `reasonCode[0].coding[0].display`                        | VARCHAR(512) | Yes       | Human-readable label                                                        |
| discharge_code    | `hospitalization.dischargeDisposition.coding[0].code`    | VARCHAR(50)  | Yes       | Where the patient went after the stay; 0.3% present                         |
| discharge_system  | `hospitalization.dischargeDisposition.coding[0].system`  | VARCHAR(255) | Yes       | Code system of the disposition                                              |
| discharge_display | `hospitalization.dischargeDisposition.coding[0].display` | VARCHAR(512) | Yes       | Human-readable label                                                        |
| ingestion_run_id  | (pipeline)                                               | BIGINT       | No        | Foreign key to ingestion_run: run that loaded the row                       |

Index: (patient_id, start_datetime), for the /encounters endpoint.

### Dropped and why

- `resourceType`: always "Encounter"
- `subject.display`: copy of the patient's name, already in patient
- `type[].text`, `hospitalization.dischargeDisposition.text`: repeat the display label
- `participant` (practitioner), `serviceProvider` (organization): left out of the core model; optional extension later

## Table: observation

| Column             | FHIR path                                   | MySQL type   | Nullable? | Why keep it                                                                |
| ------------------ | ------------------------------------------- | ------------ | --------- | -------------------------------------------------------------------------- |
| observation_id     | `id`                                        | VARCHAR(64)  | No        | Primary key (FHIR id)                                                      |
| patient_id         | `subject.reference` (without `urn:uuid:`)   | VARCHAR(64)  | No        | Foreign key to patient; required by the patient-centered model             |
| encounter_id       | `encounter.reference` (without `urn:uuid:`) | VARCHAR(64)  | Yes       | Foreign key to encounter; optional in FHIR                                 |
| status             | `status`                                    | VARCHAR(20)  | No        | Mandatory in FHIR; real feeds include amended, corrected, entered-in-error |
| category_code      | `category[0].coding[0].code`                | VARCHAR(50)  | Yes       | Kind of observation, stored as received                                    |
| category_system    | `category[0].coding[0].system`              | VARCHAR(255) | Yes       | Code system of the category                                                |
| category_display   | `category[0].coding[0].display`             | VARCHAR(512) | Yes       | Human-readable label                                                       |
| code               | `code.coding[0].code`                       | VARCHAR(50)  | No        | What was measured (LOINC); used by `?code=`                                |
| code_system        | `code.coding[0].system`                     | VARCHAR(255) | No        | Code system; required for interpretability                                 |
| code_display       | `code.coding[0].display`                    | VARCHAR(512) | Yes       | Human-readable label                                                       |
| effective_datetime | `effectiveDateTime` (UTC)                   | DATETIME(3)  | Yes       | When the measurement was taken                                             |
| issued_datetime    | `issued` (UTC)                              | DATETIME(3)  | Yes       | When the result entered the record                                         |
| value_type         | (derived)                                   | VARCHAR(20)  | No        | quantity, codeable_concept, string, component, or other                    |
| value_numeric      | `valueQuantity.value`                       | DOUBLE       | Yes       | Numeric result                                                             |
| value_unit         | `valueQuantity.unit`                        | VARCHAR(50)  | Yes       | Readable unit                                                              |
| value_unit_code    | `valueQuantity.code`                        | VARCHAR(50)  | Yes       | UCUM unit code                                                             |
| value_unit_system  | `valueQuantity.system`                      | VARCHAR(255) | Yes       | UCUM system                                                                |
| value_code         | `valueCodeableConcept.coding[0].code`       | VARCHAR(50)  | Yes       | Coded result (e.g. smoking status)                                         |
| value_system       | `valueCodeableConcept.coding[0].system`     | VARCHAR(255) | Yes       | Code system of the coded result                                            |
| value_display      | `valueCodeableConcept.coding[0].display`    | VARCHAR(512) | Yes       | Human-readable label                                                       |
| value_string       | `valueString`                               | TEXT         | Yes       | Free-text result                                                           |
| ingestion_run_id   | (pipeline)                                  | BIGINT       | No        | Foreign key to ingestion_run: run that loaded the row                      |

Index: (patient_id, code, effective_datetime), for the /observations?code= endpoint.

Database checks:

- value_type IN ('quantity', 'codeable_concept', 'string', 'component', 'other')

### Dropped and why

- `resourceType`: always "Observation"
- `code.text`, `valueCodeableConcept.text`: repeat the display labels

## Table: observation_component

| Column            | FHIR path                            | MySQL type   | Nullable? | Why keep it                                     |
| ----------------- | ------------------------------------ | ------------ | --------- | ----------------------------------------------- |
| observation_id    | (parent observation `id`)            | VARCHAR(64)  | No        | Foreign key to observation; part of primary key |
| component_code    | `component[].code.coding[0].code`    | VARCHAR(50)  | No        | What was measured; part of primary key          |
| component_system  | `component[].code.coding[0].system`  | VARCHAR(255) | No        | Code system                                     |
| component_display | `component[].code.coding[0].display` | VARCHAR(512) | Yes       | Human-readable label                            |
| value_numeric     | `component[].valueQuantity.value`    | DOUBLE       | Yes       | Numeric result                                  |
| value_unit        | `component[].valueQuantity.unit`     | VARCHAR(50)  | Yes       | Readable unit                                   |
| value_unit_code   | `component[].valueQuantity.code`     | VARCHAR(50)  | Yes       | UCUM unit code                                  |
| value_unit_system | `component[].valueQuantity.system`   | VARCHAR(255) | Yes       | UCUM system                                     |

Primary key: (observation_id, component_code). Components have no FHIR id, and each component code is unique within its observation, so no ids are invented.

Index: (component_code), so that /observations?code= can also find component codes (e.g. 8480-6 systolic blood pressure). The primary key starts with observation_id, so it cannot serve a search by component code.

### Dropped and why

- `component[].code.text`: repeats the display label

## Table: patient_condition

| Column              | FHIR path                                   | MySQL type   | Nullable? | Why keep it                                                         |
| ------------------- | ------------------------------------------- | ------------ | --------- | ------------------------------------------------------------------- |
| condition_id        | `id`                                        | VARCHAR(64)  | No        | Primary key (FHIR id)                                               |
| patient_id          | `subject.reference` (without `urn:uuid:`)   | VARCHAR(64)  | No        | Foreign key to patient; mandatory in FHIR and required by the model |
| encounter_id        | `encounter.reference` (without `urn:uuid:`) | VARCHAR(64)  | Yes       | Foreign key to encounter; optional in FHIR                          |
| code                | `code.coding[0].code`                       | VARCHAR(50)  | No        | The condition (SNOMED CT); required by the brief                    |
| code_system         | `code.coding[0].system`                     | VARCHAR(255) | No        | Code system; required by the brief                                  |
| code_display        | `code.coding[0].display`                    | VARCHAR(512) | Yes       | Human-readable label (includes the SNOMED semantic tag)             |
| clinical_status     | `clinicalStatus.coding[0].code`             | VARCHAR(30)  | Yes       | active, resolved... (single required FHIR code system)              |
| verification_status | `verificationStatus.coding[0].code`         | VARCHAR(30)  | Yes       | confirmed, refuted, entered-in-error...                             |
| onset_datetime      | `onsetDateTime` (UTC)                       | DATETIME(3)  | Yes       | When the condition began                                            |
| abatement_datetime  | `abatementDateTime` (UTC)                   | DATETIME(3)  | Yes       | When it ended; empty for active conditions                          |
| recorded_datetime   | `recordedDate` (UTC)                        | DATETIME(3)  | Yes       | When it entered the record                                          |
| ingestion_run_id    | (pipeline)                                  | BIGINT       | No        | Foreign key to ingestion_run: run that loaded the row               |

Index: (patient_id, onset_datetime), for the /conditions endpoint.

### Dropped and why

- `resourceType`: always "Condition"
- `code.text`: repeats the display label
- Status code systems: FHIR requires one specific system for each status, so storing it in every row adds nothing

## Table: comment

| Column              | Source                              | MySQL type            | Nullable? | Why                                                                  |
| ------------------- | ----------------------------------- | --------------------- | --------- | -------------------------------------------------------------------- |
| comment_id          | generated by the database           | BIGINT AUTO_INCREMENT | No        | Primary key; server-generated, naturally ordered                     |
| patient_id          | URL of POST /patients/{id}/comments | VARCHAR(64)           | No        | Foreign key to patient; every comment belongs to a patient           |
| encounter_id        | request body (optional)             | VARCHAR(64)           | Yes       | Foreign key to encounter; comment about a specific visit             |
| observation_id      | request body (optional)             | VARCHAR(64)           | Yes       | Foreign key to observation; comment about a specific result          |
| condition_id        | request body (optional)             | VARCHAR(64)           | Yes       | Foreign key to patient_condition; comment about a specific condition |
| corrects_comment_id | request body (optional)             | BIGINT                | Yes       | Foreign key to comment; the earlier comment this one corrects        |
| author              | request (who is calling the API)    | VARCHAR(100)          | No        | Who wrote it                                                         |
| author_role         | request (role of the caller)        | VARCHAR(30)           | No        | With which role                                                      |
| comment_datetime    | set by the server (UTC)             | DATETIME(3)           | No        | When it was written; never sent by the client                        |
| content             | request body                        | TEXT                  | No        | The comment itself                                                   |

Index: (patient_id, comment_datetime), for GET /patients/{id}/comments.

Database checks:

- author_role IN ('clinician', 'patient', 'data_manager', 'data_analyst')
- At most one of encounter_id, observation_id, condition_id is filled
  (accepted by MySQL: CHECK on foreign key columns is allowed because
  the keys have no cascading action)

### Rules enforced by the API

- At most one of encounter_id, observation_id, condition_id is filled.
  All empty = a comment about the patient in general.
- The referenced encounter, observation or condition must belong to
  the same patient (a foreign key only checks that it exists).
- A corrected comment must belong to the same patient.
- Content must not be empty or blank (NOT NULL does not reject "").
- No endpoint updates or deletes a comment (append-only).
- Comments are returned most recent first, ordered by comment_datetime,
  then comment_id (stable order when two comments share the same
  timestamp).

## Table: ingestion_run

| Column            | Source                    | MySQL type            | Nullable? | Why                                                     |
| ----------------- | ------------------------- | --------------------- | --------- | ------------------------------------------------------- |
| run_id            | generated by the database | BIGINT AUTO_INCREMENT | No        | Primary key                                             |
| run_by            | pipeline (who started it) | VARCHAR(100)          | No        | Who ran the pipeline                                    |
| run_by_role       | pipeline                  | VARCHAR(30)           | No        | With which role (normally data_manager)                 |
| source_name       | pipeline                  | VARCHAR(255)          | Yes       | Which dataset was loaded (e.g. synthea_fhir_r4_sep2019) |
| started_datetime  | pipeline (UTC)            | DATETIME(3)           | No        | When the run started                                    |
| finished_datetime | pipeline (UTC)            | DATETIME(3)           | Yes       | When it ended; empty while running or if it crashed     |
| status            | pipeline                  | VARCHAR(20)           | No        | running, completed or failed                            |
| files_read        | pipeline                  | INT                   | Yes       | Number of FHIR files processed                          |

Database checks:

- run_by_role IN ('clinician', 'patient', 'data_manager', 'data_analyst')
- status IN ('running', 'completed', 'failed')

Row counts per table are not stored: they can be derived by counting rows with a given ingestion_run_id.

## Table: data_quality_issue

| Column            | Source                    | MySQL type            | Nullable? | Why                                                                       |
| ----------------- | ------------------------- | --------------------- | --------- | ------------------------------------------------------------------------- |
| issue_id          | generated by the database | BIGINT AUTO_INCREMENT | No        | Primary key                                                               |
| run_id            | pipeline                  | BIGINT                | No        | Foreign key to ingestion_run: run that found the issue                    |
| source_file       | pipeline                  | VARCHAR(255)          | Yes       | FHIR file where the issue was found                                       |
| resource_type     | pipeline                  | VARCHAR(50)           | Yes       | Bundle, Patient, Encounter, Observation, Condition                        |
| resource_id       | pipeline                  | VARCHAR(64)           | Yes       | FHIR id of the resource (no foreign key: rejected records are not loaded) |
| issue_type        | pipeline                  | VARCHAR(50)           | No        | Kind of issue (see checks)                                                |
| details           | pipeline                  | TEXT                  | Yes       | What exactly was wrong (field, value, difference)                         |
| detected_datetime | pipeline (UTC)            | DATETIME(3)           | No        | When it was found                                                         |

Index: (run_id, issue_type), to review the issues of a run by kind.

Database checks:

- issue_type IN ('parse_error', 'rejected_missing_field', 'unexpected_value', 'unsupported_shape', 'patient_mismatch', 'changed_resource', 'missing_reference')

Issue types:

- parse_error: a file could not be read as JSON, or is not a FHIR Bundle; the file is skipped
- rejected_missing_field: a required field is missing (e.g. patient name, observation code); the record is not loaded
- unexpected_value: a FHIR-coded value outside the expected list; stored as received and logged
- unsupported_shape: a field in a shape the model does not support (e.g. effectivePeriod, deceasedBoolean); the record is loaded with that field left empty, and the issue is logged
- patient_mismatch: an observation or condition whose encounter belongs to another patient; the record is loaded with its patient link, encounter_id is left empty, and the mismatch is logged
- changed_resource: a re-run found an existing id with different content; the stored row is not overwritten
- missing_reference: a record points to a patient or encounter that was rejected or not found, or its subject is not the file's patient; if its patient is missing or it belongs to another patient, the record is not loaded; if only its encounter is missing, the record is loaded with encounter_id left empty
