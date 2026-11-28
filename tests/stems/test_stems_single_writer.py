"""Pin the single stems publisher and non-FLAC codec defaults (issue #15366 / #11443).

[if] a module outside ``bundle_lock`` lands bytes in a product stems root without the publisher [then] fail, [else stop].
[if] ``flac`` becomes the default ``stem_ext`` / ``DEFAULT_STEM_CODEC`` at a pinned site [then] fail, [else stop].
"""

from __future__ import annotations

import ast
from dataclasses import dataclass
from pathlib import Path

import pytest

pytestmark = pytest.mark.requirement("STEM-75")

ROOT = Path(__file__).resolve().parents[2]
PUBLISHER = ROOT / "apps" / "stems" / "bundle_lock.py"
SCAN_ROOTS = (ROOT / "apps", ROOT / "scripts")

# The publisher alone may rename or copy stem bundles into place.
GRANDFATHERED_STEM_ROOT_LANDINGS: frozenset[str] = frozenset(
    {
        "apps/stems/recompress_encode.py",
        "apps/lyrics/register_stems.py",
        "apps/cloud/stem_bundles.py",
        "apps/cloud/offload.py",
        "apps/stems/recompress.py",
    }
)

# Byte-copy maintenance mirrors: they must not gain bundle landing or codec policy.
BYTE_COPY_MAINTENANCE_SCRIPTS: frozenset[str] = frozenset(
    {
        "scripts/farm_stem_encode.py",
    }
)

PINNED_DEFAULT_SITES = (
    ROOT / "apps" / "stems" / "bundle_publish.py",
    ROOT / "apps" / "stems" / "relay/client.py",
    ROOT / "scripts" / "modal_vocal_farm.py",
)

_DEST_STAGING_MARKERS = (
    "staging",
    "tmp",
    "snapshot",
    "work",
    "claimed",
    "backup",
    "old",
    ".reencode",
    "swap",
    "publish",
    "evict",
)


@dataclass(frozen=True)
class LandingCall:
    rel: str
    lineno: int
    detail: str


def _rel(path: Path) -> str:
    return path.relative_to(ROOT).as_posix()


def _py_files() -> list[Path]:
    files: list[Path] = []
    for root in SCAN_ROOTS:
        if not root.is_dir():
            continue
        for path in root.rglob("*.py"):
            if path == PUBLISHER or "/__pycache__/" in path.as_posix():
                continue
            files.append(path)
    return sorted(files)


def _arg_text(source: str, node: ast.expr) -> str:
    return ast.get_source_segment(source, node) or ""


def _dest_looks_like_live_bundle(dest: str) -> bool:
    if not any(marker in dest for marker in ("bundle", "out_dir", "stems_root", "stems/")):
        return False
    lowered = dest.lower()
    return not any(marker in lowered for marker in _DEST_STAGING_MARKERS)


def _landing_calls(path: Path) -> list[LandingCall]:
    source = path.read_text(encoding="utf-8")
    tree = ast.parse(source)
    rel = _rel(path)
    found: list[LandingCall] = []

    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        if (
            isinstance(node.func, ast.Attribute)
            and isinstance(node.func.value, ast.Name)
            and node.func.value.id == "os"
            and node.func.attr == "rename"
            and len(node.args) >= 2
        ):
            dest = _arg_text(source, node.args[1])
            if _dest_looks_like_live_bundle(dest):
                found.append(LandingCall(rel, node.lineno, f"os.rename(..., {dest})"))
            continue
        if isinstance(node.func, ast.Attribute) and node.func.attr == "rename" and node.args:
            dest = _arg_text(source, node.args[0])
            if _dest_looks_like_live_bundle(dest):
                found.append(LandingCall(rel, node.lineno, f".rename({dest})"))
            continue
        if isinstance(node.func, ast.Attribute) and node.func.attr in {"copytree", "copy2"} and node.args:
            dest = _arg_text(source, node.args[-1])
            if _dest_looks_like_live_bundle(dest):
                found.append(LandingCall(rel, node.lineno, f".{node.func.attr}(..., {dest})"))
            continue
    return found


def _stem_root_landings() -> list[LandingCall]:
    landings: list[LandingCall] = []
    for path in _py_files():
        rel = _rel(path)
        if rel in BYTE_COPY_MAINTENANCE_SCRIPTS:
            continue
        if rel in GRANDFATHERED_STEM_ROOT_LANDINGS:
            continue
        landings.extend(_landing_calls(path))
    return landings


def _assigned_name(node: ast.stmt) -> str | None:
    if isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
        return node.target.id
    if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
        return node.targets[0].id
    return None


def _literal_string(node: ast.expr | None) -> str | None:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    return None


def test_only_grandfathered_modules_land_stems_outside_the_publisher() -> None:
    """[if] a new module renames or copies into a live bundle path [then] it must use ``bundle_lock``, [else stop]."""
    landings = _stem_root_landings()
    assert not landings, "direct stem-root landings outside bundle_lock: " + ", ".join(
        f"{item.rel}:{item.lineno} {item.detail}" for item in landings
    )


def test_byte_copy_maintenance_scripts_do_not_land_bundles() -> None:
    """[if] a maintenance mirror starts publishing bundles [then] fail, [else stop]."""
    for rel in BYTE_COPY_MAINTENANCE_SCRIPTS:
        path = ROOT / rel
        assert not _landing_calls(path), f"{rel} is a byte-copy maintenance script and must not land stem bundles"


def test_bundle_publish_keeps_by_source_not_a_flac_default() -> None:
    """[if] bundle_publish defaults the codec to flac [then] fail, [else stop]."""
    path = PINNED_DEFAULT_SITES[0]
    tree = ast.parse(path.read_text(encoding="utf-8"))
    for node in tree.body:
        name = _assigned_name(node)
        if name == "DEFAULT_STEM_CODEC":
            assert _literal_string(getattr(node, "value", None)) != "flac"
        if name == "STEM_CODEC_BY_SOURCE":
            assert _literal_string(getattr(node, "value", None)) == "by-source"


def test_relay_client_derives_stem_ext_from_the_reported_codec() -> None:
    """[if] relay/client hard-codes stem_ext to flac [then] fail, [else stop]."""
    source = PINNED_DEFAULT_SITES[1].read_text(encoding="utf-8")
    tree = ast.parse(source)
    assigns = [
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.Assign)
        and len(node.targets) == 1
        and isinstance(node.targets[0], ast.Name)
        and node.targets[0].id == "stem_ext"
    ]
    assert assigns, "relay/client lost its stem_ext assignment"
    for node in assigns:
        rhs = ast.get_source_segment(source, node.value) or ""
        assert rhs == "api.STEM_CODEC_FILES[codec][0]", f"unexpected stem_ext default: {rhs}"


def test_farm_default_stem_codec_stays_by_source() -> None:
    """[if] modal_vocal_farm defaults to flac [then] fail, [else stop]."""
    path = PINNED_DEFAULT_SITES[2]
    tree = ast.parse(path.read_text(encoding="utf-8"))
    default = next(
        node for node in tree.body if _assigned_name(node) == "DEFAULT_STEM_CODEC" and isinstance(node, ast.AnnAssign)
    )
    value = default.value
    assert isinstance(value, ast.Name) and value.id == "STEM_CODEC_BY_SOURCE"
