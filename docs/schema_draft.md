# Schema draft

## Table: patient

| Column            | FHIR path                                        | MySQL type   | Nullable? | Why keep it                                                                                       |
| ----------------- | ------------------------------------------------ | ------------ | --------- | ------------------------------------------------------------------------------------------------- |
| patient_id        | `id`                                             | VARCHAR(64)  | No        | Primary key (FHIR id, or UUID for API patients)                                                   |
| family_name       | `name[use=official].family`                      | VARCHAR(100) | No        | Clinician must identify the patient                                                               |
| given_name        | `name[use=official].given` (joined with a space) | VARCHAR(200) | No        | Same; supports several given names                                                                |
| middle_name       | (not in Synthea data; no exact core FHIR field)  | VARCHAR(100) | Yes       | Legal middle name as on identity documents (e.g. Filipino middle name); distinct from given names |
| suffix            | `name[use=official].suffix`                      | VARCHAR(20)  | Yes       | Part of legal identity (Jr., III); rare                                                           |
| gender            | `gender`                                         | VARCHAR(10)  | No        | Administrative gender, core FHIR field                                                            |
| birth_date        | `birthDate`                                      | DATE         | No        | Identification, age for clinicians and analysts                                                   |
| deceased_datetime | `deceasedDateTime`                               | DATETIME     | Yes       | Clinically important; only 15.3% have it                                                          |
| language_code     | `communication[0].language.coding[0].code`       | VARCHAR(10)  | Yes       | Interpreter needs (19% non-English); code, not label                                              |
| street            | `address[0].line` (joined)                       | VARCHAR(255) | Yes       | Administrative contact data                                                                       |
| city              | `address[0].city`                                | VARCHAR(100) | Yes       | Contact; coarse location for Phase 2                                                              |
| state             | `address[0].state`                               | VARCHAR(100) | Yes       | Same                                                                                              |
| postal_code       | `address[0].postalCode`                          | VARCHAR(20)  | Yes       | Same; missing for 287 patients                                                                    |
| country           | `address[0].country`                             | VARCHAR(10)  | Yes       | Same                                                                                              |
| phone             | `telecom[0].value`                               | VARCHAR(30)  | Yes       | Administrative contact data                                                                       |
| mrn               | `identifier[type=Medical Record Number].value`   | VARCHAR(64)  | Yes       | Identifier used by hospital staff                                                                 |
| source            | (not from FHIR)                                  | VARCHAR(10)  | No        | `fhir` or `api`: origin of the row                                                                |
| creator           | (not from FHIR)                                  | VARCHAR(100) | Yes       | Who registered the patient (API only)                                                             |
| creator_role      | (not from FHIR)                                  | VARCHAR(30)  | Yes       | Their role (API only)                                                                             |
| creation_datetime | (not from FHIR)                                  | DATETIME     | Yes       | When, in UTC (API only)                                                                           |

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

| Column            | FHIR path                                                | MySQL type   | Nullable? | Why keep it                                                          |
| ----------------- | -------------------------------------------------------- | ------------ | --------- | -------------------------------------------------------------------- |
| encounter_id      | `id`                                                     | VARCHAR(64)  | No        | Primary key (FHIR id)                                                |
| patient_id        | `subject.reference` (without `urn:uuid:`)                | VARCHAR(64)  | No        | Foreign key to patient                                               |
| status            | `status`                                                 | VARCHAR(20)  | No        | Real feeds include planned, in-progress, cancelled, entered-in-error |
| class_code        | `class.code`                                             | VARCHAR(20)  | No        | Broad category: AMB, EMER, IMP...                                    |
| class_system      | `class.system`                                           | VARCHAR(255) | No        | Code system of the class (no label in source)                        |
| type_code         | `type[0].coding[0].code`                                 | VARCHAR(50)  | Yes       | Specific visit type (SNOMED CT)                                      |
| type_system       | `type[0].coding[0].system`                               | VARCHAR(255) | Yes       | Code system of the type                                              |
| type_display      | `type[0].coding[0].display`                              | VARCHAR(512) | Yes       | Human-readable label                                                 |
| start_datetime    | `period.start` (UTC)                                     | DATETIME     | Yes       | When the encounter started                                           |
| end_datetime      | `period.end` (UTC)                                       | DATETIME     | Yes       | When it ended; empty for in-progress encounters                      |
| reason_code       | `reasonCode[0].coding[0].code`                           | VARCHAR(50)  | Yes       | Why the patient came (SNOMED CT); 28.6% present                      |
| reason_system     | `reasonCode[0].coding[0].system`                         | VARCHAR(255) | Yes       | Code system of the reason                                            |
| reason_display    | `reasonCode[0].coding[0].display`                        | VARCHAR(512) | Yes       | Human-readable label                                                 |
| discharge_code    | `hospitalization.dischargeDisposition.coding[0].code`    | VARCHAR(50)  | Yes       | Where the patient went after the stay; 0.3% present                  |
| discharge_system  | `hospitalization.dischargeDisposition.coding[0].system`  | VARCHAR(255) | Yes       | Code system of the disposition                                       |
| discharge_display | `hospitalization.dischargeDisposition.coding[0].display` | VARCHAR(512) | Yes       | Human-readable label                                                 |

Index: (patient_id, start_datetime), for the /encounters endpoint.

### Dropped and why

- `resourceType`: always "Encounter"
- `subject.display`: copy of the patient's name, already in patient
- `type[].text`, `dischargeDisposition.text`: repeat the display label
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
| category_display   | `category[0].coding[0].display`             | VARCHAR(255) | Yes       | Human-readable label                                                       |
| code               | `code.coding[0].code`                       | VARCHAR(50)  | No        | What was measured (LOINC); used by `?code=`                                |
| code_system        | `code.coding[0].system`                     | VARCHAR(255) | No        | Code system; required for interpretability                                 |
| code_display       | `code.coding[0].display`                    | VARCHAR(512) | Yes       | Human-readable label                                                       |
| effective_datetime | `effectiveDateTime` (UTC)                   | DATETIME     | Yes       | When the measurement was taken                                             |
| issued_datetime    | `issued` (UTC)                              | DATETIME     | Yes       | When the result entered the record                                         |
| value_type         | (derived)                                   | VARCHAR(20)  | No        | quantity, codeable_concept, string, component, or other                    |
| value_numeric      | `valueQuantity.value`                       | DOUBLE       | Yes       | Numeric result                                                             |
| value_unit         | `valueQuantity.unit`                        | VARCHAR(50)  | Yes       | Readable unit                                                              |
| value_unit_code    | `valueQuantity.code`                        | VARCHAR(50)  | Yes       | UCUM unit code                                                             |
| value_unit_system  | `valueQuantity.system`                      | VARCHAR(255) | Yes       | UCUM system                                                                |
| value_code         | `valueCodeableConcept.coding[0].code`       | VARCHAR(50)  | Yes       | Coded result (e.g. smoking status)                                         |
| value_code_system  | `valueCodeableConcept.coding[0].system`     | VARCHAR(255) | Yes       | Code system of the coded result                                            |
| value_display      | `valueCodeableConcept.coding[0].display`    | VARCHAR(512) | Yes       | Human-readable label                                                       |
| value_string       | `valueString`                               | TEXT         | Yes       | Free-text result                                                           |

Index: (patient_id, code, effective_datetime), for the /observations?code= endpoint.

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

### Dropped and why

- `component[].code.text`: repeats the display label
