"""The public security-contact pointer stays present and reachable (shareable v1 section 8).

`private-path-redacted` item 11 and section 8 ask for a
visible security pointer: `SECURITY.md` names a private reporting route, and the
release-facing docs a reader lands on first link to it. Ownership metadata only.

Regression lines:
  - if SECURITY.md's "Reporting a vulnerability" section names no private route
    (GitHub private vulnerability reporting, a mailto: address or an advisory URL),
    then broken (a reporter has nowhere private to go)
  - if that route is deleted from the section, then the check below must fail
  - if README.md or CONTRIBUTING.md stops linking SECURITY.md, then broken
"""

from __future__ import annotations

import re
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
SECURITY = REPO / "SECURITY.md"
RELEASE_FACING = ("README.md", "CONTRIBUTING.md")

_SECTION = re.compile(r"^## Reporting a vulnerability\s*$(.*?)(?=^## |\Z)", re.MULTILINE | re.DOTALL)
_ROUTES = (
    re.compile(r"private vulnerability reporting", re.IGNORECASE),
    re.compile(r"mailto:[^\s)>]+@[^\s)>]+"),
    re.compile(r"https://github\.com/[^\s)]+/security/advisories[^\s)]*"),
)
_LINK = re.compile(r"\]\((?:\./)?SECURITY\.md\)")


def contact_routes(text: str) -> list[str]:
    """Every private reporting route named in the "Reporting a vulnerability" section."""
    section = _SECTION.search(text)
    assert section is not None, 'SECURITY.md has no "## Reporting a vulnerability" section'
    return [match.group(0) for route in _ROUTES for match in route.finditer(section.group(1))]


def test_security_policy_names_a_private_contact_route() -> None:
    """SECURITY.md's reporting section names at least one private route."""
    routes = contact_routes(SECURITY.read_text(encoding="utf-8"))
    assert routes, "SECURITY.md 'Reporting a vulnerability' names no private contact route"


def test_removing_the_contact_route_fails_the_check() -> None:
    """The check is not vacuous: the same file with its routes deleted has none."""
    text = SECURITY.read_text(encoding="utf-8")
    stripped = text
    for route in _ROUTES:
        stripped = route.sub("", stripped)
    assert contact_routes(text)
    assert contact_routes(stripped) == []


def test_release_facing_docs_link_the_security_policy() -> None:
    """README.md and CONTRIBUTING.md each link SECURITY.md, and the link resolves."""
    missing = [name for name in RELEASE_FACING if not _LINK.search((REPO / name).read_text(encoding="utf-8"))]
    assert missing == [], f"no link to SECURITY.md in: {', '.join(missing)}"
    assert SECURITY.is_file()
