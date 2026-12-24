"""Tests for the research extract (Phase 2, docs/anonymization_spec.md).

Part 1, no database: each rule of pipeline/anonymize_rules.py, then the
whole build on small hand-made data whose answers are known.
Part 2, on the real extract: run after `python pipeline/anonymize.py`;
skipped while no extract has been completed.
"""
import math
import random
from datetime import date, datetime, timedelta

import pytest

from pipeline.anonymize_rules import (WITHHELD_CODE, WITHHELD_DISPLAY, PrivacyCheckFailed,
                                      age_band, age_in_years, band_label, build_extract,
                                      condition_measures, count_diagnoses_by_year,
                                      count_encounters_by_month, draw_shift_weeks,
                                      duration_days, duration_minutes, k_anonymity,
                                      last_contact, merge_bands, new_pseudonyms, rare_codes,
                                      round_value, shift, suppress)

EXTRACT_DATE = datetime(2026, 12, 24, 10, 0)


class FixedSource:
    """Seeded stand-in for SecretsSource: same results for the same seed."""

    def __init__(self, seed):
        self.generator = random.Random(seed)

    def token_bytes(self, n):
        return self.generator.randbytes(n)

    def randbelow(self, n):
        return self.generator.randrange(n)


# ---------------------------------------------------------------------
# Age band at last contact
# ---------------------------------------------------------------------

@pytest.mark.parametrize("age, band", [(0, "0-9"), (9, "0-9"), (10, "10-19"),
                                       (89, "80-89"), (90, "90+"), (104, "90+")])
def test_age_band_edges(age, band):
    assert age_band(age) == band


def test_age_counts_completed_years():
    birth = date(1980, 6, 15)
    assert age_in_years(birth, datetime(2020, 6, 14)) == 39
    assert age_in_years(birth, datetime(2020, 6, 15)) == 40


def test_event_before_birth_gives_age_zero():
    assert age_in_years(date(2000, 1, 1), datetime(1999, 1, 1)) == 0


def test_last_contact_order():
    death, event = datetime(2019, 1, 1), datetime(2018, 1, 1)
    registration = datetime(2017, 1, 1)
    assert last_contact(death, [event], registration, EXTRACT_DATE) == death
    assert last_contact(None, [event, None, datetime(2015, 1, 1)], registration,
                        EXTRACT_DATE) == event
    assert last_contact(None, [None], registration, EXTRACT_DATE) == registration
    assert last_contact(None, [], None, EXTRACT_DATE) == EXTRACT_DATE


def test_band_labels():
    assert band_label(20, 20) == "20-29"
    assert band_label(20, 40) == "20-49"
    assert band_label(90, 90) == "90+"
    assert band_label(80, 90) == "80+"


def test_merge_keeps_bands_that_are_large_enough():
    assert merge_bands({20: 5, 30: 7}) == {20: "20-29", 30: "30-39"}


def test_merge_joins_small_band_with_next_older():
    assert merge_bands({20: 2, 30: 4, 40: 6}) == {20: "20-39", 30: "20-39", 40: "40-49"}


def test_merge_joins_oldest_leftover_with_group_before():
    assert merge_bands({20: 6, 30: 2}) == {20: "20-39", 30: "20-39"}
    assert merge_bands({70: 5, 80: 3, 90: 1}) == {70: "70+", 80: "70+", 90: "70+"}


def test_merge_fails_when_group_too_small():
    with pytest.raises(PrivacyCheckFailed, match="4 patients in total"):
        merge_bands({30: 3, 50: 1})


# ---------------------------------------------------------------------
# Dates, durations, values
# ---------------------------------------------------------------------

def test_shift_draws_whole_weeks_from_0_to_52():
    rng = FixedSource(1)
    draws = {draw_shift_weeks(rng) for _ in range(5000)}
    assert draws == set(range(53))


def test_shift_moves_backward_and_keeps_weekday_and_time():
    original = datetime(2019, 9, 16, 8, 30, 15, 123000)
    moved = shift(original, 3)
    assert original - moved == timedelta(days=21)
    assert moved.weekday() == original.weekday()
    assert moved.time() == original.time()
    assert shift(None, 3) is None


def test_durations():
    start = datetime(2019, 1, 1, 8, 0)
    assert duration_minutes(start, start + timedelta(minutes=45, seconds=20)) == 45
    assert duration_days(start, start + timedelta(days=10)) == 10
    assert duration_minutes(start, start - timedelta(minutes=30)) == -30   # anomaly kept
    assert duration_minutes(start, None) is None
    assert duration_days(None, start) is None


@pytest.mark.parametrize("value, rounded", [
    (0.85312, 0.853), (173.9018914, 174.0), (1771.0689274, 1771.0), (12.345, 12.3),
    (5.0, 5.0), (0, 0), (-0.85312, -0.853), (-1771.07, -1771.0), (0.00045678, 0.000457),
    (None, None)])
def test_round_value(value, rounded):
    assert round_value(value) == rounded


# ---------------------------------------------------------------------
# Rare codes, small cells, pseudonyms
# ---------------------------------------------------------------------

def test_rare_codes_count_distinct_patients_per_system():
    rows = ([(f"p{i}", "snomed", "common") for i in range(5)]
            + [(f"p{i}", "snomed", "rare") for i in range(4)]
            + [("p0", "snomed", "repeated")] * 10
            + [(f"p{i}", "other", "common") for i in range(2)]
            + [("p0", "snomed", None)])
    assert rare_codes(rows) == {("snomed", "rare"), ("snomed", "repeated"),
                                ("other", "common")}


def test_suppress_below_five():
    assert suppress(4) == (None, True)
    assert suppress(5) == (5, False)
    assert suppress(0) == (None, True)


def test_pseudonyms_are_unique_and_never_a_real_id():
    real = [f"patient-{i}" for i in range(1000)]
    mapping = new_pseudonyms(real, FixedSource(2))
    assert len(set(mapping.values())) == 1000
    assert not set(mapping.values()) & set(real)
    assert all(len(pid) == 36 for pid in mapping.values())


def test_pseudonym_equal_to_a_real_id_is_redrawn():
    class Repeats(FixedSource):
        """Returns sixteen zero bytes first, then random bytes."""
        first = True

        def token_bytes(self, n):
            if self.first:
                self.first = False
                return bytes(n)
            return super().token_bytes(n)

    import uuid
    real_id = str(uuid.UUID(bytes=bytes(16), version=4))
    mapping = new_pseudonyms([real_id], Repeats(3))
    assert mapping[real_id] != real_id


def test_fixed_generator_is_reproducible():
    ids = ["a", "b", "c"]
    assert new_pseudonyms(ids, FixedSource(7)) == new_pseudonyms(ids, FixedSource(7))
    assert new_pseudonyms(ids, FixedSource(7)) != new_pseudonyms(ids, FixedSource(8))


# ---------------------------------------------------------------------
# Measures, on an example computed by hand
# ---------------------------------------------------------------------

def test_measures_hand_example():
    # Class A: 3 patients with {x}, {x, y}, {x}. Class B: 2 patients with {y}, {z}.
    qi = {"a1": "A", "a2": "A", "a3": "A", "b1": "B", "b2": "B"}
    codes = {"a1": {"x"}, "a2": {"x", "y"}, "a3": {"x"}, "b1": {"y"}, "b2": {"z"}}
    assert k_anonymity(qi) == 2
    m = condition_measures(qi, codes)
    assert m["l_diversity"] == 2              # A: x, y; B: y, z
    # Records (patient-condition pairs): A has x, x, y, x; B has y, z
    assert m["alpha_records"] == 0.75         # x is 3 of A's 4 records
    assert m["alpha_patients"] == 1.0         # every patient of A has x
    # Entropy: A = -(0.75 ln 0.75 + 0.25 ln 0.25) = 0.5623; B = ln 2
    assert m["l_entropy"] == pytest.approx(math.exp(0.5623351446))
    # Overall x 3/6, y 2/6, z 1/6. A: x 3/4, y 1/4 -> 0.25. B: y 1/2, z 1/2 -> 0.5
    assert m["t_closeness"] == pytest.approx(0.5)


def test_class_without_conditions_has_l_zero():
    m = condition_measures({"a": "A", "b": "B"}, {"a": {"x"}})
    assert m["l_diversity"] == 0 and m["l_entropy"] == 0.0
    assert (m["alpha_records"], m["alpha_patients"], m["t_closeness"]) == (1.0, 1.0, 0.0)


# ---------------------------------------------------------------------
# Aggregated counts
# ---------------------------------------------------------------------

def test_encounter_counts_by_month_with_suppression():
    encounters = ([{"start_datetime": datetime(2019, 1, d), "class_code": "AMB",
                    "class_system": "act"} for d in range(1, 7)]
                  + [{"start_datetime": datetime(2019, 2, 1), "class_code": "EMER",
                      "class_system": "act"}]
                  + [{"start_datetime": None, "class_code": "AMB", "class_system": "act"}])
    rows = count_encounters_by_month(encounters, rare_classes=set())
    assert rows == [
        {"month": "2019-01", "class_code": "AMB", "encounter_count": 6, "suppressed": False},
        {"month": "2019-02", "class_code": "EMER", "encounter_count": None, "suppressed": True}]


def test_diagnosis_counts_group_withheld_codes():
    def cond(code, year, display="Label"):
        return {"code": code, "code_system": "snomed", "code_display": display,
                "onset_datetime": datetime(year, 3, 1), "recorded_datetime": None}
    conditions = ([cond("c1", 2018) for _ in range(5)] + [cond("r1", 2018)] * 3
                  + [cond("r2", 2018)] * 2 + [cond("c1", 2019)])
    rows = count_diagnoses_by_year(conditions, {("snomed", "r1"), ("snomed", "r2")})
    assert {"year": 2018, "code": WITHHELD_CODE, "code_system": "snomed",
            "code_display": WITHHELD_DISPLAY, "diagnosis_count": 5,
            "suppressed": False} in rows
    assert {"year": 2019, "code": "c1", "code_system": "snomed", "code_display": "Label",
            "diagnosis_count": None, "suppressed": True} in rows
    assert not any(row["code"] in ("r1", "r2") for row in rows)


# ---------------------------------------------------------------------
# The whole build, on hand-made data
# ---------------------------------------------------------------------

def make_source(n_patients=10, gender="female"):
    patients, encounters, observations, components, conditions = [], [], [], [], []
    for i in range(n_patients):
        pid = f"real-patient-{i}"
        patients.append({"patient_id": pid, "gender": gender, "birth_date": date(1980, 1, 1),
                         "deceased_datetime": None, "creation_datetime": None})
        for j in range(2):
            start = datetime(2019, 1 + j, 10, 9, 0)
            encounters.append({
                "encounter_id": f"real-enc-{i}-{j}", "patient_id": pid, "status": "finished",
                "class_code": "AMB", "class_system": "act", "type_code": "checkup",
                "type_system": "snomed", "type_display": "Check up",
                "start_datetime": start, "end_datetime": start + timedelta(minutes=30),
                "reason_code": None, "reason_system": None, "reason_display": None,
                "discharge_code": None, "discharge_system": None, "discharge_display": None})
        observations.append({
            "observation_id": f"real-obs-{i}", "patient_id": pid,
            "encounter_id": f"real-enc-{i}-0", "status": "final",
            "category_code": "vital-signs", "category_system": "cat",
            "category_display": "Vital signs", "code": "8302-2", "code_system": "loinc",
            "code_display": "Body height", "effective_datetime": datetime(2019, 1, 10, 9, 5),
            "issued_datetime": datetime(2019, 1, 10, 9, 5), "value_type": "quantity",
            "value_numeric": 173.9018914, "value_unit": "cm", "value_unit_code": "cm",
            "value_unit_system": "ucum", "value_code": None, "value_system": None,
            "value_display": None})
        components.append({
            "observation_id": f"real-obs-{i}", "component_code": "8480-6",
            "component_system": "loinc", "component_display": "Systolic",
            "value_numeric": 121.456, "value_unit": "mm[Hg]", "value_unit_code": "mm[Hg]",
            "value_unit_system": "ucum"})
        conditions.append({
            "condition_id": f"real-cond-{i}", "patient_id": pid,
            "encounter_id": f"real-enc-{i}-1", "code": "common-dx", "code_system": "snomed",
            "code_display": "Common disease", "clinical_status": "active",
            "verification_status": "confirmed",
            "onset_datetime": datetime(2019, 2, 10), "abatement_datetime": None,
            "recorded_datetime": datetime(2019, 2, 10)})
    conditions[0].update(code="rare-dx", code_display="Rare disease")
    conditions[0]["abatement_datetime"] = datetime(2019, 2, 5)   # ends before onset
    return {"patients": patients, "encounters": encounters, "observations": observations,
            "components": components, "conditions": conditions}


def all_values(tables):
    for rows in tables.values():
        for row in rows:
            yield from row.values()


def test_build_refuses_fewer_than_five_patients():
    with pytest.raises(PrivacyCheckFailed, match="Only 4 patients"):
        build_extract(make_source(4), EXTRACT_DATE, FixedSource(1))


def test_build_names_small_group_without_ids():
    source = make_source(6)
    males = make_source(2, gender="male")
    for name in source:
        source[name] += [dict(row, **{k: v.replace("real-", "real-m-")
                                      for k, v in row.items()
                                      if isinstance(v, str) and v.startswith("real-")})
                         for row in males[name]]
    with pytest.raises(PrivacyCheckFailed) as failure:
        build_extract(source, EXTRACT_DATE, FixedSource(1))
    message = str(failure.value)
    assert "gender male, deceased no: 2 patients in total" in message
    assert "real-" not in message


def test_build_contains_no_real_id():
    result = build_extract(make_source(), EXTRACT_DATE, FixedSource(1))
    assert not any(isinstance(v, str) and v.startswith("real-")
                   for v in all_values(result["tables"]))


def test_build_keeps_links_between_tables():
    tables = build_extract(make_source(), EXTRACT_DATE, FixedSource(1))["tables"]
    patients = {p["patient_pid"] for p in tables["research_patient"]}
    encounters = {e["encounter_pid"]: e["patient_pid"] for e in tables["research_encounter"]}
    assert set(encounters.values()) == patients
    for obs in tables["research_observation"]:
        assert encounters[obs["encounter_pid"]] == obs["patient_pid"]
    observations = {o["observation_pid"] for o in tables["research_observation"]}
    assert all(c["observation_pid"] in observations
               for c in tables["research_observation_component"])


def test_build_one_shift_per_patient():
    source = make_source()
    tables = build_extract(source, EXTRACT_DATE, FixedSource(1))["tables"]
    by_patient = {}
    for e in tables["research_encounter"]:
        by_patient.setdefault(e["patient_pid"], []).append(e["start_datetime"])
    for starts in by_patient.values():
        first, second = sorted(starts)
        assert second - first == datetime(2019, 2, 10, 9) - datetime(2019, 1, 10, 9)
        moved = datetime(2019, 1, 10, 9) - first
        assert moved.days % 7 == 0 and 0 <= moved.days <= 52 * 7
    assert all(v <= EXTRACT_DATE for v in all_values(tables) if isinstance(v, datetime))


def test_build_rules_applied():
    result = build_extract(make_source(), EXTRACT_DATE, FixedSource(1))
    tables = result["tables"]
    assert {p["age_band"] for p in tables["research_patient"]} == {"30-39"}
    assert {o["value_numeric"] for o in tables["research_observation"]} == {174.0}
    assert {c["value_numeric"] for c in tables["research_observation_component"]} == {121.0}
    assert {e["duration_minutes"] for e in tables["research_encounter"]} == {30}
    withheld = [c for c in tables["research_condition"] if c["code"] == WITHHELD_CODE]
    assert len(withheld) == 1
    assert withheld[0]["code_display"] == WITHHELD_DISPLAY
    assert withheld[0]["code_system"] == "snomed"
    assert withheld[0]["duration_days"] == -5                   # anomaly kept
    assert not any(v in ("rare-dx", "Rare disease") for v in all_values(tables))
    assert result["measures"]["k_anonymity"] == 10
    assert result["measures"]["withheld_codes"] == 1


def test_build_counts_use_real_dates():
    tables = build_extract(make_source(), EXTRACT_DATE, FixedSource(1))["tables"]
    assert tables["count_encounters_by_month"] == [
        {"month": "2019-01", "class_code": "AMB", "encounter_count": 10, "suppressed": False},
        {"month": "2019-02", "class_code": "AMB", "encounter_count": 10, "suppressed": False}]
    years = {(r["year"], r["code"]): r for r in tables["count_diagnoses_by_year"]}
    assert years[(2019, "common-dx")]["diagnosis_count"] == 9
    assert years[(2019, WITHHELD_CODE)]["suppressed"] is True


# ---------------------------------------------------------------------
# Part 2: on the real extract
# ---------------------------------------------------------------------

@pytest.fixture(scope="module")
def research():
    from sqlalchemy import text
    from pipeline.db import get_engine
    try:
        conn = get_engine("analyst").connect()
        latest = conn.execute(text(
            "SELECT * FROM extract_run WHERE status = 'completed' "
            "ORDER BY extract_id DESC LIMIT 1")).mappings().first()
    except Exception as exc:
        pytest.skip(f"research database not reachable ({type(exc).__name__})")
    if latest is None:
        conn.close()
        pytest.skip("no completed extract yet: run pipeline/anonymize.py first")
    yield conn, latest
    conn.close()


def scalar(conn, sql):
    from sqlalchemy import text
    return conn.execute(text(sql)).scalar()


IDENTIFYING_COLUMNS = {"patient_id", "encounter_id", "observation_id", "condition_id",
                       "family_name", "given_name", "middle_name", "suffix", "birth_date",
                       "deceased_datetime", "language_code", "street", "city", "state",
                       "postal_code", "country", "phone", "mrn", "source", "creator",
                       "creator_role", "creation_datetime", "ingestion_run_id",
                       "value_string"}


def test_extract_has_no_identifier_column(research):
    conn, _ = research
    from sqlalchemy import text
    columns = set(conn.execute(text(
        "SELECT column_name FROM information_schema.columns "
        "WHERE table_schema = 'ehr_research'")).scalars())
    assert columns, "no column visible"
    assert not columns & IDENTIFYING_COLUMNS


def test_no_pseudonym_equals_a_real_id(research):
    conn, _ = research
    from sqlalchemy import text
    from pipeline.db import get_engine
    with get_engine("api").connect() as clinical:
        real = set(clinical.execute(text("SELECT patient_id FROM patient")).scalars())
    pseudonyms = set(conn.execute(text("SELECT patient_pid FROM research_patient")).scalars())
    assert pseudonyms and not pseudonyms & real


def test_extract_k_at_least_five(research):
    conn, latest = research
    smallest = scalar(conn, "SELECT MIN(n) FROM (SELECT COUNT(*) AS n FROM research_patient "
                            "GROUP BY age_band, gender, deceased) AS classes")
    assert smallest >= 5
    assert latest["k_anonymity"] == smallest


def test_extract_no_visible_count_under_five(research):
    conn, _ = research
    assert scalar(conn, "SELECT COUNT(*) FROM count_encounters_by_month "
                        "WHERE suppressed = FALSE AND encounter_count < 5") == 0
    assert scalar(conn, "SELECT COUNT(*) FROM count_diagnoses_by_year "
                        "WHERE suppressed = FALSE AND diagnosis_count < 5") == 0


def test_extract_no_social_history_or_free_text(research):
    conn, _ = research
    assert scalar(conn, "SELECT COUNT(*) FROM research_observation "
                        "WHERE category_code = 'social-history'") == 0
    assert scalar(conn, "SELECT COUNT(*) FROM research_observation "
                        "WHERE value_type = 'string' AND value_display IS NOT NULL") == 0


def test_extract_dates_consistent_and_not_after_extract(research):
    conn, latest = research
    assert scalar(conn, "SELECT COUNT(*) FROM research_encounter WHERE ABS(duration_minutes - "
                        "TIMESTAMPDIFF(SECOND, start_datetime, end_datetime) / 60) > 1") == 0
    assert scalar(conn, "SELECT MAX(start_datetime) FROM research_encounter") \
        <= latest["started_datetime"]


def test_analyst_is_refused_on_the_clinical_database():
    """Spec section 10: ehr_analyst reads ehr_research only (refused by MySQL)."""
    from sqlalchemy import text
    from sqlalchemy.exc import DBAPIError
    from pipeline.db import get_engine
    try:
        conn = get_engine("analyst").connect()
    except Exception as exc:
        pytest.skip(f"research database not reachable ({type(exc).__name__})")
    with conn:
        for sql in ["SELECT COUNT(*) FROM ehr.patient", "SELECT COUNT(*) FROM ehr.comment",
                    "SELECT COUNT(*) FROM ehr.v_anonymizer_observation"]:
            with pytest.raises(DBAPIError):
                conn.execute(text(sql))


def test_extract_row_counts_match_run(research):
    conn, latest = research
    for table, column in [("research_patient", "patients"),
                          ("research_encounter", "encounters"),
                          ("research_observation", "observations"),
                          ("research_observation_component", "components"),
                          ("research_condition", "conditions")]:
        assert scalar(conn, f"SELECT COUNT(*) FROM {table}") == latest[column]
