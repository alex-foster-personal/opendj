"""v1 stem bundles must load MP3 and FLAC parts by their own container.

Sibling modules hold the tests; this file is the public import surface (issue #11012, parent #1390).

Split across ``stem_v1_containers_test_support.py``, ``test_stem_v1_containers_bundles.py``,
and ``test_stem_v1_containers_guards.py``.
"""

from __future__ import annotations

import pytest

from tests.webui.stem_v1_containers_test_support import (  # noqa: F401
    FFMPEG,
    FFPROBE,
    FRAME_MISMATCH_TOL_S,
    LAME,
    REAL_FLAC_BUNDLE,
    REAL_MP3_BUNDLE,
    _bundle_with_aligned_mp3_tolerance,
    _bundle_with_chained_mp3_tolerance,
    _bundle_with_codec,
    _bundle_with_silence_flac,
    _client,
    _copy_real_flac_bundle,
    _copy_real_mp3_bundle,
    _encode_joint_stereo_mp3,
    _encode_mp3_with_duration,
    _ffprobe_sample_count,
    _find_flac_final_frame_header_end,
    _first_mp3_channel_mode,
    _manifest,
    _read_flac_streaminfo,
    _require_ffmpeg,
    _require_ffprobe,
    _require_real_flac_bundle,
    _require_real_mp3_bundle,
    _transcode_part,
    _transcode_vbr_mp3_no_xing,
    _truncate_flac_after_metadata,
    _wav_bundle,
    _write_silence_wav,
    _write_sine_wav,
    _write_wav,
    _zero_mp3_tail_in_place,
)

pytestmark = pytest.mark.rb_parity
