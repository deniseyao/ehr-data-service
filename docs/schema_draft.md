# Schema draft

## Table: patient

| Column            | FHIR path                                        | MySQL type   | Nullable? | Why keep it                                          |
| ----------------- | ------------------------------------------------ | ------------ | --------- | ---------------------------------------------------- |
| patient_id        | `id`                                             | VARCHAR(64)  | No        | Primary key (FHIR id, or UUID for API patients)      |
| family_name       | `name[use=official].family`                      | VARCHAR(100) | No        | Clinician must identify the patient                  |
| given_name        | `name[use=official].given` (joined with a space) | VARCHAR(200) | No        | Same; supports several given names                   |
| suffix            | `name[use=official].suffix`                      | VARCHAR(20)  | Yes       | Part of legal identity (Jr., III); rare              |
| gender            | `gender`                                         | VARCHAR(10)  | No        | Administrative gender, core FHIR field               |
| birth_date        | `birthDate`                                      | DATE         | No        | Identification, age for clinicians and analysts      |
| deceased_datetime | `deceasedDateTime`                               | DATETIME     | Yes       | Clinically important; only 15.3% have it             |
| language_code     | `communication[0].language.coding[0].code`       | VARCHAR(10)  | Yes       | Interpreter needs (19% non-English); code, not label |
| street            | `address[0].line` (joined)                       | VARCHAR(255) | Yes       | Administrative contact data                          |
| city              | `address[0].city`                                | VARCHAR(100) | Yes       | Contact; coarse location for Phase 2                 |
| state             | `address[0].state`                               | VARCHAR(100) | Yes       | Same                                                 |
| postal_code       | `address[0].postalCode`                          | VARCHAR(20)  | Yes       | Same; missing for 287 patients                       |
| country           | `address[0].country`                             | VARCHAR(10)  | Yes       | Same                                                 |
| phone             | `telecom[0].value`                               | VARCHAR(30)  | Yes       | Administrative contact data                          |
| mrn               | `identifier[type=Medical Record Number].value`   | VARCHAR(64)  | Yes       | Identifier used by hospital staff                    |
| source            | (not from FHIR)                                  | VARCHAR(10)  | No        | `fhir` or `api`: origin of the row                   |
| creator           | (not from FHIR)                                  | VARCHAR(100) | Yes       | Who registered the patient (API only)                |
| creator_role      | (not from FHIR)                                  | VARCHAR(30)  | Yes       | Their role (API only)                                |
| creation_datetime | (not from FHIR)                                  | DATETIME     | Yes       | When, in UTC (API only)                              |

### Dropped and why

- `resourceType`, `text.div`: technical, no patient information
- DALY, QALY: Synthea simulation statistics, not clinical data
- Prefix: only repeats gender and marital status
- Maiden name: extra identifying data, no endpoint needs it
- Birth sex: US-only extension; administrative gender is kept instead
- Marital status, multiple birth: not needed by any requirement, add re-identification risk
- Race, ethnicity: GDPR special category, US-specific categories, not needed
- Birthplace, mother's maiden name: identifying, not needed
- GPS coordinates: pinpoints a home, no user needs it
- SSN, driver's license, passport: highly identifying, not needed
