"""B2BBOOTH-16134f: the owner's shared-booth walk on two real hosts (the maintainer, Wed 18 Nov 2026).

"two linked sessions having four shared channels/decks and the config and track is sent to the
partner during playback ... Both have their own CUE headphone sound ... tracks coming through from
the other DJ go purple".

Laptop A and laptop B each run on their own host (megamac and nucbox-wsl), reached over ssh from
the host that runs this script, which only orchestrates (its API reads go through ssh tunnels). Each laptop is a
real ``python -m apps.engine_core serve`` on its own throwaway data dir with its own made-up library
(``tests.webui.b2b_two_host_library``), its own Carabiner, its own real /performance page in headless
Chromium (``tests/live/b2b-walk-page.mjs``, which only observes) and its own stdio MCP session
(``opendj mcp``). Every action goes through the app's MCP tools; observations come from MCP reads,
the booth route and the page's DOM. Nothing is mocked or injected.

    python -m tests.webui.b2b_two_host_walk --b-ssh nucbox-wsl --b-repo <path> --b-reach <ip> \
        --a-reach <ip> --b-carabiner <bin> --a-carabiner <bin> --out <dir>

Writes ``<out>/walk.json`` (step, pass or fail, detail, evidence paths) and a still from both pages
per step. Exit 0 only when every step passed.

- [if] a: B accepts A's code at A's address and both booths are not live within 30 s [then] step a fails
- [if] b: A's deck 1 track is not on B's deck 1, purple, playing, within POSITION_TOL_MS of A, with B never having had the file, carrying A's saved hot cue [then] step b fails
- [if] c: B's deck 3 track is not purple and in time on A [then] step c fails
- [if] d: A's deck 1 fader, EQ and tempo moves do not show on B's channel 1 [then] step d fails
- [if] e: either PAGE does not show all four titles (not only the booth state), decks 2 and 4 by different DJs [then] step e fails
- [if] f: a headphone cue on one side shows on the other side's cue routing [then] step f fails
- [if] g: B's link to A is cut for DROP_S and the booth does not say so, then recover and say so [then] step g fails
"""

from __future__ import annotations

import argparse
import asyncio
import json
import secrets
import shlex
import signal
import subprocess
import sys
import time
from collections.abc import Awaitable, Callable
from contextlib import AsyncExitStack
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import httpx
from mcp import ClientSession
from mcp.client.stdio import StdioServerParameters, stdio_client

BOOT_S = 120.0
LIVE_S = 30.0
#: The two hosts are in different houses on Tailscale (about 0.4 MB/s seen): a 26 MB track takes about a minute.
TRANSFER_S = 180.0
FOLLOW_S = 10.0
POSITION_TOL_MS = 250.0
#: The hot cue A puts on its track before the booth, to show the configuration travels.
CUE_MS = 30000.0
#: How long the control laptop's lock gets after the deck starts there before it is read.
LOCK_SETTLE_S = 8.0
DROP_S = 12.0
RECOVER_S = 60.0
FLAGS = {"link.tempo_sync": True, "b2b.shared_booth": True}


# ----------------------------------------------------------------------------- one laptop


@dataclass
class Laptop:
    name: str
    ssh: str | None
    repo: str
    reach: str
    carabiner_bin: str
    node_path: str
    root: str
    api_port: int
    door_port: int
    carabiner_port: int
    tunnel_port: int
    tracks: list[dict[str, Any]] = field(default_factory=list)
    holder: subprocess.Popen[str] | None = None
    tunnel: subprocess.Popen[bytes] | None = None
    mcp: ClientSession | None = None
    orders: list[dict[str, Any]] = field(default_factory=list)

    @property
    def label(self) -> str:
        return f"DJ {self.name.upper()}"

    @property
    def data_dir(self) -> str:
        return f"{self.root}/data"

    @property
    def base(self) -> str:
        return f"http://127.0.0.1:{self.tunnel_port}/api/v1"

    def argv(self, script: str) -> list[str]:
        # bash on both ends: the remote login shell may be zsh (macOS), and the scripts are bash.
        return ["bash", "-c", script] if self.ssh is None else ["ssh", "-T", self.ssh, f"bash -c {shlex.quote(script)}"]

    def sh(self, script: str, timeout: float = 600.0) -> str:
        done = subprocess.run(self.argv(script), capture_output=True, text=True, timeout=timeout, check=False)
        if done.returncode != 0:
            raise RuntimeError(f"{self.name}: `{script[:120]}` exited {done.returncode}: {done.stderr[-800:]}")
        return done.stdout

    def env(self, mdns_type: str) -> str:
        pairs = {
            "AF_SERVICE_ID": f"com.af.opendj.b2b-walk.engine-{self.name}",
            "MDT_DATA_DIR": self.data_dir,
            "MDT_LIBRARY_MODE": "local",
            "MDT_CARABINER_PORT": str(self.carabiner_port),
            "MDT_B2B_MDNS_TYPE": mdns_type,
            "MDT_B2B_DOOR_PORT": str(self.door_port),
            "MDT_B2B_MACHINE_LABEL": self.label,
            "MUSIC_DJ_BACKEND_PORT": str(self.api_port),
            "MUSIC_DJ_FRONTEND_PORT": str(self.api_port),
        }
        return " ".join(f"{k}={shlex.quote(v)}" for k, v in pairs.items())

    def start(self, mdns_type: str) -> None:
        q = shlex.quote
        busy = self.sh(
            f"for p in {self.api_port} {self.door_port} {self.carabiner_port}; do "
            f"(echo > /dev/tcp/127.0.0.1/$p) 2>/dev/null && echo $p; done; true"
        ).split()
        if busy:
            raise RuntimeError(f"{self.name}: ports {busy} already answer; a leftover laptop holds them")
        self.sh(f"rm -rf {q(self.root)} && mkdir -p {q(self.data_dir)}")
        built = json.loads(
            self.sh(
                f"cd {q(self.repo)} && PYTHONPATH=$PWD .venv/bin/python -m tests.webui.b2b_two_host_library "
                f"--data-dir {q(self.data_dir)} --laptop {self.name}",
                timeout=900,
            )
            .strip()
            .splitlines()[-1]
        )
        self.tracks = built["tracks"]
        self.sh(f"printf %s {q(json.dumps(FLAGS))} > {q(self.data_dir)}/feature-flags.json")
        self.sh(
            f"cd {q(self.root)} && (AF_SERVICE_ID=com.af.opendj.b2b-walk.carabiner-{self.name} nohup "
            f"{q(self.carabiner_bin)} --port {self.carabiner_port} > carabiner.log 2>&1 & echo $! > carabiner.pid)"
        )
        self.sh(
            f"cd {q(self.repo)} && (env {self.env(mdns_type)} nohup .venv/bin/python -m apps.engine_core serve "
            f"--data-dir {q(self.data_dir)} --port {self.api_port} > {q(self.root)}/engine.log 2>&1 & "
            f"echo $! > {q(self.root)}/engine.pid)"
        )
        if self.ssh is not None:
            self.tunnel = subprocess.Popen(
                [
                    "ssh",
                    "-N",
                    "-o",
                    "ExitOnForwardFailure=yes",
                    "-L",
                    f"{self.tunnel_port}:127.0.0.1:{self.api_port}",
                    self.ssh,
                ]
            )
        wait_for(f"{self.name} health", lambda: _ok(f"{self.base}/health"), BOOT_S)

    def open_page(self) -> None:
        q = shlex.quote
        url = f"http://127.0.0.1:{self.api_port}/performance"
        script = f"cd {q(self.repo)}/apps/webui/frontend && PATH={q(self.node_path)}:$PATH node tests/live/b2b-walk-page.mjs {q(url)}"
        self.holder = subprocess.Popen(
            self.argv(script), stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, bufsize=1
        )
        self._expect("READY", BOOT_S)

    def _expect(self, prefix: str, budget_s: float) -> str:
        assert self.holder is not None and self.holder.stdout is not None
        deadline = time.monotonic() + budget_s
        while time.monotonic() < deadline:
            line = self.holder.stdout.readline()
            if line == "":
                raise RuntimeError(f"{self.name}: page holder exited")
            line = line.strip()
            if line.startswith(prefix):
                return line
            print(f"  [{self.name} page] {line}", flush=True)
        raise TimeoutError(f"{self.name}: no {prefix} from the page within {budget_s}s")

    def page(self, verb: str, remote_path: str) -> None:
        assert self.holder is not None and self.holder.stdin is not None
        self.holder.stdin.write(f"{verb} {remote_path}\n")
        self.holder.stdin.flush()
        self._expect(f"{verb.upper()} ", 60.0)

    def fetch(self, remote_path: str, local: Path) -> None:
        if self.ssh is None:
            subprocess.run(["cp", remote_path, str(local)], check=True)
        else:
            with local.open("wb") as sink:
                subprocess.run(["ssh", "-T", self.ssh, f"cat {shlex.quote(remote_path)}"], stdout=sink, check=True)

    def mcp_params(self) -> StdioServerParameters:
        q = shlex.quote
        script = (
            f"cd {q(self.repo)} && env {self.env('_unused._tcp')} OPENDJ_MCP_ENABLE_DESTRUCTIVE=1 "
            f".venv/bin/python -m apps.opendj_cli --lock {q(self.data_dir)}/.engine.lock mcp"
        )
        argv = self.argv(script)
        return StdioServerParameters(command=argv[0], args=argv[1:])

    async def tool(self, name: str, **arguments: Any) -> Any:
        assert self.mcp is not None
        result = await asyncio.wait_for(self.mcp.call_tool(name, arguments), timeout=90.0)
        text = "".join(getattr(c, "text", "") for c in result.content)
        if result.is_error:
            raise ToolFailed(f"{self.name}.{name}({json.dumps(arguments)[:200]}): {text[:600]}")
        if result.structured_content is not None:
            return result.structured_content.get("result", result.structured_content)
        return json.loads(text) if text.strip().startswith(("{", "[")) else text

    async def order(self, **order: Any) -> Any:
        answer = await self.tool("command", order={"single": order})
        self.orders.append({"at": time.time(), "order": order, "answer": answer})
        return answer

    def get(self, path: str) -> Any:
        response = httpx.get(f"{self.base}{path}", timeout=15.0)
        response.raise_for_status()
        return response.json()

    def stop(self) -> None:
        for proc in (self.holder, self.tunnel):
            if proc is not None and proc.poll() is None:
                proc.terminate()
        q = shlex.quote
        try:
            self.sh(
                f"for f in {q(self.root)}/engine.pid {q(self.root)}/carabiner.pid; do [ -f $f ] && kill $(cat $f) 2>/dev/null; done; true"
            )
        except RuntimeError as exc:
            print(f"  [teardown] {exc}", flush=True)


class ToolFailed(RuntimeError):
    pass


def _ok(url: str) -> bool | None:
    try:
        return True if httpx.get(url, timeout=2.0).status_code == 200 else None
    except httpx.HTTPError:
        return None


def wait_for(what: str, probe: Callable[[], Any], budget_s: float, every_s: float = 0.5) -> Any:
    deadline = time.monotonic() + budget_s
    last: Any = None
    while time.monotonic() < deadline:
        last = probe()
        if last:
            return last
        time.sleep(every_s)
    raise TimeoutError(f"{what}: not within {budget_s}s (last: {json.dumps(last, default=str)[:300]})")


async def await_for(what: str, probe: Callable[[], Awaitable[Any]], budget_s: float, every_s: float = 0.5) -> Any:
    deadline = time.monotonic() + budget_s
    last: Any = None
    while time.monotonic() < deadline:
        last = await probe()
        if last:
            return last
        await asyncio.sleep(every_s)
    raise TimeoutError(f"{what}: not within {budget_s}s (last: {json.dumps(last, default=str)[:400]})")


# ----------------------------------------------------------------------------- reads


def mirror(lap: Laptop) -> dict[str, Any]:
    body = lap.get("/state/ui-mirror")
    return body.get("mirror", body) if isinstance(body, dict) else {}


def mirror_deck(lap: Laptop, deck: int) -> dict[str, Any]:
    decks = mirror(lap).get("decks") or {}
    found = decks.get(str(deck)) if isinstance(decks, dict) else None
    return found if isinstance(found, dict) else {}


def position_ms(deck_view: dict[str, Any]) -> float | None:
    position = deck_view.get("position")
    if isinstance(position, dict) and isinstance(position.get("ms"), (int, float)):
        return float(position["ms"])
    raw = deck_view.get("position_ms")
    return float(raw) if isinstance(raw, (int, float)) else None


def hot_cue_ms(lap: Laptop, deck: int, slot: str) -> float | None:
    for cue_slot in mirror_deck(lap, deck).get("hot_cues") or []:
        if cue_slot.get("slot") == slot:
            cue = cue_slot.get("cue") or {}
            return cue.get("in_ms") if isinstance(cue, dict) else None
    return None


def booth(lap: Laptop) -> dict[str, Any]:
    return lap.get("/b2b/booth")


def booth_deck(lap: Laptop, deck: int) -> dict[str, Any]:
    for view in booth(lap).get("decks") or []:
        if view.get("deck") == deck:
            return view
    return {}


# ----------------------------------------------------------------------------- the walk


@dataclass
class Walk:
    a: Laptop
    b: Laptop
    out: Path
    steps: list[str]
    results: list[dict[str, Any]] = field(default_factory=list)

    def stills(self, step: str) -> list[str]:
        paths: list[str] = []
        for lap in (self.a, self.b):
            remote = f"{lap.root}/{step}-{lap.name}.png"
            local = self.out / f"{step}-{lap.name}.png"
            try:
                lap.page("shot", remote)
                lap.fetch(remote, local)
                paths.append(str(local))
            except (RuntimeError, TimeoutError, subprocess.CalledProcessError) as exc:
                paths.append(f"NO STILL ({exc})")
        return paths

    def dom(self, lap: Laptop, step: str) -> dict[str, Any]:
        remote = f"{lap.root}/{step}-{lap.name}-dom.json"
        local = self.out / f"{step}-{lap.name}-dom.json"
        lap.page("read", remote)
        lap.fetch(remote, local)
        return json.loads(local.read_text())

    def save(self, name: str, body: Any) -> str:
        path = self.out / name
        path.write_text(json.dumps(body, indent=2, default=str))
        return str(path)

    async def step(self, name: str, run: Callable[[], Awaitable[dict[str, Any]]]) -> bool:
        print(f"[step {name}]", flush=True)
        started = time.time()
        try:
            detail = await run()
            ok = True
        except Exception as exc:  # each step's failure is recorded with its reason, never hidden
            detail = {"error": f"{type(exc).__name__}: {exc}"}
            ok = False
        detail["stills"] = self.stills(name)
        detail["seconds"] = round(time.time() - started, 1)
        self.results.append({"step": name, "result": "pass" if ok else "fail", **detail})
        print(f"  -> {'PASS' if ok else 'FAIL'} {json.dumps(detail, default=str)[:600]}", flush=True)
        (self.out / "walk.json").write_text(json.dumps(self.results, indent=2, default=str))
        return ok

    # prep -------------------------------------------------------------------
    async def save_a_cue(self) -> None:
        """Before any booth: A saves hot cue A at CUE_MS on its first track, solo, so step b can see
        that the track's own configuration reaches B with it."""
        track = self.a.tracks[0]
        await self.a.order(type="load", deck=1, stable_id=track["stable_id"])
        wait_for(
            "A deck 1 loaded for the cue", lambda: mirror_deck(self.a, 1).get("stable_id") == track["stable_id"], BOOT_S
        )
        slots = mirror_deck(self.a, 1).get("hot_cues") or []
        revision = next(s["revision"] for s in slots if s.get("slot") == "A")
        await self.a.order(type="hot_cue_save", deck=1, slot="A", in_ms=CUE_MS, revision=revision)
        wait_for("A's hot cue A saved", lambda: hot_cue_ms(self.a, 1, "A") == CUE_MS, FOLLOW_S)
        await self.a.order(type="unload", deck=1)

    # a ------------------------------------------------------------------------
    async def link_and_join(self) -> dict[str, Any]:
        invite = await self.a.tool("b2b_invite_create")
        code = invite["code"]
        paired = await self.b.tool("b2b_invite_accept", code=code, address=f"{self.a.reach}:{self.a.door_port}")
        assert paired.get("paired") is True, paired
        for lap in (self.a, self.b):
            await lap.order(type="link_session", enabled=True)
        views = {}
        for lap in (self.a, self.b):
            views[lap.name] = wait_for(
                f"{lap.name} booth live",
                lambda lap=lap: (lambda v: v if v.get("state") == "live" else None)(booth(lap)),
                LIVE_S,
            )
        return {
            "code": code,
            "booth_start": paired.get("booth_start"),
            "sides": {k: v.get("side") for k, v in views.items()},
            "roles": {k: v.get("role") for k, v in views.items()},
            "evidence": [self.save("a-booth-a.json", views["a"]), self.save("a-booth-b.json", views["b"])],
        }

    # b, c ---------------------------------------------------------------------
    async def load_and_play(
        self, src: Laptop, dst: Laptop, deck: int, track: dict[str, Any], step: str
    ) -> dict[str, Any]:
        own_titles = {t["title"] for t in dst.tracks}
        assert track["title"] not in own_titles, f"{dst.name} already has {track['title']}"
        await src.order(type="load", deck=deck, stable_id=track["stable_id"])
        await src.order(type="play", deck=deck, playing=True)
        got = wait_for(
            f"{dst.name} deck {deck} shows {track['title']}",
            lambda: (lambda v: v if (v.get("track") or {}).get("title") == track["title"] else None)(
                booth_deck(dst, deck)
            ),
            TRANSFER_S,
        )
        wait_for(f"{dst.name} deck {deck} playing", lambda: mirror_deck(dst, deck).get("playing") is True, TRANSFER_S)
        # In time = the control laptop's own booth position lock: its audible position against the
        # audio laptop's position samples, both on its Link clock. A is the audio laptop, so B is it.
        control = self.b
        time.sleep(LOCK_SETTLE_S)
        errors: list[float] = []
        for i in range(6):
            lock = self.dom(control, f"{step}-lock{i}")["booth_mirror"]["decks"][str(deck)]
            if isinstance(lock.get("lock_error_ms"), (int, float)):
                errors.append(round(float(lock["lock_error_ms"]), 1))
            time.sleep(0.5)
        assert errors, f"{control.name}: the booth lock reported no error for deck {deck}: {lock}"
        median = sorted(errors)[len(errors) // 2]
        gaps = errors
        dom = self.dom(dst, step)
        partner = dom["decks"][str(deck)]
        assert partner["partner"] and partner["waverow_partner"] and partner["strip_partner"], partner
        assert "155, 123, 240" in (partner["panel_shadow"] or ""), (
            f"the deck has no purple frame: {partner['panel_shadow']}"
        )
        assert partner["from_label"] == f"from {src.label}", partner
        assert abs(median) <= POSITION_TOL_MS, f"booth lock error {median} ms over {POSITION_TOL_MS} ms ({gaps})"
        # The track's own configuration travels with it: A's saved hot cue is on B's copy.
        cue_config = None
        if src is self.a and deck == 1:
            cue_config = {"a": hot_cue_ms(self.a, 1, "A"), "b": hot_cue_ms(self.b, 1, "A")}
            assert cue_config["b"] == CUE_MS, f"A's hot cue A ({CUE_MS} ms) is not on B's copy: {cue_config}"
        return {
            "resolution": got.get("resolution"),
            "control_lock_error_ms": gaps,
            "hot_cue_A_ms": cue_config,
            "median_gap_ms": median,
            "tolerance_ms": POSITION_TOL_MS,
            "dst_partner_view": partner,
            "evidence": [
                self.save(f"{step}-mirror-{src.name}.json", mirror(src)),
                self.save(f"{step}-mirror-{dst.name}.json", mirror(dst)),
            ],
        }

    # d ------------------------------------------------------------------------
    async def channel_follows(self) -> dict[str, Any]:
        await self.a.order(type="fader", deck=1, value=0.62)
        await self.a.order(type="eq", deck=1, band="low", value=0.25)
        await self.a.order(type="tempo", deck=1, ratio=1.03)
        snap = self.save("d-mirror-b-before-check.json", mirror(self.b))

        def follows() -> dict[str, Any] | None:
            m = mirror(self.b)
            channel = ((m.get("mixer") or {}).get("channels") or {}).get("1") or {}
            deck = (m.get("decks") or {}).get("1") or {}
            fader, low = channel.get("fader"), (channel.get("eq") or {}).get("low", channel.get("eq_low"))
            tempo = deck.get("tempo_ratio", deck.get("pitch"))
            ok = (
                isinstance(fader, (int, float))
                and abs(fader - 0.62) < 0.02
                and isinstance(low, (int, float))
                and abs(low - 0.25) < 0.02
                and isinstance(tempo, (int, float))
                and abs(tempo - 1.03) < 0.005
            )
            return {"fader": fader, "eq_low": low, "tempo": tempo} if ok else None

        self.save("d-mirror-a.json", mirror(self.a))
        self.save("d-booth-log-a.json", self.a.get("/b2b/booth/log?since=0"))
        seen = wait_for("B's channel 1 follows A's fader, EQ and tempo", follows, FOLLOW_S)
        return {"b_channel_1": seen, "evidence": [snap, self.save("d-mirror-b.json", mirror(self.b))]}

    # e ------------------------------------------------------------------------
    async def four_decks(self) -> dict[str, Any]:
        await self.a.order(type="load", deck=2, stable_id=self.a.tracks[1]["stable_id"])
        await self.b.order(type="load", deck=4, stable_id=self.b.tracks[1]["stable_id"])
        want = {
            1: self.a.tracks[0]["title"],
            2: self.a.tracks[1]["title"],
            3: self.b.tracks[0]["title"],
            4: self.b.tracks[1]["title"],
        }
        for lap in (self.a, self.b):
            for deck, title in want.items():
                wait_for(
                    f"{lap.name} deck {deck} = {title}",
                    lambda lap=lap, deck=deck, title=title: (
                        (booth_deck(lap, deck).get("track") or {}).get("title") == title
                    ),
                    TRANSFER_S,
                )

        # The PAGE must show all four, not only the booth state: a partner track appears once its
        # transfer lands, and the deck panel is what the DJ sees.
        def page_shows_all(lap: Laptop) -> dict[str, Any] | None:
            decks = self.dom(lap, "e")["decks"]
            return decks if all(decks[str(d)]["title"] == t for d, t in want.items()) else None

        dom_a = wait_for("A page shows all four decks", lambda: page_shows_all(self.a), TRANSFER_S, every_s=2.0)
        dom_b = wait_for("B page shows all four decks", lambda: page_shows_all(self.b), TRANSFER_S, every_s=2.0)
        assert [dom_a[str(d)]["partner"] for d in (1, 2, 3, 4)] == [False, False, True, True], dom_a
        assert [dom_b[str(d)]["partner"] for d in (1, 2, 3, 4)] == [True, True, False, False], dom_b
        return {
            "decks": want,
            "partner_a": [dom_a[str(d)]["partner"] for d in (1, 2, 3, 4)],
            "partner_b": [dom_b[str(d)]["partner"] for d in (1, 2, 3, 4)],
        }

    # f ------------------------------------------------------------------------
    async def private_cue(self) -> dict[str, Any]:
        await self.a.order(type="channel_cue", deck=1, enabled=True)
        await self.b.order(type="channel_cue", deck=3, enabled=True)
        time.sleep(2.0)

        def cue(lap: Laptop, deck: int) -> Any:
            channel = ((mirror(lap).get("mixer") or {}).get("channels") or {}).get(str(deck)) or {}
            return channel.get("cue_enabled")

        a1, b1, a3, b3 = cue(self.a, 1), cue(self.b, 1), cue(self.a, 3), cue(self.b, 3)
        log = self.a.get("/b2b/booth/log?since=0")
        sent = [e for e in json.dumps(log).split('"ctl"') if "cue" in e[:40]]
        assert a1 is True and b3 is True, f"own cue not on: A ch1 {a1}, B ch3 {b3}"
        assert b1 is not True and a3 is not True, f"cue crossed: B ch1 {b1}, A ch3 {a3}"
        assert not sent, f"a cue control reached the booth log: {sent[:2]}"
        for lap, deck in ((self.a, 1), (self.b, 3)):
            await lap.order(type="channel_cue", deck=deck, enabled=False)
        return {"a_ch1": a1, "b_ch1": b1, "a_ch3": a3, "b_ch3": b3, "booth_log": self.save("f-booth-log.json", log)}

    # g ------------------------------------------------------------------------
    async def drop_and_rejoin(self) -> dict[str, Any]:
        a_ip = shlex.quote(self.a.reach)
        cut = f"sudo -n iptables -I OUTPUT -d {a_ip} -j DROP && sudo -n iptables -I INPUT -s {a_ip} -j DROP"
        heal = f"sudo -n iptables -D OUTPUT -d {a_ip} -j DROP; sudo -n iptables -D INPUT -s {a_ip} -j DROP; true"
        self.b.sh(cut)
        try:
            time.sleep(DROP_S)
            during = {"a": booth(self.a).get("state"), "b": booth(self.b).get("state")}
            self.stills("g-dropped")
        finally:
            self.b.sh(heal)
        after = {}
        for lap in (self.a, self.b):
            after[lap.name] = wait_for(
                f"{lap.name} booth live again",
                lambda lap=lap: (lambda v: v if v.get("state") == "live" else None)(booth(lap)),
                RECOVER_S,
            )
        assert "degraded" in during.values() or "opening" in during.values(), f"no side said the link dropped: {during}"
        return {
            "during_drop": during,
            "after": {k: v.get("state") for k, v in after.items()},
            "evidence": [self.save("g-booth-a.json", after["a"]), self.save("g-booth-b.json", after["b"])],
        }

    async def teardown_state(self) -> None:
        for lap in (self.a, self.b):
            for call in (("b2b_booth_close", {}), ("b2b_pairing_forget", {})):
                try:
                    await lap.tool(call[0], **call[1])
                except Exception as exc:  # teardown reports, never hides
                    print(f"  [teardown] {lap.name}.{call[0]}: {exc}", flush=True)


async def run(walk: Walk) -> int:
    mdns = f"_odjw{secrets.token_hex(3)}._tcp"
    for lap in (walk.a, walk.b):
        lap.start(mdns)
        lap.open_page()
    async with AsyncExitStack() as stack:
        for lap in (walk.a, walk.b):
            read, write = await stack.enter_async_context(stdio_client(lap.mcp_params()))
            lap.mcp = await stack.enter_async_context(ClientSession(read, write))
            await lap.mcp.initialize()
        plan = {
            "a": walk.link_and_join,
            "b": lambda: walk.load_and_play(walk.a, walk.b, 1, walk.a.tracks[0], "b"),
            "c": lambda: walk.load_and_play(walk.b, walk.a, 3, walk.b.tracks[0], "c"),
            "d": walk.channel_follows,
            "e": walk.four_decks,
            "f": walk.private_cue,
            "g": walk.drop_and_rejoin,
        }
        if "b" in walk.steps:
            await walk.save_a_cue()
        for name in walk.steps:
            await walk.step(name, plan[name])
        await walk.teardown_state()
        walk.save("orders-a.json", walk.a.orders)
        walk.save("orders-b.json", walk.b.orders)
    return 0 if all(r["result"] == "pass" for r in walk.results) else 1


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="two_host_walk")
    p.add_argument("--out", required=True)
    p.add_argument("--a-ssh", default=None, help="ssh host for laptop A; omit to run A here")
    p.add_argument("--a-repo", required=True)
    p.add_argument("--a-reach", required=True)
    p.add_argument("--a-carabiner", required=True)
    p.add_argument("--a-node", required=True)
    p.add_argument("--b-ssh", required=True)
    p.add_argument("--b-repo", required=True)
    p.add_argument("--b-reach", required=True)
    p.add_argument("--b-carabiner", required=True)
    p.add_argument("--b-node", required=True)
    p.add_argument("--steps", default="abcdefg", help="which steps to walk, in order (a links; later steps need it)")
    args = p.parse_args(argv)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    tag = secrets.token_hex(2)
    a = Laptop(
        "a",
        args.a_ssh,
        args.a_repo,
        args.a_reach,
        args.a_carabiner,
        args.a_node,
        f"/tmp/b2bwalk-{tag}-a",
        18611,
        18612,
        17211,
        18641,
    )
    b = Laptop(
        "b",
        args.b_ssh,
        args.b_repo,
        args.b_reach,
        args.b_carabiner,
        args.b_node,
        f"/tmp/b2bwalk-{tag}-b",
        18621,
        18622,
        17221,
        18631,
    )
    walk = Walk(a, b, out, list(args.steps))
    # A SIGTERM still tears both laptops down (the finally below).
    signal.signal(signal.SIGTERM, lambda *_: (_ for _ in ()).throw(KeyboardInterrupt()))
    try:
        return asyncio.run(run(walk))
    finally:
        for lap in (a, b):
            lap.stop()
        print(json.dumps([{k: r[k] for k in ("step", "result")} for r in walk.results]), flush=True)


if __name__ == "__main__":
    sys.exit(main())
