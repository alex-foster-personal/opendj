"""Mutation verdicts for :mod:`scripts.suite_census_mutation`, split out of it.

:mod:`scripts.suite_census_mutation` stays the entry point (``python -m scripts.suite_census_mutation``)
and re-exports every name here, so callers and tests import from it unchanged.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass

K = 2
SCHEMA = 1
CRASH = "<no result: pytest did not finish>"


# ----- verdicts


def keep_cover(tests: list[str], kills: list[set[str]], seconds: dict[str, float]) -> set[str]:
    """Cheapest-first greedy choice keeping each caught mutant caught by min(K, killers)."""
    need = [min(K, len(k)) for k in kills]
    chosen: set[str] = set()
    while any(need):
        best, best_gain = None, 0.0
        for t in sorted(tests):
            if t in chosen:
                continue
            hits = sum(1 for i, k in enumerate(kills) if need[i] and t in k)
            if hits:
                gain = hits / (seconds.get(t, 0.0) + 0.01)
                if gain > best_gain:
                    best, best_gain = t, gain
        if best is None:
            break
        chosen.add(best)
        for i, k in enumerate(kills):
            if need[i] and best in k:
                need[i] -= 1
    return chosen


@dataclass
class _MutationFacts:
    kills_by: dict[str, int]
    sole_by: dict[str, int]
    needed_in: dict[str, list[str]]
    module_stats: dict[str, dict]


def _mutation_facts(scores: dict[str, dict], seconds: dict[str, float]) -> _MutationFacts:
    """Per-test kills, sole kills and the modules whose K-cover needs it; per-module stats."""
    kills_by: dict[str, int] = defaultdict(int)
    sole_by: dict[str, int] = defaultdict(int)
    needed_in: dict[str, list[str]] = defaultdict(list)
    module_stats: dict[str, dict] = {}
    for module, s in sorted(scores.items()):
        caught = [k for k in (set(m["killed_by"]) - {CRASH} for m in s["mutants"]) if k]
        for k in caught:
            for t in k:
                kills_by[t] += 1
            if len(k) == 1:
                sole_by[next(iter(k))] += 1
        for t in keep_cover(s["tests"], caught, seconds):
            needed_in[t].append(module)
        module_stats[module] = {
            "mutants": len(s["mutants"]),
            "caught": len(caught),
            "crashed": sum(1 for m in s["mutants"] if CRASH in m["killed_by"]),
            "tests": len(s["tests"]),
            "scored_at": s["scored_at"],
            "source_sha256": s["source_sha256"],
            "stopped_early": s.get("stopped_early"),
        }
    return _MutationFacts(kills_by, sole_by, needed_in, module_stats)


def _reasons_to_keep(row: dict, outcome: str, needed: list[str]) -> list[str]:
    reasons = []
    if outcome != "passed":
        reasons.append(f"outcome {outcome}")
    if row["bucket"] == "KEEP_COVER":
        reasons.append(f"in the minimal arc cover ({row['unique_arcs']} unique arcs)")
    if needed:
        reasons.append("needed to keep mutants caught in " + ", ".join(sorted(needed)))
    return reasons


def build_verdicts(
    rows: list[dict],
    outcomes: dict[str, str],
    reach: dict[str, set[str]],
    scores: dict[str, dict],
) -> dict:
    """One verdict per census row; ``reach`` is ``load_module_reach`` restricted to scored scope."""
    seconds = {r["test"]: float(r["dur_s"]) for r in rows}
    facts = _mutation_facts(scores, seconds)
    kills_by, sole_by, needed_in, module_stats = facts.kills_by, facts.sole_by, facts.needed_in, facts.module_stats
    reached: dict[str, list[str]] = defaultdict(list)
    for module, tests in reach.items():
        for t in tests:
            reached[t].append(module)

    verdicts: dict[str, dict] = {}
    for r in sorted(rows, key=lambda r: r["test"]):
        t, bucket = r["test"], r["bucket"]
        outcome = outcomes.get(t, "absent")
        reasons = _reasons_to_keep(r, outcome, needed_in[t])
        unscored = sorted(
            m for m in reached[t] if m not in scores or scores[m].get("stopped_early") or t not in scores[m]["tests"]
        )
        if reasons:
            verdict = "keep"
        elif bucket != "REDUNDANT_IN_SET" or unscored:
            verdict = "unscored"
        else:
            verdict = "candidate"
        verdicts[t] = {
            "verdict": verdict,
            "reasons": reasons,
            "bucket": bucket,
            "outcome": outcome,
            "dur_s": seconds[t],
            "kills": kills_by[t],
            "sole_kills": sole_by[t],
            "modules_reached": len(reached[t]),
            "modules_unscored": len(unscored),
        }
    counts = {v: {"cases": 0, "serial_s": 0.0} for v in ("keep", "candidate", "unscored")}
    for row in verdicts.values():
        counts[row["verdict"]]["cases"] += 1
        counts[row["verdict"]]["serial_s"] = round(counts[row["verdict"]]["serial_s"] + row["dur_s"], 3)
    return {
        "schema": SCHEMA,
        "verdicts": counts,
        "modules_scored": len(module_stats),
        "mutants": sum(m["mutants"] for m in module_stats.values()),
        "mutants_caught": sum(m["caught"] for m in module_stats.values()),
        "modules": module_stats,
        "tests": verdicts,
    }
