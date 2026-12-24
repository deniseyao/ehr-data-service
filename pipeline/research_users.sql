-- =====================================================================
-- EHR data service: database users for Phase 2 (MySQL 8.0)
-- Run once, as root, AFTER research_schema.sql.
-- Principle: least privilege, table by table and column by column.
-- Passwords are placeholders created EXPIRED, as in users.sql; real
-- passwords are stored only in .env (never in git).
-- Local connections only ('localhost'); the Docker deployment needs its
-- own version.
-- =====================================================================


-- ---------------------------------------------------------------------
-- Anonymizer: reads only the clinical columns the extract needs, and
-- rebuilds the extract. No access to comments, pipeline tables, names,
-- addresses, phones, MRNs, free text or social-history observations.
-- ---------------------------------------------------------------------

CREATE USER 'ehr_anonymizer'@'localhost' IDENTIFIED BY 'change_me' PASSWORD EXPIRE;

-- Clinical database: columns needed, never ingestion_run_id
GRANT SELECT (patient_id, gender, birth_date, deceased_datetime, creation_datetime)
    ON ehr.patient TO 'ehr_anonymizer'@'localhost';
GRANT SELECT (encounter_id, patient_id, status, class_code, class_system,
              type_code, type_system, type_display, start_datetime, end_datetime,
              reason_code, reason_system, reason_display,
              discharge_code, discharge_system, discharge_display)
    ON ehr.encounter TO 'ehr_anonymizer'@'localhost';
GRANT SELECT ON ehr.v_anonymizer_observation TO 'ehr_anonymizer'@'localhost';
GRANT SELECT ON ehr.observation_component    TO 'ehr_anonymizer'@'localhost';
GRANT SELECT (condition_id, patient_id, encounter_id, code, code_system, code_display,
              clinical_status, verification_status,
              onset_datetime, abatement_datetime, recorded_datetime)
    ON ehr.patient_condition TO 'ehr_anonymizer'@'localhost';

-- Extract tables: a derived copy, replaced at each run
GRANT SELECT, INSERT, DELETE ON ehr_research.research_patient               TO 'ehr_anonymizer'@'localhost';
GRANT SELECT, INSERT, DELETE ON ehr_research.research_encounter             TO 'ehr_anonymizer'@'localhost';
GRANT SELECT, INSERT, DELETE ON ehr_research.research_observation           TO 'ehr_anonymizer'@'localhost';
GRANT SELECT, INSERT, DELETE ON ehr_research.research_observation_component TO 'ehr_anonymizer'@'localhost';
GRANT SELECT, INSERT, DELETE ON ehr_research.research_condition             TO 'ehr_anonymizer'@'localhost';
GRANT SELECT, INSERT, DELETE ON ehr_research.count_encounters_by_month      TO 'ehr_anonymizer'@'localhost';
GRANT SELECT, INSERT, DELETE ON ehr_research.count_diagnoses_by_year        TO 'ehr_anonymizer'@'localhost';

-- Extract history: written once per run, never changed or deleted
GRANT SELECT, INSERT ON ehr_research.extract_run         TO 'ehr_anonymizer'@'localhost';
GRANT SELECT, INSERT ON ehr_research.extract_missingness TO 'ehr_anonymizer'@'localhost';


-- ---------------------------------------------------------------------
-- Analyst: reads the research database, nothing else. No access to the
-- clinical database at all.
-- ---------------------------------------------------------------------

CREATE USER 'ehr_analyst'@'localhost' IDENTIFIED BY 'change_me' PASSWORD EXPIRE;

GRANT SELECT ON ehr_research.extract_run                    TO 'ehr_analyst'@'localhost';
GRANT SELECT ON ehr_research.extract_missingness            TO 'ehr_analyst'@'localhost';
GRANT SELECT ON ehr_research.research_patient               TO 'ehr_analyst'@'localhost';
GRANT SELECT ON ehr_research.research_encounter             TO 'ehr_analyst'@'localhost';
GRANT SELECT ON ehr_research.research_observation           TO 'ehr_analyst'@'localhost';
GRANT SELECT ON ehr_research.research_observation_component TO 'ehr_analyst'@'localhost';
GRANT SELECT ON ehr_research.research_condition             TO 'ehr_analyst'@'localhost';
GRANT SELECT ON ehr_research.count_encounters_by_month      TO 'ehr_analyst'@'localhost';
GRANT SELECT ON ehr_research.count_diagnoses_by_year        TO 'ehr_analyst'@'localhost';
