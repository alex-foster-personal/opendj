"""JEV pre-push reads requirement ids added in requirements.d fragments (#11786 item 3).

[if] a fragment's new id is not read, or a README edit or removed line reads as one [then] fragment PRs skip or misfire JEV, [else stop].
"""

from __future__ import annotations

import pytest

from scripts.jev_pre_push import touched_requirement_ids

pytestmark = pytest.mark.requirement("REQHYG-15927")

NEW_FRAGMENT = """diff --git a/.planning/requirements.d/SET-15000.md b/.planning/requirements.d/SET-15000.md
new file mode 100644
--- /dev/null
+++ b/.planning/requirements.d/SET-15000.md
@@ -0,0 +1,4 @@
+## v1 Requirements
+
+### Sets (SET)
+- [ ] **SET-15000** (issue #1): a set does a thing.
"""

README_EDIT = """diff --git a/.planning/requirements.d/README.md b/.planning/requirements.d/README.md
--- a/.planning/requirements.d/README.md
+++ b/.planning/requirements.d/README.md
@@ -1,1 +1,2 @@
 # Fragments
+- [ ] **DOC-15001** an example line in the README.
"""

REMOVED_LINE = """diff --git a/.planning/requirements.d/SET-14000.md b/.planning/requirements.d/SET-14000.md
--- a/.planning/requirements.d/SET-14000.md
+++ b/.planning/requirements.d/SET-14000.md
@@ -1,2 +1,1 @@
 ### Sets (SET)
-- [ ] **SET-14000** (issue #2): gone.
"""

REQUIREMENTS_ADD = """diff --git a/.planning/REQUIREMENTS.md b/.planning/REQUIREMENTS.md
--- a/.planning/REQUIREMENTS.md
+++ b/.planning/REQUIREMENTS.md
@@ -10,1 +10,2 @@
 ### Guard (GUARD)
+- [ ] **GUARD-9001** a guard.
"""


def test_an_id_added_in_a_new_fragment_is_read() -> None:
    """[if] a diff adds requirements.d/SET-15000.md with a SET-15000 bullet [then] touched_requirement_ids returns SET-15000, [else stop]."""
    assert touched_requirement_ids(NEW_FRAGMENT) == {"SET-15000"}


def test_a_readme_edit_or_a_removed_fragment_line_reads_no_id() -> None:
    """[if] a diff only edits requirements.d/README.md, or removes a fragment line [then] it returns no id, [else stop]."""
    assert touched_requirement_ids(README_EDIT) == set()
    assert touched_requirement_ids(REMOVED_LINE) == set()


def test_ids_in_requirements_md_and_a_fragment_are_both_read() -> None:
    """[if] a diff adds ids in both REQUIREMENTS.md and a fragment [then] both ids are returned, [else stop]."""
    assert touched_requirement_ids(REQUIREMENTS_ADD + NEW_FRAGMENT) == {"GUARD-9001", "SET-15000"}
