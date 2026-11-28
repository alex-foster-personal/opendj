"""Structural checks for the perf-lab press timing primitive.

Production gesture acceptance lives in the performance Playwright lane. These
checks keep the timing helper's causal guarantees visible without replacing
the production page with a test-only application.
"""

from __future__ import annotations

from tests.perf.perflab_support import LAB

_PRESS_SRC = LAB / "press.mjs"


def _endpoint_body(src: str) -> str:
    start = src.index("const renderedAfterPaint")
    return src[start : src.index("return { promise, markInput, dispose };", start)]


def _endpoint_violations(body: str) -> list[str]:
    violations: list[str] = []
    if "new MutationObserver(observeMatch)" not in body:
        violations.append("no mutation observer")
    if "requestAnimationFrame(onFrame)" not in body:
        violations.append("no frame callback")
    if "channel.port2.postMessage(0)" not in body:
        violations.append("no task posted from the frame callback")
    if "dispose(performance.now())" not in body:
        violations.append("endpoint is not read inside the post-render task")
    if "mutationFrame === frameNumber" not in body:
        violations.append("mutation is not associated with its showing frame")
    if "probeTick(() => window.__perflabRenderedControl" not in body:
        violations.append("render predicate is not isolated as harness work")
    if "resolveResult(performance.now())" in body:
        violations.append("endpoint resolves directly from a callback")
    return violations


def _observer_body(body: str) -> str:
    start = body.index("const observeMatch")
    return body[start : body.index("obs = new MutationObserver", start)]


def _observer_violations(body: str) -> list[str]:
    violations: list[str] = []
    if "new MessageChannel" in body or "port2.postMessage" in body:
        violations.append("observer posts its own endpoint task")
    if "dispose(" in body:
        violations.append("observer resolves the endpoint directly")
    if "if (frameOpen) mutationFrame = frameNumber" in body:
        violations.append("observer assigns mutation to frame before paint")
    return violations


def _frame_task_body(body: str) -> str:
    start = body.index("channel.port1.onmessage")
    return body[start : body.index("channel.port2.postMessage(0)", start)]


def _carry_violations(task: str) -> list[str]:
    violations: list[str] = []
    if "if (mutationFrame !== null)" not in task:
        violations.append("a latch set after the frame callback is cleared before it gets a frame")
    if "scheduleFrame();" not in task:
        violations.append("the frame task does not schedule the next frame")
    return violations


def test_the_press_endpoint_crosses_frame_then_task() -> None:
    body = _endpoint_body(_PRESS_SRC.read_text(encoding="utf-8"))
    assert _endpoint_violations(body) == [], body
    assert body.index("obs.observe(document.body") < body.rindex("scheduleFrame();")


def test_endpoint_mutations_go_red_for_early_or_prepaint_endpoints() -> None:
    body = _endpoint_body(_PRESS_SRC.read_text(encoding="utf-8"))
    assert _endpoint_violations(body.replace("dispose(performance.now())", "resolveResult(performance.now())"))
    assert _endpoint_violations(body.replace("dispose(performance.now())", "dispose(frameTimestamp)"))
    assert _endpoint_violations(body.replace("mutationFrame === frameNumber", "mutationFrame !== frameNumber"))
    assert _observer_violations(_observer_body(body.replace("mutationLatched = true;", "dispose(performance.now());")))
    direct_task = body.replace(
        "mutationLatched = true;",
        "mutationLatched = true; if (frameOpen) mutationFrame = frameNumber;",
    )
    assert _observer_violations(_observer_body(direct_task))


def test_observer_is_armed_before_the_gesture_and_has_full_cleanup() -> None:
    src = _PRESS_SRC.read_text(encoding="utf-8")
    body = _endpoint_body(src)
    assert src.index("const rendered = commanded ? renderedAfterPaint") < src.index("window.__perflabArmed = token")
    for marker in (
        "obs?.disconnect()",
        "cancelAnimationFrame(frameId)",
        "channel.port1.close()",
        "channel.port2.close()",
        "rendered?.dispose()",
    ):
        assert marker in body or marker in src, marker
    assert "window.__perflabRenderedControl(action, deck, shown)" in body
    assert "if (inputSeen" in body
    assert _observer_violations(_observer_body(body)) == []
    assert "for (let i = 0; commanded && tReflected" not in src
    assert "await nextFrame()" not in src


def test_driver_presses_only_through_press_mjs() -> None:
    """Setup may dispatch, but a measured action must remain a pointer gesture."""
    src = (LAB / "driver.mjs").read_text(encoding="utf-8")
    latency = src[src.index("async function scenarioLatency(") : src.index("async function scenarioLeak(")]
    assert "const row = await press(page, { action, deck, FADER_OPEN, EQ_UNITY, attribution: !budget });" in latency
    assert "ipc.dispatch" not in latency and "dispatch(cmd" not in latency
    press = _PRESS_SRC.read_text(encoding="utf-8")
    assert "dispatch" not in press.split("async function pressInPage(", 1)[1].replace("dispatcher", "")


def test_a_latch_after_the_frame_callback_carries_to_the_next_frame() -> None:
    body = _endpoint_body(_PRESS_SRC.read_text(encoding="utf-8"))
    task = _frame_task_body(body)
    assert _carry_violations(task) == [], task
    assert _carry_violations(task.replace("if (mutationFrame !== null)", "if (true)"))
