"""In-app feedback store + endpoints (FB-02..FB-05).

Regression lines:
- if a created todo does not land in data-dir/feedback/review-todos.json then
  the store round-trip is broken
- if PATCHing done/feedback/chosen_option does not persist to disk then the maintainer's
  review is lost on reload
- if a chosen_option outside the todo's options is accepted then the choice
  modal can record an impossible answer
- if a pin outside 0..100 percent is accepted then it renders off-viewport
- if the general note loses its build stamp then feedback no longer maps to
  the version it was given on
- if archive deletes anything instead of moving it then feedback is lost
- if a second archive re-archives already-harvested feedback then zTasks.md
  grows duplicates
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from apps.shared.app_version import APP_VERSION
from apps.webui.server.app import create_app
from apps.webui.server.backend import InMemoryBackend


@pytest.fixture
def fb(tmp_path: Path) -> TestClient:
    data_dir = tmp_path / "data"
    (data_dir / "state").mkdir(parents=True)
    app = create_app(
        backend=InMemoryBackend(),
        bind_host="127.0.0.1",
        hostname="test-host",
        mount_frontend=False,
    )
    app.state.data_dir = data_dir
    with TestClient(app) as client:
        client.data_dir = data_dir  # type: ignore[attr-defined]
        yield client


def _feedback_dir(client: TestClient) -> Path:
    return client.data_dir / "feedback"  # type: ignore[attr-defined]


# ----- todos --------------------------------------------------------------
@pytest.mark.requirement("FB-02")
@pytest.mark.parametrize("mode", ["inline", "modal"])
def test_todo_options_display_roundtrip(fb: TestClient, mode: str) -> None:
    """[if] a mode is posted [then] creation and choice preserve it on disk, [else stop]."""
    response = fb.post(
        "/api/v1/feedback/todos",
        json={"title": "Pick one", "options": ["a", "b"], "options_display": mode},
    )
    assert response.status_code == 201
    created = response.json()
    assert created["options_display"] == mode
    path = _feedback_dir(fb) / "review-todos.json"
    assert json.loads(path.read_text(encoding="utf-8"))["todos"][0] == created
    assert fb.get("/api/v1/feedback/todos").json()["todos"] == [created]

    response = fb.patch(
        f"/api/v1/feedback/todos/{created['id']}", json={"chosen_option": "b"}
    )
    assert response.status_code == 200
    chosen = response.json()
    assert chosen["chosen_option"] == "b"
    assert chosen["options_display"] == mode
    assert fb.get("/api/v1/feedback/todos").json()["todos"] == [chosen]
    assert json.loads(path.read_text(encoding="utf-8"))["todos"] == [chosen]


@pytest.mark.requirement("FB-02")
def test_todo_options_display_legacy_default(fb: TestClient) -> None:
    """[if] clients or stored todos omit mode [then] they use modal choices, [else stop]."""
    response = fb.post(
        "/api/v1/feedback/todos", json={"title": "Legacy", "options": ["a"]}
    )
    assert response.status_code == 201
    created = response.json()
    assert created["options_display"] == "modal"
    path = _feedback_dir(fb) / "review-todos.json"
    assert json.loads(path.read_text(encoding="utf-8"))["todos"] == [created]
    assert fb.get("/api/v1/feedback/todos").json()["todos"] == [created]

    # Only this disposable store models a historical record, never a locked fixture.
    legacy = {key: value for key, value in created.items() if key != "options_display"}
    path.write_text(json.dumps({"todos": [legacy]}) + "\n", encoding="utf-8")
    assert fb.get("/api/v1/feedback/todos").json()["todos"] == [created]
    response = fb.patch(
        f"/api/v1/feedback/todos/{created['id']}", json={"chosen_option": "a"}
    )
    assert response.status_code == 200
    assert response.json()["options_display"] == "modal"
    assert response.json()["chosen_option"] == "a"
    assert json.loads(path.read_text(encoding="utf-8"))["todos"] == [response.json()]


@pytest.mark.requirement("FB-02")
@pytest.mark.parametrize("mode", ["automatic", "", None])
def test_todo_options_display_rejects_invalid_mode(fb: TestClient, mode: str | None) -> None:
    """[if] a mode is invalid or null [then] creation refuses without writing, [else stop]."""
    response = fb.post(
        "/api/v1/feedback/todos", json={"title": "Invalid", "options_display": mode}
    )
    assert response.status_code == 422
    assert fb.get("/api/v1/feedback/todos").json()["todos"] == []
    assert not (_feedback_dir(fb) / "review-todos.json").exists()


@pytest.mark.requirement("FB-02")
def test_todo_create_list_roundtrip_hits_disk(fb: TestClient) -> None:
    r = fb.post(
        "/api/v1/feedback/todos",
        json={"title": "Review the panel", "detail": "drag it around"},
    )
    assert r.status_code == 201
    created = r.json()
    assert created["done"] is False
    assert created["feedback"] == ""
    assert created["build"]["git_sha"], "repo checkout must stamp a sha"

    listed = fb.get("/api/v1/feedback/todos").json()["todos"]
    assert [t["id"] for t in listed] == [created["id"]]

    disk = json.loads(
        (_feedback_dir(fb) / "review-todos.json").read_text(encoding="utf-8")
    )
    assert disk["todos"][0]["title"] == "Review the panel"


@pytest.mark.requirement("FB-02")
def test_todo_patch_done_feedback_and_option_persist(fb: TestClient) -> None:
    created = fb.post(
        "/api/v1/feedback/todos",
        json={"title": "Pick a layout", "options": ["compact", "roomy"]},
    ).json()
    r = fb.patch(
        f"/api/v1/feedback/todos/{created['id']}",
        json={"done": True, "feedback": "compact wins", "chosen_option": "compact"},
    )
    assert r.status_code == 200
    body = r.json()
    assert body["done"] is True
    assert body["chosen_option"] == "compact"

    disk = json.loads(
        (_feedback_dir(fb) / "review-todos.json").read_text(encoding="utf-8")
    )
    assert disk["todos"][0]["done"] is True
    assert disk["todos"][0]["feedback"] == "compact wins"


@pytest.mark.requirement("FB-02")
def test_todo_patch_unknown_id_404s(fb: TestClient) -> None:
    r = fb.patch("/api/v1/feedback/todos/nope", json={"done": True})
    assert r.status_code == 404
    assert r.json()["detail"]["code"] == "FEEDBACK_TODO_NOT_FOUND"


@pytest.mark.requirement("FB-02")
def test_todo_chosen_option_outside_options_422s(fb: TestClient) -> None:
    created = fb.post(
        "/api/v1/feedback/todos",
        json={"title": "Pick one", "options": ["a", "b"]},
    ).json()
    r = fb.patch(
        f"/api/v1/feedback/todos/{created['id']}", json={"chosen_option": "c"}
    )
    assert r.status_code == 422
    assert r.json()["detail"]["code"] == "FEEDBACK_INVALID"


@pytest.mark.requirement("FB-02")
def test_todo_empty_title_422s(fb: TestClient) -> None:
    assert fb.post("/api/v1/feedback/todos", json={"title": ""}).status_code == 422


@pytest.mark.requirement("FB-02")
def test_todo_patch_rejects_explicit_null_title_and_does_not_advertise_it(
    fb: TestClient,
) -> None:
    todo = fb.post("/api/v1/feedback/todos", json={"title": "original"}).json()

    response = fb.patch(f"/api/v1/feedback/todos/{todo['id']}", json={"title": None})

    assert response.status_code == 422, response.text
    title_schema = fb.get("/openapi.json").json()["components"]["schemas"][
        "TodoPatchIn"
    ]["properties"]["title"]
    assert "anyOf" not in title_schema, (
        "if title accepts null in OpenAPI then typed clients can send a request "
        "the server cannot store - broken"
    )


# ----- comments -----------------------------------------------------------
@pytest.mark.requirement("FB-03")
def test_comment_roundtrip_and_bounds(fb: TestClient) -> None:
    r = fb.post(
        "/api/v1/feedback/comments",
        json={
            "x_pct": 41.5,
            "y_pct": 12.0,
            "anchor": "#vibe-meter",
            "page": "/performance",
            "text": "this overlaps the clock",
            "ui": "chrome-loop",
            "viewport_width": 1280,
            "viewport_height": 800,
        },
    )
    assert r.status_code == 201
    pin = r.json()
    assert pin["build"]["git_sha"]
    assert pin["environment"] == {
        "ui": "chrome-loop",
        "viewport_width": 1280,
        "viewport_height": 800,
        # No machine or version stamp without consent (#15276).
        "machine": None,
        "release_version": None,
        "user_email": None,
        "ui_config": None,
    }
    assert pin["support"] is None

    listed = fb.get("/api/v1/feedback/comments").json()["comments"]
    assert [c["id"] for c in listed] == [pin["id"]]

    off = fb.post(
        "/api/v1/feedback/comments",
        json={"x_pct": 140, "y_pct": 5, "page": "/performance", "text": "x"},
    )
    assert off.status_code == 422


# ----- consent-gated support metadata (#15276) ---------------------------
_PIN = {
    "x_pct": 10.0,
    "y_pct": 20.0,
    "page": "/performance",
    "text": "the clock overlaps",
    "ui": "chrome-loop",
    "viewport_width": 1280,
    "viewport_height": 800,
}
_GH_TOKEN = "ghp_" + "A" * 36
_BEARER = "Bearer sk-test-0123456789abcdef"


def _stored_comments(client: TestClient) -> list[dict[str, object]]:
    disk = json.loads((_feedback_dir(client) / "comments.json").read_text(encoding="utf-8"))
    return disk["comments"]


@pytest.mark.requirement("PLATFORM-16069")
@pytest.mark.parametrize("consent_field", [{}, {"feedback_consent": False}])
def test_feedback_without_consent_attaches_no_metadata(
    fb: TestClient, consent_field: dict[str, bool]
) -> None:
    r = fb.post("/api/v1/feedback/comments", json={**_PIN, **consent_field})

    assert r.status_code == 201, r.text
    pin = r.json()
    stored = _stored_comments(fb)[0]
    for record in (pin, stored):
        assert record["support"] is None, "if absent consent attaches support metadata then opt-in is broken"
        env = record["environment"]
        assert (env["machine"], env["release_version"], env["user_email"]) == (None, None, None)
    raw = (_feedback_dir(fb) / "comments.json").read_text(encoding="utf-8")
    assert "test-host" not in raw, "if the machine name reaches stored feedback then machine data leaks"
    assert APP_VERSION not in json.dumps(pin["environment"])


@pytest.mark.requirement("PLATFORM-16069")
def test_feedback_with_consent_attaches_only_version_and_support_id(fb: TestClient) -> None:
    r = fb.post("/api/v1/feedback/comments", json={**_PIN, "feedback_consent": True})

    assert r.status_code == 201, r.text
    pin = r.json()
    expected = {"app_version": APP_VERSION, "support_id": r.headers["X-Request-Id"]}
    assert pin["support"] == expected, "if consented support carries more or other than version and id then broken"
    stored = _stored_comments(fb)[0]
    assert stored["support"] == expected
    for record in (pin, stored):
        env = record["environment"]
        assert (env["machine"], env["user_email"]) == (None, None)
    assert "test-host" not in (_feedback_dir(fb) / "comments.json").read_text(encoding="utf-8")


@pytest.mark.requirement("PLATFORM-16069")
def test_feedback_token_shaped_text_never_reaches_metadata(fb: TestClient) -> None:
    injected = "sk-test-injected-support-value"
    r = fb.post(
        "/api/v1/feedback/comments",
        json={
            **_PIN,
            "text": f"crash after login {_GH_TOKEN} {_BEARER}",
            "feedback_consent": True,
            "support_id": injected,
            "app_version": injected,
            "machine": injected,
            "user_email": injected,
            "support": {"app_version": injected, "support_id": injected},
        },
    )

    assert r.status_code == 201, r.text
    pin = r.json()
    assert pin["support"] == {"app_version": APP_VERSION, "support_id": r.headers["X-Request-Id"]}
    for record in (pin, _stored_comments(fb)[0]):
        assert _GH_TOKEN in record["text"], "the operator's own text is kept verbatim"
        metadata = json.dumps({"support": record["support"], "environment": record["environment"]})
        for leak in ("ghp_", "sk-test", injected):
            assert leak not in metadata, f"if {leak!r} reaches feedback metadata then user input leaks"


# ----- general note -------------------------------------------------------
@pytest.mark.requirement("FB-04")
def test_general_note_roundtrip_with_build_stamp(fb: TestClient) -> None:
    empty = fb.get("/api/v1/feedback/general").json()
    assert empty == {"text": "", "updated_at": None, "build": None}

    r = fb.put("/api/v1/feedback/general", json={"text": "love the chevron"})
    assert r.status_code == 200
    note = r.json()
    assert note["text"] == "love the chevron"
    assert note["updated_at"] is not None
    assert note["build"]["git_sha"], "note must map to the build it was given on"

    disk = json.loads(
        (_feedback_dir(fb) / "general-note.json").read_text(encoding="utf-8")
    )
    assert disk["text"] == "love the chevron"


# ----- archive ------------------------------------------------------------
@pytest.mark.requirement("FB-06")
def test_archive_moves_never_deletes(fb: TestClient) -> None:
    done = fb.post("/api/v1/feedback/todos", json={"title": "done item"}).json()
    fb.patch(f"/api/v1/feedback/todos/{done['id']}", json={"done": True})
    open_todo = fb.post(
        "/api/v1/feedback/todos", json={"title": "still open"}
    ).json()
    fb.patch(
        f"/api/v1/feedback/todos/{open_todo['id']}",
        json={"feedback": "needs bigger text"},
    )
    fb.post(
        "/api/v1/feedback/comments",
        json={
            "x_pct": 1,
            "y_pct": 1,
            "page": "/performance",
            "text": "pin",
            "ui": "chrome-loop",
            "viewport_width": 1280,
            "viewport_height": 800,
        },
    )
    fb.put("/api/v1/feedback/general", json={"text": "general thoughts"})

    r = fb.post("/api/v1/feedback/archive")
    assert r.status_code == 200
    out = r.json()
    assert out["todos_archived"] == 1
    assert out["todo_feedback_archived"] == 1
    assert out["comments_archived"] == 1
    assert out["general_archived"] is True

    archive = json.loads(Path(out["archived_to"]).read_text(encoding="utf-8"))
    assert archive["todos"][0]["title"] == "done item"
    assert archive["todo_feedback"][0]["feedback"] == "needs bigger text"
    assert archive["comments"][0]["text"] == "pin"
    assert archive["general"]["text"] == "general thoughts"

    # The open todo survives with its harvested feedback reset; pins stay on the board.
    todos = fb.get("/api/v1/feedback/todos").json()["todos"]
    assert [t["title"] for t in todos] == ["still open"]
    assert todos[0]["feedback"] == ""
    comments = fb.get("/api/v1/feedback/comments").json()["comments"]
    assert len(comments) == 1
    assert comments[0]["text"] == "pin"
    assert comments[0]["agent_snapshot_at"]
    assert fb.get("/api/v1/feedback/general").json()["text"] == ""


@pytest.mark.requirement("FB-06")
def test_second_archive_with_nothing_new_writes_no_file(fb: TestClient) -> None:
    fb.put("/api/v1/feedback/general", json={"text": "once"})
    first = fb.post("/api/v1/feedback/archive").json()
    assert first["archived_to"] is not None

    second = fb.post("/api/v1/feedback/archive").json()
    assert second["archived_to"] is None
    assert second["general_archived"] is False

    archives = sorted(_feedback_dir(fb).glob("archive-*.json"))
    assert len(archives) == 1


# ----- contract -----------------------------------------------------------
@pytest.mark.requirement("FB-05")
def test_feedback_paths_present_in_openapi(fb: TestClient) -> None:
    spec = fb.get("/openapi.json").json()
    for path in (
        "/api/v1/feedback/todos",
        "/api/v1/feedback/todos/{todo_id}",
        "/api/v1/feedback/comments",
        "/api/v1/feedback/comments/{comment_id}/replies",
        "/api/v1/feedback/general",
        "/api/v1/feedback/archive",
    ):
        assert path in spec["paths"], f"{path} missing from the contract"

pytestmark = pytest.mark.rb_parity
