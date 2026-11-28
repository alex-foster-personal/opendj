"""Shared fixtures for rekordbox XML reader tests (issue #11019 split)."""

from __future__ import annotations

from pathlib import Path
from xml.etree import ElementTree as ET

import pytest

from apps.adapters.rekordbox_xml import read_rekordbox_xml

TESTS_ROOT = Path(__file__).resolve().parents[2]
MINIMAL_TRACK_XML = TESTS_ROOT / "fixtures" / "rekordbox_xml" / "minimal.xml"

XML = """<?xml version="1.0" encoding="UTF-8"?>
<DJ_PLAYLISTS Version="1.0.0">
  <PRODUCT Name="Lexicon" Version="1.11" Company="Lexicon"/>
  <COLLECTION Entries="3">
    <TRACK TrackID="11" Name="Invented Tune" Artist="Invented Artist" Album="Invented LP"
           TotalTime="242" AverageBpm="128.00" Tonality="Am" Rating="204" PlayCount="7"
           Comments="peak time" Colour="0xFF007F"
           Location="file://localhost/Volumes/Invented%20DJ/Invented%20Tune.mp3">
      <TEMPO Inizio="0.025" Bpm="128.00" Metro="4/4" Battito="1"/>
      <POSITION_MARK Name="Drop" Type="0" Start="32.000" Num="2" Red="40" Green="226" Blue="20"/>
      <POSITION_MARK Name="" Type="0" Start="1.000" Num="-1"/>
      <POSITION_MARK Name="Roll" Type="4" Start="64.000" End="68.000" Num="-1"/>
    </TRACK>
    <TRACK TrackID="12" Name="Invented Two" Location="file://localhost/C:/Music/two.mp3"/>
    <TRACK TrackID="13" Name="Invented Stream" Location="tidal:tracks:1"/>
  </COLLECTION>
  <PLAYLISTS>
    <NODE Type="0" Name="ROOT" Count="2">
      <NODE Type="0" Name="Gigs" Count="1">
        <NODE Name="Invented Friday" Type="1" KeyType="0" Entries="2">
          <TRACK Key="12"/><TRACK Key="11"/>
        </NODE>
      </NODE>
      <NODE Name="By Path" Type="1" KeyType="1" Entries="1">
        <TRACK Key="file://localhost/Volumes/Invented%20DJ/Invented%20Tune.mp3"/>
      </NODE>
    </NODE>
  </PLAYLISTS>
</DJ_PLAYLISTS>
"""


@pytest.fixture
def parsed(tmp_path: Path):
    path = tmp_path / "rekordbox.xml"
    path.write_text(XML)
    return read_rekordbox_xml(path)


def _one_track(tmp_path: Path, attrs: str, marks: str = "") -> Path:
    path = tmp_path / "one.xml"
    path.write_text(
        '<DJ_PLAYLISTS Version="1.0.0"><COLLECTION Entries="1">'
        f'<TRACK TrackID="7" Name="Invented" Location="file://localhost/Volumes/Invented/a.mp3" {attrs}>{marks}</TRACK>'
        "</COLLECTION></DJ_PLAYLISTS>"
    )
    return path


def _playlists(tmp_path: Path, nodes: str) -> Path:
    path = tmp_path / "lists.xml"
    root_count = len(ET.fromstring(f"<R>{nodes}</R>"))
    path.write_text(
        '<DJ_PLAYLISTS Version="1.0.0"><COLLECTION Entries="0"/>'
        f'<PLAYLISTS><NODE Type="0" Name="ROOT" Count="{root_count}">{nodes}</NODE></PLAYLISTS></DJ_PLAYLISTS>'
    )
    return path
