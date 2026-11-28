"""OJ's skills store: short procedures OJ follows, kept as files in the library data dir.

Real files in a temp data dir and a real engine router on loopback; no model, no mocks.
"""

from __future__ import annotations

import os
from pathlib import Path

import httpx
import pytest
from fastapi import FastAPI

from apps.engine_core.assistant import skills as sk
from apps.engine_core.assistant.skills_api import router as skills_router
from tests.engine_core.test_assistant_agent import serving

REQ = "OJ-16805"
BODY = "1. Read the plan with `plan_read`.\n2. Load the deck.\n3. Watch the mix.\n"
DESC = "Use when the DJ asks OJ to play a set and keep watch on it"


def _builtin(root: Path, name: str, description: str, body: str) -> Path:
    folder = root / name
    folder.mkdir(parents=True)
    (folder / "SKILL.md").write_text(f"---\nname: {name}\ndescription: {description}\n---\n{body}", encoding="utf-8")
    return folder


@pytest.fixture
def store(tmp_path: Path) -> sk.SkillStore:
    builtins = tmp_path / "builtin"
    builtins.mkdir()
    _builtin(
        builtins,
        "build-a-set",
        "Use when the DJ asks for a set built from the library",
        "1. Pick.\n2. Order.\n3. Save.\n",
    )
    return sk.SkillStore(tmp_path / "data", builtin_dir=builtins, known_tools=frozenset({"plan_read", "deck_load"}))


# ----- store ----------------------------------------------------------------
@pytest.mark.requirement(REQ)
def test_a_saved_skill_reads_back_byte_for_byte(store: sk.SkillStore) -> None:
    """[if] a skill saved through the store reads back with a different body byte [then] broken, [else stop]."""
    body = "  1. Step with trailing spaces   \n\n\n2. Two\r\n3. `deck_load` three\n\tindented\n"
    row = store.save("play-a-set", description=DESC, body=body)
    assert row["source"] == "user"
    read = store.get("play-a-set")
    assert read["body"] == body
    assert read["raw"] == f"---\nname: play-a-set\ndescription: {DESC}\n---\n{body}"
    assert (store.root / "play-a-set" / "SKILL.md").read_bytes() == read["raw"].encode()


@pytest.mark.requirement(REQ)
def test_a_stale_expected_updated_at_is_refused(store: sk.SkillStore) -> None:
    """[if] a stale expected_updated_at overwrites the newer save [then] broken, [else stop]."""
    first = store.save("play-a-set", description=DESC, body=BODY)
    newer = store.save(
        "play-a-set", description=DESC, body=BODY + "4. Newer.\n", expected_updated_at=first["updated_at"]
    )
    with pytest.raises(sk.SkillConflict) as caught:
        store.save("play-a-set", description=DESC, body="stale\n", expected_updated_at=first["updated_at"])
    assert caught.value.current["updated_at"] == newer["updated_at"]
    assert store.get("play-a-set")["body"] == BODY + "4. Newer.\n"


@pytest.mark.requirement(REQ)
def test_delete_goes_to_trash_and_restore_brings_back_the_earlier_text(store: sk.SkillStore) -> None:
    """[if] deleting a skill leaves no copy in trash, or restore does not bring back the earlier text [then] broken, [else stop]."""
    store.save("play-a-set", description=DESC, body=BODY)
    store.save("play-a-set", description=DESC, body="second\n")
    history = store.history("play-a-set")
    assert [h["version"] for h in history] == [2, 1] and history[0]["by"] == "user"
    gone = store.delete("play-a-set")
    assert gone["deleted"] == "play-a-set" and not (store.root / "play-a-set").exists()
    assert list((store.root / sk.TRASH_DIRNAME).iterdir()), "no copy in trash"
    with pytest.raises(sk.SkillError):
        store.get("play-a-set")
    back = store.restore("play-a-set", version=1)
    assert back["body"] == BODY
    assert store.restore("play-a-set", version=2)["body"] == "second\n"


@pytest.mark.requirement(REQ)
def test_history_keeps_the_last_twenty_versions(store: sk.SkillStore) -> None:
    """[if] history grows without bound or forgets the latest saves [then] broken, [else stop]."""
    for n in range(25):
        store.save("play-a-set", description=DESC, body=f"{n}\n")
    versions = [h["version"] for h in store.history("play-a-set")]
    assert len(versions) == sk.HISTORY_KEEP and versions[0] == 25 and versions[-1] == 6


@pytest.mark.requirement(REQ)
def test_editing_a_builtin_makes_an_override_and_delete_resets_it(store: sk.SkillStore) -> None:
    """[if] a builtin is written in place, or reset does not bring the builtin back [then] broken, [else stop]."""
    assert store.get("build-a-set")["source"] == "builtin"
    store.save("build-a-set", description="Use when the DJ wants a set", body="1. Mine.\n2. Two.\n3. Three.\n")
    assert store.get("build-a-set")["source"] == "user_override"
    store.delete("build-a-set")
    reset = store.get("build-a-set")
    assert reset["source"] == "builtin" and reset["body"] == "1. Pick.\n2. Order.\n3. Save.\n"
    with pytest.raises(sk.SkillError) as caught:
        store.delete("build-a-set")
    assert caught.value.code == "builtin_readonly"


@pytest.mark.requirement(REQ)
def test_links_give_uses_and_used_by(store: sk.SkillStore) -> None:
    """[if] a body with [[build-a-set]] does not list it under uses, or build-a-set does not list it under used_by [then] broken, [else stop]."""
    store.save("play-a-set", description=DESC, body="1. Follow [[build-a-set]].\n2. Load.\n3. Watch.\n")
    assert store.get("play-a-set")["uses"] == ["build-a-set"]
    assert store.get("build-a-set")["used_by"] == ["play-a-set"]


@pytest.mark.requirement(REQ)
def test_rename_rewrites_links_in_other_user_skills(store: sk.SkillStore) -> None:
    """[if] renaming a skill leaves a dangling [[old-name]] in another user skill [then] broken, [else stop]."""
    store.save("warm-up", description="Use when the night starts", body="1. Low energy.\n2. Slow.\n3. Wait.\n")
    store.save("play-a-set", description=DESC, body="1. Start with [[warm-up]].\n2. Then [[warm-up]] again.\n")
    result = store.rename("warm-up", to="open-the-night")
    assert result["rewritten"] == ["play-a-set"]
    assert "[[warm-up]]" not in store.get("play-a-set")["body"]
    assert store.get("play-a-set")["uses"] == ["open-the-night"]
    assert store.history("open-the-night")[0]["version"] == 1
    with pytest.raises(sk.SkillError):
        store.rename("build-a-set", to="other-name")


@pytest.mark.requirement(REQ)
def test_ojs_own_save_is_refused_over_sixty_lines_but_a_person_may_save_it(store: sk.SkillStore) -> None:
    """[if] skill_save by OJ over 60 lines succeeds [then] broken, [else stop]."""
    long_body = "".join(f"{n}. step\n" for n in range(61))
    with pytest.raises(sk.SkillError) as caught:
        store.save("long-one", description=DESC, body=long_body, by="oj")
    assert caught.value.code == "lint_refused"
    row = store.save("long-one", description=DESC, body=long_body, by="user")
    assert any(item["code"] == "body_long" and item["level"] == "warning" for item in row["lint"])


@pytest.mark.requirement(REQ)
def test_lint_names_each_problem(store: sk.SkillStore) -> None:
    """[if] lint passes a bad description, a restated linked skill or an unknown tool [then] skills stop being skimmable, [else stop]."""
    codes = {i["code"] for i in store.lint("x", description="Plays a set", body="1. Run `deck_explode`.\n")}
    assert {"description_use_when", "unknown_tool"} <= codes
    restated = "1. Pick.\n2. Order.\n3. Save.\n4. Follow [[build-a-set]].\n"
    dup = [i for i in store.lint("y", description=DESC, body=restated) if i["code"] == "restates_linked_skill"]
    assert dup and "build-a-set" in dup[0]["message"]
    assert store.lint("play-a-set", description=DESC, body=BODY) == []
    with pytest.raises(sk.SkillError):
        store.save("Bad Name", description=DESC, body=BODY)
    with pytest.raises(sk.SkillError):
        store.save("ok-name", description="Use when\nsplit", body=BODY)


@pytest.mark.requirement(REQ)
def test_index_stays_under_the_cap_with_sixty_skills(store: sk.SkillStore) -> None:
    """[if] the prompt index exceeds 1,500 chars with 60 skills present [then] broken, [else stop]."""
    for n in range(60):
        store.save(f"skill-number-{n:02d}-for-the-night", description=f"Use when job {n} " + "x" * 120, body=BODY)
    store.read_for_use("skill-number-07-for-the-night")
    text, trimmed = store.index()
    assert len(text) <= sk.INDEX_CAP
    assert text.splitlines()[0].startswith("skill-number-07-for-the-night: Use when job 7")
    assert "skill-number-07-for-the-night" not in trimmed and trimmed
    row = store.get(sorted(trimmed)[0])
    assert any(i["code"] == "index_name_only" for i in row["lint"])


@pytest.mark.requirement(REQ)
def test_read_for_use_counts_a_use(store: sk.SkillStore) -> None:
    """[if] OJ reading a skill is not counted [then] the least used skills cannot be trimmed first, [else stop]."""
    store.read_for_use("build-a-set")
    store.read_for_use("build-a-set")
    row = store.get("build-a-set")
    assert row["use_count"] == 2 and row["last_used_at"]


@pytest.mark.requirement(REQ)
def test_extra_files_are_kept_and_paths_are_confined(store: sk.SkillStore) -> None:
    """[if] an extra file escapes the skill folder or is lost [then] broken, [else stop]."""
    store.save("play-a-set", description=DESC, body=BODY)
    store.write_file("play-a-set", "details.md", "more\n")
    assert store.read_file("play-a-set", "details.md") == "more\n"
    store.write_file("play-a-set", "details.md", "changed\n")
    assert [h["version"] for h in store.history("play-a-set", file="details.md")] == [2, 1]
    store.restore("play-a-set", version=1, file="details.md")
    assert store.read_file("play-a-set", "details.md") == "more\n"
    assert store.get("play-a-set")["files"] == ["SKILL.md", "details.md"]
    for bad in ("../x.md", ".hidden.md", "SKILL.md", "a/b.md", "notes.txt"):
        with pytest.raises(sk.SkillError):
            store.write_file("play-a-set", bad, "x")
    store.delete_file("play-a-set", "details.md")
    assert store.get("play-a-set")["files"] == ["SKILL.md"]


@pytest.mark.requirement(REQ)
def test_a_damaged_file_is_shown_not_overwritten_silently(store: sk.SkillStore) -> None:
    """[if] a hand-damaged SKILL.md crashes the list [then] one bad file hides every skill, [else stop]."""
    folder = store.root / "broken-one"
    folder.mkdir(parents=True)
    (folder / "SKILL.md").write_text("no front matter here\n", encoding="utf-8")
    rows = {row["name"]: row for row in store.list_all()}
    assert any(i["code"] == "front_matter_damaged" for i in rows["broken-one"]["lint"])


# ----- routes on loopback ------------------------------------------------------
def _engine(tmp_path: Path) -> FastAPI:
    app = FastAPI()
    app.state.state_db_path = str(tmp_path / "state" / "state.db")
    app.include_router(skills_router, prefix="/api/v1")
    return app


@pytest.mark.requirement(REQ)
def test_routes_cover_the_editor_contract(tmp_path: Path) -> None:
    """[if] a route in the editor contract is missing or answers another shape [then] the editor cannot load or save, [else stop]."""
    with serving(_engine(tmp_path), "the engine") as engine:
        base = f"{engine}/api/v1/assistant/skills"
        listed = httpx.get(base).json()
        assert {"skills", "index_chars", "index_cap"} <= listed.keys()
        assert listed["index_cap"] == sk.INDEX_CAP
        made = httpx.put(f"{base}/play-a-set", json={"description": DESC, "body": BODY})
        assert made.status_code == 200, made.text
        row = made.json()
        assert row["source"] == "user" and row["updated_at"]
        stale = httpx.put(
            f"{base}/play-a-set",
            json={"description": DESC, "body": "x\n", "expected_updated_at": "2000-01-01T00:00:00.000000Z"},
        )
        assert stale.status_code == 409 and stale.json()["detail"]["current"]["body"] == BODY
        shown = httpx.get(f"{base}/play-a-set").json()
        assert shown["body"] == BODY and shown["raw"].endswith(BODY)
        assert httpx.put(f"{base}/play-a-set/files/details.md", json={"text": "more\n"}).status_code == 200
        assert httpx.get(f"{base}/play-a-set/files/details.md").json() == {"text": "more\n"}
        assert httpx.delete(f"{base}/play-a-set/files/details.md").status_code == 200
        lint = httpx.post(f"{base}/lint", json={"name": "x", "description": "no", "body": ""}).json()["lint"]
        assert any(i["code"] == "description_use_when" for i in lint)
        renamed = httpx.post(f"{base}/play-a-set/rename", json={"to": "run-a-set"}).json()
        assert renamed["skill"]["name"] == "run-a-set" and renamed["rewritten"] == []
        httpx.put(f"{base}/run-a-set", json={"description": DESC, "body": "two\n"})
        history = httpx.get(f"{base}/run-a-set/history").json()
        assert [h["version"] for h in history] == [2, 1]
        assert httpx.post(f"{base}/run-a-set/restore", json={"version": 1}).json()["body"] == BODY
        assert httpx.delete(f"{base}/run-a-set").status_code == 200
        assert httpx.get(f"{base}/run-a-set").status_code == 404
        assert httpx.post(f"{base}/run-a-set/restore", json={}).json()["body"] == BODY
        assert httpx.put(f"{base}/Bad%20Name", json={"description": DESC, "body": BODY}).status_code == 422
        too_long = "".join(f"{n}\n" for n in range(61))
        refused = httpx.put(f"{base}/long-one", json={"description": DESC, "body": too_long, "by": "oj"})
        assert refused.status_code == 422 and refused.json()["detail"]["code"] == "lint_refused"
        used = httpx.get(f"{base}/run-a-set", params={"count_use": "true"}).json()
        assert used["use_count"] == 1


@pytest.mark.requirement(REQ)
def test_the_store_is_one_folder_beside_the_notebook(tmp_path: Path) -> None:
    """[if] skills land outside oj-skills in the data dir [then] the storage ADR is wrong, [else stop]."""
    store = sk.SkillStore(tmp_path, builtin_dir=tmp_path / "none")
    store.save("play-a-set", description=DESC, body=BODY)
    assert sorted(os.listdir(tmp_path)) == [sk.SKILLS_DIRNAME]
    assert sk.SKILLS_DIRNAME == "oj-skills"
