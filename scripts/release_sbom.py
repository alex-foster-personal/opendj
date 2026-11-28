"""CycloneDX release SBOM pinned to the exact source revision (issue #12950).

The inventory comes from a frozen lockfile and must name both the git commit that
released it and a machine locator for every locked package. Generation and validation
are stdlib-only: no index lookups, no package imports.

Usage::

    python -m scripts.release_sbom generate --revision <sha> [--lock uv.lock] [--out sbom.json]
    python -m scripts.release_sbom validate <sbom.json>

Requirements (mini-PRD)
- [if] ``generate`` runs with a full 40-character git revision [then] the document
  records ``opendj:source-revision`` and ``opendj:inventory-source`` and every
  component carries a ``purl``, [else stop]
- [if] ``generate`` runs without a revision [then] exit 1, never write an SBOM,
  [else stop]
- [if] ``validate`` sees a document without ``opendj:source-revision`` or with a
  package missing ``purl`` [then] exit 1 naming each gap, [else stop]
- [if] the lockfile is missing or does not parse [then] exit 2 UNKNOWN, never 0,
  [else stop]
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
import tomllib
from pathlib import Path
from urllib.parse import quote

from packaging.utils import canonicalize_name

REPO_ROOT = Path(__file__).resolve().parents[1]
SOURCE_REVISION_PROP = "opendj:source-revision"
INVENTORY_SOURCE_PROP = "opendj:inventory-source"
_SHA_RE = re.compile(r"^[0-9a-f]{40}$")

EXIT_OK = 0
EXIT_FINDINGS = 1
EXIT_UNKNOWN = 2

_LOCAL_SOURCE_KEYS = frozenset({"editable", "virtual", "directory", "path"})


class Unmeasurable(Exception):
    """The SBOM could not be built or checked; never read as a pass."""


def _inventory_source(lock_path: Path) -> str:
    digest = hashlib.sha256(lock_path.read_bytes()).hexdigest()
    return f"{lock_path.name}#sha256={digest}"


def _pypi_purl(name: str, version: str) -> str:
    canonical = canonicalize_name(name)
    return f"pkg:pypi/{quote(canonical, safe='')}@{quote(version, safe='')}"


def _component_locator(name: str, version: str, source: dict[str, object]) -> str:
    if "registry" in source:
        return _pypi_purl(name, version)
    if "git" in source:
        url = str(source["git"])
        ref = str(source.get("rev") or source.get("tag") or source.get("branch") or "")
        if not ref:
            raise Unmeasurable(f"{name}: git source has no rev, tag or branch")
        base = _pypi_purl(name, version)
        return f"{base}?vcs_url={quote(url, safe='')}&vcs_ref={quote(ref, safe='')}"
    if "url" in source:
        return f"pkg:generic/{quote(canonicalize_name(name), safe='')}@{quote(version, safe='')}#download_url={quote(str(source['url']), safe='')}"
    if any(key in source for key in _LOCAL_SOURCE_KEYS):
        subpath = str(
            source.get("editable") or source.get("virtual") or source.get("directory") or source.get("path") or "."
        )
        return f"pkg:generic/{quote(canonicalize_name(name), safe='')}@{quote(version, safe='')}#path={quote(subpath, safe='')}"
    raise Unmeasurable(f"{name}: unsupported lock source {source!r}")


def _read_lock(lock_path: Path) -> list[dict[str, object]]:
    if not lock_path.is_file():
        raise Unmeasurable(f"missing lockfile: {lock_path}")
    try:
        data = tomllib.loads(lock_path.read_text(encoding="utf-8"))
    except tomllib.TOMLDecodeError as exc:
        raise Unmeasurable(f"{lock_path}: does not parse ({exc})") from exc
    packages = data.get("package")
    if not isinstance(packages, list):
        raise Unmeasurable(f"{lock_path}: package list missing or not a list")
    return [entry for entry in packages if isinstance(entry, dict)]


def build_document(*, revision: str, lock_path: Path) -> dict[str, object]:
    """Build a CycloneDX 1.5 document from ``lock_path`` and ``revision``."""
    if not revision or not _SHA_RE.fullmatch(revision):
        raise ValueError(f"source revision must be a full 40-character git sha, got {revision!r}")
    entries = _read_lock(lock_path)
    root = next(
        (
            entry
            for entry in entries
            if isinstance(entry.get("source"), dict) and _LOCAL_SOURCE_KEYS & entry["source"].keys()
        ),
        None,
    )
    components: list[dict[str, object]] = []
    for entry in entries:
        name = str(entry.get("name") or "")
        version = str(entry.get("version") or "")
        source = entry.get("source")
        if not name or not isinstance(source, dict):
            raise Unmeasurable(f"{lock_path}: package entry missing name or source")
        if set(source) & _LOCAL_SOURCE_KEYS and entry is root:
            continue
        locator = _component_locator(name, version, source)
        components.append({"type": "library", "name": name, "version": version, "purl": locator})
    metadata_component: dict[str, object] | None = None
    if root is not None:
        root_name = str(root["name"])
        root_version = str(root.get("version") or "")
        root_source = root["source"]
        if isinstance(root_source, dict):
            metadata_component = {
                "type": "application",
                "name": root_name,
                "version": root_version,
                "purl": _component_locator(root_name, root_version, root_source),
            }
    return {
        "bomFormat": "CycloneDX",
        "specVersion": "1.5",
        "version": 1,
        "metadata": {
            "component": metadata_component,
            "properties": [
                {"name": SOURCE_REVISION_PROP, "value": revision},
                {"name": INVENTORY_SOURCE_PROP, "value": _inventory_source(lock_path)},
            ],
        },
        "components": components,
    }


def _property_map(doc: dict[str, object]) -> dict[str, str]:
    metadata = doc.get("metadata")
    if not isinstance(metadata, dict):
        return {}
    props = metadata.get("properties")
    if not isinstance(props, list):
        return {}
    out: dict[str, str] = {}
    for item in props:
        if isinstance(item, dict) and isinstance(item.get("name"), str) and isinstance(item.get("value"), str):
            out[item["name"]] = item["value"]
    return out


def validate_document(doc: dict[str, object]) -> list[str]:
    """Every identity gap in ``doc``; empty means the SBOM is attached to its source."""
    problems: list[str] = []
    props = _property_map(doc)
    revision = props.get(SOURCE_REVISION_PROP)
    if not revision:
        problems.append(f"missing metadata property {SOURCE_REVISION_PROP}")
    elif not _SHA_RE.fullmatch(revision):
        problems.append(f"{SOURCE_REVISION_PROP}={revision!r} is not a full git sha")
    if not props.get(INVENTORY_SOURCE_PROP):
        problems.append(f"missing metadata property {INVENTORY_SOURCE_PROP}")
    metadata = doc.get("metadata")
    if isinstance(metadata, dict):
        component = metadata.get("component")
        if isinstance(component, dict) and not component.get("purl"):
            problems.append(f"metadata component {component.get('name')!r} lacks purl source locator")
    components = doc.get("components")
    if not isinstance(components, list):
        problems.append("components is missing or not a list")
        return problems
    for component in components:
        if not isinstance(component, dict):
            problems.append(f"component entry is not an object: {component!r}")
            continue
        if not component.get("purl"):
            problems.append(f"component {component.get('name')!r} lacks purl source locator")
    return problems


def _emit_findings(problems: list[str]) -> int:
    for problem in problems:
        print(f"[ERROR] {problem}", file=sys.stderr)
    return EXIT_FINDINGS if problems else EXIT_OK


def _cmd_generate(revision: str, lock_path: Path, out: Path | None) -> int:
    try:
        doc = build_document(revision=revision, lock_path=lock_path)
    except ValueError as exc:
        print(f"[ERROR] {exc}", file=sys.stderr)
        return EXIT_FINDINGS
    except Unmeasurable as exc:
        print(f"[ERROR] UNKNOWN, could not measure: {exc}", file=sys.stderr)
        return EXIT_UNKNOWN
    code = _emit_findings(validate_document(doc))
    if code != EXIT_OK:
        return code
    payload = json.dumps(doc, indent=2, sort_keys=True) + "\n"
    if out:
        out.write_text(payload, encoding="utf-8")
        print(f"[OK] wrote {out}")
    else:
        sys.stdout.write(payload)
    return EXIT_OK


def _load_json_document(path: Path) -> dict[str, object]:
    if not path.is_file():
        raise Unmeasurable(f"missing {path}")
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise Unmeasurable(f"{path} ({exc})") from exc
    if not isinstance(doc, dict):
        raise Unmeasurable(f"{path}: root is not an object")
    return doc


def _cmd_validate(path: Path) -> int:
    try:
        doc = _load_json_document(path)
    except Unmeasurable as exc:
        print(f"[ERROR] UNKNOWN, could not measure: {exc}", file=sys.stderr)
        return EXIT_UNKNOWN
    code = _emit_findings(validate_document(doc))
    if code == EXIT_OK:
        print(f"[OK] {path} records source revision and package locators")
    return code


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    sub = parser.add_subparsers(dest="command", required=True)

    generate = sub.add_parser("generate", help="write a release SBOM from a lockfile")
    generate.add_argument("--revision", required=True, help="full 40-character git commit sha")
    generate.add_argument("--lock", type=Path, default=REPO_ROOT / "uv.lock", help="lockfile path (default: uv.lock)")
    generate.add_argument("--out", type=Path, help="write JSON here (default: stdout)")

    validate = sub.add_parser("validate", help="verify SBOM identity metadata")
    validate.add_argument("path", type=Path, help="CycloneDX JSON file")

    args = parser.parse_args(argv)
    if args.command == "generate":
        return _cmd_generate(args.revision, args.lock, args.out)
    if args.command == "validate":
        return _cmd_validate(args.path)
    raise AssertionError(f"unhandled command {args.command}")


if __name__ == "__main__":
    sys.exit(main())
