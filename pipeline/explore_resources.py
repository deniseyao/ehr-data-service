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


# 7. Patient details: what is inside the lists
name_count = Counter()   # how many name entries per patient
name_use = Counter()     # official, maiden...
given_len = Counter()    # how many given names per name entry
prefixes = Counter()
suffixes = Counter()
languages = Counter()
marital = Counter()
id_checks = Counter()

for f in files:
    bundle = json.loads(f.read_text(encoding="utf-8"))
    for entry in bundle["entry"]:
        r = entry["resource"]
        if r["resourceType"] != "Patient":
            continue

        names = r.get("name", [])
        name_count[len(names)] += 1
        for n in names:
            name_use[n.get("use")] += 1
            given_len[len(n.get("given", []))] += 1
            for p in n.get("prefix", []):
                prefixes[p] += 1
            for s in n.get("suffix", []):
                suffixes[s] += 1

        for c in r.get("communication", []):
            languages[c["language"].get("text")] += 1

        marital[r.get("maritalStatus", {}).get("text")] += 1

        # Compare the identifiers with the FHIR id
        ident = {}
        for i in r.get("identifier", []):
            label = i.get("type", {}).get("text", "Synthea id")
            ident[label] = i.get("value")
        mrn = ident.get("Medical Record Number")
        id_checks["MRN == Synthea id" if mrn == ident.get("Synthea id") else "MRN != Synthea id"] += 1
        id_checks["MRN == FHIR id" if mrn == r["id"] else "MRN != FHIR id"] += 1

print("\n===== Patient details =====")
for title, counter in [
    ("Name entries per patient", name_count),
    ("Name use values", name_use),
    ("Given names per name entry", given_len),
    ("Prefixes", prefixes),
    ("Suffixes", suffixes),
    ("Languages", languages),
    ("Marital status", marital),
    ("Identifier checks", id_checks),
]:
    print(f"\n{title}:")
    for value, n in counter.most_common():
        print(f"  {value}: {n}")


# 8. Encounter details: what is inside the fields
from datetime import datetime

enc_status = Counter()
enc_class = Counter()
type_len = Counter()       # how many type entries per encounter
type_systems = Counter()   # which code systems the types use
reason_len = Counter()     # how many reasons per encounter
part_len = Counter()       # how many participants per encounter
providers = set()          # distinct service provider names
discharge = Counter()
period_checks = Counter()

for f in files:
    bundle = json.loads(f.read_text(encoding="utf-8"))
    for entry in bundle["entry"]:
        r = entry["resource"]
        if r["resourceType"] != "Encounter":
            continue

        enc_status[r.get("status")] += 1
        enc_class[r.get("class", {}).get("code")] += 1

        types = r.get("type", [])
        type_len[len(types)] += 1
        for t in types:
            for c in t.get("coding", []):
                type_systems[c.get("system")] += 1

        reason_len[len(r.get("reasonCode", []))] += 1
        part_len[len(r.get("participant", []))] += 1
        providers.add(r.get("serviceProvider", {}).get("display"))

        if "hospitalization" in r:
            disp = r["hospitalization"].get("dischargeDisposition", {})
            discharge[disp.get("text")] += 1

        # Data quality: does every encounter end after it starts?
        start = datetime.fromisoformat(r["period"]["start"])
        end = datetime.fromisoformat(r["period"]["end"])
        period_checks["end before start" if end < start else "end after or equal to start"] += 1

print("\n===== Encounter details =====")
for title, counter in [
    ("Status", enc_status),
    ("Class codes", enc_class),
    ("Type entries per encounter", type_len),
    ("Type code systems", type_systems),
    ("Reasons per encounter", reason_len),
    ("Participants per encounter", part_len),
    ("Discharge dispositions", discharge),
    ("Period checks", period_checks),
]:
    print(f"\n{title}:")
    for value, n in counter.most_common():
        print(f"  {value}: {n}")
print(f"\nDistinct service providers: {len(providers)}")


# 9. Observation details: what is inside the fields
obs_status = Counter()
obs_categories = Counter()
category_len = Counter()      # how many categories per observation
code_coding_len = Counter()   # how many codings per observation code
code_systems = Counter()
component_len = Counter()     # how many components per component observation
component_parents = Counter() # which observations use components
component_codes = Counter()
unit_checks = Counter()       # is unit always equal to the UCUM code?
value_strings = Counter()
time_checks = Counter()       # issued compared with effectiveDateTime

for f in files:
    bundle = json.loads(f.read_text(encoding="utf-8"))
    for entry in bundle["entry"]:
        r = entry["resource"]
        if r["resourceType"] != "Observation":
            continue

        obs_status[r.get("status")] += 1

        cats = r.get("category", [])
        category_len[len(cats)] += 1
        for c in cats:
            for coding in c.get("coding", []):
                obs_categories[coding.get("code")] += 1

        codings = r.get("code", {}).get("coding", [])
        code_coding_len[len(codings)] += 1
        for coding in codings:
            code_systems[coding.get("system")] += 1

        if "component" in r:
            comps = r["component"]
            component_len[len(comps)] += 1
            component_parents[codings[0].get("display") if codings else None] += 1
            for comp in comps:
                for coding in comp.get("code", {}).get("coding", []):
                    component_codes[f"{coding.get('code')} {coding.get('display')}"] += 1

        if "valueQuantity" in r:
            vq = r["valueQuantity"]
            unit_checks["unit == code" if vq.get("unit") == vq.get("code") else "unit != code"] += 1

        if "valueString" in r:
            value_strings[r["valueString"][:60]] += 1

        effective = datetime.fromisoformat(r["effectiveDateTime"])
        issued = datetime.fromisoformat(r["issued"])
        diff = (issued - effective).total_seconds()
        if diff < 0:
            time_checks["issued before effective"] += 1
        elif diff < 60:
            time_checks["issued within 1 minute"] += 1
        else:
            time_checks["issued more than 1 minute later"] += 1

print("\n===== Observation details =====")
for title, counter in [
    ("Status", obs_status),
    ("Category codes", obs_categories),
    ("Categories per observation", category_len),
    ("Codings per observation code", code_coding_len),
    ("Code systems", code_systems),
    ("Components per component observation", component_len),
    ("Observations that use components", component_parents),
    ("Component codes", component_codes),
    ("Unit vs UCUM code", unit_checks),
    ("valueString examples (first 60 characters)", value_strings),
    ("issued vs effectiveDateTime", time_checks),
]:
    print(f"\n{title}:")
    for value, n in counter.most_common(15):
        print(f"  {value}: {n}")


# 10. Condition details: what is inside the fields
cond_clinical = Counter()
cond_verification = Counter()
cond_coding_len = Counter()
cond_systems = Counter()
abatement_vs_status = Counter()  # does an end date match a resolved status?
cond_time_checks = Counter()

for f in files:
    bundle = json.loads(f.read_text(encoding="utf-8"))
    for entry in bundle["entry"]:
        r = entry["resource"]
        if r["resourceType"] != "Condition":
            continue

        clinical = r.get("clinicalStatus", {}).get("coding", [{}])[0].get("code")
        verification = r.get("verificationStatus", {}).get("coding", [{}])[0].get("code")
        cond_clinical[clinical] += 1
        cond_verification[verification] += 1

        codings = r.get("code", {}).get("coding", [])
        cond_coding_len[len(codings)] += 1
        for coding in codings:
            cond_systems[coding.get("system")] += 1

        has_end = "abatementDateTime" in r
        abatement_vs_status[f"end date: {'yes' if has_end else 'no'}, clinical status: {clinical}"] += 1

        onset = datetime.fromisoformat(r["onsetDateTime"])
        recorded = datetime.fromisoformat(r["recordedDate"])
        if recorded < onset:
            cond_time_checks["recorded before onset"] += 1
        elif recorded == onset:
            cond_time_checks["recorded at onset"] += 1
        else:
            cond_time_checks["recorded after onset"] += 1
        if has_end:
            end = datetime.fromisoformat(r["abatementDateTime"])
            cond_time_checks["end before onset" if end < onset else "end after or at onset"] += 1

print("\n===== Condition details =====")
for title, counter in [
    ("Clinical status", cond_clinical),
    ("Verification status", cond_verification),
    ("Codings per condition code", cond_coding_len),
    ("Code systems", cond_systems),
    ("End date vs clinical status", abatement_vs_status),
    ("Date checks", cond_time_checks),
]:
    print(f"\n{title}:")
    for value, n in counter.most_common(15):
        print(f"  {value}: {n}")