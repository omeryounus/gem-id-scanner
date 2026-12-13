#!/usr/bin/env python3
"""Check that the three mineral catalogs have not drifted apart.

The web app and the backend must hold the same catalog:
  gem-id-scanner-web/frontend/src/data/minerals.json
  gem-id-scanner-backend/minerals_data.py (MINERALS)

The iOS catalog (MineralDatabase.swift) still names a different set of species.
ios_differences.json records today's differences. This check fails if they grow,
and also if one disappears, so the file is updated as the catalogs converge.

Standard library only. Run from anywhere: python3 catalog/check_catalog.py
Pass --write-ios-differences to rewrite ios_differences.json from the current files.
"""
import importlib.util
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
WEB = ROOT / "gem-id-scanner-web/frontend/src/data/minerals.json"
BACKEND = ROOT / "gem-id-scanner-backend/minerals_data.py"
IOS = ROOT / "gem-id-scanner-ios/GemIDScanner/Sources/Database/MineralDatabase.swift"
IOS_DIFF = Path(__file__).resolve().parent / "ios_differences.json"


def load_backend():
    spec = importlib.util.spec_from_file_location("minerals_data", BACKEND)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod.MINERALS


def ios_names():
    src = IOS.read_text(encoding="utf-8")
    blocks = src.split("catalog.append(Mineral(")[1:]
    names = []
    for b in blocks:
        m = re.search(r'name:\s*"([^"]+)"', b)
        if m:
            names.append(m.group(1))
    return names


def norm(name):
    return re.sub(r"\s+", " ", name.strip().lower())


def main():
    errors = []
    web = json.loads(WEB.read_text(encoding="utf-8"))
    backend = load_backend()

    web_by_id = {m["id"]: m for m in web}
    be_by_id = {m["id"]: m for m in backend}
    if len(web_by_id) != len(web):
        errors.append("minerals.json has duplicate ids")
    if len(be_by_id) != len(backend):
        errors.append("minerals_data.py has duplicate ids")
    for mid in sorted(set(web_by_id) - set(be_by_id)):
        errors.append(f"{mid}: in minerals.json but not in minerals_data.py")
    for mid in sorted(set(be_by_id) - set(web_by_id)):
        errors.append(f"{mid}: in minerals_data.py but not in minerals.json")
    for mid in sorted(set(web_by_id) & set(be_by_id)):
        a, b = web_by_id[mid], be_by_id[mid]
        for key in sorted(set(a) | set(b)):
            if a.get(key) != b.get(key):
                errors.append(f"{mid}.{key}: minerals.json and minerals_data.py differ")

    # Lookalikes must point at species in the catalog.
    for m in web:
        for look in m.get("lookalikes", []):
            look_id = look.get("id") if isinstance(look, dict) else look
            if look_id not in web_by_id:
                errors.append(f"{m['id']}: lookalike {look_id!r} is not in the catalog")

    ios = ios_names()
    if len({norm(n) for n in ios}) != len(ios):
        errors.append("MineralDatabase.swift names a species twice")
    shared = {norm(m["name"]) for m in web}
    current = {
        "only_ios": sorted({n for n in ios if norm(n) not in shared}, key=str.lower),
        "only_web_and_backend": sorted({m["name"] for m in web if norm(m["name"]) not in {norm(n) for n in ios}}, key=str.lower),
    }

    if "--write-ios-differences" in sys.argv:
        IOS_DIFF.write_text(json.dumps(current, indent=2) + "\n", encoding="utf-8")
        print(f"Wrote {IOS_DIFF.name}")
    else:
        recorded = json.loads(IOS_DIFF.read_text(encoding="utf-8"))
        for key in ("only_ios", "only_web_and_backend"):
            new = sorted(set(current[key]) - set(recorded.get(key, [])))
            gone = sorted(set(recorded.get(key, [])) - set(current[key]))
            for n in new:
                errors.append(f"New catalog drift ({key}): {n}. Add it to every catalog instead.")
            for n in gone:
                errors.append(f"{n} is no longer different ({key}). Remove it from ios_differences.json.")

    if errors:
        print("Catalog check failed:")
        for e in errors:
            print("  -", e)
        return 1
    print(f"Catalogs agree: {len(web)} species on web and backend, {len(ios)} on iOS, "
          f"{len(current['only_ios'])}/{len(current['only_web_and_backend'])} recorded iOS differences.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
