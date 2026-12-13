"""Check the transformations on every file, without the database.

Compares the results with the known facts from the data exploration.
"""
import json
from collections import Counter
from pathlib import Path

from transform import transform_patient

DATA_DIR = Path(__file__).resolve().parent.parent / "data" / "fhir"

transformed = 0
rejected = 0
issue_types = Counter()
issue_examples = []
empty_values = Counter()  # how many rows have an empty value, per column

for f in sorted(DATA_DIR.glob("*.json")):
    bundle = json.loads(f.read_text(encoding="utf-8"))
    for entry in bundle["entry"]:
        resource = entry["resource"]
        if resource["resourceType"] != "Patient":
            continue

        row, issues = transform_patient(resource)
        for issue_type, details in issues:
            issue_types[issue_type] += 1
            if len(issue_examples) < 10:
                issue_examples.append((f.name, issue_type, details))

        if row is None:
            rejected += 1
            continue
        transformed += 1
        for column, value in row.items():
            if value is None:
                empty_values[column] += 1

print(f"Patients transformed: {transformed}")
print(f"Patients rejected: {rejected}")

print("\nIssues by type:")
for issue_type, n in issue_types.most_common():
    print(f"  {issue_type}: {n}")
if not issue_types:
    print("  none")

print("\nExamples of issues:")
for example in issue_examples:
    print(f"  {example}")
if not issue_examples:
    print("  none")

print("\nEmpty values per column:")
for column, n in empty_values.most_common():
    print(f"  {column}: {n}")