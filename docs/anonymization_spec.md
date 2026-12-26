# Anonymization specification (Phase 2)

The data analyst extracts data to build dashboards and detect anomalies,
and must not be able to re-identify patients (brief). This document lists
every rule of the research extract. Reasons and measurements are in
decisions.md. Method: the course's attribute classification (identifiers,
quasi-identifiers, sensitive, insensitive), privacy models and techniques.

## 1. Threat model

The attacker is the data analyst, or anyone who obtains the extract,
with public or personal knowledge about a person: age, gender, death,
a known hospital visit, a known diagnosis. Every rule below is judged
against this attacker.

## 2. Anonymization level

- The analyst works on an **anonymized extract**: every table goes
  through the anonymization techniques of sections 5 to 7, and the
  analyst never reaches the clinical database.
- Because patient-level medical histories stay unique, the patient-level
  tables are **legally pseudonymized data**, and are protected
  accordingly. Measured on this data, patients stay unique by their
  visit months (1,170 of 1,180), their set of conditions (1,016 of
  1,153), and their demographics plus one diagnosis (382). They remain
  personal data under the GDPR. Their protection rests on the
  techniques, on access control and on data minimization; k-anonymity
  covers the demographic quasi-identifiers only.
- The aggregated counts hold no individuals and suppress small counts:
  they are low risk, but not proven anonymous (section 11).

## 3. Architecture

- Separate database `ehr_research`, rebuilt from the clinical database by
  `pipeline/anonymize.py --run-by <name>`, run by the data manager.
- Database users (least privilege):
  - `ehr_anonymizer`: column-level SELECT on patient (patient_id, gender,
    birth_date, deceased_datetime, creation_datetime only), encounter and
    patient_condition (never ingestion_run_id); SELECT on
    observation_component; observations only through the view
    `ehr.v_anonymizer_observation`, which excludes the social-history rows
    and the free text, so the anonymizer cannot read what it must always
    discard. Never comment or the pipeline tables. SELECT, INSERT and
    DELETE on the extract tables, a derived copy rebuilt at each run, not
    the legal record; SELECT and INSERT only on `extract_run` and
    `extract_missingness`, whose history is never changed.
  - `ehr_analyst`: SELECT only, on `ehr_research` only.
- Scripts: `pipeline/research_schema.sql` (the view and the research
  database) and `pipeline/research_users.sql` (the two users), each run
  once as root, after the Phase 1 scripts.
- Each run:
  1. reads the source in one read transaction, so it sees one consistent
     snapshot even if the pipeline loads data at the same time; then
     builds the new extract in memory, with new random pseudonyms and
     new date shifts;
  2. measures it (section 8); if a target is missed, the run fails,
     names the classes that are too small, and replaces nothing;
  3. otherwise replaces the extract in **one transaction**, so the
     analyst never sees a half-built extract;
  4. writes its `extract_run` row and the missingness summary.
  A failed run writes its `extract_run` row too (status failed, with the
  reason), so every run is traceable. The reason is the privacy-check
  message (classes as age band, gender and death status, never ids) or
  only the error type (for example IntegrityError): a raw database error
  can quote an id. A population under 5 patients fails the same way.
  Two simultaneous runs are serialized by MySQL's locks; the last one
  wins. The `extract_run` row is written once, at the end: the
  anonymizer needs no UPDATE right. The option `--show-errors` prints
  the full error on screen for the data manager, who may see the
  clinical data; it is never stored.
- Pseudonyms and shifts come from Python's `secrets` module, never from
  `random` (predictable from its seed). They are never stored: no
  mapping, no shift table. Tests pass a fixed generator instead.
- The script prints and logs counts and measures only, never ids or
  values.
- The database is reset before the final extract, so test records
  (the test patient, test comments) are not in it.

## 4. Two parts, each for one kind of analysis

| Part | Serves | Protection |
| --- | --- | --- |
| Patient-level tables | trajectories, durations, record-level anomalies | pseudonyms, shifted dates, age bands, rare codes withheld, rounding |
| Aggregated counts | seasons, epidemics, trends (real calendar) | no individuals, counts below 5 suppressed, no totals |

Each kind of analysis uses the least identifying data that serves it
(data minimization).

## 5. Patient-level tables

### Attribute treatment

| Type (course) | Attributes | Treatment |
| --- | --- | --- |
| Identifiers | names, street, city, postal code, country, phone, MRN, FHIR ids, comments | Removed |
| Traceability | source, creator, creator_role, creation_datetime, ingestion_run_id | Removed (source reveals hand-registered patients; creator names staff) |
| Patient key | patient_id | Random pseudonym |
| Record keys | encounter, observation, condition ids | Random pseudonyms; links between tables kept |
| Quasi-identifiers | birth date | Age band at last contact (rules below) |
| Quasi-identifiers | deceased | Kept as yes/no |
| Quasi-identifiers | gender | Kept |
| Quasi-identifiers | all event dates | Shifted (rules below) |
| Quasi-identifiers | language, state, death date | Removed |
| Sensitive | conditions, including depression, substance use, overdose, miscarriage | Kept (the analyst's subject) |
| Sensitive | observation values | Kept, rounded to 3 significant digits |
| Very sensitive | observation category social-history (sexual orientation, HIV status, housing, insurance, abuse status) | Suppressed (not clinical findings) |
| Free text | observation valueString | Suppressed (can carry identifiers) |

### Rules

- **Age band:** 10-year bands (0-9, 10-19, ..., 80-89, 90+), at last
  contact: at death; otherwise at the last recorded event; otherwise at
  registration; otherwise at the extract date. One band per patient, no
  age at each event.
- **Band merging:** within each gender and death status, a band with
  fewer than 5 patients merges with the next older band (e.g. 20-49),
  until every class has at least 5 patients; bands still under 5 at the
  oldest end join the group before them (e.g. 70+). A gender and death
  status with fewer than 5 patients in total fails the run.
- **Date shifting:** every date of a patient moves backward by the same
  random number of whole weeks, from 0 to 52, different for each patient.
  Intervals, durations, order of events and weekdays stay exact; no
  shifted date falls after the extract date.
- **Durations:** encounter length (minutes) and condition duration
  (days), unaffected by the shift. A negative duration (end before
  start) is kept as it is: it is a data anomaly the analyst should see.
- **Rare codes:** a code held by fewer than 5 patients in its field of
  the extract is withheld, in every coded field: condition codes,
  encounter classes, types, reasons and discharge dispositions,
  observation codes, observation coded values, component codes. The code
  becomes `withheld`, the label "Rare code (detail withheld)", and the
  code system is kept. Statuses and categories are exempt: small FHIR
  value sets, not identifying.
- **Rounding:** numeric values of observations and components, to 3
  significant digits but never fewer than whole units (173.9018914
  becomes 174; 0.85312 becomes 0.853; 1771.07 becomes 1771, not 1770).
- **Pseudonyms** are random, not hashes: a hash of a known id can be
  recomputed by anyone holding the ids, and matched back.

### Tables

- `research_patient`: patient_pid, gender, age_band, deceased
- `research_encounter`: encounter_pid, patient_pid, status, class_code,
  class_system, type_code, type_system, type_display, start_datetime,
  end_datetime, duration_minutes, reason_code, reason_system,
  reason_display, discharge_code, discharge_system, discharge_display
- `research_observation`: observation_pid, patient_pid, encounter_pid,
  status, category_code, category_system, category_display, code,
  code_system, code_display, effective_datetime, issued_datetime,
  value_type, value_numeric, value_unit, value_unit_code,
  value_unit_system, value_code, value_system, value_display
- `research_observation_component`: component_id (own number: two rare
  components of one observation can both become `withheld`),
  observation_pid, component_code,
  component_system, component_display, value_numeric, value_unit,
  value_unit_code, value_unit_system
- `research_condition`: condition_pid, patient_pid, encounter_pid, code,
  code_system, code_display, clinical_status, verification_status,
  onset_datetime, abatement_datetime, recorded_datetime, duration_days

## 6. Aggregated counts

- `count_encounters_by_month`: month (real calendar), class_code, count
- `count_diagnoses_by_year`: year (real calendar), condition code and
  label, count
- Computed from the real dates, before shifting.
- A count below 5 is shown as "fewer than 5" (count empty, suppressed =
  true). A CHECK constraint makes MySQL refuse a visible count under 5,
  so the rule is enforced by the database as well as by the code. No
  totals are published: a total minus the visible cells would reveal a
  suppressed cell.
- Codes withheld in the patient-level tables are withheld in the counts
  too, grouped into one `withheld` row per year and code system (itself
  suppressed below 5): even "fewer than 5" would reveal that a rare diagnosis occurred.
- No pseudonyms: counts cannot be linked to patients.

## 7. Not applied, deliberately

- Winsorization, perturbation, swapping and microaggregation of clinical
  values: they would make values untrue (truthfulness) and hide the
  extremes the analyst must detect. Date shifting perturbs dates, not
  values; rounding keeps values true at 3 significant digits.
- Imputation: missing values stay empty. The missingness summary
  (`extract_missingness`: table, column, empty values, total) shows the
  gaps.

## 8. Privacy measures (each run, recorded in `extract_run`)

Quasi-identifiers: age band, gender, deceased.

| Measure | Target |
| --- | --- |
| k-anonymity on patients | k >= 5, enforced (measured: 5) |
| l-diversity on conditions (distinct) | reported |
| Entropy l-diversity on conditions (course slide 99) | reported |
| Largest share of one condition among a class's records (alpha, course slide 97) | reported |
| Largest share of a class's patients with one condition (alpha, patient level, stricter) | reported |
| t-closeness on conditions | reported, not enforced: age groups have different diseases, and a low t would erase age patterns |
| Share of suppressed count cells | reported |
| Number of withheld rare codes | reported |

Computed in the project's own code from the course definitions, and
cross-checked once with pyCANON in a separate environment (pyCANON
cannot install on Python 3.14 for Windows). Result on extract 1: k, l
and t identical; entropy l 12.56 (pyCANON gives the whole part, 12); alpha differs only by definition (pyCANON counts rows,
the script counts patients). Export: `pipeline/export_crosscheck.py`.

`extract_run` also records: who ran it, with which role, when, status,
failure reason, and row counts per table.

## 9. Analyst access (API)

- Role `data_analyst`; endpoints under `/research/` (`api/research.py`),
  connecting as `ehr_analyst`, paginated like the other list endpoints
  (up to 500 rows); no bulk export.
- `/research/extract`: the latest completed extract, its row counts,
  measures and missingness summary; who ran it is not shown
  (minimization). Failed runs are not shown.
- `/research/patients`; `/research/encounters` (filter: patient
  pseudonym); `/research/observations` (patient pseudonym, code, matching
  component codes too, as in Phase 1); `/research/conditions` (patient
  pseudonym, code); `/research/counts/encounters-by-month`;
  `/research/counts/diagnoses-by-year`. On count pages, `total` is the
  number of cells, not a sum of counts.
- Two filters only: one patient's history (anomaly detection) and one
  code. Other subsets are made in the analyst's dashboard tool.
- 403 for the analyst on every other data endpoint, and for every other
  role on `/research/`. `/health` and `/whoami` return no data and stay
  open.

## 10. Verification (tests)

- No identifier or traceability column exists in `ehr_research`.
- No pseudonym equals a real id.
- One shift per patient: intervals between a patient's events are
  unchanged; no shifted date is after the extract date. Tested on the
  build with hand-made data: on the real extract it cannot be checked,
  by design, since no mapping or shift is stored. The real extract is
  checked for durations matching the shifted dates.
- k >= 5 on every published extract; a run that misses it replaces
  nothing.
- Rare codes withheld in every coded field; social-history and free text
  absent; values rounded, never below whole units.
- Counts below 5 suppressed; no totals.
- `ehr_analyst` is refused on the `ehr` database; `ehr_anonymizer` is
  refused on patient names.
- 403 rules of section 9.

## 11. Limitations

- Patient-level tables are legally pseudonymized (section 2).
- Shifted dates hide calendar dates but not intervals: someone knowing
  two visit dates of a person could look for that interval.
- Yearly diagnosis counts can narrow a patient's shift for conditions
  with few patients (bounded by the year and the 52-week shift).
- Extreme numeric values can identify someone known to have them.
- Homogeneity: some conditions are held by all or most of a class
  (extract 1: normal pregnancy in 58 of 59 living women aged 30 to 39 and
  in 5 of 5 deceased women aged 20 to 39); common conditions of the group,
  guessable from age and gender alone. Reported (alpha), not limited.
- Privacy models assume one sensitive value per record; patients have
  several conditions.
- Small population: most diagnosis counts fall below 5 and are
  suppressed; a larger hospital would lose far less with the same rule.
- Differences between successive extracts can reveal a patient added
  between two runs.
- Membership: appearing in the extract reveals treatment at this
  hospital.
- The view leaves out social-history observations by their first
  category only, because Phase 1 stores only the first one. A real feed
  that lists social-history second would let such an observation through;
  in this data every observation has a single category.
- One age band per patient: children's growth measurements (7,192 for
  369 patients) cannot be read against age.
- A run stopped from outside (computer switched off) can leave no
  `extract_run` row; every failure the script itself detects is recorded.
- The API process holds both the `ehr_api` and the `ehr_analyst`
  credentials: a compromise of the API would expose both. A real
  deployment would run the research endpoints as a separate service.

## 12. Out of scope

Authentication (as in the brief), data protection impact assessment
(DPIA), legal basis of the processing, and retention period: they are
organizational measures, not part of this data service.
