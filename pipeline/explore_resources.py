import json
from pathlib import Path
from collections import Counter
import os

os.chdir(os.path.dirname(os.path.abspath(__file__)))

DATA_DIR = Path("./synthea_sample_data_fhir_r4_sep2019/fhir")  # change to your unzipped folder path

coverage = Counter()     # patients with at least one of each type
obs_shapes = Counter()   # how observation values are stored
pract_ids = set()

for f in DATA_DIR.glob("*.json"):
    bundle = json.loads(f.read_text(encoding="utf-8"))
    types_in_file = set()
    for entry in bundle["entry"]:
        r = entry["resource"]
        rt = r["resourceType"]
        types_in_file.add(rt)
        if rt == "Practitioner":
            pract_ids.add(r["id"])
        if rt == "Observation":
            if "valueQuantity" in r:
                obs_shapes["valueQuantity"] += 1
            elif "component" in r:
                obs_shapes["component"] += 1
            elif "valueCodeableConcept" in r:
                obs_shapes["valueCodeableConcept"] += 1
            else:
                obs_shapes["other: " + ",".join(k for k in r if k.startswith("value")) or "no value"] += 1
    for t in ("Condition", "Procedure", "MedicationRequest", "Observation", "Encounter"):
        if t in types_in_file:
            coverage[t] += 1

print("Patients with at least one:")
for t, n in coverage.most_common():
    print(f"  {t}: {n} / 1180")
print("\nObservation value shapes:")
for s, n in obs_shapes.most_common():
    print(f"  {s}: {n}")
print("\nDistinct practitioners:", len(pract_ids), "(vs 2980 total)")