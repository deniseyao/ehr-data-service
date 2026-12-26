# Hospital EHR Data Service

Final project for the Operational Tools course (M2 Data Management in
Biosciences, Université Catholique de Lille).

A data service for a hospital's electronic health records: an **ETL
pipeline** loads Synthea FHIR R4 patient files into a **MySQL** database,
and a **FastAPI REST API** serves them with role-based access control.
In a hospital, the clinical record is a legal document: clinical data can
only be read or added to (new patients, append-only comments), never
modified or deleted.

Phase 2 adds a **data analyst**, who reads only an **anonymized extract**
in a separate database, rebuilt by a script from the clinical data. The
rules are in `docs/anonymization_spec.md`.

## Users and permissions

| Endpoint                                                                 | clinician | patient  | data_manager | data_analyst |
| ------------------------------------------------------------------------ | --------- | -------- | ------------ | ------------ |
| `GET /patients`                                                          | yes       | no       | yes          | no           |
| `GET /patients/{id}`                                                     | yes       | own only | yes          | no           |
| `GET /patients/{id}/encounters`                                          | yes       | own only | yes          | no           |
| `GET /patients/{id}/observations?code=`                                  | yes       | own only | yes          | no           |
| `GET /patients/{id}/conditions` (addition)                               | yes       | own only | yes          | no           |
| `GET /patients/{id}/comments`                                            | yes       | own only | yes          | no           |
| `POST /patients/{id}/comments`                                           | yes       | no       | no           | no           |
| `POST /patients`                                                         | no        | no       | yes          | no           |
| `GET /ingestion-runs` (monitoring, addition)                             | no        | no       | yes          | no           |
| `GET /ingestion-runs/{run_id}/issues?issue_type=` (monitoring, addition) | no        | no       | yes          | no           |
| `GET /research/...` (7 endpoints, anonymized extract, Phase 2)           | no        | no       | no           | yes          |

The research endpoints are `/research/extract` (the latest extract and
its privacy measures), `/research/patients`, `/research/encounters`,
`/research/observations`, `/research/conditions`,
`/research/counts/encounters-by-month` and
`/research/counts/diagnoses-by-year`.

Authentication is out of scope: each request states its caller in two
headers, `X-User-Id` (for patients, their own `patient_id`) and
`X-User-Role`. Error codes are used consistently: 401 (identity missing
or unknown role), 403 (not allowed), 404 (unknown patient,
ingestion run or extract), 422 (invalid request).

## Project structure

```
api/          REST API (FastAPI)
pipeline/     database scripts, ingestion pipeline, transformations
tests/        automated tests (pytest)
docs/         design documents and decision log
data/fhir/    the FHIR JSON files (not in git)
```

Main files in `pipeline/`:

- `schema.sql`, `users.sql`: tables, and the least-privilege database users
- `ingest.py`: the ingestion pipeline; `transform.py`: FHIR to rows
- `db.py`: connections, one database user per part of the project
- `research_schema.sql`, `research_users.sql`: the research database and
  its two users (Phase 2)
- `anonymize.py`: builds the anonymized extract; `anonymize_rules.py`:
  every anonymization rule and privacy measure
- `export_crosscheck.py`: exports the extract for the one-time pyCANON
  cross-check
- `explore_resources.py`: the data exploration behind the design
- `check_transform.py`: runs the transformations on every file, without
  the database, and prints counts to compare with the exploration

Design documents:

- `docs/schema_draft.md`: data model, column by column
- `docs/pipeline_spec.md`: every rule the pipeline follows
- `docs/anonymization_spec.md`: every rule of the anonymized extract
- `docs/decisions.md`: design decisions with their reasons, test results
  and known limitations

## Setup

Tested with Python 3.14 and MySQL 8.0 on Windows. Commands below are for
the Windows command prompt, run from the project root. If `mysql` is not
on your PATH, use its full path, e.g.
`"C:\Program Files\MySQL\MySQL Server 8.0\bin\mysql.exe"`.

### 1. Python environment

```
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
```

### 2. Data

Download the Synthea sample
([synthea_sample_data_fhir_r4_sep2019.zip](https://synthetichealth.github.io/synthea-sample-data/downloads/synthea_sample_data_fhir_r4_sep2019.zip))
and put the 1,180 JSON files in `data/fhir/`.

### 3. Database and admin user (as root)

```
mysql --default-character-set=utf8mb4 -u root -p
```

```sql
CREATE DATABASE ehr CHARACTER SET utf8mb4 COLLATE utf8mb4_bin;
CREATE USER 'ehr_admin'@'localhost' IDENTIFIED BY 'your_admin_password';
GRANT ALL PRIVILEGES ON ehr.* TO 'ehr_admin'@'localhost';
EXIT;
```

The database must be named `ehr`: `pipeline/users.sql` grants rights on
its tables by name.

### 4. Tables (as ehr_admin)

```
mysql --default-character-set=utf8mb4 -u ehr_admin -p ehr < pipeline\schema.sql
```

### 5. Pipeline and API users (as root)

```
mysql --default-character-set=utf8mb4 -u root -p < pipeline\users.sql
```

Both users are created with an expired placeholder password. Set the real
ones:

```
mysql --default-character-set=utf8mb4 -u root -p
```

```sql
ALTER USER 'ehr_pipeline'@'localhost' IDENTIFIED BY 'your_pipeline_password';
ALTER USER 'ehr_api'@'localhost' IDENTIFIED BY 'your_api_password';
EXIT;
```

### 6. Research database and its users (as root)

```
mysql --default-character-set=utf8mb4 -u root -p < pipeline\research_schema.sql
mysql --default-character-set=utf8mb4 -u root -p < pipeline\research_users.sql
```

The first creates the `ehr_research` database and the view through which
the anonymizer reads observations; the second creates `ehr_anonymizer`
and `ehr_analyst`, also with expired placeholder passwords:

```
mysql --default-character-set=utf8mb4 -u root -p
```

```sql
ALTER USER 'ehr_anonymizer'@'localhost' IDENTIFIED BY 'your_anonymizer_password';
ALTER USER 'ehr_analyst'@'localhost' IDENTIFIED BY 'your_analyst_password';
EXIT;
```

### 7. Connection settings

```
copy .env.example .env
```

Open `.env` and replace the five placeholder passwords with the ones
set in steps 3, 5 and 6. Then check that every user connects, and that
forbidden operations are refused (5 users connect, 14 operations are
refused):

```
python pipeline\db.py
```

## Running

### Load the data

```
python pipeline\ingest.py --run-by <your_name>
```

About 6 minutes for the 1,180 files. Re-running is safe: identical
records are skipped, and changed ones are logged in `data_quality_issue`,
never overwritten. `--limit N` processes only the first N files (for
testing).

### Build the anonymized extract

```
python pipeline\anonymize.py --run-by <your_name>
```

Run it after each data load. Each run replaces the whole extract, with
new random pseudonyms and date shifts, in one transaction, and records
itself in `ehr_research.extract_run`. If a privacy target is missed (for
example k below 5), the run fails, names the classes that are too small,
and the previous extract stays. Add `--show-errors` to see the full error
on screen when a run fails.

### Start the API

```
uvicorn api.main:app --reload
```

Interactive documentation: http://127.0.0.1:8000/docs. Fill in the
`x-user-id` and `x-user-role` headers on each request. Two system
endpoints help check the setup: `GET /health` (the API runs and reaches
the database, no headers needed) and `GET /whoami` (shows the caller
identity the API read from your headers).

Example (Windows command prompt):

```
curl -H "X-User-Id: dr_martin" -H "X-User-Role: clinician" "http://127.0.0.1:8000/patients?limit=3"
curl -H "X-User-Id: analyst_1" -H "X-User-Role: data_analyst" "http://127.0.0.1:8000/research/extract"
```

### Monitor data quality

Every pipeline run is recorded in `ingestion_run` (who ran it, when, its
outcome, files read), and every problem found in `data_quality_issue`:
files that are not FHIR bundles, rejected records, unexpected values,
unsupported shapes, broken references, and records that changed since
they were loaded. The data manager reads them through the API:

```
curl -H "X-User-Id: denise" -H "X-User-Role: data_manager" "http://127.0.0.1:8000/ingestion-runs"
```

`GET /ingestion-runs/{run_id}/issues` lists the issues of one run,
optionally filtered with `?issue_type=`.

### Run the tests

```
pytest
```

281 tests, about 10 seconds. The API and research tests need MySQL
running, `.env` filled in, the full dataset loaded and an extract built;
the transformation and anonymization rule tests need nothing. No test
writes to the database.

## Reset

**Warning: a reset deletes everything in both databases**, including
every comment, every registered patient, the whole history of ingestion
runs and data quality issues, and every extract. It cannot be undone.
Use it only to start from empty databases (for example, after
development).

As root:

```sql
DROP DATABASE ehr_research;
DROP DATABASE ehr;
DROP USER 'ehr_pipeline'@'localhost', 'ehr_api'@'localhost',
          'ehr_anonymizer'@'localhost', 'ehr_analyst'@'localhost';
CREATE DATABASE ehr CHARACTER SET utf8mb4 COLLATE utf8mb4_bin;
EXIT;
```

Then repeat setup steps 4, 5 and 6 (set the same passwords again, and
`.env` needs no change), load the data, and build the extract. The four
application users are dropped because their privileges point to tables
that no longer exist; the scripts create them again. `ehr_admin` keeps
its privileges on `ehr.*`.

## Data

Synthea synthetic patients (no real person behind the records), FHIR R4,
September 2019 sample: 1,180 patients, 46,868 encounters, 259,929
observations, 8,766 conditions. The anonymized extract keeps every
patient, encounter and condition, and 259,401 observations (the 528
social-history ones are left out), with k = 5.
