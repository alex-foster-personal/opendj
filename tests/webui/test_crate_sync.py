"""Real-file crate sync coverage for the playlist-spike path."""

from __future__ import annotations

import json
import os
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest

from apps.shared import platform_paths
from apps.shared.state import db as state_db
from apps.shared.state.writer import StateWriter
from apps.webui import crate_sync, run_agentbox
from tests.webui.merge_base_line_counts import line_counts_at

pytestmark = [pytest.mark.requirement("INFRA-01"), pytest.mark.rb_parity]


@pytest.fixture(autouse=True)
def _configured_agentbox_host(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(run_agentbox.AGENTBOX_HOST_ENV, "agentbox")


SID = "a" * 40


def _fake_home_env(home: Path) -> dict[str, str]:
    """Env that moves every home-derived lookup onto the fixture tree.

    ``Path.home()`` reads HOME on POSIX but USERPROFILE on Windows, and the
    Windows rekordbox app dir comes from APPDATA. All three have to move
    together or the child process resolves a share root outside the fixture.
    """
    return {
        "HOME": str(home),
        "USERPROFILE": str(home),
        "APPDATA": str(home / "AppData" / "Roaming"),
    }


# The app dir each platform derives from the fixture home, tail-first. Any
# platform that is neither macOS nor Windows takes the dotted POSIX default.
_SHARE_ROOT_TAILS: dict[str, tuple[str, ...]] = {
    "darwin": ("Library", "Pioneer", "rekordbox", "share"),
    "win32": ("AppData", "Roaming", "Pioneer", "rekordbox", "share"),
}
_POSIX_SHARE_ROOT_TAIL = (".Pioneer", "rekordbox", "share")


def _fixture_share_root(home: Path) -> Path:
    """Where ``platform_paths.rekordbox_app_dir()`` looks under that env."""
    return home.joinpath(*_SHARE_ROOT_TAILS.get(sys.platform, _POSIX_SHARE_ROOT_TAIL))


def _write_source_library(tmp_path: Path) -> tuple[Path, Path, Path, Path]:
    data_dir = tmp_path / "data"
    source_root = tmp_path / "owner" / "Users" / "dev"
    audio = source_root / "Music" / "Crate One" / "track with spaces.mp3"
    audio.parent.mkdir(parents=True)
    audio.write_bytes(b"ID3" + bytes(4096))

    home = source_root
    share = _fixture_share_root(home)
    anlz_dir = share / "PIONEER" / "USBANLZ" / "abc" / "track"
    artwork_dir = share / "PIONEER" / "Artwork" / "abc" / "track"
    anlz_dir.mkdir(parents=True)
    artwork_dir.mkdir(parents=True)
    (anlz_dir / "ANLZ0000.DAT").write_bytes(b"PMAI-dat")
    (anlz_dir / "ANLZ0000.EXT").write_bytes(b"PMAI-ext")
    (artwork_dir / "artwork.jpg").write_bytes(b"jpeg-orig")
    (artwork_dir / "artwork_s.jpg").write_bytes(b"jpeg-small")

    conn = state_db.open_rw(data_dir / "state" / "state.db")
    writer = StateWriter(conn, actor="crate-sync-test")
    try:
        writer.upsert_track(
            stable_id=SID,
            stable_id_tier="inferred",
            title="Crate Track",
            artists=["Test Artist"],
            album=None,
            isrc=None,
            duration_ms=180_000,
            file_path=str(audio),
        )
        writer.set_vendor_id(SID, "rekordbox", "rb-1")
    finally:
        writer.close()

    master = sqlite3.connect(data_dir / "master.plain.db")
    try:
        master.execute(
            "CREATE TABLE djmdContent ("
            "ID TEXT PRIMARY KEY, FolderPath TEXT, ImagePath TEXT, "
            "AnalysisDataPath TEXT, rb_local_deleted INTEGER NOT NULL)"
        )
        master.execute(
            "INSERT INTO djmdContent VALUES (?, ?, ?, ?, 0)",
            (
                "rb-1",
                str(audio),
                "/PIONEER/Artwork/abc/track/artwork.jpg",
                "/PIONEER/USBANLZ/abc/track/ANLZ0000.DAT",
            ),
        )
        master.commit()
    finally:
        master.close()
    return data_dir, source_root, home, audio


def _run_cli(
    args: list[str], *, home: Path, crate: Path, data_dir: Path, source_root: Path
) -> subprocess.CompletedProcess[str]:
    env = os.environ.copy()
    env.update(_fake_home_env(home))
    env["MDT_LIBRARY_MODE"] = "local"
    return subprocess.run(
        [
            sys.executable,
            "-m",
            "apps.webui.crate_sync",
            *args,
            "--dest",
            "local",
            "--crate-root",
            str(crate),
            "--data-dir",
            str(data_dir),
            "--map",
            f"{source_root}={crate / 'users' / 'dev'}",
        ],
        cwd=crate_sync.PROJECT_ROOT,
        env=env,
        check=False,
        capture_output=True,
        text=True,
    )


def test_filtered_live_copy_includes_audio_anlz_and_artwork(tmp_path: Path) -> None:
    data_dir, source_root, home, audio = _write_source_library(tmp_path)
    crate = tmp_path / "crate"
    result = _run_cli(
        ["--live", "--stable-ids", SID],
        home=home,
        crate=crate,
        data_dir=data_dir,
        source_root=source_root,
    )
    assert result.returncode == 0, result.stderr
    assert (crate / "users" / "dev" / audio.relative_to(source_root)).is_file()
    assert (crate / "pioneer-share" / "PIONEER" / "USBANLZ" / "abc" / "track" / "ANLZ0000.DAT").is_file()
    assert (crate / "pioneer-share" / "PIONEER" / "USBANLZ" / "abc" / "track" / "ANLZ0000.EXT").is_file()
    assert (crate / "pioneer-share" / "PIONEER" / "Artwork" / "abc" / "track" / "artwork.jpg").is_file()

    manifest = json.loads((crate / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["schema_version"] == 3
    assert manifest["scope"] == "stable-ids"
    assert manifest["count"] == 5
    assert manifest["spike_verified"] is False
    assert manifest["track_files"] == {SID: str(crate / "users" / "dev" / audio.relative_to(source_root))}
    assert len(manifest["ledger_digest"]) == 64
    assert all(entry["stable_ids"] == [SID] for entry in manifest["files"])
    assert [track["stable_id"] for track in manifest["library"]["tracks"]] == [SID]
    assert manifest["library"]["playlists"] == []
    assert len(manifest["library_digest"]) == 64
    path_map = json.loads((data_dir / "path-map.json").read_text(encoding="utf-8"))
    assert path_map == {"entries": [{"from": str(source_root), "to": str(crate / "users" / "dev")}]}


def test_second_live_copy_transfers_nothing_and_both_books_agree(
    tmp_path: Path,
) -> None:
    data_dir, source_root, home, _audio = _write_source_library(tmp_path)
    crate = tmp_path / "crate"
    args = ["--live", "--local", "--stable-ids", SID]

    first = _run_cli(
        args,
        home=home,
        crate=crate,
        data_dir=data_dir,
        source_root=source_root,
    )
    second = _run_cli(
        args,
        home=home,
        crate=crate,
        data_dir=data_dir,
        source_root=source_root,
    )

    assert first.returncode == 0, first.stderr
    assert second.returncode == 0, second.stderr
    result = json.loads(second.stdout)
    assert result["direction"] == "push"
    assert result["transferred_files"] == 0
    assert result["reconciliation"]["ok"] is True
    assert result["reconciliation"]["expected_digest"] == result["reconciliation"]["actual_digest"]


# Built by concatenation so the going-public audit (scripts/oss_tip_audit.py) does
# not flag this file's own negative control as a tailnet name.
OTHER_TAILNET_BOX = "agentbox." + "not-this-deployments-tailnet" + ".ts.net"


PROJECT_ROOT = Path(__file__).resolve().parents[2]

_PUSH_HOST_PROBE = (
    "import sys;"
    "from apps.webui import crate_sync;"
    "crate_sync.assert_push_host("
    "dest_kind='ssh', dest_host=sys.argv[1], to_explicit=True)"
)


def _probe_push_host(dest_host: str, allowlist: str | None) -> subprocess.CompletedProcess[str]:
    """Run assert_push_host in a REAL subprocess with an explicit environment.

    The allowlist reads the PROCESS environment, so a monkeypatched `os.environ`
    mutated after import proves the wrong thing: it exercises a dictionary this
    test wrote, not the boundary a deployment configures (Codex P1/BLOCKING,
    #1440, discussion_r3970400357). Building the child's environment by hand is
    also the only way to assert the UNCONFIGURED case honestly, because the
    parent may well have the variable set.

    PYTHONPATH carries the repo root because the child inherits no `sys.path[0]`
    pointing at it; that is module resolution only and has no bearing on how
    `crate_sync` reads the allowlist.
    """
    env = {k: v for k, v in os.environ.items() if k != run_agentbox.AGENTBOX_SSH_HOSTS_ENV}
    env["PYTHONPATH"] = str(PROJECT_ROOT)
    env[run_agentbox.AGENTBOX_HOST_ENV] = "agentbox"
    if allowlist is not None:
        env[run_agentbox.AGENTBOX_SSH_HOSTS_ENV] = allowlist
    return subprocess.run(
        [sys.executable, "-c", _PUSH_HOST_PROBE, dest_host],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )


@pytest.mark.parametrize(
    ("allowlist", "dest_host", "accepted"),
    [
        (None, "agentbox", True),
        (None, OTHER_TAILNET_BOX, False),
        ("agentbox.example.ts.net", "agentbox.example.ts.net", True),
        ("agentbox.example.ts.net", OTHER_TAILNET_BOX, False),
        # The ssh ALIAS stays in the set even once a deployment names its own
        # hosts. That is deliberate and documented on `agentbox_ssh_hosts`:
        # `~/.ssh/config` resolves the alias, so it names one machine by
        # definition and carries no tailnet identity into the tree. Pinned here
        # because it reads like an additive-allowlist bug until you know why.
        ("agentbox.example.ts.net", "agentbox", True),
    ],
)
def test_push_dest_must_be_a_named_agentbox(allowlist: str | None, dest_host: str, accepted: bool) -> None:
    """assert_push_host gates a destination that goes straight to mkdir/rsync,
    with no remote-hostname verification behind it, so it must accept only the
    hosts this deployment actually named -- not everything of the right shape.
    """
    if sys.platform != "darwin":
        pytest.skip("the push-host arm under test is the darwin one")
    done = _probe_push_host(dest_host, allowlist)
    if accepted:
        assert done.returncode == 0, done.stderr
    else:
        assert done.returncode != 0, done.stdout
        assert "refusing dest host" in done.stderr, done.stderr


def test_explicit_side_flags_are_mutually_exclusive() -> None:
    parser = crate_sync.build_parser()
    with pytest.raises(SystemExit):
        parser.parse_args(["--dry-run", "--local", "--remote"])


def test_full_live_copy_is_refused_before_spike_verification(tmp_path: Path) -> None:
    data_dir, source_root, home, _audio = _write_source_library(tmp_path)
    crate = tmp_path / "crate"
    result = _run_cli(
        ["--live", "--full"],
        home=home,
        crate=crate,
        data_dir=data_dir,
        source_root=source_root,
    )
    assert result.returncode == 2
    assert "full crate push refused until a spike verify" in result.stderr
    assert not (crate / "manifest.json").exists()


def test_resolve_local_leaves_a_path_this_os_cannot_address_alone() -> None:
    """The other OS's absolute path must not be anchored to a local root.

    Path.resolve would answer with the current drive on Windows and the
    current directory on POSIX -- both fabricated, and both then compare
    unequal to the prefix the caller mapped against.
    """
    foreign = Path("/Users/user/Music") if sys.platform == "win32" else Path("D:\\Users\\user\\Music")
    assert platform_paths.resolve_local(foreign) == foreign


def test_source_group_preserves_relative_path_with_spaces(tmp_path: Path) -> None:
    source_root = tmp_path / "owner"
    source = source_root / "Music" / "Crate One" / "track name.mp3"
    source.parent.mkdir(parents=True)
    source.write_bytes(b"ID3")
    crate = tmp_path / "crate"
    dest_root = crate / "users" / "dev"
    item = crate_sync.CrateFile(
        source=source,
        dest=dest_root / "Music" / "Crate One" / "track name.mp3",
        kind="audio",
        size_bytes=3,
    )
    assert crate_sync._source_group(
        item,
        crate_root=crate,
        user_maps=((str(source_root), str(dest_root)),),
    ) == (
        source_root / "Music",
        dest_root / "Music",
        Path("Crate One/track name.mp3"),
    )


def test_source_group_prefers_nested_pioneer_share_over_user_map(tmp_path: Path) -> None:
    source_root = tmp_path / "owner" / "Users" / "dev"
    share_root = source_root / "Library" / "Pioneer" / "rekordbox" / "share"
    relative = Path("PIONEER/USBANLZ/abc/track/ANLZ0000.DAT")
    source = share_root / relative
    source.parent.mkdir(parents=True)
    source.write_bytes(b"PMAI-dat")
    crate = tmp_path / "crate"
    pioneer_dest = crate / "pioneer-share"
    item = crate_sync.CrateFile(
        source=source,
        dest=pioneer_dest / relative,
        kind="anlz",
        size_bytes=8,
    )

    assert crate_sync._source_group(
        item,
        crate_root=crate,
        user_maps=((str(source_root), str(crate / "users" / "dev")),),
        share_root=share_root,
    ) == (share_root, pioneer_dest, relative)


def test_owner_manifest_narrows_user_home_to_approved_media_subtree(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(crate_sync.DEFAULT_USER_PREFIXES_ENV, "/Users/user")
    crate = tmp_path / "crate"
    source = Path("/Users/user/Music/Crate One/track.mp3")
    dest = crate / "users" / "user" / "Music" / "Crate One" / "track.mp3"
    item = crate_sync.CrateFile(
        source=source,
        dest=dest,
        kind="audio",
        size_bytes=3,
    )

    assert crate_sync._source_group(
        item,
        crate_root=crate,
        user_maps=crate_sync.default_user_maps(crate),
        share_root=tmp_path / "not-pioneer",
    ) == (
        Path("/Users/user/Music"),
        crate / "users" / "user" / "Music",
        Path("Crate One/track.mp3"),
    )


def test_source_group_narrows_via_map_without_env_var(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """#910/P1: --map is a fully supported alternative to the env var, so
    the OWNER_MEDIA_SUBTREES narrowing must fire for it too -- was: the
    whole home passed through unnarrowed whenever the env var was unset.
    """
    monkeypatch.delenv(crate_sync.DEFAULT_USER_PREFIXES_ENV, raising=False)
    crate = tmp_path / "crate"
    source = Path("/Users/mapped/Music/Crate One/track.mp3")
    dest = crate / "users" / "mapped" / "Music" / "Crate One" / "track.mp3"
    item = crate_sync.CrateFile(source=source, dest=dest, kind="audio", size_bytes=3)
    user_maps = ((str(Path("/Users/mapped")), str(crate / "users" / "mapped")),)

    assert crate_sync._source_group(
        item,
        crate_root=crate,
        user_maps=user_maps,
        share_root=tmp_path / "not-pioneer",
    ) == (
        Path("/Users/mapped/Music"),
        crate / "users" / "mapped" / "Music",
        Path("Crate One/track.mp3"),
    )


def test_source_group_refuses_bare_home_source_root(tmp_path: Path) -> None:
    """A file that resolves under a mapped owner home but not under an
    approved media subtree must be refused, not synced with the bare home
    directory as its rsync source root (#910/P1).
    """
    crate = tmp_path / "crate"
    source = Path("/Users/mapped/Downloads/track.mp3")
    dest = crate / "users" / "mapped" / "Downloads" / "track.mp3"
    item = crate_sync.CrateFile(source=source, dest=dest, kind="audio", size_bytes=3)
    user_maps = ((str(Path("/Users/mapped")), str(crate / "users" / "mapped")),)

    with pytest.raises(RuntimeError, match="refusing bare-home rsync source"):
        crate_sync._source_group(
            item,
            crate_root=crate,
            user_maps=user_maps,
            share_root=tmp_path / "not-pioneer",
        )


def test_default_user_maps_fails_fast_without_env_or_map(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """#910: no hardcoded owner-Mac prefix placeholder -- unset means fail,
    never a silent no-op mapping.
    """
    monkeypatch.delenv(crate_sync.DEFAULT_USER_PREFIXES_ENV, raising=False)
    with pytest.raises(RuntimeError, match=crate_sync.DEFAULT_USER_PREFIXES_ENV):
        crate_sync.default_user_maps(tmp_path / "crate")


def test_default_user_maps_uses_configured_prefixes(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv(
        crate_sync.DEFAULT_USER_PREFIXES_ENV,
        os.pathsep.join(["/Users/test-owner", "/Users/test-old"]),
    )
    crate = tmp_path / "crate"
    assert crate_sync.default_user_maps(crate) == (
        ("/Users/test-owner", str(crate / "users" / "test-owner")),
        ("/Users/test-old", str(crate / "users" / "test-old")),
    )


def test_owner_ssh_targets_fails_fast_when_unset(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """#910: the scrub left a real tailnet IP/username hardcoded here. An
    unset allowlist must refuse every owner explicitly, not silently pass
    because ``in ()`` is always False for the wrong reason.
    """
    monkeypatch.delenv(crate_sync.OWNER_SSH_TARGETS_ENV, raising=False)
    with pytest.raises(RuntimeError, match=crate_sync.OWNER_SSH_TARGETS_ENV):
        crate_sync.allowed_owner_ssh("dev@whoever")


def test_owner_ssh_targets_matches_configured_value(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv(
        crate_sync.OWNER_SSH_TARGETS_ENV,
        os.pathsep.join(["dev@test-owner-1", "dev@test-owner-2"]),
    )
    assert crate_sync.allowed_owner_ssh("dev@test-owner-1")
    assert crate_sync.allowed_owner_ssh("dev@test-owner-2")
    assert not crate_sync.allowed_owner_ssh("dev@someone-else")
    assert crate_sync._owner_ssh_default() == "dev@test-owner-1"


def test_owner_repo_default_fails_fast_when_unset(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv(crate_sync.OWNER_REPO_ENV, raising=False)
    with pytest.raises(RuntimeError, match=crate_sync.OWNER_REPO_ENV):
        crate_sync._owner_repo_default()


def test_owner_manifest_refuses_a_repo_that_does_not_match_the_configured_default(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv(crate_sync.OWNER_REPO_ENV, "/Users/test-owner/code/music-dj-tools")
    with pytest.raises(RuntimeError, match="refusing owner repo"):
        crate_sync.owner_manifest(
            owner="dev@irrelevant",
            owner_repo=Path("/Users/somebody-else/code/music-dj-tools"),
            forwarded_args=[],
        )


def test_status_report_probes_the_configured_prefix_not_a_placeholder(
    tmp_path: Path,
) -> None:
    """#910: the probe used to be a hardcoded ``/Users/user/...`` literal,
    which never matches a real configured prefix and would always report
    the mapping as broken even when it works.
    """
    crate = tmp_path / "crate"
    user_maps = (("/Users/test-owner", str(crate / "users" / "test-owner")),)
    report = crate_sync.status_report(
        state_db=tmp_path / "no-such-state.db",
        crate_root=crate,
        user_maps=user_maps,
        manifest_path=tmp_path / "no-such-manifest.json",
    )
    assert report["mapped_sample"] == str(crate / "users" / "test-owner" / "Music" / "track.mp3")


def test_status_report_requires_at_least_one_user_map() -> None:
    with pytest.raises(RuntimeError, match="user_maps"):
        crate_sync.status_report(
            state_db=Path("/no-such-state.db"),
            crate_root=Path("/no-such-crate"),
            user_maps=(),
            manifest_path=Path("/no-such-manifest.json"),
        )


def test_crate_push_destination_must_be_on_the_configured_allowlist(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The dest host is handed to mkdir/rsync directly, so the allowlist is the guard.

    A MagicDNS destination is accepted only once it has been CONFIGURED, which is
    what stops a typo (or a hostile argument) aiming a library copy at somebody
    else's tailnet node.
    """
    from apps.webui.run_agentbox import AGENTBOX_HOST_ENV, AGENTBOX_SSH_HOSTS_ENV

    tailnet_host = "agentbox.example-tailnet.ts.net"
    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setenv(AGENTBOX_HOST_ENV, "agentbox")
    monkeypatch.delenv(AGENTBOX_SSH_HOSTS_ENV, raising=False)

    crate_sync.assert_push_host(dest_kind="ssh", dest_host="agentbox", to_explicit=False)
    with pytest.raises(RuntimeError, match="refusing dest host"):
        crate_sync.assert_push_host(dest_kind="ssh", dest_host=tailnet_host, to_explicit=False)

    monkeypatch.setenv(AGENTBOX_SSH_HOSTS_ENV, tailnet_host)
    crate_sync.assert_push_host(dest_kind="ssh", dest_host=tailnet_host, to_explicit=False)


def test_the_owner_pull_key_is_configured_not_hardcoded(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """A path under one deployment's /root is config, so an unset value is fatal.

    Defaulting it would send the pull lane after a file that exists on exactly
    one machine, which reads as a permission error rather than as config that was
    never supplied.
    """
    monkeypatch.delenv(crate_sync.OWNER_SSH_KEY_ENV, raising=False)
    with pytest.raises(RuntimeError, match=crate_sync.OWNER_SSH_KEY_ENV):
        crate_sync.owner_ssh_key_path()

    configured_but_absent = tmp_path / "no_such_key"
    monkeypatch.setenv(crate_sync.OWNER_SSH_KEY_ENV, str(configured_but_absent))
    with pytest.raises(RuntimeError, match="owner SSH key missing"):
        crate_sync._require_owner_ssh_key()

    real_key = tmp_path / "owner_key"
    real_key.write_text("not a key", encoding="utf-8")
    monkeypatch.setenv(crate_sync.OWNER_SSH_KEY_ENV, f"  {real_key}  ")
    assert crate_sync.owner_ssh_key_path() == real_key


REPO_ROOT = Path(__file__).resolve().parents[2]
CRATE_SYNC_PATH = REPO_ROOT / "apps" / "webui" / "crate_sync.py"
CRATE_SYNC_PATHS_PATH = REPO_ROOT / "apps" / "webui" / "crate_sync_paths.py"
STRICT_LINE_LIMIT = 1500


def _module_line_count(path: Path) -> int:
    return len(path.read_text(encoding="utf-8").splitlines())


def test_crate_sync_modules_stay_under_strict_line_limit() -> None:
    """[if] crate_sync or crate_sync_paths exceeds 1500 lines [then] fail, [else stop]."""
    assert _module_line_count(CRATE_SYNC_PATH) <= STRICT_LINE_LIMIT
    assert _module_line_count(CRATE_SYNC_PATHS_PATH) <= STRICT_LINE_LIMIT


def test_source_group_implementation_lives_in_crate_sync_paths() -> None:
    """[if] _source_group is not defined in crate_sync_paths [then] fail, [else stop]."""
    from apps.webui import crate_sync_paths

    assert crate_sync_paths._source_group is crate_sync._source_group


def test_file_size_over_limit_python_not_higher_than_merge_base() -> None:
    """[if] strict >1500 python count rose vs merge-base [then] fail, [else stop]."""
    import subprocess

    from scripts import quality_gate as qg

    def _over_count() -> int:
        for metric in qg._eval_size():
            if metric.key == "file_size.over_limit_python":
                return int(metric.value)
        raise AssertionError("file_size.over_limit_python missing from size eval")

    merge_base = subprocess.check_output(
        ["git", "merge-base", "HEAD", "origin/main"],
        cwd=REPO_ROOT,
        text=True,
    ).strip()
    head_count = _over_count()

    rels = [path.relative_to(REPO_ROOT).as_posix() for path in qg._python_files()]
    base_counts = line_counts_at(merge_base, rels, REPO_ROOT)
    base_count = sum(1 for count in base_counts.values() if count > qg.CFG.PY_FILE_LIMIT)
    assert head_count <= base_count


def test_baseline_burn_down_records_crate_sync_paths_split() -> None:
    """[if] baseline.json lacks ISSUE_11225_CRATE_SYNC_PATHS burn_down [then] fail, [else stop]."""
    payload = json.loads((REPO_ROOT / "ops" / "quality" / "baseline.json").read_text(encoding="utf-8"))
    row = payload["burn_down"]["ISSUE_11225_CRATE_SYNC_PATHS"]
    assert "crate_sync.py" in row["what"]
    assert "crate_sync_paths.py" in row["what"]
    assert "crate_sync_paths.py" in row["paid"]["file_size.over_limit_python"]
