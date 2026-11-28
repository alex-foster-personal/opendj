"""Read-only comparison of selected test modules and supplied main-red identities.

[if] a red identity is unreadable [then] classify unknown, [else stop].
"""

from __future__ import annotations

import pytest

from scripts.ci_scoped_main_red import ScopedRed, classify

pytestmark = pytest.mark.requirement("OPS-16")


def test_selected_file_overlaps_main_red() -> None:
    identity = "tests/a/test_x.py::test_one"
    assert classify(["tests/a/test_x.py"], frozenset({identity})) == ScopedRed("overlap", (identity,))


def test_different_selected_file_is_disjoint() -> None:
    assert classify(
        ["tests/b/test_y.py"],
        frozenset({"tests/a/test_x.py::test_one", "tests/a/test_z.py::test_two"}),
    ) == ScopedRed("disjoint", ())


@pytest.mark.parametrize("selection", [None, [], ["tests/a/test_x.py"]])
@pytest.mark.parametrize("red", [None, frozenset(), frozenset({"tests/a/test_x.py::test_one"})])
def test_unread_inputs_are_unknown_and_known_empty_sets_are_disjoint(
    selection: list[str] | None, red: frozenset[str] | None
) -> None:
    if selection is None or red is None:
        expected = ScopedRed("unknown", ())
    elif selection and red:
        expected = ScopedRed("overlap", ("tests/a/test_x.py::test_one",))
    else:
        expected = ScopedRed("disjoint", ())
    assert classify(selection, red) == expected


@pytest.mark.parametrize(
    "malformed",
    [
        "",
        "pytest fast lane",
        "tests/a/test_x.py",
        "tests/a/test_x.py::",
        "tests/a/test_x.py::   ",
        "test_x.py::test_one",
        "src/test_x.py::test_one",
        "other/tests/a/test_x.py::test_one",
        "/tests/a/test_x.py::test_one",
        "C:/tests/a/test_x.py::test_one",
        "./tests/a/test_x.py::test_one",
        "tests/../test_x.py::test_one",
        "tests/a/./test_x.py::test_one",
        "tests//test_x.py::test_one",
        "tests/a\\test_x.py::test_one",
        "tests/a/test_x.txt::test_one",
        "FAILED FAILED tests/a/test_x.py::test_one",
        "PASSED tests/a/test_x.py::test_one",
        "[chromium] tests/a/test_x.spec.ts:4:1",
        "not ok - tests/a/test_x.py::test_one",
        "svelte-check tests/a/test_x.py::test_one",
    ],
)
@pytest.mark.parametrize("selection", [[], ["tests/a/test_x.py"]])
@pytest.mark.parametrize("include_valid", [False, True])
def test_any_unclassifiable_identity_forces_unknown(malformed: str, selection: list[str], include_valid: bool) -> None:
    red = {malformed}
    if include_valid:
        red.add("tests/a/test_x.py::test_one")
    assert classify(selection, frozenset(red)) == ScopedRed("unknown", ())


def test_status_prefixes_and_parameterized_nodes_are_preserved_and_sorted() -> None:
    overlapping = (
        "ERROR tests/a/test_x.py::TestGroup::test_two[a b]",
        "FAILED tests/a/test_x.py::test_three[FAILED tests/other.py::test_x - text]",
        "tests/a/test_x.py::test_one",
    )
    red = frozenset((*reversed(overlapping), "tests/b/test_y.py::test_other"))
    assert classify(("tests/a/test_x.py",), red) == ScopedRed("overlap", overlapping)


@pytest.mark.parametrize("other_file", ["tests/a/test_x_extra.py", "tests/aa/test_x.py", "tests/a/test_x.py.extra.py"])
def test_file_matching_is_exact(other_file: str) -> None:
    assert classify(["tests/a/test_x.py"], frozenset({f"{other_file}::test_one"})) == ScopedRed("disjoint", ())


def test_generator_selection_and_duplicate_paths() -> None:
    identity = "tests/a/test_x.py::test_one"
    selection = (path for path in ["tests/a/test_x.py", "tests/a/test_x.py"])
    assert classify(selection, frozenset({identity})) == ScopedRed("overlap", (identity,))
    assert list(selection) == []


def test_input_containers_are_unchanged() -> None:
    selection = {"tests/a/test_x.py", "tests/b/test_y.py"}
    red = frozenset({"ERROR tests/a/test_x.py::test_one"})
    original_selection = selection.copy()
    original_red = red.copy()
    assert classify(selection, red).verdict == "overlap"
    assert selection == original_selection
    assert red == original_red
