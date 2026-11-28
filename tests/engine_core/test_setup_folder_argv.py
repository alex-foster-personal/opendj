"""Folder-mode job argv validation."""

from __future__ import annotations

from pathlib import Path

import pytest

from apps.engine_core.setup.jobs import SetupPayloadError, build_argv

# ----- argv ---------------------------------------------------------------


def test_folder_mode_argv_carries_every_root() -> None:
    argv = build_argv(
        {
            "data_dir": "/tmp/library",
            "mode": "folder",
            "roots": ["/tmp/a", "/tmp/b"],
        }
    )
    assert argv.count("--root") == 2
    assert "--mode" in argv and "folder" in argv


@pytest.mark.parametrize(
    "payload",
    [
        {"data_dir": "/tmp/library", "mode": "sideways"},
        {"data_dir": "/tmp/library", "mode": "folder"},
        {"data_dir": "/tmp/library", "mode": "folder", "roots": []},
        {"data_dir": "/tmp/library", "mode": "folder", "roots": ["relative"]},
        {"data_dir": "/tmp/library", "mode": "folder", "roots": ["/"]},
        {"data_dir": "/tmp/library", "mode": "folder", "roots": [""]},
        {"data_dir": "/tmp/library", "mode": "folder", "roots": "/tmp/a"},
    ],
)
def test_folder_mode_argv_refuses_what_it_cannot_trust(
    payload: dict[str, object],
) -> None:
    with pytest.raises(SetupPayloadError):
        build_argv(payload)


def _dotdot_chain_to_root(start: Path) -> Path:
    """A path built only from `..` segments that lands on the filesystem root.

    Written this way because the obvious literal is a platform trap. This
    case used to be spelled `/tmp/..`, which reaches the root on Linux and
    NOT on macOS, where `/tmp` is a symlink to `/private/tmp` so `/tmp/..`
    resolves to `/private`. The guard was right to accept `/private`, the
    literal was wrong, and the macOS run therefore exercised nothing while
    still looking like a real assertion.
    """
    resolved = start.resolve()
    # parts[0] is the anchor ('/'), so everything after it is one level to climb.
    climbs = len(resolved.parts) - 1
    return resolved.joinpath(*([".."] * climbs))


def test_a_dotdot_chain_that_reaches_the_root_is_refused(tmp_path: Path) -> None:
    """SETUP-08 through a path that only RESOLVES to the root, not '/' literally.

    Refusing the literal "/" is easy. The case that matters is a path the
    operator could plausibly submit, which walks up to the root once resolved.
    """
    candidate = _dotdot_chain_to_root(tmp_path)

    # The fixture's own precondition, asserted rather than assumed: if this
    # does not actually reach the root on this platform, fail HERE and say so,
    # instead of passing the test for a reason that has nothing to do with the
    # guard under test.
    assert candidate.resolve(strict=False) == Path(tmp_path.resolve().anchor), (
        f"fixture is not exercising the root guard: {candidate} resolves to "
        f"{candidate.resolve(strict=False)}, not {tmp_path.resolve().anchor}"
    )

    with pytest.raises(SetupPayloadError):
        build_argv(
            {
                "data_dir": str(tmp_path),
                "mode": "folder",
                "roots": [str(candidate)],
            }
        )


@pytest.mark.requirement("SETUP-14678")
def test_a_dotdot_chain_stopping_above_the_root_is_refused_as_non_canonical(
    tmp_path: Path,
) -> None:
    """[if] an absolute root holds a '..' segment that stops above the filesystem root [then] build_argv refuses it, [else stop]."""
    resolved = tmp_path.resolve()
    candidate = resolved.joinpath(*([".."] * (len(resolved.parts) - 2)))
    assert candidate.resolve(strict=False) != Path(resolved.anchor)

    with pytest.raises(SetupPayloadError, match=r"no '\.\.' segment"):
        build_argv({"data_dir": str(tmp_path), "mode": "folder", "roots": [str(candidate)]})


def test_a_canonical_link_that_resolves_to_the_root_is_refused(tmp_path: Path) -> None:
    """[if] a root with no '..' segment resolves to the filesystem root [then] the root guard still refuses it, [else stop]."""
    link = tmp_path / "to-root"
    try:
        link.symlink_to(Path(tmp_path.resolve().anchor), target_is_directory=True)
    except OSError as exc:
        pytest.skip(f"cannot create a directory symlink here: {exc}")
    with pytest.raises(SetupPayloadError, match="filesystem root"):
        build_argv({"data_dir": str(tmp_path), "mode": "folder", "roots": [str(link)]})
