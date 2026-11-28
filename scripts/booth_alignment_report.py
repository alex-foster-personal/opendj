"""B2BBOOTH-65: the booth instruments' report: p50/p95/max per instrument, its bar, its verdict,
and the RTT it ran under. Docs: private-path-redacted.

    uv run --no-sync python -m scripts.booth_alignment_report score <results.json> [--bundle NAME] [--json]
        Re-score the bundles a rig run wrote (~/.cache/opendj-b2b-e2e/booth-quality/*.json).
    uv run --no-sync python -m scripts.booth_alignment_report real --audio URL --control URL [--json]
        REAL-MAC MODE, read-only: GETs only (never a POST, PUT or DELETE). The audio laptop's
        engine (silver) and the control laptop's (the Air): both Link clocks (the cross-laptop
        offset from the shared Link beat timeline), both booth states, and each page's tap drain
        from ``GET /api/v1/b2b/booth/quality``. Whatever is missing is UNKNOWN with the reason.
    uv run --no-sync python -m scripts.booth_alignment_report pilot --out pilot.wav [--seconds 600]
        Write the pilot track (1 kHz tone over a seeded noise bed) to import as a booth track:
        the instruments read level steps, pitch and heard position best on it.

Exit codes: 0 every instrument measured and none FAIL; 1 any FAIL; 3 any UNKNOWN (never a pass).

- [if] a GET answers non-2xx or not JSON, the instruments that need it report UNKNOWN naming the URL and status [then] correct
- [if] the real mode ever sends anything but GET [then] fail (``_get`` is the only network call)
- [if] the pilot WAV does not hold the exact samples booth_alignment.pilot_track makes [then] fail
"""

from __future__ import annotations

import argparse
import json
import sys
import time
import urllib.error
import urllib.request
import wave
from pathlib import Path
from typing import Any

import numpy as np

from tests.b2b_e2e import booth_alignment as ba

GET_TIMEOUT_S = 5.0
CLOCK_READS = 25


# ----------------------------------------------------------------------------- read-only engine access


def _get(url: str) -> tuple[Any | None, str | None]:
    """GET ``url`` -> (json, None) or (None, reason). The only network call this script makes."""
    request = urllib.request.Request(url, method="GET", headers={"Accept": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=GET_TIMEOUT_S) as response:
            return json.loads(response.read()), None
    except urllib.error.HTTPError as exc:
        return None, f"GET {url} answered {exc.code}"
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        return None, f"GET {url} failed: {exc}"
    except json.JSONDecodeError:
        return None, f"GET {url} did not answer JSON"


def _clock_read(base: str) -> tuple[ba.LinkBeatRead | None, str | None]:
    sent = time.monotonic()
    body, reason = _get(f"{base}/api/v1/link/clock")
    recv = time.monotonic()
    if body is None:
        return None, reason
    if not body.get("enabled") or body.get("beat") is None or body.get("bpm") is None:
        return None, f"{base}: Link not joined or no beat (enabled={body.get('enabled')}, error={body.get('error')})"
    return ba.LinkBeatRead(sent, recv, float(body["link_now_us"]), float(body["beat"]), float(body["bpm"])), None


def _interleaved_clock_reads(
    audio: str, control: str
) -> tuple[list[ba.LinkBeatRead], list[ba.LinkBeatRead], str | None]:
    """Both engines' Link clocks, alternated so each pair is read close together in time."""
    reads_a: list[ba.LinkBeatRead] = []
    reads_c: list[ba.LinkBeatRead] = []
    for _ in range(CLOCK_READS):
        got_a, why_a = _clock_read(audio)
        got_c, why_c = _clock_read(control)
        if got_a is None or got_c is None:
            return reads_a, reads_c, why_a or why_c
        reads_a.append(got_a)
        reads_c.append(got_c)
    return reads_a, reads_c, None


def _booth_states(audio: str, control: str, context: dict[str, Any]) -> list[str]:
    reasons = []
    for name, base in (("audio", audio), ("control", control)):
        state, why = _get(f"{base}/api/v1/b2b/booth")
        context[f"{name}_booth"] = state if state is not None else why
        if state is None:
            reasons.append(why or f"{base}: no booth state")
        elif state.get("role") != name:
            reasons.append(
                f"{base} reports booth role {state.get('role')!r}, expected {name!r} (swap --audio/--control?)"
            )
    return reasons


def collect_real(audio: str, control: str) -> tuple[ba.Bundle | None, dict[str, Any], list[str]]:
    """Everything the real-Mac report can read without changing anything."""
    context: dict[str, Any] = {"audio_engine": audio, "control_engine": control}
    reasons = _booth_states(audio, control, context)
    reads_a, reads_c, why = _interleaved_clock_reads(audio, control)
    if why:
        reasons.append(why)
    drains: dict[str, Any] = {}
    for name, base in (("audio", audio), ("control", control)):
        drains[name], why = _get(f"{base}/api/v1/b2b/booth/quality")
        if why:
            reasons.append(f"{why} (the page tap's drain route: see BOOTH-QUALITY.md, 'Wiring the real booth')")
    if drains["audio"] is None or drains["control"] is None or not reads_a or not reads_c:
        return None, context, reasons
    # Each tap stamps on its own laptop's Link clock. link_beat_offset_us(a, b) is b's clock minus
    # a's, and the control-to-audio mapping is audio minus control: a = control, b = audio.
    cross = {"method": "link_beats", "a": [r.__dict__ for r in reads_c], "b": [r.__dict__ for r in reads_a]}
    rtt = float(np.median([(r.recv_s - r.sent_s) * 1000 for r in reads_a + reads_c]))
    context["rtt_note"] = "RTT here is nucbox->engine HTTP, not the booth channel; the booth's own RTT needs its trips"
    bundle = ba.Bundle(drains["control"], drains["audio"], cross, cue_tap=drains["control"].get("cue_tap"), rtt_ms=rtt)
    return bundle, context, reasons


# ----------------------------------------------------------------------------- output


def print_report(title: str, summaries: list[ba.Summary], context: dict[str, Any], as_json: bool) -> int:
    if as_json:
        print(
            json.dumps(
                {"title": title, "instruments": [s.as_dict() for s in summaries], "context": context}, default=str
            )
        )
    else:
        print(f"== {title}")
        print(ba.report_table(summaries))
        for s in summaries:
            if s.unknown:
                print(f"   {s.name}: {len(s.unknown)} UNKNOWN, e.g. {sorted(set(s.unknown))[:3]}")
        print(f"   context: {json.dumps(context, default=str)}")
    verdicts = {s.verdict for s in summaries}
    return 3 if "UNKNOWN" in verdicts else (1 if "FAIL" in verdicts else 0)


def cmd_score(path: Path, only: str | None, as_json: bool) -> int:
    data = json.loads(path.read_text())
    reference = ba.pilot_track(90.0)
    worst = 0
    for name, b in data["bundles"].items():
        if only and name != only:
            continue
        bundle = ba.Bundle(b["control"], b["audio"], b["cross"], cue_tap=b.get("cue_tap"))
        summaries, context = ba.score(bundle, reference)
        context.pop("audio_stalls_us", None)
        context.pop("cue_stalls_us", None)
        worst = max(worst, print_report(f"{path.name} :: {name}", summaries, context, as_json))
    return worst


def cmd_real(audio: str, control: str, reference: Path | None, as_json: bool) -> int:
    bundle, context, reasons = collect_real(audio.rstrip("/"), control.rstrip("/"))
    if bundle is None:
        reason = "; ".join(r for r in reasons if r) or "nothing readable"
        summaries = [ba.unknown_summary(name, reason, bar) for name, bar in ba.BARS.items()]
        return print_report("real booth (read-only)", summaries, context, as_json)
    ref = None if reference is None else read_wav(reference)
    summaries, more = ba.score(bundle, ref)
    return print_report("real booth (read-only)", summaries, context | more | {"notes": reasons}, as_json)


def read_wav(path: Path) -> np.ndarray:
    with wave.open(str(path), "rb") as w:
        if w.getsampwidth() != 2:
            raise SystemExit(f"[ERROR] {path}: 16-bit PCM WAV only (got {8 * w.getsampwidth()}-bit)")
        pcm = np.frombuffer(w.readframes(w.getnframes()), dtype="<i2").astype(np.float64) / 32767.0
        return pcm.reshape(-1, w.getnchannels()).mean(axis=1)


def cmd_pilot(out: Path, seconds: float) -> int:
    pcm = (np.clip(ba.pilot_track(seconds), -1, 1) * 32767).astype("<i2")
    with wave.open(str(out), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(48_000)
        w.writeframes(pcm.tobytes())
    print(f"[OK] pilot track {seconds:.0f} s at 48 kHz written to {out}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="cmd", required=True)
    score = sub.add_parser("score", help="re-score a rig results file")
    score.add_argument("path", type=Path)
    score.add_argument("--bundle")
    score.add_argument("--json", action="store_true")
    real = sub.add_parser("real", help="read-only report from two engines (silver = audio, Air = control)")
    real.add_argument("--audio", required=True, help="audio laptop's engine, e.g. http://<silver>:8715")
    real.add_argument("--control", required=True, help="control laptop's engine, e.g. http://<air>:8682")
    real.add_argument("--reference", type=Path, help="the playing track as 16-bit WAV (the pilot track for acceptance)")
    real.add_argument("--json", action="store_true")
    pilot = sub.add_parser("pilot", help="write the pilot track WAV")
    pilot.add_argument("--out", type=Path, required=True)
    pilot.add_argument("--seconds", type=float, default=600.0)
    args = parser.parse_args(argv)
    if args.cmd == "score":
        return cmd_score(args.path, args.bundle, args.json)
    if args.cmd == "real":
        return cmd_real(args.audio, args.control, args.reference, args.json)
    if args.cmd == "pilot":
        return cmd_pilot(args.out, args.seconds)
    raise AssertionError(f"unhandled command {args.cmd}")


if __name__ == "__main__":
    sys.exit(main())
