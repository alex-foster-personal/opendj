"""#12296: folder import roots must be canonical."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from apps.engine_core.jobs.store import JobStore
from apps.engine_core.setup.jobs import SetupPayloadError, build_argv
from tests.engine_core.availability_test_support import data_dir  # noqa: F401
from tests.engine_core.setup_folder_test_support import (  # noqa: F401
    API,
    client,
    library,
)

# ----- #12296: folder import roots must be canonical ------------------------


def _job_count(client: TestClient) -> int:
    store: JobStore = client.app.state.jobs_store  # type: ignore[attr-defined]
    return len(store.list())


@pytest.mark.requirement("SETUP-14678")
@pytest.mark.parametrize("suffix", ["..", "../library", "sub/../.."])
def test_folder_import_refuses_a_parent_traversal_root_before_any_job(
    client: TestClient, library: Path, suffix: str
) -> None:
    """[if] a folder import root holds a '..' segment [then] one 422 answers and no job is constructed, [else stop]."""
    root = f"{library}/{suffix}"
    assert Path(root).is_absolute()

    response = client.post(f"{API}/import/folder", json={"folders": [root]})

    assert response.status_code == 422, response.text
    assert "no '..' segment" in response.text
    assert _job_count(client) == 0, "if a traversal root reaches job construction then broken"
    with pytest.raises(SetupPayloadError, match=r"no '\.\.' segment"):
        build_argv({"data_dir": str(library), "mode": "folder", "roots": [root]})


@pytest.mark.requirement("SETUP-14678")
@pytest.mark.parametrize("root", ["", "relative/path", "~/Music"])
def test_folder_import_refuses_an_empty_or_relative_root_before_any_job(client: TestClient, root: str) -> None:
    """[if] a folder import root is empty or relative [then] one 422 answers and no job is constructed, [else stop]."""
    response = client.post(f"{API}/import/folder", json={"folders": [root]})

    assert response.status_code == 422, response.text
    assert _job_count(client) == 0, "if an empty or relative root reaches job construction then broken"


@pytest.mark.requirement("SETUP-14678")
def test_folder_import_accepts_a_canonical_existing_absolute_directory(
    client: TestClient, library: Path, data_dir: Path
) -> None:
    """[if] a canonical existing absolute directory is submitted [then] its job carries that exact root, [else stop]."""
    response = client.post(f"{API}/import/folder", json={"folders": [str(library)]})

    assert response.status_code == 202, response.text
    payload = response.json()["payload"]
    assert payload["roots"] == [str(library)]
    argv = build_argv(payload)
    assert argv[argv.index("--root") + 1] == str(library)
    assert _job_count(client) == 1
