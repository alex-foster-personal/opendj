"""Markdown table builders and reproduction cross-check for the verdict report."""

from __future__ import annotations

import json

from four_stem_verdict_constants import (
    FARM_PY,
    LADDER_ARMS,
    LADDER_JSON,
    SHORT,
    STEMS,
    TIER_OF,
)


def table(headers: list[str], rows: list[list[str]], align: list[str] | None = None) -> str:
    widths = [max([len(headers[i])] + [len(r[i]) for r in rows]) for i in range(len(headers))]
    align = align or ["l"] * len(headers)

    def pad(text: str, i: int) -> str:
        return text.ljust(widths[i]) if align[i] == "l" else text.rjust(widths[i])

    head = "| " + " | ".join(pad(h, i) for i, h in enumerate(headers)) + " |"
    rule = (
        "|"
        + "|".join(
            ("-" * (widths[i] + 2)) if align[i] == "l" else ("-" * (widths[i] + 1)) + ":" for i in range(len(headers))
        )
        + "|"
    )
    body = "\n".join("| " + " | ".join(pad(c, i) for i, c in enumerate(r)) + " |" for r in rows)
    return f"{head}\n{rule}\n{body}"


def sgn(value: float) -> str:
    return f"{value:+.3f}"


def h100_usd_per_s() -> float:
    """Read the published rate out of the farm rather than restating it."""
    for line in FARM_PY.read_text().splitlines():
        if line.strip().startswith('"H100":'):
            return float(line.split(":")[1].strip().rstrip(","))
    raise RuntimeError("no H100 rate found in scripts/modal_vocal_farm.py")


def reproduction(gpu: dict) -> tuple[str, int, int]:
    ladder = json.loads(LADDER_JSON.read_text())
    track = ladder["track"].split(" (")[0]
    arms = {a["id"]: a for a in ladder["arms"]}
    rows, mismatches = [], 0
    for model, arm_id in LADDER_ARMS.items():
        for stem in STEMS:
            was = arms[arm_id]["stems"][stem]["si_sdr"]
            now = gpu["si_sdr"][track][model][stem]
            delta = now - was
            if abs(delta) > 0.05:
                mismatches += 1
            rows.append([model, stem, f"{was:.3f}", f"{now:.3f}", sgn(delta)])
    return (
        table(
            ["model", "stem", "ladder_4stem_all.json (M3 CPU)", "this run (H100)", "delta dB"],
            rows,
            ["l", "l", "r", "r", "r"],
        ),
        len(rows),
        mismatches,
    )


def scores_table(gpu: dict, stem: str) -> str:
    models = gpu["models"]
    rows = []
    for track in sorted(gpu["si_sdr"]):
        best = max(models, key=lambda m: gpu["si_sdr"][track][m][stem])
        cells = []
        for m in models:
            value = f"{gpu['si_sdr'][track][m][stem]:.3f}"
            cells.append(f"**{value}**" if m == best else value)
        rows.append(
            [SHORT.get(track, track)]
            + cells
            + [
                f"{gpu['mixture_floor_si_sdr'][track][stem]:.3f}",
                "yes" if gpu["gate"][track]["stem_passed"][stem] else "NO",
            ]
        )
    return table(
        ["track"] + [f"{m} ({TIER_OF[m]})" for m in models] + ["do-nothing floor", "stem gated"],
        rows,
        ["l"] + ["r"] * (len(models) + 1) + ["r"],
    )


def deltas_table(gpu: dict, stem: str) -> str:
    rows = []
    for row in gpu["paired_deltas_vs_default"]:
        if row["stem"] != stem:
            continue
        rows.append(
            [
                f"{row['model']} minus {row['vs']}",
                str(row["n_gated"]),
                sgn(row["mean_delta_db"]),
                sgn(row["median_delta_db"]),
                f"{row['sd']:.3f}",
                "n/a" if row["t"] is None else f"{row['t']:+.2f}",
                f"{sgn(row['min_delta_db'])} .. {sgn(row['max_delta_db'])}",
                f"{row['tracks_favouring_challenger']}/{row['n_gated']}",
                "YES" if row["beats_audibility_bar"] else "no",
            ]
        )
    return table(
        [
            "paired comparison",
            "n",
            "mean dB",
            "median dB",
            "sd",
            "t",
            "per-track range",
            "challenger wins",
            "mean >= 0.2 dB",
        ],
        rows,
        ["l", "r", "r", "r", "r", "r", "r", "r", "r"],
    )
