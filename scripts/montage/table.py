"""Per-scene table (markdown) from a takes report and an optional visual-check file.

Usage: python3 table.py <takes_dir> <scenes.json> [visual.json] > SCENES.md

visual.json (written by whoever ran the visual check): {"<scene>/<skin>": {"verdict": "PASS"|"FAIL", "why": "..."}}
A take counts as done only when the rig check AND the visual check both say PASS.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path


def cell(rig: dict | None, vis: dict | None) -> str:
    if rig is None:
        return "not recorded"
    if rig["status"] == "BLOCKED":
        return "blocked"
    if rig["status"] != "PASS":
        return "rig FAIL: " + "; ".join(rig.get("fails") or [])[:90]
    if vis is None or vis.get("checked_at", "") < rig.get("at", "")[:19]:
        return "rig PASS, visual pending"
    if vis["verdict"] != "PASS":
        return "visual FAIL: " + vis.get("why", "")[:90]
    return "DONE"


def main() -> None:
    takes = Path(sys.argv[1])
    scenes = json.loads(Path(sys.argv[2]).read_text())["scenes"]
    report_path = takes / "report.json"
    report = json.loads(report_path.read_text()) if report_path.exists() else {}
    visual = json.loads(Path(sys.argv[3]).read_text()) if len(sys.argv) > 3 and Path(sys.argv[3]).exists() else {}
    print("| Scene | Title | Gothic | Main | Blocker or note |")
    print("|---|---|---|---|---|")
    for s in scenes:
        g = cell(report.get(f"{s['id']}/gothic"), visual.get(f"{s['id']}/gothic"))
        m = cell(report.get(f"{s['id']}/main"), visual.get(f"{s['id']}/main"))
        blocked = (report.get(f"{s['id']}/gothic") or {}).get("reason") or s.get("blocked") or ""
        print(f"| {s['id']} | {s['title']} | {g} | {m} | {blocked[:120]} |")


if __name__ == "__main__":
    main()
