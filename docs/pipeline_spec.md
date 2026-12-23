# Ingestion pipeline specification

The pipeline reads the Synthea FHIR R4 bundles (one JSON file per patient),
transforms them into the relational model (see schema_draft.md) and loads
them into MySQL. This document lists every rule the pipeline follows.
Design reasons are in decisions.md.

## 1. Running the pipeline

```
python pipeline/ingest.py --run-by <name> [--limit N]
```

- `--run-by` (required): who runs the pipeline. The role is always
  `data_manager`: running the pipeline is that role's job in the brief.
- `--limit N` (optional): process only the first N files, for testing.
- Data folder: `data/fhir/` (all `*.json` files).
- Database user: `ehr_pipeline` (least privilege: SELECT and INSERT,
  no UPDATE or DELETE on clinical data).

## 2. Run lifecycle

1. Insert an `ingestion_run` row: `status = running`, `run_by`,
   `run_by_role = data_manager`, `source_name`, `started_datetime` (UTC).
2. Process each file (section 3).
3. Close the run (the only UPDATE in the system): `status = completed`,
   `finished_datetime`, `files_read`.
4. If the pipeline itself crashes (not a problem inside one file), the run
   is closed with `status = failed`.

At the end, the pipeline prints a summary: files read, rows inserted per
table, rows skipped as identical, and issues per type.

## 3. Processing one file

- Each file is processed in **one transaction**: either all its records are
  committed, or none are. A partial patient can never appear.
- A file that cannot be read as JSON, or that is not a FHIR Bundle (wrong
  `resourceType`, or `entry` not a list), is logged as `parse_error` and
  skipped. The run goes on with the next file.
- An entry without a usable resource (no resource, or no `resourceType`)
  is skipped and logged as `unsupported_shape`; the rest of the file is
  loaded. In FHIR R4 an entry's resource is optional (0..1): a transaction
  bundle can hold a request without a resource, such as a delete.
- A file that does not contain exactly one Patient resource is logged as
  `rejected_missing_field` and not loaded.
- Resources are processed in dependency order: Patient, Encounter,
  Observation (with its components), Condition.
- All other resource types (Claim, ExplanationOfBenefit, Practitioner,
  Organization, Procedure, Immunization...) are ignored.

## 4. Common transformation rules

- **References:** the `urn:uuid:` prefix is stripped
  (`urn:uuid:5cbc121b-...` becomes `5cbc121b-...`).
- **Datetimes:** parsed with their timezone offset, converted to UTC,
  rounded to milliseconds, stored without timezone (`DATETIME(3)`).
  A datetime without an offset is read as UTC and logged as
  `unexpected_value`. An unreadable date or datetime leaves the field
  empty and is logged as `unexpected_value`; if the field is required,
  the record is then rejected.
- **Dates without time** (`birthDate`): stored as `DATE`, no conversion.
- **Codings:** the first coding of a CodeableConcept is used (code,
  system, display).
- **Lists:** selected by meaning where possible, otherwise the first entry
  (see section 5).
- **Values are stored as received:** the pipeline never corrects source
  data (e.g. category "vital-sign" is kept as is).

## 5. Resource-specific rules

Column mappings are in schema_draft.md. Additional rules:

### Patient

- `source = 'fhir'`; `creator`, `creator_role`, `creation_datetime` empty;
  `ingestion_run_id` = current run.
- Name: the entry with `use = official`. `given` names joined with a space.
- Address: the entry with `use = home`, otherwise the first; `line` entries
  joined with a space.
- Phone: the first `telecom` entry with `system = phone`.
- MRN: the `identifier` whose type has the code `MR` (system
  `http://terminology.hl7.org/CodeSystem/v2-0203`), matched on the code
  rather than the label "Medical Record Number".
- Language: `communication[0].language.coding[0].code`.

### Observation

- `value_type`, checked in this order:
  `valueQuantity` -> quantity; `valueCodeableConcept` -> codeable_concept;
  `valueString` -> string; `component` -> component; any other `value[x]`,
  or no value at all -> other (logged as `unsupported_shape`).
- Components: one `observation_component` row each, linked by
  `observation_id`. Only `valueQuantity` is supported in components; any
  other value shape is logged as `unsupported_shape`. A component code
  appearing twice in one observation is loaded once; the second is logged
  as `unexpected_value` (the primary key needs unique codes).

## 6. Validation

### Required fields (record rejected if missing: `rejected_missing_field`)

| Resource    | Required                                                |
| ----------- | ------------------------------------------------------- |
| Patient     | id, official family name, given name, gender, birthDate |
| Encounter   | id, subject, status, class code                         |
| Observation | id, subject, status, code and code system               |
| Component   | code and code system                                    |
| Condition   | id, subject, code and code system                       |

### Expected values (stored as received; logged as `unexpected_value` if outside the list)

From the FHIR R4 value sets:

| Field                         | Expected values                                                                                 |
| ----------------------------- | ----------------------------------------------------------------------------------------------- |
| Patient gender                | male, female, other, unknown                                                                    |
| Encounter status              | planned, arrived, triaged, in-progress, onleave, finished, cancelled, entered-in-error, unknown |
| Observation status            | registered, preliminary, final, amended, corrected, cancelled, entered-in-error, unknown        |
| Condition clinical status     | active, recurrence, relapse, inactive, remission, resolved                                      |
| Condition verification status | unconfirmed, provisional, differential, confirmed, refuted, entered-in-error                    |

### Unsupported shapes (field left empty, record loaded, logged as `unsupported_shape`)

- Patient: `deceasedBoolean` (only `deceasedDateTime` is supported)
- Observation: `effective[x]` other than `effectiveDateTime`; `value[x]`
  other than quantity, codeable concept, string or components;
  component values other than quantity
- Condition: `onset[x]` and `abatement[x]` other than `DateTime`

### References

- **Patient rejected:** the whole file is not loaded (every other record
  points to that patient). Logged: the patient's issue, plus one
  `missing_reference` issue with the number of dependent records skipped.
- **Encounter, observation or condition whose subject is not the file's patient:**
  rejected (each file holds one patient, so this is an anomaly)
  and logged as `missing_reference`.
- **Encounter rejected or not found:** observations and conditions pointing
  to it are loaded with `encounter_id` empty; each is logged as
  `missing_reference`.
- **Observation or condition pointing to another patient's encounter:**
  the record is loaded with its patient link and `encounter_id` empty;
  logged as `patient_mismatch`.

## 7. Re-runs and change detection

- Before inserting, the pipeline checks whether the id already exists.
- **Not found:** inserted.
- **Found:** the incoming record is compared with the stored row, on the
  columns that come from FHIR only. `ingestion_run_id` and `source` are
  ignored (they always differ between runs). An observation is compared
  together with its components, as a set.
  - **Identical:** skipped.
  - **Different:** not overwritten (legal record); logged as
    `changed_resource`, with the fields that differ in `details`.
- Datetimes are rounded to milliseconds before comparison, as in storage,
  so precision never creates false differences.

## 8. Logging format

Each issue is one `data_quality_issue` row: `run_id`, `source_file`,
`resource_type`, `resource_id`, `issue_type`, `detected_datetime` (UTC),
and `details` written as readable text, for example:

- `missing field: name[use=official].family`
- `field gender: unexpected value "x"`
- `changed fields: value_numeric (87.84 -> 88.10)`

## 9. Known limitations

- One version per FHIR id: amended results with the same id are logged as
  `changed_resource`, not stored.
- Lists reduced to their first entry where no meaning-based selection
  exists (encounter type and reason, codings).
- Unsupported FHIR shapes are logged, not converted.
- The data manager's identity (`--run-by`) is not verified
  (authentication is out of scope).
- Only `urn:uuid:` references are recognized: relative references
  (`Patient/5cbc...`) would not match the file's patient, and the
  file's records would be rejected as `missing_reference`.
- Partial dates (`2019-04-22`, `2019-04`), valid in FHIR, are not
  supported: a date alone is logged as missing its offset, a month
  alone is unreadable.
