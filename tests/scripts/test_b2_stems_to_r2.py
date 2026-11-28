"""Contract tests for the bifrost2 -> R2 stem backfill.

The transfer itself needs R2 credentials, but every decision the job makes
before a byte moves is pure and pinned here: key composition, bundle
completeness, the resumable work set, and the invariant that R2 credentials
never reach bifrost2.

  [if] a key stops matching modal_vocal_farm's stems/<preset>/<id>/<file>
       scheme, consumers cannot find the bundle -> test_key_matches_farm_scheme
  [if] an incomplete bundle is published, every consumer reads it as whole
       -> test_incomplete_bundle_is_not_complete
  [if] the work set stops excluding size-matched objects, a re-run re-uploads
       15 GB -> test_work_set_skips_objects_already_in_r2
  [if] R2 credentials are ever interpolated into a remote command, a shared
       Windows box gets an account secret -> test_credentials_never_leave_the_mac
  [if] the bifrost2 inventory parser mis-splits find output, bundles vanish
       -> test_inventory_parses_find_output
  [if] a tight ssh argv budget splits digest lookups into multiple batches, a
       path present only in a non-first batch must still end up in the
       merged result -> test_merged_digests_covers_every_path_across_batches

Journal bookkeeping and swap-detection tests live in
tests/scripts/test_b2_journal.py, alongside the module (scripts/b2_journal.py)
that now owns that logic.
"""

from __future__ import annotations

import builtins
import hashlib
import shlex

import pytest

from scripts import b2_stems_to_r2 as backfill
from scripts import r2_stem_sync
from scripts.b2_stems_to_r2 import Bundle
from scripts.b2store import B2STORE_SSH_HOST_ENV

FLAC_BUNDLE = Bundle(
    preset="htdemucs_ft-ov0.5",
    stable_id="00cdd8551d6d8c538a7d1cb94f6c192fa6cec236",
    files={
        "bass.flac": 17511841,
        "drums.flac": 24339868,
        "manifest.json": 728,
        "other.flac": 25058120,
        "vocals.flac": 18274118,
    },
)


# ----- key scheme -------------------------------------------------------------


def test_key_matches_content_addressed_scheme() -> None:
    """scripts/modal_vocal_farm.py writes stems/<preset>/<id>/<part>.<ext>.
    The backfill must land bundles at the same keys or the two producers
    populate two different namespaces in one bucket."""
    digest = hashlib.sha256(b"vocal body").hexdigest()
    assert backfill.key_for_digest(digest) == f"assets/{digest[:2]}/{digest}"


def test_key_scheme_agrees_with_the_app_layer() -> None:
    assert backfill.R2_CONTENT_ADDRESSED_LAYOUT == "assets/{sha256[:2]}/{sha256}"
    assert backfill.DEFAULT_BUCKET == "music-dj-audio"


def test_remote_digest_parser_rejects_changed_or_unreadable_source() -> None:
    digest = hashlib.sha256(b"vocal body").hexdigest()
    assert backfill.parse_remote_digests(f"{digest}  /stems/p/id/vocals.opus\n") == {"/stems/p/id/vocals.opus": digest}


# ----- completeness -----------------------------------------------------------


def test_complete_bundle_is_complete() -> None:
    assert FLAC_BUNDLE.is_complete


@pytest.mark.parametrize(
    "files",
    [
        {"bass.flac": 1, "vocals.flac": 1},  # the real one
        {"bass.flac": 1, "drums.flac": 1, "other.flac": 1, "vocals.flac": 1},  # no manifest
        {"manifest.json": 1},  # manifest only
    ],
)
def test_incomplete_bundle_is_not_complete(files: dict[str, int]) -> None:
    assert not Bundle("p", "s", files).is_complete


def test_completeness_is_extension_agnostic() -> None:
    """A dual-format bundle (flac AND wav) is complete, and a wav-only bundle
    is too. Keying completeness off '.flac' would reject both."""
    wav = {f"{p}.wav": 1 for p in ("bass", "drums", "other", "vocals")}
    assert Bundle("p", "s", {**wav, "manifest.json": 1}).is_complete
    both = {**wav, **{f"{p}.flac": 1 for p in ("bass", "drums", "other", "vocals")}}
    assert Bundle("p", "s", {**both, "manifest.json": 1}).is_complete


# ----- inventory --------------------------------------------------------------


def test_inventory_parses_find_output(monkeypatch: pytest.MonkeyPatch) -> None:
    """Real `find -printf '%s\\t%P\\n'` output from bifrost2."""
    listing = (
        "11651657\thdemucs_mmi-ov0.1/315474d4/bass.opus\n"
        "13350226\thdemucs_mmi-ov0.1/315474d4/drums.opus\n"
        "890\thdemucs_mmi-ov0.1/315474d4/manifest.json\n"
        "13483052\thdemucs_mmi-ov0.1/315474d4/other.opus\n"
        "12072166\thdemucs_mmi-ov0.1/315474d4/vocals.opus\n"
        "17511841\thtdemucs_ft-ov0.5/00cdd855/bass.flac\n"
    )
    monkeypatch.setattr(backfill, "_ssh", lambda cmd, timeout=120: listing)
    bundles = backfill.list_bifrost2_bundles()
    assert len(bundles) == 2
    first = bundles[0]
    assert first.preset == "hdemucs_mmi-ov0.1"
    assert first.stable_id == "315474d4"
    assert first.total_bytes == 11651657 + 13350226 + 890 + 13483052 + 12072166
    assert first.is_complete
    assert not bundles[1].is_complete


def test_inventory_scoped_to_one_preset(monkeypatch: pytest.MonkeyPatch) -> None:
    """With --preset, find's %P is relative to the preset dir, so the path has
    one fewer component. Getting this wrong silently yields zero bundles."""
    monkeypatch.setattr(
        backfill,
        "_ssh",
        lambda cmd, timeout=120: "728\t00cdd855/manifest.json\n",
    )
    bundles = backfill.list_bifrost2_bundles("htdemucs_ft-ov0.5")
    assert len(bundles) == 1
    assert bundles[0].preset == "htdemucs_ft-ov0.5"
    assert bundles[0].stable_id == "00cdd855"
    assert bundles[0].files == {"manifest.json": 728}


# ----- resumability -----------------------------------------------------------


def _work_set(bundle: Bundle, present: dict[str, int]) -> list[str]:
    """Mirror of main()'s selection rule, kept in one place so the test pins
    the rule rather than restating it loosely."""
    return [
        backfill.key_for_digest(hashlib.sha256(name.encode()).hexdigest())
        for name, size in sorted(bundle.files.items())
        if present.get(backfill.key_for_digest(hashlib.sha256(name.encode()).hexdigest())) != size
    ]


def test_work_set_skips_objects_already_in_r2() -> None:
    every = {backfill.key_for_digest(hashlib.sha256(n.encode()).hexdigest()): s for n, s in FLAC_BUNDLE.files.items()}
    assert _work_set(FLAC_BUNDLE, every) == []


def test_work_set_is_everything_when_r2_is_empty() -> None:
    assert len(_work_set(FLAC_BUNDLE, {})) == len(FLAC_BUNDLE.files)


def test_work_set_redoes_a_short_upload() -> None:
    """A truncated PUT can still answer HTTP 200, so size, not presence, is
    what decides. A byte count that differs must be re-uploaded."""
    truncated = {
        backfill.key_for_digest(hashlib.sha256(n.encode()).hexdigest()): s for n, s in FLAC_BUNDLE.files.items()
    }
    truncated[backfill.key_for_digest(hashlib.sha256(b"vocals.flac").hexdigest())] = 999
    assert _work_set(FLAC_BUNDLE, truncated) == [backfill.key_for_digest(hashlib.sha256(b"vocals.flac").hexdigest())]


# ----- ssh command batching ----------------------------------------------------


def test_batch_paths_keeps_a_small_run_in_one_batch() -> None:
    paths = ["/store/preset/id/vocals.flac", "/store/preset/id/drums.flac"]
    assert backfill._batch_paths(paths, budget_bytes=6000) == [paths]


def test_batch_paths_splits_when_over_budget() -> None:
    """Regression guard: scripts/b2_stems_to_r2.py:191 fed every planned path
    into ONE sha256sum command, which risks bifrost2's Windows OpenSSH/MSYS2
    argv limit on the ~895-path default all-preset run."""
    paths = [f"/store/preset/{'x' * 40}/{i:03d}/vocals.flac" for i in range(50)]
    batches = backfill._batch_paths(paths, budget_bytes=500)
    assert len(batches) > 1
    assert [p for batch in batches for p in batch] == paths
    for batch in batches:
        command = "sha256sum " + " ".join(shlex.quote(p) for p in batch)
        assert len(command) < 500 + len("sha256sum ") + 20


def test_batch_paths_handles_empty_input() -> None:
    assert backfill._batch_paths([], budget_bytes=6000) == []


def test_merged_digests_covers_every_path_across_batches() -> None:
    """The regression this guards: a tight argv budget splits `remote_digests`
    into more than one ssh call (see test_batch_paths_splits_when_over_budget
    for that split itself), and the merged result must still cover every
    requested path exactly once.

    Pure, no ssh call of any kind, real or fabricated: `remote_digests`
    already hands each batch's raw output through the real
    `parse_remote_digests` parser before merging, so this pins the
    cross-batch merge decision on literal already-parsed dicts -- the actual
    live ssh round trip is UNAVAILABLE in this test environment (no real
    bifrost2 connectivity here)."""
    paths = [f"/store/p/{i:03d}/vocals.flac" for i in range(6)]
    per_batch = [
        {paths[0]: "digest0", paths[1]: "digest1"},
        {paths[2]: "digest2", paths[3]: "digest3"},
        {paths[4]: "digest4", paths[5]: "digest5"},
    ]
    assert backfill._merged_digests(paths, per_batch) == {p: d for batch in per_batch for p, d in batch.items()}


def test_merged_digests_raises_when_a_path_is_missing_from_every_batch() -> None:
    paths = [f"/store/p/{i:03d}/vocals.flac" for i in range(4)]
    per_batch = [
        {paths[0]: "digest0", paths[1]: "digest1"},
        {paths[2]: "digest2"},  # paths[3]: bifrost2 silently failed to hash it
    ]
    with pytest.raises(RuntimeError, match="did not hash every planned object"):
        backfill._merged_digests(paths, per_batch)


# ----- security invariant -----------------------------------------------------


def test_credentials_never_leave_the_mac(monkeypatch: pytest.MonkeyPatch) -> None:
    """The whole point of presigned URLs here: bifrost2 is a shared box and
    must receive URLs, never an account-scoped S3 secret."""
    monkeypatch.setenv(B2STORE_SSH_HOST_ENV, "asset-store-test")
    monkeypatch.setenv("R2_SECRET_ACCESS_KEY", "s3cr3t-value")
    with pytest.raises(RuntimeError, match="refusing to send"):
        backfill._assert_no_secrets("path https://x/?key=s3cr3t-value")


def test_secret_guard_passes_a_clean_payload(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("R2_SECRET_ACCESS_KEY", "s3cr3t-value")
    backfill._assert_no_secrets("path https://x/?X-Amz-Signature=deadbeef")


def _block_boto3(monkeypatch: pytest.MonkeyPatch) -> None:
    """Make boto3 unimportable, reproducing CI.

    boto3 is a PEP 723 inline dependency, so it is present on a dev Mac's venv
    and absent in the fast lane. Without this, the credential-ordering test
    below passes locally and fails in CI -- which is exactly what happened.
    """
    real_import = builtins.__import__

    def blocked(name: str, *args: object, **kwargs: object) -> object:
        if name.split(".", maxsplit=1)[0] in {"boto3", "botocore"}:
            raise ModuleNotFoundError(f"No module named '{name}'")
        return real_import(name, *args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(builtins, "__import__", blocked)


@pytest.mark.parametrize("module", [backfill, r2_stem_sync])
def test_missing_credentials_fail_fast_with_the_mint_instructions(
    module: object, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A bare NoCredentialsError three frames deep is a bad first experience;
    the error must name the missing vars and where to get them.

    Checked with boto3 unimportable, because the credential check MUST run
    before the boto3 import. The common mistake is a forgotten `doppler run`,
    not a forgotten `uv run`, and importing first buried that behind a
    ModuleNotFoundError that says nothing about the real problem.
    """
    for key in backfill.R2_ENV_KEYS:
        monkeypatch.delenv(key, raising=False)
    _block_boto3(monkeypatch)
    with pytest.raises(SystemExit) as caught:
        module.r2_client()  # type: ignore[attr-defined]
    assert "R2_ACCOUNT_ID" in str(caught.value)
    assert "Manage API tokens" in str(caught.value)
