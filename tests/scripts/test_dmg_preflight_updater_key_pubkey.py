"""dmg preflight item H: pubkey corruption must be refused by the pairing check.

[if] a pubkey with a corrupted body, algorithm tag, key id or base64 byte passes the updater-key check [then] broken, [else stop].

Split out of test_dmg_preflight_updater_key.py to keep it under the 600-line
file limit. Moved verbatim; the shared helpers live in dmg_updater_key_support.
"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest

from tests.scripts.dmg_updater_key_support import (
    PREFLIGHT,
    REPO,
    _generate_keypair,
    _report_line,
    _require_signer,
    _tree_with_pubkey,
)

pytestmark = pytest.mark.requirement("OPS-11")


def _mutate_pubkey_body(pubkey: str) -> str:
    """Same header, same key id, one flipped bit in the Ed25519 body.

    THE control for this check. A key-id comparison passes this happily, and
    the resulting build ships updates every installed copy rejects, so a
    pairing check that cannot fail here is not measuring pairing.
    """
    import base64

    raw = base64.b64decode(pubkey).decode()
    lines = raw.splitlines()
    idx = next(i for i, line in enumerate(lines) if not line.startswith("untrusted"))
    body = bytearray(base64.b64decode(lines[idx]))
    body[41] ^= 0xFF  # last byte of the 32-byte public key, id untouched
    lines[idx] = base64.b64encode(bytes(body)).decode()
    return base64.b64encode(("\n".join(lines) + "\n").encode()).decode()


def test_a_pubkey_that_cannot_verify_is_refused(tmp_path: Path) -> None:
    """Matching key ids are not proof of pairing.

    pub[2:10] is an 8-byte tag chosen at generation and copied into both
    files. It proves the artifacts CLAIM one identity; it does not prove the
    32-byte Ed25519 body can verify what the private key signs.

    Regression lines:
      - if a pubkey with the right id but a corrupted body passes then broken
      - if the intact pubkey from the same pair is refused then broken
    """
    _require_signer()
    private, pubkey = _generate_keypair(tmp_path)

    def run(pub: str, name: str) -> str:
        root = _tree_with_pubkey(tmp_path / name, pub)
        env = dict(os.environ)
        env["MDT_SHIP_UNSIGNED"] = "1"
        env["MDT_REPO_ROOT"] = str(root)
        env["TAURI_SIGNING_PRIVATE_KEY"] = private
        env["TAURI_SIGNING_PRIVATE_KEY_PASSWORD"] = ""
        proc = subprocess.run(
            [str(PREFLIGHT)],
            capture_output=True,
            text=True,
            timeout=600,
            check=False,
            env=env,
            cwd=REPO,
        )
        return proc.stdout + proc.stderr

    mutated = run(_mutate_pubkey_body(pubkey), "bad")
    if "could NOT be measured" in mutated or "did not complete" in mutated:
        pytest.skip(f"UNAVAILABLE: the Ed25519 verification could not run:\n{mutated}")
    assert "does NOT verify against that pubkey" in mutated, mutated
    assert "updater signing key" in _report_line(mutated), mutated

    # The control: the intact pubkey from the SAME pair must pass, or the
    # assertion above would hold for a check that refuses everything.
    intact = run(pubkey, "good")
    assert "VERIFIES against the compiled-in pubkey" in intact, intact


def _corrupt_pubkey_tag(pubkey: str) -> str:
    """Intact 32-byte body, corrupted 2-byte minisign algorithm tag.

    Verifying only the body would report OK here, while the real minisign
    parser compiled into the app rejects the tag and every client rejects
    every update.
    """
    import base64

    raw = base64.b64decode(pubkey).decode()
    lines = raw.splitlines()
    idx = next(i for i, line in enumerate(lines) if not line.startswith("untrusted"))
    body = bytearray(base64.b64decode(lines[idx]))
    body[0] = ord("X")  # tag only; id and key body untouched
    lines[idx] = base64.b64encode(bytes(body)).decode()
    return base64.b64encode(("\n".join(lines) + "\n").encode()).decode()


def test_an_invalid_minisign_algorithm_tag_is_refused(tmp_path: Path) -> None:
    """Reading a tag is not validating it.

    Regression lines:
      - if a pubkey with an intact body but a corrupted algorithm tag passes
        then broken
      - if the untouched pubkey from the same pair is refused then broken
    """
    _require_signer()
    private, pubkey = _generate_keypair(tmp_path)

    def run(pub: str, name: str) -> str:
        root = _tree_with_pubkey(tmp_path / name, pub)
        env = dict(os.environ)
        env["MDT_SHIP_UNSIGNED"] = "1"
        env["MDT_REPO_ROOT"] = str(root)
        env["TAURI_SIGNING_PRIVATE_KEY"] = private
        env["TAURI_SIGNING_PRIVATE_KEY_PASSWORD"] = ""
        proc = subprocess.run(
            [str(PREFLIGHT)],
            capture_output=True,
            text=True,
            timeout=600,
            check=False,
            env=env,
            cwd=REPO,
        )
        return proc.stdout + proc.stderr

    bad = run(_corrupt_pubkey_tag(pubkey), "badtag")
    if "could NOT be measured" in bad or "did not complete" in bad:
        pytest.skip(f"UNAVAILABLE: the Ed25519 verification could not run:\n{bad}")
    assert "algorithm tag is not one this format allows" in bad, bad
    assert "updater signing key" in _report_line(bad), bad

    # The control: the untouched pubkey from the SAME pair must pass.
    intact = run(pubkey, "goodtag")
    assert "VERIFIES against the compiled-in pubkey" in intact, intact


def _corrupt_pubkey_id(pubkey: str) -> str:
    """Intact tag and intact 32-byte body, mutated 8-byte key id.

    Raw Ed25519 ignores the key id, so verification alone passes this while
    the minisign-verify inside the app refuses the signature for the id
    mismatch. The mirror of _mutate_pubkey_body: one is why an id check is
    not enough, the other is why verification alone is not either.
    """
    import base64

    raw = base64.b64decode(pubkey).decode()
    lines = raw.splitlines()
    idx = next(i for i, line in enumerate(lines) if not line.startswith("untrusted"))
    body = bytearray(base64.b64decode(lines[idx]))
    body[2] ^= 0xFF  # first byte of the key id; tag and key body untouched
    lines[idx] = base64.b64encode(bytes(body)).decode()
    return base64.b64encode(("\n".join(lines) + "\n").encode()).decode()


def test_a_mismatched_minisign_key_id_is_refused(tmp_path: Path) -> None:
    """Verification alone is not enough either.

    Regression lines:
      - if a pubkey whose id differs from the signature's passes because the
        Ed25519 body still verifies then broken
      - if the untouched pubkey from the same pair is refused then broken
    """
    _require_signer()
    private, pubkey = _generate_keypair(tmp_path)

    def run(pub: str, name: str) -> str:
        root = _tree_with_pubkey(tmp_path / name, pub)
        env = dict(os.environ)
        env["MDT_SHIP_UNSIGNED"] = "1"
        env["MDT_REPO_ROOT"] = str(root)
        env["TAURI_SIGNING_PRIVATE_KEY"] = private
        env["TAURI_SIGNING_PRIVATE_KEY_PASSWORD"] = ""
        proc = subprocess.run(
            [str(PREFLIGHT)],
            capture_output=True,
            text=True,
            timeout=600,
            check=False,
            env=env,
            cwd=REPO,
        )
        return proc.stdout + proc.stderr

    bad = run(_corrupt_pubkey_id(pubkey), "badid")
    if "could NOT be measured" in bad or "did not complete" in bad:
        pytest.skip(f"UNAVAILABLE: the Ed25519 verification could not run:\n{bad}")
    assert "minisign key ids disagree" in bad, bad
    assert "updater signing key" in _report_line(bad), bad

    intact = run(pubkey, "goodid")
    assert "VERIFIES against the compiled-in pubkey" in intact, intact


def _stray_base64_byte(pubkey: str) -> str:
    """A byte outside the base64 alphabet in the inner payload line.

    Lenient base64 DISCARDS it and decodes to the identical 42 bytes, so
    every byte-level check above passes. The strict minisign parser in the
    app rejects the string outright, so the gate would be green while the
    updater is broken for everyone.
    """
    import base64

    raw = base64.b64decode(pubkey).decode()
    lines = raw.splitlines()
    idx = next(i for i, line in enumerate(lines) if not line.startswith("untrusted"))
    lines[idx] = lines[idx][:10] + "!" + lines[idx][10:]
    return base64.b64encode(("\n".join(lines) + "\n").encode()).decode()


def test_a_pubkey_with_non_base64_bytes_is_refused(tmp_path: Path) -> None:
    """Decoding leniently is not validating.

    Regression lines:
      - if a pubkey carrying a stray non-base64 byte passes because the
        decoder silently dropped it then broken
      - if the untouched pubkey from the same pair is refused then broken
    """
    _require_signer()
    private, pubkey = _generate_keypair(tmp_path)
    # The premise, measured: the stray byte really does decode to the same key,
    # so nothing downstream of the decode could catch it.
    import base64

    def payload(pub: str) -> bytes:
        raw = base64.b64decode(pub).decode()
        line = next(x for x in raw.splitlines() if not x.startswith("untrusted"))
        return base64.b64decode(line)

    assert payload(_stray_base64_byte(pubkey)) == payload(pubkey), "premise: lenient decoding hides the stray byte"

    def run(pub: str, name: str) -> str:
        root = _tree_with_pubkey(tmp_path / name, pub)
        env = dict(os.environ)
        env["MDT_SHIP_UNSIGNED"] = "1"
        env["MDT_REPO_ROOT"] = str(root)
        env["TAURI_SIGNING_PRIVATE_KEY"] = private
        env["TAURI_SIGNING_PRIVATE_KEY_PASSWORD"] = ""
        proc = subprocess.run(
            [str(PREFLIGHT)],
            capture_output=True,
            text=True,
            timeout=600,
            check=False,
            env=env,
            cwd=REPO,
        )
        return proc.stdout + proc.stderr

    bad = run(_stray_base64_byte(pubkey), "stray")
    if "could NOT be measured" in bad or "did not complete" in bad:
        pytest.skip(f"UNAVAILABLE: the Ed25519 verification could not run:\n{bad}")
    assert "not strict base64" in bad, bad
    assert "updater signing key" in _report_line(bad), bad

    intact = run(pubkey, "goodb64")
    assert "VERIFIES against the compiled-in pubkey" in intact, intact
