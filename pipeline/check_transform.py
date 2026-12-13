"""Check the transformations on every file, without the database.

Compares the results with the known facts from the data exploration.
"""
import json
from collections import Counter, defaultdict
from pathlib import Path

from transform import (transform_components, transform_condition, transform_encounter,
                       transform_observation, transform_patient)

DATA_DIR = Path(__file__).resolve().parent.parent / "data" / "fhir"

TRANSFORMS = {
    "Patient": transform_patient,
    "Encounter": transform_encounter,
    "Observation": transform_observation,
    "Condition": transform_condition,
}

transformed = Counter()
rejected = Counter()
issue_types = defaultdict(Counter)
issue_examples = defaultdict(list)
empty_values = defaultdict(Counter)  # per type: empty values per column
value_types = Counter()              # observations per value shape4
max_lengths = defaultdict(dict)      # per type: longest text value per column


def record(rtype, file_name, row, issues):
    for issue_type, details in issues:
        issue_types[rtype][issue_type] += 1
        if len(issue_examples[rtype]) < 5:
            issue_examples[rtype].append((file_name, issue_type, details))
    if row is None:
        rejected[rtype] += 1
        return
    transformed[rtype] += 1
    for column, value in row.items():
        if value is None:
            empty_values[rtype][column] += 1
        elif isinstance(value, str):
            max_lengths[rtype][column] = max(max_lengths[rtype].get(column, 0), len(value))


for f in sorted(DATA_DIR.glob("*.json")):
    bundle = json.loads(f.read_text(encoding="utf-8"))
    for entry in bundle["entry"]:
        resource = entry["resource"]
        rtype = resource["resourceType"]
        if rtype not in TRANSFORMS:
            continue

        row, issues = TRANSFORMS[rtype](resource)
        record(rtype, f.name, row, issues)

        if rtype == "Observation" and row is not None:
            value_types[row["value_type"]] += 1
            component_rows, component_issues = transform_components(resource, row["observation_id"])
            for issue in component_issues:
                record("Component", f.name, None, [issue])
            for component_row in component_rows:
                record("Component", f.name, component_row, [])

for rtype in [*TRANSFORMS, "Component"]:
    print(f"\n===== {rtype} =====")
    print(f"Transformed: {transformed[rtype]}")
    print(f"Rejected: {rejected[rtype]}")
    print("Issues:", dict(issue_types[rtype]) if issue_types[rtype] else "none")
    for example in issue_examples[rtype]:
        print(f"  {example}")
    print("Empty values per column:")
    for column, n in empty_values[rtype].most_common():
        print(f"  {column}: {n}")
    if rtype == "Observation":
        print("Value types:", dict(value_types))
    print("Longest text value per column:")
    for column, length in sorted(max_lengths[rtype].items()):
        print(f"  {column}: {length}")