"""Tests for :mod:`apps.adapters.path_nfc`."""

from __future__ import annotations

import unicodedata

import pytest

from apps.adapters import library_import
from apps.adapters.path_nfc import nfc


@pytest.mark.requirement("DJIMPORT-01")
def test_nfc_normalizes_nfd_path_segments() -> None:
    """[if] a path uses NFD combining accents [then] nfc returns NFC, [else stop]."""
    nfd = unicodedata.normalize("NFD", "/Music/Café/track.mp3")
    assert nfc(nfd) == unicodedata.normalize("NFC", "/Music/Café/track.mp3")


@pytest.mark.requirement("DJIMPORT-01")
def test_library_import_reexports_nfc() -> None:
    """[if] callers import nfc from library_import [then] it matches path_nfc.nfc, [else stop]."""
    sample = "/a/b"
    assert library_import.nfc is nfc
    assert library_import.nfc(sample) == nfc(sample)
