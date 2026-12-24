-- =====================================================================
-- EHR data service: research database for the data analyst (Phase 2)
-- Rules: docs/anonymization_spec.md. Run once, as root, AFTER schema.sql
-- and users.sql, and BEFORE research_users.sql.
-- Every table uses the Phase 1 conventions: InnoDB, utf8mb4 with
-- utf8mb4_bin collation, named constraints, DATETIME(3) in UTC.
-- =====================================================================


-- ---------------------------------------------------------------------
-- View in the clinical database: what the anonymizer may read of the
-- observations. No social-history rows, no free text (valueString), no
-- pipeline column. The anonymizer is granted this view, never the table,
-- so it cannot read what it must always discard (data minimization).
-- Owned by ehr_admin, which can read the table: the anonymizer reads the
-- view with ehr_admin's rights on these columns and rows only.
-- ---------------------------------------------------------------------

CREATE DEFINER = 'ehr_admin'@'localhost' SQL SECURITY DEFINER
VIEW ehr.v_anonymizer_observation AS
SELECT observation_id, patient_id, encounter_id, status,
       category_code, category_system, category_display,
       code, code_system, code_display,
       effective_datetime, issued_datetime,
       value_type, value_numeric, value_unit, value_unit_code, value_unit_system,
       value_code, value_system, value_display
FROM ehr.observation
WHERE category_code IS NULL OR category_code <> 'social-history';


-- ---------------------------------------------------------------------
-- Research database
-- ---------------------------------------------------------------------

CREATE DATABASE ehr_research CHARACTER SET utf8mb4 COLLATE utf8mb4_bin;


-- Extract history: one row per run, completed or failed, never deleted
CREATE TABLE ehr_research.extract_run (
    extract_id            BIGINT       NOT NULL AUTO_INCREMENT,
    run_by                VARCHAR(100) NOT NULL,
    run_by_role           VARCHAR(30)  NOT NULL,
    started_datetime      DATETIME(3)  NOT NULL,
    finished_datetime     DATETIME(3)  NOT NULL,
    status                VARCHAR(20)  NOT NULL,
    failure_reason        TEXT,                       -- e.g. the classes below k
    patients              INT,
    encounters            INT,
    observations          INT,
    components            INT,
    conditions            INT,
    k_anonymity           INT,
    l_diversity           INT,                        -- distinct l
    l_entropy             DOUBLE,                     -- entropy l (course)
    alpha_max             DOUBLE,                     -- per patient
    alpha_records         DOUBLE,                     -- per record (course)
    t_closeness           DOUBLE,
    suppressed_cell_share DOUBLE,
    withheld_codes        INT,
    CONSTRAINT pk_extract_run PRIMARY KEY (extract_id),
    CONSTRAINT chk_extract_status CHECK (status IN ('completed', 'failed')),
    CONSTRAINT chk_extract_run_by_role CHECK (run_by_role IN ('clinician', 'patient', 'data_manager', 'data_analyst'))
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin;


CREATE TABLE ehr_research.extract_missingness (
    extract_id    BIGINT      NOT NULL,
    table_name    VARCHAR(64) NOT NULL,
    column_name   VARCHAR(64) NOT NULL,
    missing_count INT         NOT NULL,
    total_count   INT         NOT NULL,
    CONSTRAINT pk_extract_missingness PRIMARY KEY (extract_id, table_name, column_name),
    CONSTRAINT fk_missingness_run FOREIGN KEY (extract_id) REFERENCES ehr_research.extract_run (extract_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin;


-- ---------------------------------------------------------------------
-- Patient-level tables (pseudonymized; dates shifted; rare codes withheld)
-- ---------------------------------------------------------------------

CREATE TABLE ehr_research.research_patient (
    patient_pid CHAR(36)    NOT NULL,   -- random pseudonym
    gender      VARCHAR(10) NOT NULL,
    age_band    VARCHAR(10) NOT NULL,   -- e.g. 60-69, 20-49 (merged), 90+
    deceased    BOOLEAN     NOT NULL,
    CONSTRAINT pk_research_patient PRIMARY KEY (patient_pid)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin;


CREATE TABLE ehr_research.research_encounter (
    encounter_pid     CHAR(36)     NOT NULL,
    patient_pid       CHAR(36)     NOT NULL,
    status            VARCHAR(20)  NOT NULL,
    class_code        VARCHAR(20)  NOT NULL,
    class_system      VARCHAR(255),
    type_code         VARCHAR(50),
    type_system       VARCHAR(255),
    type_display      VARCHAR(512),
    start_datetime    DATETIME(3),            -- shifted
    end_datetime      DATETIME(3),            -- shifted
    duration_minutes  INT,
    reason_code       VARCHAR(50),
    reason_system     VARCHAR(255),
    reason_display    VARCHAR(512),
    discharge_code    VARCHAR(50),
    discharge_system  VARCHAR(255),
    discharge_display VARCHAR(512),
    CONSTRAINT pk_research_encounter PRIMARY KEY (encounter_pid),
    CONSTRAINT fk_research_encounter_patient FOREIGN KEY (patient_pid)
        REFERENCES ehr_research.research_patient (patient_pid),
    INDEX idx_research_encounter_patient_start (patient_pid, start_datetime)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin;


CREATE TABLE ehr_research.research_observation (
    observation_pid    CHAR(36)     NOT NULL,
    patient_pid        CHAR(36)     NOT NULL,
    encounter_pid      CHAR(36),
    status             VARCHAR(20)  NOT NULL,
    category_code      VARCHAR(50),
    category_system    VARCHAR(255),
    category_display   VARCHAR(512),
    code               VARCHAR(50)  NOT NULL,   -- 'withheld' for a rare code
    code_system        VARCHAR(255) NOT NULL,
    code_display       VARCHAR(512),
    effective_datetime DATETIME(3),             -- shifted
    issued_datetime    DATETIME(3),             -- shifted
    value_type         VARCHAR(20)  NOT NULL,
    value_numeric      DOUBLE,                  -- 3 significant digits
    value_unit         VARCHAR(50),
    value_unit_code    VARCHAR(50),
    value_unit_system  VARCHAR(255),
    value_code         VARCHAR(50),             -- 'withheld' for a rare code
    value_system       VARCHAR(255),
    value_display      VARCHAR(512),
    CONSTRAINT pk_research_observation PRIMARY KEY (observation_pid),
    CONSTRAINT fk_research_observation_patient FOREIGN KEY (patient_pid)
        REFERENCES ehr_research.research_patient (patient_pid),
    CONSTRAINT fk_research_observation_encounter FOREIGN KEY (encounter_pid)
        REFERENCES ehr_research.research_encounter (encounter_pid),
    CONSTRAINT chk_research_observation_value_type CHECK (
        value_type IN ('quantity', 'codeable_concept', 'string', 'component', 'other')),
    INDEX idx_research_observation_patient_code (patient_pid, code, effective_datetime),
    INDEX idx_research_observation_code (code)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin;


CREATE TABLE ehr_research.research_observation_component (
    component_id      BIGINT       NOT NULL AUTO_INCREMENT,  -- two rare components can both be 'withheld'
    observation_pid   CHAR(36)     NOT NULL,
    component_code    VARCHAR(50)  NOT NULL,                 -- 'withheld' for a rare code
    component_system  VARCHAR(255) NOT NULL,
    component_display VARCHAR(512),
    value_numeric     DOUBLE,                                -- 3 significant digits
    value_unit        VARCHAR(50),
    value_unit_code   VARCHAR(50),
    value_unit_system VARCHAR(255),
    CONSTRAINT pk_research_component PRIMARY KEY (component_id),
    CONSTRAINT fk_research_component_observation FOREIGN KEY (observation_pid)
        REFERENCES ehr_research.research_observation (observation_pid),
    INDEX idx_research_component_code (component_code)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin;


CREATE TABLE ehr_research.research_condition (
    condition_pid       CHAR(36)     NOT NULL,
    patient_pid         CHAR(36)     NOT NULL,
    encounter_pid       CHAR(36),
    code                VARCHAR(50)  NOT NULL,   -- 'withheld' for a rare code
    code_system         VARCHAR(255) NOT NULL,
    code_display        VARCHAR(512),
    clinical_status     VARCHAR(30),
    verification_status VARCHAR(30),
    onset_datetime      DATETIME(3),             -- shifted
    abatement_datetime  DATETIME(3),             -- shifted
    recorded_datetime   DATETIME(3),             -- shifted
    duration_days       INT,
    CONSTRAINT pk_research_condition PRIMARY KEY (condition_pid),
    CONSTRAINT fk_research_condition_patient FOREIGN KEY (patient_pid)
        REFERENCES ehr_research.research_patient (patient_pid),
    CONSTRAINT fk_research_condition_encounter FOREIGN KEY (encounter_pid)
        REFERENCES ehr_research.research_encounter (encounter_pid),
    INDEX idx_research_condition_patient_onset (patient_pid, onset_datetime),
    INDEX idx_research_condition_code (code)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin;


-- ---------------------------------------------------------------------
-- Aggregated counts (real calendar, no individuals)
-- A suppressed cell has its count empty and suppressed = TRUE. The CHECK
-- makes MySQL refuse a visible count under 5: the small-cell rule is
-- enforced by the database as well as by the code.
-- ---------------------------------------------------------------------

CREATE TABLE ehr_research.count_encounters_by_month (
    month           CHAR(7)     NOT NULL,   -- YYYY-MM
    class_code      VARCHAR(20) NOT NULL,
    encounter_count INT,
    suppressed      BOOLEAN     NOT NULL,
    CONSTRAINT pk_count_encounters PRIMARY KEY (month, class_code),
    CONSTRAINT chk_encounter_count_suppressed CHECK (
        (suppressed = TRUE AND encounter_count IS NULL)
        OR (suppressed = FALSE AND encounter_count >= 5))
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin;


CREATE TABLE ehr_research.count_diagnoses_by_year (
    year            SMALLINT     NOT NULL,
    code            VARCHAR(50)  NOT NULL,   -- 'withheld' groups the rare codes
    code_system     VARCHAR(255) NOT NULL,
    code_display    VARCHAR(512),
    diagnosis_count INT,
    suppressed      BOOLEAN      NOT NULL,
    CONSTRAINT pk_count_diagnoses PRIMARY KEY (year, code_system, code),
    CONSTRAINT chk_diagnosis_count_suppressed CHECK (
        (suppressed = TRUE AND diagnosis_count IS NULL)
        OR (suppressed = FALSE AND diagnosis_count >= 5))
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin;
