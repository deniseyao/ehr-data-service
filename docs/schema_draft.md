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
