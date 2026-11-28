"""SYNC-12986/SYNC-16047: ratings apply records per-decision write provenance.

[if] a live ratings run completes [then] every diff row has a provenance record, [else stop].
[if] a ratings safety abort stops a live run [then] unattempted writes are identified, [else stop].
"""

from __future__ import annotations

import json
import re
import sqlite3
from dataclasses import asdict
from pathlib import Path
from typing import Any

import pytest

from apps.audit.sync_diff import DiffRow, write_diff_csv
from apps.shared.djay_db import extract_rating_from_tsaf
from apps.sync import apply_ratings
from apps.sync.apply_ratings import _row_provenance, live_run
from apps.sync.diff_csv import load_diff_rows, match_provenance
from apps.sync.djay_sync_service import unmatched_rating_rows
from apps.sync.safety import SafetyAbort

# Live-write mechanics against tmp fixtures only (never a real rb target).
pytestmark = [
    pytest.mark.requirement("SYNC-12986"),
    pytest.mark.requirement("SYNC-16047"),
    pytest.mark.rekordbox_writeback,
]


class _Content:
    """Duck-typed stand-in for a pyrekordbox ``DjmdContent`` row."""

    def __init__(self, rating: int = 0) -> None:
        self.Rating = rating


class _Query:
    """Duck-typed ``.one()`` wrapper over a single content row."""

    def __init__(self, value: _Content | None) -> None:
        self._value = value

    def one(self) -> _Content:
        """Return the row or raise like pyrekordbox does when absent."""
        if self._value is None:
            raise LookupError("not found")
        return self._value


class _RBDB:
    """Minimal ``open_db``-compatible stub that stores ratings in memory."""

    def __init__(self, contents: dict[str, _Content], *, drop_on_commit: str = "") -> None:
        self._contents = contents
        self._drop_on_commit = drop_on_commit
        self.commits = 0
        self.rollbacks = 0

    def get_content(self, *, ID: str) -> _Query:
        """Look up one content row by id."""
        return _Query(self._contents.get(str(ID)))

    def commit(self) -> None:
        """Count one commit and optionally simulate a post-commit mismatch."""
        self.commits += 1
        if self._drop_on_commit:
            self._contents[self._drop_on_commit].Rating = 0

    def rollback(self) -> None:
        """Confirm a staged batch rollback."""
        self.rollbacks += 1

    def close(self) -> None:
        """Accept a close (no-op)."""


class _NonTTY:
    """Make safety verification aborts deterministic under pytest capture."""

    def isatty(self) -> bool:
        return False


def _open_test_gates(monkeypatch: pytest.MonkeyPatch) -> None:
    """Open process/iCloud rails and force the noninteractive abort branch."""
    monkeypatch.setattr("apps.sync.safety._is_running", lambda _name: False)
    monkeypatch.setattr("apps.sync.safety.assert_icloud_quiesced", lambda *_a, **_k: None)
    monkeypatch.setattr("apps.sync.safety.sys.stdin", _NonTTY())
    monkeypatch.setattr(
        "apps.shared.rekordbox_db.open_db",
        lambda _path: _RBDB(
            {
                **{f"rb-{index}": _Content(1) for index in range(4)},
                "1": _Content(0),
                "2": _Content(0),
                "3": _Content(0),
                "same": _Content(0),
                "rb-write": _Content(1),
                "rb-djay": _Content(4),
                "rb-comment": _Content(1),
                "djay-target": _Content(0),
            }
        ),
    )
    monkeypatch.setattr("apps.sync.apply_ratings._read_djay_rating", lambda _path, _uuid: 0)


def _rows() -> list[dict[str, str]]:
    """Return one ISRC write, one lower-confidence write and one conflict row."""
    return [
        {
            "rb_content_id": "10",
            "djay_uuid": "u-10",
            "field": "rating",
            "rb_value": "0",
            "djay_value": "5",
            "resolution": "accept_djay",
            "action_hint": "write djay -> RB",
            "match_confidence": "0.95",
            "match_signals": "isrc_exact|duration|title_artist",
        },
        {
            "rb_content_id": "20",
            "djay_uuid": "u-20",
            "field": "rating",
            "rb_value": "4",
            "djay_value": "0",
            "resolution": "accept_rb",
            "action_hint": "write RB -> djay",
            "match_confidence": "0.72",
            "match_signals": "duration|title_artist|bpm",
        },
        {
            "rb_content_id": "30",
            "djay_uuid": "u-30",
            "field": "rating",
            "rb_value": "3",
            "djay_value": "5",
            "resolution": "conflict",
            "action_hint": "manual review",
            "match_confidence": "0.90",
            "match_signals": "isrc_exact|duration|title_artist",
        },
    ]


def _run(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, prefer: str = "rb") -> dict[str, Any]:
    """Run live_run over the fixture rows under ``prefer`` and return the parsed artifact."""
    rb_db = tmp_path / "master.db"
    rb_db.write_bytes(b"rb")
    djay_db = _make_djay_db(
        tmp_path,
        {row["djay_uuid"]: _tsaf_blob(int(row["djay_value"])) for row in _rows()},
    )
    real_read_djay_rating = apply_ratings._read_djay_rating
    _open_test_gates(monkeypatch)
    monkeypatch.setattr(
        "apps.sync.apply_ratings._read_djay_rating",
        real_read_djay_rating,
    )
    monkeypatch.setattr(
        "apps.shared.rekordbox_db.open_db",
        lambda _p: _RBDB({"10": _Content(0), "20": _Content(4), "30": _Content(3)}),
    )
    monkeypatch.setattr("apps.sync.apply_ratings._verify_djay_rating", lambda _p, _u, _r: True)
    out = tmp_path / "ratings-apply-result.json"
    assert (
        live_run(
            _rows(),
            flag_ok=True,
            rb_db_path=rb_db,
            djay_db_path=djay_db,
            prefer=prefer,
            provenance_out=out,
        )
        == 0
    )
    return json.loads(out.read_text(encoding="utf-8"))


def test_isrc_exact_write_records_provenance(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """An exact-ISRC write records policy, confidence and planned ratings."""
    artifact = _run(tmp_path, monkeypatch)
    assert artifact["kind"] == "ratings-apply-result"
    assert artifact["prefer"] == "rb"
    rec = artifact["decisions"][0]
    assert rec["decision"] == "write"
    assert rec["resolution"] == "accept_djay"
    assert rec["match_method"] == "isrc_exact"
    assert rec["match_confidence"] == pytest.approx(0.95)
    assert (rec["source"], rec["target"]) == ("djay", "rekordbox")
    assert rec["source_rating"] == 5
    assert rec["target_rating_before"] == 0
    assert rec["planned_target_rating"] == 5
    assert rec["rb_value_raw"] == "0"
    assert rec["djay_value_raw"] == "5"
    assert rec["written"] is True
    assert rec["execution_status"] == "verified"
    assert rec["execution_reason"] == ""
    assert all(
        decision["execution_status"] == "verified" and decision["written"] is True
        for decision in artifact["decisions"]
        if decision["decision"] == "write"
    )
    assert artifact["aborted"] is False
    assert artifact["abort_reason"] is None


def test_lower_confidence_write_records_provenance(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A permitted lower-confidence write is labelled as such, not as ISRC."""
    rec = _run(tmp_path, monkeypatch)["decisions"][1]
    assert rec["decision"] == "write"
    assert rec["match_method"] == "lower_confidence"
    assert rec["match_confidence"] == pytest.approx(0.72)
    assert rec["match_signals"] == ["duration", "title_artist", "bpm"]
    assert (rec["source"], rec["target"]) == ("rekordbox", "djay")
    assert rec["rb_value_raw"] == "4"
    assert rec["djay_value_raw"] == "0"
    assert rec["planned_target_rating"] == 4
    assert rec["written"] is True


def test_conflict_row_records_refusal(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A conflict row no policy settles is recorded as refused with both side ratings and no plan."""
    artifact = _run(tmp_path, monkeypatch, prefer="newest")
    assert artifact["prefer"] == "newest"
    rec = artifact["decisions"][2]
    assert rec["decision"] == "refused_conflict"
    assert rec["rb_rating"] == 3
    assert rec["djay_rating"] == 5
    assert rec["rb_value_raw"] == "3"
    assert rec["djay_value_raw"] == "5"
    assert rec["planned_target_rating"] is None
    assert "written" not in rec
    assert artifact["written"] == {"rekordbox": 1, "djay": 1}


def test_conflict_row_settled_by_prefer_records_the_write(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A conflict row ``--prefer rb`` settles (SYNC-12980) is recorded as the write it was."""
    artifact = _run(tmp_path, monkeypatch, prefer="rb")
    rec = artifact["decisions"][2]
    assert rec["decision"] == "write"
    assert rec["resolution"] == "conflict"
    assert (rec["source"], rec["target"]) == ("rekordbox", "djay")
    assert rec["source_rating"] == 3
    assert rec["target_rating_before"] == 5
    assert rec["planned_target_rating"] == 3
    assert rec["written"] is True
    assert artifact["written"] == {"rekordbox": 1, "djay": 2}


def test_non_rating_row_is_recorded_as_skipped(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A diff row for another field (SYNC-12989) is never planned, so it is recorded as a skip."""
    row = {**_rows()[0], "field": "comment"}
    rec = _row_provenance(row, None, "rb")
    assert rec["decision"] == "skip"
    assert rec["rb_value_raw"] == "0"
    assert rec["djay_value_raw"] == "5"
    assert rec["planned_target_rating"] is None


@pytest.mark.requirement("SYNC-16044")
@pytest.mark.parametrize(
    ("field", "expected", "zero_record_field"),
    [
        ("rb_value", " malformed ", "rb_value"),
        ("djay_value", "not-a-rating", "djay_value"),
    ],
)
def test_malformed_rating_text_is_preserved_without_changing_planning(
    field: str, expected: str, zero_record_field: str
) -> None:
    """[if] a rating cell is malformed [then] raw and planning values stay distinct, [else stop]."""
    row = {**_rows()[0], field: expected}
    malformed = _row_provenance(row, None, "newest")
    genuine_zero = _row_provenance({**_rows()[0], zero_record_field: "0"}, None, "newest")

    assert malformed[f"{field}_raw"] == expected
    for key in (
        "rb_rating",
        "djay_rating",
        "decision",
        "source",
        "target",
        "source_rating",
        "target_rating_before",
        "planned_target_rating",
    ):
        assert malformed[key] == genuine_zero[key]


@pytest.mark.requirement("SYNC-16044")
def test_empty_and_missing_rating_cells_remain_distinguishable() -> None:
    """[if] rating cells are empty or missing [then] provenance keeps both states, [else stop]."""
    empty = _row_provenance({**_rows()[0], "rb_value": ""}, None)
    missing = _row_provenance({key: value for key, value in _rows()[0].items() if key != "djay_value"}, None)
    assert empty["rb_value_raw"] == ""
    assert missing["djay_value_raw"] is None


def test_unmatched_rows_keep_absence_distinct_from_an_explicit_zero() -> None:
    """[if] report-only rows omit a vendor [then] provenance keeps absence distinct, [else stop]."""
    rb_only, djay_only = unmatched_rating_rows({"rb-only": 4}, {"djay-only": 3}, [])
    rb_record = _row_provenance(asdict(rb_only), None)
    djay_record = _row_provenance(asdict(djay_only), None)
    explicit_zero = _row_provenance(
        {
            "rb_content_id": "rb-zero",
            "djay_uuid": "",
            "field": "rating",
            "rb_value": "0",
            "djay_value": "",
            "resolution": "unmatched",
        },
        None,
    )

    assert (rb_record["decision"], rb_record["rb_rating"], rb_record["djay_rating"]) == (
        "skip",
        4,
        None,
    )
    assert (djay_record["decision"], djay_record["rb_rating"], djay_record["djay_rating"]) == (
        "skip",
        None,
        3,
    )
    assert explicit_zero["rb_rating"] == 0
    for record in (rb_record, djay_record, explicit_zero):
        assert record["source"] is None
        assert record["target"] is None
        assert record["planned_target_rating"] is None


@pytest.mark.requirement("SYNC-16044")
def test_filtered_row_keeps_raw_rating_cells() -> None:
    """[if] a rating row is filtered [then] its raw cells remain in provenance, [else stop]."""
    record = _row_provenance(_rows()[0], {"different-track"}, "newest")
    assert record["decision"] == "filtered"
    assert record["rb_value_raw"] == "0"
    assert record["djay_value_raw"] == "5"


@pytest.mark.requirement("SYNC-16044")
def test_planning_failure_writes_raw_csv_provenance(tmp_path: Path) -> None:
    """[if] planning fails [then] raw CSV cells and the error are written before re-raise, [else stop]."""
    csv_path = tmp_path / "ratings-diff.csv"
    csv_path.write_text(
        "rb_content_id,djay_uuid,field,rb_value,djay_value,resolution\n10,u-10,rating, malformed ,9,accept_djay\n",
        encoding="utf-8",
    )
    rows = load_diff_rows(csv_path)
    out = tmp_path / "nested" / "ratings-apply-result.json"
    with pytest.raises(
        ValueError,
        match=r"(canonical 0\.\.5 rating string|0\.\.5 rating domain)",
    ):
        live_run(
            rows,
            flag_ok=True,
            rb_db_path=tmp_path / "master.db",
            djay_db_path=tmp_path / "MediaLibrary.db",
            provenance_out=out,
        )
    artifact = json.loads(out.read_text(encoding="utf-8"))
    record = artifact["decisions"][0]
    assert record["rb_value_raw"] == " malformed "
    assert record["djay_value_raw"] == "9"
    assert record["written"] is False
    assert artifact["written"] == {"rekordbox": 0, "djay": 0}
    assert artifact["planning_error"]["type"] == "ValueError"
    assert re.search(
        r"canonical 0\.\.5 rating string|0\.\.5 rating domain",
        artifact["planning_error"]["message"],
    )


@pytest.mark.requirement("SYNC-16044")
def test_duplicate_target_failure_writes_provenance_without_vendor_calls(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """[if] duplicate targets conflict [then] failure provenance is written before re-raise, [else stop]."""
    rows = [
        {
            **_rows()[0],
            "rb_content_id": "10",
            "djay_uuid": "u-10",
            "djay_value": "4",
            "resolution": "accept_djay",
        },
        {
            **_rows()[0],
            "rb_content_id": "10",
            "djay_uuid": "u-11",
            "djay_value": "2",
            "resolution": "accept_djay",
        },
    ]
    calls: list[str] = []
    monkeypatch.setattr(
        "apps.sync.apply_ratings._apply_rb_rating_targets",
        lambda *_a, **_k: calls.append("rb") or 1,
    )
    monkeypatch.setattr(
        "apps.sync.apply_ratings._apply_djay_rating_targets",
        lambda *_a, **_k: calls.append("djay") or 1,
    )
    out = tmp_path / "ratings-apply-result.json"
    with pytest.raises(SafetyAbort, match="conflicting duplicate"):
        live_run(
            rows,
            flag_ok=True,
            rb_db_path=tmp_path / "master.db",
            djay_db_path=tmp_path / "MediaLibrary.db",
            provenance_out=out,
        )
    artifact = json.loads(out.read_text(encoding="utf-8"))
    assert calls == []
    assert artifact["written"] == {"rekordbox": 0, "djay": 0}
    assert artifact["planning_error"]["type"] == "SafetyAbort"
    assert [record["djay_value_raw"] for record in artifact["decisions"]] == ["4", "2"]


def test_match_provenance_without_columns_is_unknown() -> None:
    """A legacy diff row without match columns reports an unknown method."""
    assert match_provenance({"resolution": "accept_rb"}) == {
        "match_confidence": None,
        "match_signals": [],
        "match_method": "unknown",
    }


def test_abort_artifact_marks_committed_later_djay_targets_unverified(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """[if] the first djay target fails readback [then] committed later rows stay unverified, [else stop]."""
    rb_db = tmp_path / "master.db"
    rb_db.write_bytes(b"rb")
    rows = [
        {
            "rb_content_id": f"rb-{index}",
            "djay_uuid": f"u-{index}",
            "field": "rating",
            "rb_value": "1",
            "djay_value": "0",
            "resolution": "accept_rb",
        }
        for index in range(3)
    ]
    djay_db = _make_djay_db(tmp_path, {f"u-{index}": _tsaf_blob(0) for index in range(3)})
    _open_test_gates(monkeypatch)
    monkeypatch.setattr("apps.sync.apply_ratings._verify_djay_rating", lambda *_a: False)
    out = tmp_path / "ratings-apply-result.json"

    with pytest.raises(SafetyAbort, match="verify_readback failed for u-0"):
        live_run(
            rows,
            flag_ok=True,
            rb_db_path=rb_db,
            djay_db_path=djay_db,
            provenance_out=out,
        )

    artifact = json.loads(out.read_text(encoding="utf-8"))
    with sqlite3.connect(djay_db) as con:
        stored = dict(con.execute("SELECT key, data FROM database2"))
    assert all(extract_rating_from_tsaf(stored[f"u-{index}"]) == 1 for index in range(3))
    assert artifact["aborted"] is True
    assert "verify_readback failed for u-0" in artifact["abort_reason"]
    assert [record.get("execution_status") for record in artifact["decisions"]] == [
        "failed",
        "written_unverified",
        "written_unverified",
    ]
    assert [record["execution_reason"] for record in artifact["decisions"]] == [
        "verify_failed",
        "verification_not_reached",
        "verification_not_reached",
    ]


def test_abort_artifact_preserves_verified_djay_target(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[if] a later djay target fails readback [then] earlier success remains verified, [else stop]."""
    rb_db = tmp_path / "master.db"
    rb_db.write_bytes(b"rb")
    rows = [
        {
            "rb_content_id": f"rb-{index}",
            "djay_uuid": f"u-{index}",
            "field": "rating",
            "rb_value": "1",
            "djay_value": "0",
            "resolution": "accept_rb",
        }
        for index in range(3)
    ] + [
        {
            "rb_content_id": "rb-filtered",
            "djay_uuid": "u-filtered",
            "field": "rating",
            "rb_value": "1",
            "djay_value": "0",
            "resolution": "accept_rb",
        },
        {
            "rb_content_id": "rb-conflict",
            "djay_uuid": "u-conflict",
            "field": "rating",
            "rb_value": "2",
            "djay_value": "4",
            "resolution": "conflict",
        },
        {
            "rb_content_id": "rb-comment",
            "djay_uuid": "u-comment",
            "field": "comment",
            "rb_value": "1",
            "djay_value": "0",
            "resolution": "accept_rb",
        },
    ]
    djay_db = _make_djay_db(tmp_path, {f"u-{index}": _tsaf_blob(0) for index in range(3)})
    verifies = iter([True, False])
    _open_test_gates(monkeypatch)
    monkeypatch.setattr("apps.sync.apply_ratings._verify_djay_rating", lambda *_a: next(verifies))
    out = tmp_path / "ratings-apply-result.json"

    with pytest.raises(SafetyAbort, match="verify_readback failed for u-1"):
        live_run(
            rows,
            flag_ok=True,
            rb_db_path=rb_db,
            djay_db_path=djay_db,
            only_tracks={"u-0", "u-1", "u-2", "u-conflict"},
            provenance_out=out,
        )

    artifact = json.loads(out.read_text(encoding="utf-8"))
    with sqlite3.connect(djay_db) as con:
        stored = dict(con.execute("SELECT key, data FROM database2"))
    assert all(extract_rating_from_tsaf(stored[f"u-{index}"]) == 1 for index in range(3))
    assert artifact["written"] == {"rekordbox": 0, "djay": 1}
    assert [record.get("execution_status") for record in artifact["decisions"]] == [
        "verified",
        "failed",
        "written_unverified",
        None,
        None,
        None,
    ]
    assert [record["decision"] for record in artifact["decisions"][3:]] == [
        "filtered",
        "refused_conflict",
        "skip",
    ]
    assert all("execution_status" not in record for record in artifact["decisions"][3:])


def test_abort_artifact_distinguishes_rollback_and_unattempted_rb_targets(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """[if] RB staging misses a row [then] rollback and untouched targets are distinct, [else stop]."""
    rb_db = tmp_path / "master.db"
    rb_db.write_bytes(b"rb")
    djay_db = tmp_path / "MediaLibrary.db"
    djay_db.write_bytes(b"djay")
    rows = [
        {
            "rb_content_id": str(index),
            "djay_uuid": f"u-{index}",
            "field": "rating",
            "rb_value": "0",
            "djay_value": "2",
            "resolution": "accept_djay",
        }
        for index in range(1, 4)
    ]
    db = _RBDB({"1": _Content(), "2": _Content(), "3": _Content()})
    _open_test_gates(monkeypatch)
    monkeypatch.setattr("apps.shared.rekordbox_db.open_db", lambda _path: db)
    monkeypatch.setattr("apps.sync.apply_ratings._read_djay_rating", lambda _path, _uuid: 2)
    real_write = apply_ratings._write_rb_rating

    def _fail_staging(target_db: object, content_id: str, rating: int) -> bool:
        if content_id == "2":
            return False
        return real_write(target_db, content_id, rating)

    monkeypatch.setattr(apply_ratings, "_write_rb_rating", _fail_staging)
    out = tmp_path / "ratings-apply-result.json"

    with pytest.raises(SafetyAbort, match="batch aborted before commit"):
        live_run(
            rows,
            flag_ok=True,
            rb_db_path=rb_db,
            djay_db_path=djay_db,
            provenance_out=out,
        )

    artifact = json.loads(out.read_text(encoding="utf-8"))
    assert db.commits == 0
    assert db.rollbacks == 1
    assert artifact["written"] == {"rekordbox": 0, "djay": 0}
    assert [record["execution_status"] for record in artifact["decisions"]] == [
        "rolled_back",
        "failed",
        "not_attempted",
    ]
    assert [record["execution_reason"] for record in artifact["decisions"]] == [
        "batch_rolled_back",
        "write_failed",
        "session_aborted",
    ]


def test_post_commit_rb_failure_preserves_written_unverified_and_unstarted_djay(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """[if] RB verification fails after commit [then] later committed rows are explicit and djay is unattempted, [else stop]."""
    rb_db = tmp_path / "master.db"
    rb_db.write_bytes(b"rb")
    djay_db = tmp_path / "MediaLibrary.db"
    djay_db.write_bytes(b"djay")
    rows = [
        {
            "rb_content_id": str(index),
            "djay_uuid": f"u-{index}",
            "field": "rating",
            "rb_value": "0",
            "djay_value": str(rating),
            "resolution": "accept_djay",
        }
        for index, rating in enumerate((5, 3, 1), start=1)
    ] + [
        {
            "rb_content_id": "djay-target",
            "djay_uuid": "djay-target",
            "field": "rating",
            "rb_value": "0",
            "djay_value": "4",
            "resolution": "accept_rb",
        }
    ]
    db = _RBDB(
        {str(index): _Content() for index in range(1, 4)} | {"djay-target": _Content()},
        drop_on_commit="2",
    )
    _open_test_gates(monkeypatch)
    monkeypatch.setattr("apps.shared.rekordbox_db.open_db", lambda _path: db)
    monkeypatch.setattr(
        "apps.sync.apply_ratings._read_djay_rating",
        lambda _path, uuid: {"u-1": 5, "u-2": 3, "u-3": 1, "djay-target": 4}[uuid],
    )
    out = tmp_path / "ratings-apply-result.json"

    with pytest.raises(SafetyAbort, match="verify_readback failed for 2"):
        live_run(
            rows,
            flag_ok=True,
            rb_db_path=rb_db,
            djay_db_path=djay_db,
            provenance_out=out,
        )

    artifact = json.loads(out.read_text(encoding="utf-8"))
    assert db.commits == 1
    assert artifact["written"] == {"rekordbox": 1, "djay": 0}
    assert [record.get("execution_status") for record in artifact["decisions"]] == [
        "verified",
        "failed",
        "written_unverified",
        "not_attempted",
    ]
    assert [record.get("execution_reason") for record in artifact["decisions"]] == [
        "",
        "verify_failed",
        "verification_not_reached",
        "session_aborted",
    ]


def test_prewrite_safety_abort_marks_every_target_not_attempted(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """[if] the pre-write safety gate aborts [then] every planned target is not attempted, [else stop]."""
    rb_db = tmp_path / "master.db"
    rb_db.write_bytes(b"rb")
    djay_db = tmp_path / "MediaLibrary.db"
    djay_db.write_bytes(b"djay")
    rows = [
        {
            "rb_content_id": f"rb-{index}",
            "djay_uuid": f"u-{index}",
            "field": "rating",
            "rb_value": "1",
            "djay_value": "0",
            "resolution": "accept_rb",
        }
        for index in range(2)
    ]
    _open_test_gates(monkeypatch)
    out = tmp_path / "ratings-apply-result.json"

    with pytest.raises(SafetyAbort, match="Typed confirm required"):
        live_run(
            rows,
            flag_ok=False,
            rb_db_path=rb_db,
            djay_db_path=djay_db,
            provenance_out=out,
        )

    artifact = json.loads(out.read_text(encoding="utf-8"))
    assert artifact["written"] == {"rekordbox": 0, "djay": 0}
    assert artifact["aborted"] is True
    assert "Typed confirm required" in artifact["abort_reason"]
    assert [record["execution_status"] for record in artifact["decisions"]] == [
        "not_attempted",
        "not_attempted",
    ]


def test_duplicate_targets_share_one_write_and_vendor_ids_are_independent(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """[if] duplicate rows plan one target per vendor [then] counts and statuses are shared without cross-vendor collision, [else stop]."""
    rb_db = tmp_path / "master.db"
    rb_db.write_bytes(b"rb")
    djay_db = _make_djay_db(
        tmp_path,
        {"u-rb": _tsaf_blob(5), "same": _tsaf_blob(0)},
    )
    rows = [
        {
            "rb_content_id": "same",
            "djay_uuid": "u-rb",
            "field": "rating",
            "rb_value": "0",
            "djay_value": "5",
            "resolution": "accept_djay",
        },
        {
            "rb_content_id": "same",
            "djay_uuid": "u-rb",
            "field": "rating",
            "rb_value": "0",
            "djay_value": "5",
            "resolution": "accept_djay",
        },
        {
            "rb_content_id": "rb-djay",
            "djay_uuid": "same",
            "field": "rating",
            "rb_value": "4",
            "djay_value": "0",
            "resolution": "accept_rb",
        },
        {
            "rb_content_id": "rb-djay",
            "djay_uuid": "same",
            "field": "rating",
            "rb_value": "4",
            "djay_value": "0",
            "resolution": "accept_rb",
        },
    ]
    real_read_djay_rating = apply_ratings._read_djay_rating
    _open_test_gates(monkeypatch)
    monkeypatch.setattr(
        "apps.shared.rekordbox_db.open_db",
        lambda _path: _RBDB({"same": _Content(0), "rb-djay": _Content(4)}),
    )
    monkeypatch.setattr("apps.sync.apply_ratings._read_djay_rating", real_read_djay_rating)
    monkeypatch.setattr("apps.sync.apply_ratings._verify_djay_rating", lambda *_a: True)
    out = tmp_path / "ratings-apply-result.json"

    assert (
        live_run(
            rows,
            flag_ok=True,
            rb_db_path=rb_db,
            djay_db_path=djay_db,
            provenance_out=out,
        )
        == 0
    )

    artifact = json.loads(out.read_text(encoding="utf-8"))
    assert artifact["written"] == {"rekordbox": 1, "djay": 1}
    assert all(
        record["execution_status"] == "verified" and record["written"] is True for record in artifact["decisions"]
    )


def test_abort_without_provenance_path_still_propagates(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[if] an abort has no output path [then] the abort still propagates and no artifact is fabricated, [else stop]."""
    rb_db = tmp_path / "master.db"
    rb_db.write_bytes(b"rb")
    djay_db = _make_djay_db(tmp_path, {"u-0": _tsaf_blob(0)})
    _open_test_gates(monkeypatch)
    monkeypatch.setattr("apps.sync.apply_ratings._verify_djay_rating", lambda *_a: False)

    with pytest.raises(SafetyAbort, match="verify_readback failed for u-0"):
        live_run(
            [
                {
                    "rb_content_id": "rb-0",
                    "djay_uuid": "u-0",
                    "field": "rating",
                    "rb_value": "1",
                    "djay_value": "0",
                    "resolution": "accept_rb",
                }
            ],
            flag_ok=True,
            rb_db_path=rb_db,
            djay_db_path=djay_db,
        )
    assert not list(tmp_path.glob("ratings-apply-result*.json"))


def _tsaf_blob(rating: int) -> bytes:
    """Build the small TSAF payload used by the real djay writer boundary."""
    body = b"\x0f" + bytes([rating]) + b"\x08rating\x00" if rating else b""
    return b"TSAF" + b"\x00" * 12 + body + b"\x0b\x05\x00\x00"


def _make_djay_db(tmp_path: Path, rows: dict[str, bytes]) -> Path:
    """Create a disposable SQLite database with mediaItemUserData rows."""
    path = tmp_path / "MediaLibrary.db"
    with sqlite3.connect(path) as con:
        con.execute("CREATE TABLE database2 (collection TEXT, key TEXT, data BLOB)")
        con.executemany(
            "INSERT INTO database2 VALUES ('mediaItemUserData', ?, ?)",
            list(rows.items()),
        )
    return path


def _mixed_report_rows(*, matched_rb_value: str = "1") -> list[DiffRow]:
    """Return producer-shaped unmatched rows around one actionable djay target."""
    rb_only, djay_only = unmatched_rating_rows({"rb-unmatched": 4}, {"u-unmatched": 3}, [])
    return [
        rb_only,
        DiffRow(
            rb_content_id="rb-write",
            djay_uuid="u-write",
            field="rating",
            rb_value=matched_rb_value,
            djay_value="3",
            resolution="accept_rb",
            action_hint="write RB -> djay",
        ),
        djay_only,
    ]


@pytest.mark.requirement("SYNC-16040")
def test_mixed_report_csv_applies_only_matched_djay_rating(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[if] report rows surround a match [then] only its djay rating changes, [else stop]."""
    rb_db = tmp_path / "master.db"
    rb_db.write_bytes(b"rb")
    # Synthesized TSAF payloads belong only to this disposable SQLite database.
    djay_db = _make_djay_db(
        tmp_path,
        {"u-write": _tsaf_blob(3), "u-unmatched": _tsaf_blob(3)},
    )
    before_unmatched = _tsaf_blob(3)
    csv_path = tmp_path / "ratings-diff.csv"
    write_diff_csv(_mixed_report_rows(), csv_path)
    out = tmp_path / "ratings-apply-result.json"
    from apps.sync import apply_ratings

    real_read_djay_rating = apply_ratings._read_djay_rating
    _open_test_gates(monkeypatch)
    monkeypatch.setattr(
        "apps.shared.rekordbox_db.open_db",
        lambda _path: _RBDB({"rb-write": _Content(1)}),
    )
    monkeypatch.setattr("apps.sync.apply_ratings._read_djay_rating", real_read_djay_rating)

    assert (
        live_run(
            load_diff_rows(csv_path),
            flag_ok=True,
            rb_db_path=rb_db,
            djay_db_path=djay_db,
            provenance_out=out,
        )
        == 0
    )

    with sqlite3.connect(djay_db) as con:
        stored = dict(con.execute("SELECT key, data FROM database2"))
    assert extract_rating_from_tsaf(stored["u-write"]) == 1
    assert stored["u-unmatched"] == before_unmatched

    artifact = json.loads(out.read_text(encoding="utf-8"))
    assert artifact["written"] == {"rekordbox": 0, "djay": 1}
    assert "planning_error" not in artifact
    assert [record["decision"] for record in artifact["decisions"]] == [
        "skip",
        "write",
        "skip",
    ]
    assert artifact["decisions"][1]["execution_status"] == "verified"
    assert artifact["decisions"][0]["djay_value_raw"] == ""
    assert artifact["decisions"][0]["djay_rating"] is None
    assert artifact["decisions"][2]["rb_value_raw"] == ""
    assert artifact["decisions"][2]["rb_rating"] is None


@pytest.mark.requirement("SYNC-16040")
def test_invalid_matched_cell_keeps_unmatched_report_rows_in_failure_artifact(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """[if] a mixed report has an invalid match [then] no ratings change, [else stop]."""
    rb_db = tmp_path / "master.db"
    rb_db.write_bytes(b"rb")
    # Synthesized TSAF payloads belong only to this disposable SQLite database.
    djay_db = _make_djay_db(
        tmp_path,
        {"u-write": _tsaf_blob(3), "u-unmatched": _tsaf_blob(3)},
    )
    with sqlite3.connect(djay_db) as con:
        before = dict(con.execute("SELECT key, data FROM database2"))
    csv_path = tmp_path / "ratings-diff.csv"
    write_diff_csv(_mixed_report_rows(matched_rb_value="3.0"), csv_path)
    out = tmp_path / "ratings-apply-result.json"
    _open_test_gates(monkeypatch)

    with pytest.raises(ValueError, match=r"canonical 0\.\.5 rating string"):
        live_run(
            load_diff_rows(csv_path),
            flag_ok=True,
            rb_db_path=rb_db,
            djay_db_path=djay_db,
            provenance_out=out,
        )

    with sqlite3.connect(djay_db) as con:
        assert dict(con.execute("SELECT key, data FROM database2")) == before
    artifact = json.loads(out.read_text(encoding="utf-8"))
    assert artifact["written"] == {"rekordbox": 0, "djay": 0}
    assert artifact["planning_error"]["type"] == "ValueError"
    assert artifact["decisions"][1]["rb_value_raw"] == "3.0"
    assert [record["decision"] for record in artifact["decisions"]] == [
        "skip",
        "write",
        "skip",
    ]
    assert artifact["decisions"][0]["djay_rating"] is None
    assert artifact["decisions"][2]["rb_rating"] is None


def test_real_sqlite_djay_abort_preserves_prior_and_later_rows(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[if] a middle djay verification fails [then] SQLite readback proves prior and later outcomes, [else stop]."""
    rb_db = tmp_path / "master.db"
    rb_db.write_bytes(b"rb")
    djay_db = _make_djay_db(
        tmp_path,
        {"u-0": _tsaf_blob(3), "u-1": _tsaf_blob(0), "u-2": _tsaf_blob(2)},
    )
    from apps.sync import apply_ratings

    real_read_djay_rating = apply_ratings._read_djay_rating
    real_verify_djay_rating = apply_ratings._verify_djay_rating
    _open_test_gates(monkeypatch)
    monkeypatch.setattr(
        "apps.shared.rekordbox_db.open_db",
        lambda _path: _RBDB({f"rb-{index}": _Content(1) for index in range(3)}),
    )
    monkeypatch.setattr("apps.sync.apply_ratings._read_djay_rating", real_read_djay_rating)
    monkeypatch.setattr(
        "apps.sync.apply_ratings._verify_djay_rating",
        lambda path, uuid, rating: False if uuid == "u-1" else real_verify_djay_rating(path, uuid, rating),
    )
    out = tmp_path / "ratings-apply-result.json"
    rows = [
        {
            "rb_content_id": f"rb-{index}",
            "djay_uuid": f"u-{index}",
            "field": "rating",
            "rb_value": "1",
            "djay_value": str((3, 0, 2)[index]),
            "resolution": "accept_rb",
        }
        for index in range(3)
    ]

    with pytest.raises(SafetyAbort, match="verify_readback failed for u-1"):
        live_run(
            rows,
            flag_ok=True,
            rb_db_path=rb_db,
            djay_db_path=djay_db,
            provenance_out=out,
        )

    with sqlite3.connect(djay_db) as con:
        stored = {
            key: data
            for key, data in con.execute("SELECT key, data FROM database2 WHERE collection = 'mediaItemUserData'")
        }
    assert extract_rating_from_tsaf(stored["u-0"]) == 1
    assert extract_rating_from_tsaf(stored["u-1"]) == 1
    assert extract_rating_from_tsaf(stored["u-2"]) == 1
    artifact = json.loads(out.read_text(encoding="utf-8"))
    assert artifact["written"] == {"rekordbox": 0, "djay": 1}
    assert [record["execution_status"] for record in artifact["decisions"]] == [
        "verified",
        "failed",
        "written_unverified",
    ]
    assert [record["execution_reason"] for record in artifact["decisions"]] == [
        "",
        "verify_failed",
        "verification_not_reached",
    ]
