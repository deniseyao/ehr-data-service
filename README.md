# Hospital EHR Data Service

Final project for the Operational Tools course (M2 Data Management in
Biosciences, Université Catholique de Lille).

A data service for a hospital's electronic health records: an **ETL
pipeline** loads Synthea FHIR R4 patient files into a **MySQL** database,
and a **FastAPI REST API** serves them with role-based access control.
In a hospital, the clinical record is a legal document: clinical data can
only be read or added to (new patients, append-only comments), never
modified or deleted.

## Users and permissions

| Endpoint                                                                 | clinician | patient  | data_manager |
| ------------------------------------------------------------------------ | --------- | -------- | ------------ |
| `GET /patients`                                                          | yes       | no       | yes          |
| `GET /patients/{id}`                                                     | yes       | own only | yes          |
| `GET /patients/{id}/encounters`                                          | yes       | own only | yes          |
| `GET /patients/{id}/observations?code=`                                  | yes       | own only | yes          |
| `GET /patients/{id}/conditions` (addition to the brief)                  | yes       | own only | yes          |
| `GET /patients/{id}/comments`                                            | yes       | own only | yes          |
| `POST /patients/{id}/comments`                                           | yes       | no       | no           |
| `POST /patients`                                                         | no        | no       | yes          |
| `GET /ingestion-runs` (monitoring, addition)                             | no        | no       | yes          |
| `GET /ingestion-runs/{run_id}/issues?issue_type=` (monitoring, addition) | no        | no       | yes          |

The data analyst role (anonymized data) belongs to Phase 2.

Authentication is out of scope: each request states its caller in two
headers, `X-User-Id` (for patients, their own `patient_id`) and
`X-User-Role`. Error codes are used consistently: 401 (identity missing
or unknown role), 403 (not allowed), 404 (unknown patient or
ingestion run), 422 (invalid
request).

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
- `explore_resources.py`: the data exploration behind the design
- `check_transform.py`: runs the transformations on every file, without
  the database, and prints counts to compare with the exploration

Design documents:

- `docs/schema_draft.md`: data model, column by column
- `docs/pipeline_spec.md`: every rule the pipeline follows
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

### 6. Connection settings

```
copy .env.example .env
```

Open `.env` and replace the three placeholder passwords with the ones
set in steps 3 and 5. Then check that every user connects, and that
forbidden operations are refused:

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

188 tests, about 2 seconds. The API tests need MySQL running, `.env`
filled in and the full dataset loaded; the transformation tests need
nothing. No test writes to the database.

## Reset

**Warning: a reset deletes everything in the database**, including every
comment, every registered patient, and the whole history of ingestion
runs and data quality issues. It cannot be undone. Use it only to start
from an empty database (for example, after development).

As root:

```sql
DROP DATABASE ehr;
DROP USER 'ehr_pipeline'@'localhost', 'ehr_api'@'localhost';
CREATE DATABASE ehr CHARACTER SET utf8mb4 COLLATE utf8mb4_bin;
```

Then repeat setup steps 4 and 5, and load the data again. The pipeline
and API users are dropped too: their privileges point to tables that no
longer exist, and `users.sql` creates them again. `ehr_admin` keeps its
privileges on `ehr.*`, and `.env` needs no change if the same passwords
are set again.

## Data

Synthea synthetic patients (no real person behind the records), FHIR R4,
September 2019 sample: 1,180 patients, 46,868 encounters, 259,929
observations, 8,766 conditions.
