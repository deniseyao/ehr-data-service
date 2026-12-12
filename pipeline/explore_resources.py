import json
from pathlib import Path
from collections import Counter, defaultdict

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = PROJECT_ROOT / "data" / "fhir"
INVENTORY_FILE = PROJECT_ROOT / "docs" / "field_inventory.txt"

files = list(DATA_DIR.glob("*.json"))

resource_counts = Counter()  # total number of each resourceType
coverage = Counter()         # number of patients with at least one of each type
obs_shapes = Counter()       # how observation values are stored
pract_ids = set()            # distinct practitioner ids
pract_total = 0              # practitioner entries, including duplicates
errors = []

COVERAGE_TYPES = ("Condition", "Procedure", "MedicationRequest", "Observation", "Encounter")

# Field inventory: only the resource types we plan to turn into tables
INVENTORY_TYPES = {"Patient", "Encounter", "Observation", "Condition"}
path_counts = defaultdict(Counter)  # for each type: how many resources contain each field path


def collect_paths(obj, prefix, found):
    """Record every field path in a resource, e.g. 'name[].family'.
    '[]' means the field is inside a list."""
    if isinstance(obj, dict):
        for key, value in obj.items():
            path = f"{prefix}.{key}" if prefix else key
            found.add(path)
            collect_paths(value, path, found)
    elif isinstance(obj, list):
        for item in obj:
            collect_paths(item, prefix + "[]", found)


for f in files:
    try:
        bundle = json.loads(f.read_text(encoding="utf-8"))
    except Exception as e:
        errors.append((f.name, str(e)))
        continue

    types_in_file = set()
    for entry in bundle["entry"]:
        r = entry["resource"]
        rt = r["resourceType"]
        resource_counts[rt] += 1
        types_in_file.add(rt)

        if rt == "Practitioner":
            pract_ids.add(r["id"])
            pract_total += 1

        if rt == "Observation":
            if "valueQuantity" in r:
                obs_shapes["valueQuantity"] += 1
            elif "component" in r:
                obs_shapes["component"] += 1
            elif "valueCodeableConcept" in r:
                obs_shapes["valueCodeableConcept"] += 1
            else:
                value_keys = [k for k in r if k.startswith("value")]
                label = "other: " + ",".join(value_keys) if value_keys else "no value"
                obs_shapes[label] += 1

        if rt in INVENTORY_TYPES:
            found = set()
            collect_paths(r, "", found)
            for path in found:
                path_counts[rt][path] += 1

    for t in COVERAGE_TYPES:
        if t in types_in_file:
            coverage[t] += 1

# 1. Resource counts
print(len(files), "files")
for rtype, n in resource_counts.most_common():
    print(f"  {rtype}: {n}")

# 2. Coverage per patient
print(f"\nPatients with at least one (out of {len(files)}):")
for t, n in coverage.most_common():
    print(f"  {t}: {n}")

# 3. Observation value shapes
print("\nObservation value shapes:")
for shape, n in obs_shapes.most_common():
    print(f"  {shape}: {n}")

# 4. Practitioner duplication
print(f"\nDistinct practitioners: {len(pract_ids)} (out of {pract_total} entries)")

# 5. Parsing errors
print("\nErrors:", len(errors))
for name, err in errors[:10]:
    print(f"  {name} -> {err}")

# 6. Field inventory (written to a file because it is long)
lines = []
for rtype in sorted(INVENTORY_TYPES):
    total = resource_counts[rtype]
    lines.append(f"\n===== {rtype} ({total} resources) =====")
    for path, n in sorted(path_counts[rtype].items()):
        pct = 100 * n / total
        lines.append(f"{pct:6.1f}%  {n:>7}  {path}")

INVENTORY_FILE.write_text("\n".join(lines), encoding="utf-8")
print("\nField inventory written to", INVENTORY_FILE)
for rtype in sorted(INVENTORY_TYPES):
    print(f"  {rtype}: {len(path_counts[rtype])} distinct field paths")