"""Gather a publish bundle for the sitrep's Montage scenes tab (for whoever holds the Artifact tool).

Usage: python3 publish_bundle.py <takes_dir> <scenes.json> <visual.json> <out_dir>

Writes <out_dir>/cards.json (one card per scene: id, title, view, sees, feature, status per skin,
clip file per skin, blocker) and copies each DONE take's preview.mp4 as <scene>--<skin>.mp4.
A card's skin toggle shows only skins whose take is DONE (rig and visual both PASS).

Requirements:
    [if] a take is not DONE [then] its clip is not copied and the card says why
    [if] a reason quotes on-screen text [then] it is dropped (no track, artist or lyric text)
"""

from __future__ import annotations

import json
import shutil
import sys
from pathlib import Path

SKINS = ("gothic", "main")


def status(rig: dict | None, vis: dict | None) -> tuple[str, str]:
    if rig is None:
        return "not recorded", ""
    if rig["status"] == "BLOCKED":
        return "blocked", rig.get("reason", "")
    if rig["status"] != "PASS":
        return "rig check failed", "; ".join(f.split("(")[0].strip() for f in rig.get("fails") or [])
    if vis is None or vis.get("checked_at", "") < rig.get("at", "")[:19]:
        return "visual check pending", ""
    if vis["verdict"] != "PASS":
        return "visual check failed", vis.get("why", "").split('"')[0]
    return "done", ""


def main() -> None:
    takes, scenes_path, visual_path, out = (Path(a) for a in sys.argv[1:5])
    scenes = json.loads(scenes_path.read_text())["scenes"]
    report = json.loads((takes / "report.json").read_text())
    visual = json.loads(visual_path.read_text()) if visual_path.exists() else {}
    out.mkdir(parents=True, exist_ok=True)
    cards = []
    for s in scenes:
        card = {k: s.get(k, "") for k in ("id", "title", "view", "sees", "feature")}
        card["new"] = s["id"].startswith("new-")
        card["skins"] = {}
        for skin in SKINS:
            key = f"{s['id']}/{skin}"
            st, why = status(report.get(key), visual.get(key))
            entry: dict[str, str] = {"status": st, "why": why}
            preview = takes / s["id"] / skin / "preview.mp4"
            if st == "done" and preview.exists():
                name = f"{s['id']}--{skin}.mp4"
                shutil.copy2(preview, out / name)
                entry["clip"] = name
            card["skins"][skin] = entry
        if s.get("blocked"):
            card["blocked"] = s["blocked"]
        cards.append(card)
    (out / "cards.json").write_text(json.dumps(cards, indent=1))
    done = sum(1 for c in cards for e in c["skins"].values() if e["status"] == "done")
    print(f"[OK] {len(cards)} cards, {done} done takes, bundle in {out}")


if __name__ == "__main__":
    main()
