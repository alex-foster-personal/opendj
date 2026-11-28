"""Finding verdicts against the lines changed since the reviewed head.

[if] a finding's verdict says changed for an untouched line, unchanged for an added one, or unchanged with no baseline [then] review tooling misjudges what needs a blocking re-review, [else stop].
"""

from __future__ import annotations

import pytest

from scripts.review_changed_lines import changed_new_lines, finding_verdict

pytestmark = pytest.mark.requirement("REVIEW-15859")

HEAD = "a" * 40

DIFF = """diff --git a/apps/x.py b/apps/x.py
index 1111111..2222222 100644
--- a/apps/x.py
+++ b/apps/x.py
@@ -40,3 +40,4 @@ def f():
     a = 1
     b = 2
+    c = 3

     return a
@@ -90,2 +91,1 @@ def g():
-    gone = 1
     kept = 2
diff --git a/apps/new.py b/apps/new.py
new file mode 100644
--- /dev/null
+++ b/apps/new.py
@@ -0,0 +1,2 @@
+first = 1
+second = 2
diff --git a/apps/old.py b/apps/old.py
deleted file mode 100644
--- a/apps/old.py
+++ /dev/null
@@ -1,1 +0,0 @@
-old = 1
"""


def test_an_added_line_reads_changed() -> None:
    """[if] the diff from the reviewed head adds line 42 of apps/x.py and a finding targets apps/x.py:42 [then] the verdict is changed, [else stop]."""
    changed = changed_new_lines(DIFF)
    assert changed == {"apps/x.py": {42}, "apps/new.py": {1, 2}}
    assert finding_verdict("apps/x.py", 42, HEAD, changed) == "changed"
    assert finding_verdict("apps/new.py", 2, HEAD, changed) == "changed"


@pytest.mark.parametrize(
    ("path", "line"),
    [("apps/x.py", 10), ("apps/x.py", 41), ("apps/x.py", 91), ("apps/untouched.py", 42)],
    ids=["outside-hunks", "context-line", "line-after-a-deletion", "file-not-in-diff"],
)
def test_a_line_outside_the_added_lines_or_an_untouched_file_reads_unchanged(path: str, line: int) -> None:
    """[if] a finding targets a line outside every hunk's added lines or a file the diff does not touch [then] the verdict is unchanged, [else stop]."""
    assert finding_verdict(path, line, HEAD, changed_new_lines(DIFF)) == "unchanged"


def test_no_reviewed_head_or_no_diff_is_no_baseline_never_unchanged() -> None:
    """[if] reviewed_head is None or the diff could not be read [then] the verdict is no-baseline, never unchanged, [else stop]."""
    changed = changed_new_lines(DIFF)
    assert finding_verdict("apps/x.py", 10, None, changed) == "no-baseline"
    assert finding_verdict("apps/x.py", 42, None, changed) == "no-baseline"
    assert finding_verdict("apps/x.py", 10, HEAD, None) == "no-baseline"
    assert finding_verdict("apps/x.py", 42, HEAD, {}) == "unchanged"
