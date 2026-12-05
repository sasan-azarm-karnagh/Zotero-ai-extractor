"""Verify the live Studies -> Exposure_Groups catalog mapping without editing Excel."""
from __future__ import annotations

from pathlib import Path

from config import PROJECT_ROOT, WORKBOOK_PATH
from core.workbook_manager import load_workbook_snapshot


EXPECTED = {
    "S0028": ("Danio rerio", "Adult"),
    "S0029": ("Carassius carassius", "Larvae"),
    "S0030": ("Danio rerio", "Larvae"),
    "S0031": ("Danio rerio", "Embryo"),
    "S0032": ("Danio rerio", "Adult"),
}


def main() -> int:
    path = Path(WORKBOOK_PATH)
    if not path.is_absolute():
        path = PROJECT_ROOT / path
    snapshot = load_workbook_snapshot(path)
    records = {row["study_id"]: row for row in snapshot["catalog"]}
    print(f"Workbook: {path}")
    failed = False
    for study_id, expected in EXPECTED.items():
        row = records.get(study_id)
        if row is None:
            print(f"{study_id}: MISSING FROM STUDIES")
            failed = True
            continue
        actual = (row.get("species", ""), row.get("life_stage", ""))
        status = "PASS" if actual == expected else "FAIL"
        print(
            f"{study_id}: Species={actual[0]!r}; Life_Stage={actual[1]!r} "
            f"| expected={expected!r} | {status}"
        )
        if status != "PASS":
            failed = True
    print("Catalog metadata verification:", "FAILED" if failed else "PASSED")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
