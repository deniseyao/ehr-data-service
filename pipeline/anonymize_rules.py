"""Anonymization rules for the research extract (Phase 2).

Pure functions, no database: each rule of docs/anonymization_spec.md is a
small function, tested with hand-made data in tests/test_anonymize.py.
build_extract() applies them all to rows already read from the clinical
database, and returns the extract tables and their privacy measures.
"""
import math
import secrets
import uuid
from collections import Counter, defaultdict
from datetime import timedelta

K_TARGET = 5           # k-anonymity on patients, enforced (section 8)
RARE_CODE = 5          # a code held by fewer patients is withheld (section 5)
SMALL_CELL = 5         # a count below this is suppressed (section 6)
MAX_SHIFT_WEEKS = 52   # dates move backward by 0 to 52 whole weeks
BAND_WIDTH = 10
TOP_BAND = 90          # 90 and over form one band
WITHHELD_CODE = "withheld"
WITHHELD_DISPLAY = "Rare code (detail withheld)"

# Columns of each research table, in insert order (pipeline/research_schema.sql)
TABLE_COLUMNS = {
    "research_patient": ["patient_pid", "gender", "age_band", "deceased"],
    "research_encounter": [
        "encounter_pid", "patient_pid", "status", "class_code", "class_system",
        "type_code", "type_system", "type_display", "start_datetime", "end_datetime",
        "duration_minutes", "reason_code", "reason_system", "reason_display",
        "discharge_code", "discharge_system", "discharge_display"],
    "research_observation": [
        "observation_pid", "patient_pid", "encounter_pid", "status",
        "category_code", "category_system", "category_display",
        "code", "code_system", "code_display", "effective_datetime", "issued_datetime",
        "value_type", "value_numeric", "value_unit", "value_unit_code", "value_unit_system",
        "value_code", "value_system", "value_display"],
    "research_observation_component": [
        "observation_pid", "component_code", "component_system", "component_display",
        "value_numeric", "value_unit", "value_unit_code", "value_unit_system"],
    "research_condition": [
        "condition_pid", "patient_pid", "encounter_pid", "code", "code_system",
        "code_display", "clinical_status", "verification_status",
        "onset_datetime", "abatement_datetime", "recorded_datetime", "duration_days"],
    "count_encounters_by_month": ["month", "class_code", "encounter_count", "suppressed"],
    "count_diagnoses_by_year": [
        "year", "code", "code_system", "code_display", "diagnosis_count", "suppressed"],
}

# Patient-level tables, summarized in extract_missingness
PATIENT_LEVEL_TABLES = ["research_patient", "research_encounter", "research_observation",
                        "research_observation_component", "research_condition"]


class PrivacyCheckFailed(Exception):
    """The extract misses a privacy target. The message names classes
    (gender, death status, age band) and sizes, never ids or values."""


class SecretsSource:
    """Randomness for pseudonyms and shifts, from the secrets module
    (never random, whose output is predictable from its seed). Tests pass
    an object with the same two methods, built on a seeded generator."""

    def token_bytes(self, n):
        return secrets.token_bytes(n)

    def randbelow(self, n):
        return secrets.randbelow(n)


# ---------------------------------------------------------------------
# Pseudonyms
# ---------------------------------------------------------------------

def new_pseudonyms(real_ids, rng):
    """One random pseudonym per id, in UUID version 4 format (36 characters).
    Random, not a hash: a hash of a known id can be recomputed and matched.
    Never equal to another pseudonym or to any real id given."""
    real = set(real_ids)
    mapping = {}
    used = set()
    for real_id in real_ids:
        while True:
            pid = str(uuid.UUID(bytes=rng.token_bytes(16), version=4))
            if pid not in used and pid not in real:
                break
        used.add(pid)
        mapping[real_id] = pid
    return mapping


# ---------------------------------------------------------------------
# Age band at last contact
# ---------------------------------------------------------------------

def last_contact(death, event_datetimes, registration, extract_date):
    """Death; otherwise the latest recorded event; otherwise registration;
    otherwise the extract date."""
    if death is not None:
        return death
    events = [d for d in event_datetimes if d is not None]
    if events:
        return max(events)
    if registration is not None:
        return registration
    return extract_date


def age_in_years(birth_date, on_date):
    """Completed years on a date. An event before birth (data anomaly) gives 0."""
    years = on_date.year - birth_date.year
    if (on_date.month, on_date.day) < (birth_date.month, birth_date.day):
        years -= 1
    return max(years, 0)


def band_start(age):
    """Start of the 10-year band (0, 10, ..., 80), or 90 for 90 and over."""
    return min(age // BAND_WIDTH * BAND_WIDTH, TOP_BAND)


def band_label(first_start, last_start):
    """Label of one band or of merged bands: 0-9, 20-49, 90+, 80+."""
    if last_start == TOP_BAND:
        return f"{first_start}+"
    return f"{first_start}-{last_start + BAND_WIDTH - 1}"


def age_band(age):
    start = band_start(age)
    return band_label(start, start)


def merge_bands(patients_per_band, k=K_TARGET):
    """Merge the bands of one gender and death status until each has k patients.

    patients_per_band: {band start: number of patients}, bands present only.
    From the youngest, a band under k merges with the next older band; bands
    still under k at the oldest end join the group before them.
    Returns {band start: label}. Raises PrivacyCheckFailed if the whole
    group has fewer than k patients.
    """
    total = sum(patients_per_band.values())
    if total < k:
        raise PrivacyCheckFailed(f"{total} patients in total, fewer than {k}")
    groups, current, size = [], [], 0
    for start in sorted(patients_per_band):
        current.append(start)
        size += patients_per_band[start]
        if size >= k:
            groups.append(current)
            current, size = [], 0
    if current:
        groups[-1].extend(current)
    labels = {}
    for group in groups:
        label = band_label(group[0], group[-1])
        for start in group:
            labels[start] = label
    return labels


# ---------------------------------------------------------------------
# Dates, durations, values
# ---------------------------------------------------------------------

def draw_shift_weeks(rng):
    """Random whole number of weeks, 0 to 52 included."""
    return rng.randbelow(MAX_SHIFT_WEEKS + 1)


def shift(value, weeks):
    """Move a datetime backward by whole weeks: intervals, order of events
    and weekdays stay exact."""
    return None if value is None else value - timedelta(weeks=weeks)


def duration_minutes(start, end):
    """Rounded to the minute; negative (end before start) kept as data."""
    if start is None or end is None:
        return None
    return round((end - start).total_seconds() / 60)


def duration_days(start, end):
    """Rounded to the day; negative (end before start) kept as data."""
    if start is None or end is None:
        return None
    return round((end - start).total_seconds() / 86400)


def round_value(value):
    """3 significant digits, never fewer than whole units:
    0.85312 -> 0.853; 173.9018914 -> 174; 1771.07 -> 1771 (not 1770)."""
    if value is None or value == 0:
        return value
    digits = 2 - math.floor(math.log10(abs(value)))
    return float(round(value, max(digits, 0)))


# ---------------------------------------------------------------------
# Rare codes and small cells
# ---------------------------------------------------------------------

def rare_codes(patient_system_code, threshold=RARE_CODE):
    """Codes of one field held by fewer than threshold distinct patients.

    patient_system_code: iterable of (patient id, code system, code); the
    same code in two systems is two codes. Returns a set of (system, code).
    """
    patients = defaultdict(set)
    for patient_id, system, code in patient_system_code:
        if code is not None:
            patients[(system, code)].add(patient_id)
    return {key for key, ids in patients.items() if len(ids) < threshold}


def withhold(row, code_col, system_col, display_col, rare):
    """Replace a rare code in place: code 'withheld', label replaced,
    system kept. Returns True if the code was withheld."""
    if row[code_col] is None or (row[system_col], row[code_col]) not in rare:
        return False
    row[code_col] = WITHHELD_CODE
    if display_col is not None:
        row[display_col] = WITHHELD_DISPLAY
    return True


def suppress(count, threshold=SMALL_CELL):
    """(count, suppressed): a count below threshold is hidden."""
    if count < threshold:
        return None, True
    return count, False


# ---------------------------------------------------------------------
# Privacy measures (course definitions)
# ---------------------------------------------------------------------

def class_sizes(qi_by_patient):
    """Equivalence classes: {quasi-identifier tuple: number of patients}."""
    return Counter(qi_by_patient.values())


def k_anonymity(qi_by_patient):
    """Size of the smallest equivalence class."""
    return min(class_sizes(qi_by_patient).values())


def condition_measures(qi_by_patient, codes_by_patient):
    """l-diversity, alpha and t-closeness of conditions (course slides 96 to 102).

    codes_by_patient: {patient: set of condition codes} (a patient counts a
    code once, however often it is recorded). The course's models assume one
    sensitive value per record; here a record is one patient-condition pair.
    Returns a dict:
    l_diversity: smallest number of distinct codes in a class (distinct l).
    l_entropy: largest l such that every class has entropy H(EC) >= log(l),
       that is the smallest exp(H(EC)), with H over the class's records.
    alpha_records: largest share of one code among a class's records, the
       course's (alpha, k) definition.
    alpha_patients: largest share of a class's patients that have one same
       code (stricter: the homogeneity question asked about patients).
    t_closeness: largest distance between a class's code distribution and
       the whole table's, with equal distance between codes (half the sum
       of absolute differences).
    A class without any condition counts as l = 0 and is left out of
    alpha and t, which are undefined for it.
    """
    members = defaultdict(list)
    for patient, qi in qi_by_patient.items():
        members[qi].append(patient)

    overall = Counter()
    for patient in qi_by_patient:
        overall.update(codes_by_patient.get(patient, ()))
    overall_total = sum(overall.values())

    l_values, entropies = [], []
    alpha_records, alpha_patients, t_value = 0.0, 0.0, 0.0
    for patients in members.values():
        in_class = Counter()
        for patient in patients:
            in_class.update(codes_by_patient.get(patient, ()))
        l_values.append(len(in_class))
        if not in_class:
            entropies.append(None)
            continue
        class_total = sum(in_class.values())
        shares = [n / class_total for n in in_class.values()]
        entropies.append(-sum(s * math.log(s) for s in shares))
        alpha_records = max(alpha_records, max(shares))
        alpha_patients = max(alpha_patients, max(in_class.values()) / len(patients))
        distance = sum(abs(in_class[c] / class_total - overall[c] / overall_total)
                       for c in overall) / 2
        t_value = max(t_value, distance)
    l_entropy = 0.0 if None in entropies else math.exp(min(entropies))
    return {"l_diversity": min(l_values), "l_entropy": l_entropy,
            "alpha_records": alpha_records, "alpha_patients": alpha_patients,
            "t_closeness": t_value}


def missingness(tables):
    """(table, column, empty values, rows) for each patient-level column."""
    summary = []
    for table in PATIENT_LEVEL_TABLES:
        rows = tables[table]
        for column in TABLE_COLUMNS[table]:
            missing = sum(1 for row in rows if row[column] is None)
            summary.append((table, column, missing, len(rows)))
    return summary


# ---------------------------------------------------------------------
# Aggregated counts (real calendar)
# ---------------------------------------------------------------------

def most_common_display(displays):
    """The label used most often for a code (ties: alphabetical)."""
    counts = Counter(d for d in displays if d is not None)
    if not counts:
        return None
    return sorted(counts.items(), key=lambda item: (-item[1], item[0]))[0][0]


def count_encounters_by_month(encounters, rare_classes):
    """Encounters per real month and class; rare classes grouped as 'withheld'."""
    counts = Counter()
    for enc in encounters:
        if enc["start_datetime"] is None:
            continue
        cls = enc["class_code"]
        if (enc["class_system"], cls) in rare_classes:
            cls = WITHHELD_CODE
        counts[(enc["start_datetime"].strftime("%Y-%m"), cls)] += 1
    rows = []
    for (month, cls), n in sorted(counts.items()):
        count, hidden = suppress(n)
        rows.append({"month": month, "class_code": cls,
                     "encounter_count": count, "suppressed": hidden})
    return rows


def count_diagnoses_by_year(conditions, rare_conditions):
    """Diagnoses per real year (onset, else recorded) and code; rare codes
    grouped into one 'withheld' row per year and code system."""
    counts = Counter()
    displays = defaultdict(list)
    for cond in conditions:
        when = cond["onset_datetime"] or cond["recorded_datetime"]
        if when is None:
            continue
        system, code = cond["code_system"], cond["code"]
        if (system, code) in rare_conditions:
            code = WITHHELD_CODE
        else:
            displays[(system, code)].append(cond["code_display"])
        counts[(when.year, system, code)] += 1
    rows = []
    for (year, system, code), n in sorted(counts.items()):
        count, hidden = suppress(n)
        display = (WITHHELD_DISPLAY if code == WITHHELD_CODE
                   else most_common_display(displays[(system, code)]))
        rows.append({"year": year, "code": code, "code_system": system,
                     "code_display": display, "diagnosis_count": count,
                     "suppressed": hidden})
    return rows


# ---------------------------------------------------------------------
# The whole extract
# ---------------------------------------------------------------------

def _event_datetimes(source):
    """All real datetimes of each patient's records."""
    events = defaultdict(list)
    for enc in source["encounters"]:
        events[enc["patient_id"]] += [enc["start_datetime"], enc["end_datetime"]]
    for obs in source["observations"]:
        events[obs["patient_id"]] += [obs["effective_datetime"], obs["issued_datetime"]]
    for cond in source["conditions"]:
        events[cond["patient_id"]] += [cond["onset_datetime"], cond["abatement_datetime"],
                                       cond["recorded_datetime"]]
    return events


def _age_bands(patients, events, extract_date):
    """{patient id: age band label} after merging, or PrivacyCheckFailed
    naming every group (gender and death status) that is too small."""
    start_by_patient = {}
    groups = defaultdict(Counter)
    for p in patients:
        contact = last_contact(p["deceased_datetime"], events.get(p["patient_id"], []),
                               p["creation_datetime"], extract_date)
        start = band_start(age_in_years(p["birth_date"], contact))
        start_by_patient[p["patient_id"]] = start
        groups[(p["gender"], p["deceased_datetime"] is not None)][start] += 1

    labels, failures = {}, []
    for (gender, deceased), per_band in sorted(groups.items()):
        try:
            labels[(gender, deceased)] = merge_bands(per_band)
        except PrivacyCheckFailed as exc:
            failures.append(f"gender {gender}, deceased {'yes' if deceased else 'no'}: {exc}")
    if failures:
        raise PrivacyCheckFailed("Classes below k = 5: " + "; ".join(failures))
    return {p["patient_id"]: labels[(p["gender"], p["deceased_datetime"] is not None)]
            [start_by_patient[p["patient_id"]]] for p in patients}


def build_extract(source, extract_date, rng):
    """Build the whole extract in memory.

    source: {"patients", "encounters", "observations", "components",
    "conditions"}: lists of dicts with the clinical column names, as the
    anonymizer reads them (observations through the view; components of
    those observations only). extract_date: naive UTC datetime.
    Returns {"tables": {table: rows}, "measures": {...}}.
    Raises PrivacyCheckFailed if a target is missed.
    """
    patients = source["patients"]
    if len(patients) < K_TARGET:
        raise PrivacyCheckFailed(
            f"Only {len(patients)} patients: at least {K_TARGET} are needed")

    events = _event_datetimes(source)
    bands = _age_bands(patients, events, extract_date)

    patient_pid = new_pseudonyms([p["patient_id"] for p in patients], rng)
    encounter_pid = new_pseudonyms([e["encounter_id"] for e in source["encounters"]], rng)
    observation_pid = new_pseudonyms([o["observation_id"] for o in source["observations"]], rng)
    condition_pid = new_pseudonyms([c["condition_id"] for c in source["conditions"]], rng)
    weeks = {p["patient_id"]: draw_shift_weeks(rng) for p in patients}

    def linked(mapping, real_id, what):
        if real_id is None:
            return None
        if real_id not in mapping:
            raise ValueError(f"a record refers to a {what} outside the extract")
        return mapping[real_id]

    # Rare codes, field by field (counted on distinct patients)
    obs_patient = {o["observation_id"]: o["patient_id"] for o in source["observations"]}
    enc, obs, comp, cond = (source["encounters"], source["observations"],
                            source["components"], source["conditions"])
    rare = {
        "class": rare_codes((e["patient_id"], e["class_system"], e["class_code"]) for e in enc),
        "type": rare_codes((e["patient_id"], e["type_system"], e["type_code"]) for e in enc),
        "reason": rare_codes((e["patient_id"], e["reason_system"], e["reason_code"]) for e in enc),
        "discharge": rare_codes((e["patient_id"], e["discharge_system"], e["discharge_code"])
                                for e in enc),
        "observation": rare_codes((o["patient_id"], o["code_system"], o["code"]) for o in obs),
        "value": rare_codes((o["patient_id"], o["value_system"], o["value_code"]) for o in obs),
        "component": rare_codes((obs_patient[c["observation_id"]], c["component_system"],
                                 c["component_code"]) for c in comp),
        "condition": rare_codes((c["patient_id"], c["code_system"], c["code"]) for c in cond),
    }

    research_patient = [{"patient_pid": patient_pid[p["patient_id"]], "gender": p["gender"],
                         "age_band": bands[p["patient_id"]],
                         "deceased": p["deceased_datetime"] is not None} for p in patients]

    research_encounter = []
    for e in enc:
        w = weeks[e["patient_id"]]
        row = {"encounter_pid": encounter_pid[e["encounter_id"]],
               "patient_pid": linked(patient_pid, e["patient_id"], "patient"),
               "status": e["status"], "class_code": e["class_code"],
               "class_system": e["class_system"],
               "type_code": e["type_code"], "type_system": e["type_system"],
               "type_display": e["type_display"],
               "start_datetime": shift(e["start_datetime"], w),
               "end_datetime": shift(e["end_datetime"], w),
               "duration_minutes": duration_minutes(e["start_datetime"], e["end_datetime"]),
               "reason_code": e["reason_code"], "reason_system": e["reason_system"],
               "reason_display": e["reason_display"],
               "discharge_code": e["discharge_code"], "discharge_system": e["discharge_system"],
               "discharge_display": e["discharge_display"]}
        withhold(row, "class_code", "class_system", None, rare["class"])
        withhold(row, "type_code", "type_system", "type_display", rare["type"])
        withhold(row, "reason_code", "reason_system", "reason_display", rare["reason"])
        withhold(row, "discharge_code", "discharge_system", "discharge_display",
                 rare["discharge"])
        research_encounter.append(row)

    research_observation = []
    for o in obs:
        w = weeks[o["patient_id"]]
        row = {"observation_pid": observation_pid[o["observation_id"]],
               "patient_pid": linked(patient_pid, o["patient_id"], "patient"),
               "encounter_pid": linked(encounter_pid, o["encounter_id"], "encounter"),
               "status": o["status"], "category_code": o["category_code"],
               "category_system": o["category_system"],
               "category_display": o["category_display"],
               "code": o["code"], "code_system": o["code_system"],
               "code_display": o["code_display"],
               "effective_datetime": shift(o["effective_datetime"], w),
               "issued_datetime": shift(o["issued_datetime"], w),
               "value_type": o["value_type"], "value_numeric": round_value(o["value_numeric"]),
               "value_unit": o["value_unit"], "value_unit_code": o["value_unit_code"],
               "value_unit_system": o["value_unit_system"],
               "value_code": o["value_code"], "value_system": o["value_system"],
               "value_display": o["value_display"]}
        withhold(row, "code", "code_system", "code_display", rare["observation"])
        withhold(row, "value_code", "value_system", "value_display", rare["value"])
        research_observation.append(row)

    research_component = []
    for c in comp:
        row = {"observation_pid": linked(observation_pid, c["observation_id"], "observation"),
               "component_code": c["component_code"],
               "component_system": c["component_system"],
               "component_display": c["component_display"],
               "value_numeric": round_value(c["value_numeric"]),
               "value_unit": c["value_unit"], "value_unit_code": c["value_unit_code"],
               "value_unit_system": c["value_unit_system"]}
        withhold(row, "component_code", "component_system", "component_display",
                 rare["component"])
        research_component.append(row)

    research_condition = []
    codes_by_patient = defaultdict(set)
    for c in cond:
        w = weeks[c["patient_id"]]
        row = {"condition_pid": condition_pid[c["condition_id"]],
               "patient_pid": linked(patient_pid, c["patient_id"], "patient"),
               "encounter_pid": linked(encounter_pid, c["encounter_id"], "encounter"),
               "code": c["code"], "code_system": c["code_system"],
               "code_display": c["code_display"],
               "clinical_status": c["clinical_status"],
               "verification_status": c["verification_status"],
               "onset_datetime": shift(c["onset_datetime"], w),
               "abatement_datetime": shift(c["abatement_datetime"], w),
               "recorded_datetime": shift(c["recorded_datetime"], w),
               "duration_days": duration_days(c["onset_datetime"], c["abatement_datetime"])}
        withhold(row, "code", "code_system", "code_display", rare["condition"])
        codes_by_patient[c["patient_id"]].add((row["code_system"], row["code"]))
        research_condition.append(row)

    counts_month = count_encounters_by_month(enc, rare["class"])
    counts_year = count_diagnoses_by_year(cond, rare["condition"])

    # Measures
    qi = {p["patient_id"]: (bands[p["patient_id"]], p["gender"],
                            p["deceased_datetime"] is not None) for p in patients}
    k = k_anonymity(qi)
    if k < K_TARGET:
        small = sorted((band, gender, dead, n) for (band, gender, dead), n
                       in class_sizes(qi).items() if n < K_TARGET)
        raise PrivacyCheckFailed("Classes below k = 5: " + "; ".join(
            f"age band {b}, gender {g}, deceased {'yes' if d else 'no'}: {n} patients"
            for b, g, d, n in small))
    conditions_measured = condition_measures(qi, codes_by_patient)
    cells = counts_month + counts_year

    tables = {
        "research_patient": research_patient,
        "research_encounter": research_encounter,
        "research_observation": research_observation,
        "research_observation_component": research_component,
        "research_condition": research_condition,
        "count_encounters_by_month": counts_month,
        "count_diagnoses_by_year": counts_year,
    }
    measures = {
        "k_anonymity": k,
        "l_diversity": conditions_measured["l_diversity"],
        "l_entropy": round(conditions_measured["l_entropy"], 4),
        "alpha_max": round(conditions_measured["alpha_patients"], 4),
        "alpha_records": round(conditions_measured["alpha_records"], 4),
        "t_closeness": round(conditions_measured["t_closeness"], 4),
        "suppressed_cell_share": (round(sum(c["suppressed"] for c in cells) / len(cells), 4)
                                  if cells else None),
        "withheld_codes": sum(len(codes) for codes in rare.values()),
    }
    return {"tables": tables, "measures": measures}
