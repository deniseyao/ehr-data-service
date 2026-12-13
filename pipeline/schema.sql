-- =====================================================================
-- EHR data service: database schema (MySQL 8.0)
-- Design decisions: docs/schema_draft.md and docs/decisions.md
-- Run once, on an empty database. Tables are created in dependency
-- order (a table only references tables created before it).
-- All datetimes are stored in UTC, with millisecond precision.
-- Collation utf8mb4_bin: exact comparisons (FHIR ids are case-sensitive).
-- =====================================================================


-- ---------------------------------------------------------------------
-- Pipeline traceability
-- ---------------------------------------------------------------------

CREATE TABLE ingestion_run (
    run_id            BIGINT       NOT NULL AUTO_INCREMENT,
    run_by            VARCHAR(100) NOT NULL,
    run_by_role       VARCHAR(30)  NOT NULL,
    source_name       VARCHAR(255),
    started_datetime  DATETIME(3)  NOT NULL,
    finished_datetime DATETIME(3),
    status            VARCHAR(20)  NOT NULL,
    files_read        INT,
    CONSTRAINT pk_ingestion_run PRIMARY KEY (run_id),
    CONSTRAINT chk_run_by_role CHECK (run_by_role IN ('clinician', 'patient', 'data_manager', 'data_analyst')),
    CONSTRAINT chk_run_status  CHECK (status IN ('running', 'completed', 'failed'))
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin;


CREATE TABLE data_quality_issue (
    issue_id          BIGINT       NOT NULL AUTO_INCREMENT,
    run_id            BIGINT       NOT NULL,
    source_file       VARCHAR(255),
    resource_type     VARCHAR(50),
    resource_id       VARCHAR(64),
    issue_type        VARCHAR(50)  NOT NULL,
    details           TEXT,
    detected_datetime DATETIME(3)  NOT NULL,
    CONSTRAINT pk_data_quality_issue PRIMARY KEY (issue_id),
    CONSTRAINT fk_issue_run FOREIGN KEY (run_id) REFERENCES ingestion_run (run_id),
    CONSTRAINT chk_issue_type CHECK (issue_type IN (
        'parse_error', 'rejected_missing_field', 'unexpected_value',
        'unsupported_shape', 'patient_mismatch', 'changed_resource',
        'missing_reference'
    )),
    INDEX idx_issue_run_type (run_id, issue_type)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin;


-- ---------------------------------------------------------------------
-- Clinical data
-- ---------------------------------------------------------------------

CREATE TABLE patient (
    patient_id        VARCHAR(64)  NOT NULL,   -- FHIR id, or UUID for API patients
    family_name       VARCHAR(100) NOT NULL,
    given_name        VARCHAR(200) NOT NULL,   -- all given names, joined with a space
    middle_name       VARCHAR(100),            -- legal middle name (not in Synthea data)
    suffix            VARCHAR(20),
    gender            VARCHAR(10)  NOT NULL,   -- FHIR administrative gender
    birth_date        DATE         NOT NULL,
    deceased_datetime DATETIME(3),
    language_code     VARCHAR(35),             -- BCP-47
    street            VARCHAR(255),
    city              VARCHAR(100),
    state             VARCHAR(100),
    postal_code       VARCHAR(20),
    country           VARCHAR(10),
    phone             VARCHAR(30),
    mrn               VARCHAR(64),
    source            VARCHAR(10)  NOT NULL,   -- 'fhir' or 'api'
    creator           VARCHAR(100),            -- API registrations only
    creator_role      VARCHAR(30),
    creation_datetime DATETIME(3),
    ingestion_run_id  BIGINT,                  -- FHIR patients only
    CONSTRAINT pk_patient PRIMARY KEY (patient_id),
    CONSTRAINT fk_patient_run FOREIGN KEY (ingestion_run_id) REFERENCES ingestion_run (run_id),
    CONSTRAINT chk_patient_source CHECK (source IN ('fhir', 'api')),
    CONSTRAINT chk_patient_creator_role CHECK (creator_role IN ('clinician', 'patient', 'data_manager', 'data_analyst')),
    CONSTRAINT chk_patient_traceability CHECK (
        (source = 'fhir' AND ingestion_run_id IS NOT NULL)
        OR
        (source = 'api' AND creator IS NOT NULL AND creator_role IS NOT NULL AND creation_datetime IS NOT NULL)
    )
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin;


CREATE TABLE encounter (
    encounter_id      VARCHAR(64)  NOT NULL,
    patient_id        VARCHAR(64)  NOT NULL,
    status            VARCHAR(20)  NOT NULL,
    class_code        VARCHAR(20)  NOT NULL,
    class_system      VARCHAR(255),
    type_code         VARCHAR(50),
    type_system       VARCHAR(255),
    type_display      VARCHAR(512),
    start_datetime    DATETIME(3),
    end_datetime      DATETIME(3),
    reason_code       VARCHAR(50),
    reason_system     VARCHAR(255),
    reason_display    VARCHAR(512),
    discharge_code    VARCHAR(50),
    discharge_system  VARCHAR(255),
    discharge_display VARCHAR(512),
    ingestion_run_id  BIGINT       NOT NULL,
    CONSTRAINT pk_encounter PRIMARY KEY (encounter_id),
    CONSTRAINT fk_encounter_patient FOREIGN KEY (patient_id) REFERENCES patient (patient_id),
    CONSTRAINT fk_encounter_run FOREIGN KEY (ingestion_run_id) REFERENCES ingestion_run (run_id),
    INDEX idx_encounter_patient_start (patient_id, start_datetime)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin;


CREATE TABLE observation (
    observation_id     VARCHAR(64)  NOT NULL,
    patient_id         VARCHAR(64)  NOT NULL,
    encounter_id       VARCHAR(64),
    status             VARCHAR(20)  NOT NULL,
    category_code      VARCHAR(50),
    category_system    VARCHAR(255),
    category_display   VARCHAR(512),
    code               VARCHAR(50)  NOT NULL,   -- LOINC
    code_system        VARCHAR(255) NOT NULL,
    code_display       VARCHAR(512),
    effective_datetime DATETIME(3),
    issued_datetime    DATETIME(3),
    value_type         VARCHAR(20)  NOT NULL,
    value_numeric      DOUBLE,
    value_unit         VARCHAR(50),
    value_unit_code    VARCHAR(50),
    value_unit_system  VARCHAR(255),
    value_code         VARCHAR(50),
    value_system       VARCHAR(255),
    value_display      VARCHAR(512),
    value_string       TEXT,
    ingestion_run_id   BIGINT       NOT NULL,
    CONSTRAINT pk_observation PRIMARY KEY (observation_id),
    CONSTRAINT fk_observation_patient FOREIGN KEY (patient_id) REFERENCES patient (patient_id),
    CONSTRAINT fk_observation_encounter FOREIGN KEY (encounter_id) REFERENCES encounter (encounter_id),
    CONSTRAINT fk_observation_run FOREIGN KEY (ingestion_run_id) REFERENCES ingestion_run (run_id),
    CONSTRAINT chk_observation_value_type CHECK (value_type IN ('quantity', 'codeable_concept', 'string', 'component', 'other')),
    INDEX idx_observation_patient_code_date (patient_id, code, effective_datetime)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin;


CREATE TABLE observation_component (
    observation_id    VARCHAR(64)  NOT NULL,
    component_code    VARCHAR(50)  NOT NULL,
    component_system  VARCHAR(255) NOT NULL,
    component_display VARCHAR(512),
    value_numeric     DOUBLE,
    value_unit        VARCHAR(50),
    value_unit_code   VARCHAR(50),
    value_unit_system VARCHAR(255),
    CONSTRAINT pk_observation_component PRIMARY KEY (observation_id, component_code),
    CONSTRAINT fk_component_observation FOREIGN KEY (observation_id) REFERENCES observation (observation_id),
    INDEX idx_component_code (component_code)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin;


CREATE TABLE patient_condition (
    condition_id        VARCHAR(64)  NOT NULL,
    patient_id          VARCHAR(64)  NOT NULL,
    encounter_id        VARCHAR(64),
    code                VARCHAR(50)  NOT NULL,   -- SNOMED CT
    code_system         VARCHAR(255) NOT NULL,
    code_display        VARCHAR(512),
    clinical_status     VARCHAR(30),
    verification_status VARCHAR(30),
    onset_datetime      DATETIME(3),
    abatement_datetime  DATETIME(3),
    recorded_datetime   DATETIME(3),
    ingestion_run_id    BIGINT       NOT NULL,
    CONSTRAINT pk_patient_condition PRIMARY KEY (condition_id),
    CONSTRAINT fk_condition_patient FOREIGN KEY (patient_id) REFERENCES patient (patient_id),
    CONSTRAINT fk_condition_encounter FOREIGN KEY (encounter_id) REFERENCES encounter (encounter_id),
    CONSTRAINT fk_condition_run FOREIGN KEY (ingestion_run_id) REFERENCES ingestion_run (run_id),
    INDEX idx_condition_patient_onset (patient_id, onset_datetime)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin;


-- ---------------------------------------------------------------------
-- Additions through the API
-- ---------------------------------------------------------------------

CREATE TABLE comment (
    comment_id          BIGINT       NOT NULL AUTO_INCREMENT,
    patient_id          VARCHAR(64)  NOT NULL,
    encounter_id        VARCHAR(64),
    observation_id      VARCHAR(64),
    condition_id        VARCHAR(64),
    corrects_comment_id BIGINT,
    author              VARCHAR(100) NOT NULL,
    author_role         VARCHAR(30)  NOT NULL,
    comment_datetime    DATETIME(3)  NOT NULL,   -- set by the server, UTC
    content             TEXT         NOT NULL,
    CONSTRAINT pk_comment PRIMARY KEY (comment_id),
    CONSTRAINT fk_comment_patient FOREIGN KEY (patient_id) REFERENCES patient (patient_id),
    CONSTRAINT fk_comment_encounter FOREIGN KEY (encounter_id) REFERENCES encounter (encounter_id),
    CONSTRAINT fk_comment_observation FOREIGN KEY (observation_id) REFERENCES observation (observation_id),
    CONSTRAINT fk_comment_condition FOREIGN KEY (condition_id) REFERENCES patient_condition (condition_id),
    CONSTRAINT fk_comment_corrects FOREIGN KEY (corrects_comment_id) REFERENCES comment (comment_id),
    CONSTRAINT chk_comment_author_role CHECK (author_role IN ('clinician', 'patient', 'data_manager', 'data_analyst')),
    CONSTRAINT chk_comment_single_target CHECK (
        (encounter_id IS NOT NULL) + (observation_id IS NOT NULL) + (condition_id IS NOT NULL) <= 1
    ),
    INDEX idx_comment_patient_date (patient_id, comment_datetime)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin;