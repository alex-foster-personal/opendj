"""Seed a RECORDING engine for the montage and write the picks file the scenes refer to.

Usage: python3 seed.py <base_url> <picks_out.json> [--decks id1,id2,id3,id4] [--extra id]

Never point this at the app you use: it creates playlists. Run it against a sandboxed clone or a
made-up library. The picks file holds track ids and playlist names, so keep it out of git.

Requirements:
    [if] fewer than 60 tracks have stems, artwork and a file [then] stop with the count
    [if] the three montage playlists already exist [then] they are reused, not duplicated
    [if] --decks is given [then] those ids are decks 1 to 4, [else] the four best-matched tracks by BPM
"""

from __future__ import annotations

import argparse
import json
import random
import urllib.error
import urllib.parse
import urllib.request

PLAYLISTS = {"peak": "Friday Peak Time", "warm": "Saturday Warm-up", "late": "Late Night Heaters"}
SIZES = {"peak": 32, "warm": 24, "late": 24}


def call(base: str, method: str, path: str, body: object | None = None) -> dict | list:
    data = None if body is None else json.dumps(body).encode()
    req = urllib.request.Request(
        f"{base}/api/v1{path}",
        data=data,
        method=method,
        headers={"Content-Type": "application/json", "X-Undo-Session": "montage-seed"},
    )
    try:
        with urllib.request.urlopen(req, timeout=180) as resp:
            raw = resp.read()
            return json.loads(raw) if raw else {}
    except urllib.error.HTTPError as err:
        raise SystemExit(f"[ERROR] {method} {path} -> {err.code} {err.read()[:400]!r}") from err


def all_tracks(base: str) -> list[dict]:
    out: list[dict] = []
    cursor = ""
    while True:
        page = call(base, "GET", "/tracks?limit=500" + (f"&cursor={urllib.parse.quote(cursor)}" if cursor else ""))
        out += page["items"]
        cursor = page.get("next_cursor") or ""
        if not cursor:
            return out


def good(row: dict) -> bool:
    return bool(
        row.get("stems_available") and row.get("artwork_available") and row.get("bpm") and row.get("duration_ms", 1)
    )


def ensure_playlists(base: str, pool: list[dict]) -> dict[str, dict]:
    existing = {p["name"]: p for p in call(base, "GET", "/playlists?limit=2000")}
    rng = random.Random(17)
    out = {}
    for key, name in PLAYLISTS.items():
        if name in existing:
            out[key] = {"id": existing[name]["playlist_id"], "name": name}
            continue
        made = call(base, "POST", "/playlists", {"name": name, "kind": "playlist"})
        pid = made.get("playlist_id") or made.get("id")
        members = [r["stable_id"] for r in rng.sample(pool, SIZES[key])]
        call(base, "POST", f"/playlists/{pid}/items:add", {"stable_ids": members})
        out[key] = {"id": pid, "name": name}
        print(f"[OK] playlist {key}: {len(members)} tracks")
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("base")
    ap.add_argument("out")
    ap.add_argument("--decks")
    ap.add_argument("--extra")
    a = ap.parse_args()
    base = a.base.rstrip("/")
    rows = all_tracks(base)
    pool = [r for r in rows if good(r)]
    if len(pool) < 60:
        raise SystemExit(f"[ERROR] only {len(pool)} of {len(rows)} tracks have stems, artwork and BPM")
    print(f"[OK] pool {len(pool)} of {len(rows)} tracks")
    by_id = {r["stable_id"]: r for r in rows}
    if a.decks:
        decks = a.decks.split(",")
    else:
        lyr = sorted((r for r in pool if r.get("lyrics_available")), key=lambda r: abs(float(r["bpm"]) - 127))
        decks = [r["stable_id"] for r in lyr[:4]]
    ids = {f"deck{i + 1}": sid for i, sid in enumerate(decks)}
    if a.extra:
        ids["extra"] = a.extra
    picks = {
        "ids": ids,
        "duration_ms": {sid: int(by_id[sid].get("duration_ms") or 240000) for sid in ids.values()},
        "playlists": ensure_playlists(base, pool),
    }
    with open(a.out, "w") as f:
        json.dump(picks, f, indent=1)
    print(f"[OK] picks written to {a.out}")


if __name__ == "__main__":
    main()
