"""Read the flag file, once, at startup.

THE FILE.  ``<data-dir>/feature-flags.json``, a flat JSON object of
``{"<flag_id>": true|false}``.  Override the location with
``MDT_FEATURE_FLAGS_FILE`` (a lane, a test, a packaged build pointing at a
read-only default).  No file at all is the NORMAL state: flags are opt-in
overrides, so every declared flag simply sits at its declared default.

FLAGS ARE DECLARED IN CODE, NOT IN THE FILE.  :data:`FLAGS` is the registry,
and the file may only OVERRIDE what is declared there.  That is what makes
every failure loud:

  * a key in the file that no :class:`FlagDef` declares  -> :class:`FlagFileError`
    (otherwise ``"enable_fast_pathh": true`` sits in a file doing nothing,
    forever, while somebody swears the flag is on);
  * a non-boolean value                                  -> :class:`FlagFileError`
    (``"1"`` is not ``true``, and reading it as either is a guess);
  * ``enabled("typo")`` at a call site                   -> ``KeyError``
    (a flag nobody declared must not read as "off by default", which would
    disable a code path silently and permanently).

WHY THE REGISTRY IS EXPLICIT.  Every entry represents a real shipped code path,
with ownership, a retirement date and a note explaining its refusal behavior.
The file may only override these declared definitions; it cannot create a new
capability by naming an undeclared key.

READ AT STARTUP, NOT PER CALL.  ``apps.engine_core.app.create_app`` calls
:func:`load_flags` once and mounts the store on ``app.state``.  A flag is a
deploy-time decision; re-reading the file per request would make it a runtime
one and let a half-written file change behaviour mid-request.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from apps.feature_flags.persistence import (
    FLAGS_FILE_ENV,
    FLAGS_FILENAME,
    FlagFileError,
    flags_path,
    read_overrides,
)
from apps.feature_flags.profiles import STORE_PROFILE, profile_path, selected_profile
from apps.shared.sandbox import (
    STORE_BUILD_REFUSAL_CODE,
    STORE_BUILD_REFUSAL_TITLE,
    store_build_refusal_message,
)

@dataclass(frozen=True)
class FlagDef:
    """One declared flag.

    ``owner`` and ``retire_by`` are required because a flag is TEMPORARY by
    definition.  A flag with no owner and no end date is how a codebase ends
    up with forty of them and two live branches per flag.

    ``sandbox_gated`` is required, not defaulted, for the same reason: it is a
    claim about the capability ("the macOS App Sandbox actually forbids
    this"), not a convenience, and a silent False for every future flag would
    let a genuinely sandbox-broken capability ship with no runtime refusal
    (SAND-04) merely because nobody remembered to opt it in.
    """

    flag_id: str
    default: bool
    owner: str
    note: str
    retire_by: str
    sandbox_gated: bool


@dataclass(frozen=True)
class FlagState:
    """A resolved flag, as the HTTP surface reports it."""

    flag_id: str
    enabled: bool
    default: bool
    overridden: bool
    owner: str
    note: str
    retire_by: str
    sandbox_gated: bool


#: Every declared production flag; see the module docstring.
FLAGS: tuple[FlagDef, ...] = (
    FlagDef(
        flag_id="usb.export",
        default=True,
        owner="maintainer",
        note=(
            "USB export and drive discovery. ON everywhere except the Mac App "
            "Store build, which selects the 'appstore' profile (see "
            "apps/feature_flags/profiles/) turning it off: a sandboxed "
            "process cannot list /Volumes at all, so the "
            "feature cannot work there and must not appear to. Turning the "
            "flag off is what makes the store build a CONFIG of this build "
            "rather than a fork of it. See SAND-02 in "
            "private-path-redacted."
        ),
        retire_by="2027-03-01",
        sandbox_gated=True,
    ),
    FlagDef(
        flag_id="lighting.output",
        default=False,
        owner="maintainer",
        note=(
            "Lighting output (LIGHT-9913): the lighting feed, OS2L, Art-Net, sACN "
            "and show routes under /api/v1/lighting. OFF until the feed and the "
            "flash limiter have landed; while off every lighting route refuses "
            "explicitly with this flag id, never a silent empty stream. Specs: "
            "private-path-redacted/."
        ),
        retire_by="2027-06-01",
        sandbox_gated=False,
    ),
    FlagDef(
        flag_id="local_stems.executor",
        default=True,
        owner="maintainer",
        note=(
            "On-device stem separation for local-only CloudSync policy "
            "(issue #1866). OFF hides the path with an explicit refusal; "
            "never a silent no-op."
        ),
        retire_by="2027-03-01",
        sandbox_gated=False,
    ),
    FlagDef(
        flag_id="sets.recording",
        default=True,
        owner="maintainer",
        note=(
            "Set recording (REC: master mix, loopback, external input), SET-12. "
            "The v1 fallback if the packaged-build verify fails: OFF hides the "
            "REC controls and POST /api/sets/recorder/start answers 403 "
            "'set recording is disabled in this build', never a broken start."
        ),
        retire_by="2027-03-01",
        sandbox_gated=False,
    ),
    FlagDef(
        flag_id="shell.backstage",
        default=False,
        owner="maintainer",
        note=(
            "Backstage shell, option A 'Desk' (the maintainer, Tue 13 Oct 2026). ON swaps "
            "the flat sidebar for Gig + grouped Backstage nav and opens /admin "
            "panels one at a time by ?p=<id>. OFF (default) leaves the shell "
            "exactly as before. Retire once Backstage is the only shell."
        ),
        retire_by="2027-04-01",
        sandbox_gated=False,
    ),
    FlagDef(
        flag_id="ui.react.deck",
        default=False,
        owner="maintainer",
        note=(
            "React twins for the deck's leaf controls (v2 UI migration, "
            "REACT-01). ON renders PadStrip, PadModeMenu, StemRow, "
            "DeckErrorBanner, SecondaryLoadBadge and HotCueProposalLabel "
            "through their React twins via ReactIsland, with the same props "
            "and callbacks. BeatJump stays Svelte (it reads the per-frame "
            "position). OFF, or flags unread, keeps every Svelte original."
        ),
        retire_by="2027-03-01",
        sandbox_gated=False,
    ),
    FlagDef(
        flag_id="b2b.partner_audio",
        default=False,
        owner="maintainer",
        note=(
            "B2BAUDIO-01..06: stream the paired partner's master into this laptop's room "
            "output over WebRTC, delaying this laptop's own room output by the measured "
            "stream latency. The stopgap before the shared booth. Needs link.tempo_sync "
            "(pairing) too. OFF by default; the shared booth replaces it. OFF: every "
            "/api/v1/b2b/partner-audio route answers 403 with the reason."
        ),
        retire_by="2027-03-01",
        sandbox_gated=False,
    ),
    FlagDef(
        flag_id="b2b.shared_booth",
        default=True,
        owner="maintainer",
        note=(
            "B2BBOOTH-01..19: the shared booth, one booth and four decks driven from both "
            "paired laptops (ordered log on the inviter, grab lease, turn lock, audio laptop). "
            "ON since the two-host acceptance walk passed (B2BBOOTH-16134f, Wed 18 Nov 2026). Needs link.tempo_sync "
            "(pairing) too. OFF: every /api/v1/b2b/booth route answers 403 with the reason."
        ),
        retire_by="2027-03-01",
        sandbox_gated=False,
    ),
    FlagDef(
        flag_id="link.tempo_sync",
        default=True,
        owner="maintainer",
        note=(
            "Ableton Link tempo sync and B2B Link pairing, through a Carabiner sidecar on "
            "localhost (LINK-10, LINK-11; GPL stays out of this binary, LINK-05 D1). ON since "
            "Wed 18 Nov 2026. OFF: the B2B LINK button stays inert and /api/v1/link and "
            "/api/v1/b2b answer 403 with the reason. Disabling also closes "
            "GET /api/v1/link/clock/ws with RFC 6455 code 1008 (issue #13575)."
        ),
        retire_by="2027-03-01",
        sandbox_gated=False,
    ),
    FlagDef(
        flag_id="cmdk.v2",
        default=True,
        owner="maintainer",
        note=(
            "The redesigned Cmd K bar (CMDK-04..07, design artifact Thu 8 Oct "
            "2026): one in-memory search over the open playlist and the whole "
            "collection, the library's filters as an icon row, deck rings above "
            "the bar. ON by default since issue #9463; OFF restores the shipped "
            "CMDK-01..03 bar unchanged."
        ),
        retire_by="2027-03-01",
        sandbox_gated=False,
    ),
    FlagDef(
        flag_id="sets.routes_view",
        default=False,
        owner="maintainer",
        note=(
            "Set routes view (SET-6586): the Routes toggle, route glyphs on set "
            "tabs and Make component in a playlist. OFF by default while the "
            "view is new; OFF hides the controls and the playlist shows the "
            "plain track table, the HTTP routes stay available."
        ),
        retire_by="2027-03-01",
        sandbox_gated=False,
    ),
    FlagDef(
        flag_id="sets.replay_live",
        default=False,
        owner="maintainer",
        note=(
            "Live set replay (SETREC-17109): /performance?replay=<session id or bundle URL> "
            "loads a recorded set into the real deck page, plays the recorded mix and "
            "drives every deck load, play and mixer control at its recorded time. OFF "
            "(default) ignores the replay parameter and the replay-live bundle route "
            "answers 404."
        ),
        retire_by="2027-05-01",
        sandbox_gated=False,
    ),
    FlagDef(
        flag_id="deck.snapped_jump",
        default=True,
        owner="maintainer",
        note=(
            "Snapped deck jumps (DECKUX-6794, private-path-redacted): "
            "Cmd/Ctrl+Left and Right (and Cmd+A/D) jump the selected deck on a "
            "fixed 4-bar grid from bar 1 (Shift 8), stopping at section starts, "
            "so Right then Left replays the same block. ON binds the keys; OFF "
            "is the kill switch."
        ),
        retire_by="2027-03-01",
        sandbox_gated=False,
    ),
    FlagDef(
        flag_id="cmdk.v2.preview",
        default=True,
        owner="maintainer",
        note=(
            "Cmd K v2 slice 2 (CMDK-07..10, issue #6090): the preview strip above "
            "the bar for the highlighted track, the left and right arrows "
            "previewing it in the headphone cue in phase with the master, and the "
            "deck picker on Enter. Needs cmdk.v2. OFF keeps the bar as slice 1 "
            "left it."
        ),
        retire_by="2027-03-01",
        sandbox_gated=False,
    ),
    FlagDef(
        flag_id="cmdk.v2.preview_inline",
        default=False,
        owner="maintainer",
        note=(
            "Cmd K v2 preview option C (CMDK-10, issue #6090): draw the preview "
            "inside the highlighted row instead of the strip above the bar, so "
            "the two can be compared for performance. Needs cmdk.v2.preview."
        ),
        retire_by="2027-03-01",
        sandbox_gated=False,
    ),
    FlagDef(
        flag_id="dj.tryer",
        default=False,
        owner="maintainer",
        note=(
            "The transition try-er page (TRYER-14, Tue 27 Oct 2026): render N "
            "candidate transitions for a pair, audition them, pick one. OFF hides "
            "the page; the HTTP, CLI and MCP try-er surfaces stay on for agents."
        ),
        retire_by="2027-04-01",
        sandbox_gated=False,
    ),
    FlagDef(
        flag_id="cmdk.v2.actions",
        default=True,
        owner="maintainer",
        note=(
            "Cmd K v2 settings and commands as results (CMDK-11..14, issue #6091): "
            "one typed character searches only settings, commands and recent loads, "
            "tracks join from two, and holding Cmd (Ctrl off macOS) numbers the "
            "first nine rows for a quick pick. Needs cmdk.v2."
        ),
        retire_by="2027-03-01",
        sandbox_gated=False,
    ),
    FlagDef(
        flag_id="cmdk.v2.pairs",
        default=False,
        owner="maintainer",
        note=(
            "Cmd K v2 pairs on open (CMDK-17..19, issue #6092): with nothing typed "
            "the bar opens on the master deck's pairs, each drawn with the Comet "
            "lightning edge and an aligned or loose chip; an aligned pair loads at "
            "its captured sync offset with the fader at 0. Needs cmdk.v2.actions."
        ),
        retire_by="2027-03-01",
        sandbox_gated=False,
    ),
    FlagDef(
        flag_id="cmdk.v2.ai",
        default=False,
        owner="maintainer",
        note=(
            "Cmd K v2 AI search (CMDK-20..22, issue #6093): Tab switches the bar to AI "
            "search, which shortlists tracks that mix into the master and ranks them by "
            "one JEV call on OpenRouter; with no OPENROUTER_API_KEY it shows an add-key "
            "row instead. Needs cmdk.v2."
        ),
        retire_by="2027-03-01",
        sandbox_gated=False,
    ),
    FlagDef(
        flag_id="library.pair_edge_pulses",
        default=False,
        owner="maintainer",
        note=(
            "PAIR-09's earlier in-row pulses: three pulses lapping a paired "
            "row's ring forever while a partner is on a deck. OFF ships the "
            "Comet edge (one lap on view and on hover, then still), which the maintainer "
            "picked Thu 8 Oct 2026; kept so the looping version can come back "
            "if it measures fine for performance."
        ),
        retire_by="2027-03-01",
        sandbox_gated=False,
    ),
    FlagDef(
        flag_id="library.art_thumbnails",
        default=True,
        owner="maintainer",
        note=(
            "ARTTHUMB-8592 (issue #8592): playlist art thumbnails in the sidebar and "
            "the /playlists card grid, behind the library_sidebar_art view option. "
            "ON by default; OFF hides the option, the sidebar tiles and the grid "
            "link. GET /api/v1/playlists/{id}/thumbnail stays on for agents."
        ),
        retire_by="2027-05-01",
        sandbox_gated=False,
    ),
    FlagDef(
        flag_id="assistant.sidebar",
        default=True,
        owner="maintainer",
        note=(
            "The agent sidebar (AISIDE-7892f, AISIDE-7892j): the right-edge tab, the "
            "Cmd+I chord and its hotkeys row. ON by default so a new user "
            "finds OJ (WEBUI-16290); OFF hides all three; the HTTP "
            "assistant routes stay on for agents, and the gateway Worker is "
            "not deployed by this code."
        ),
        retire_by="2027-04-01",
        sandbox_gated=False,
    ),
    FlagDef(
        flag_id="waveform.quick_settings",
        default=True,
        owner="maintainer",
        note=(
            "WAVEQS-8348..8348e (issue #8343): the top bar's waveform glyph that opens the "
            "waveform quick-settings popover, a second view over the same ui-prefs the "
            "Settings overlay edits. ON by default; OFF hides the glyph and every "
            "setting stays reachable in Settings."
        ),
        retire_by="2027-03-01",
        sandbox_gated=False,
    ),
    FlagDef(
        flag_id="fx.beat_rack",
        default=False,
        owner="maintainer",
        note=(
            "Beat FX unit graph (BEATFX, issue #9782): each channel's post-fader send "
            "and dry nodes, one kernel slot hosting the shared echo kernel, the wet "
            "joining the master gain. OFF (default) builds today's channel graph with "
            "no beat FX node, and every beat_fx and beat_fx_release command is refused "
            "with the reason fx.beat_rack is off (issue #9783)."
        ),
        retire_by="2027-05-01",
        sandbox_gated=False,
    ),
)

APP_MODE_IDS: tuple[str, ...] = (
    "performance",
    "library-management",
    "library",
    "music-player",
)

#: Per-mode in-scope flag ids (PERFMODE-07 / issue #2041).
#: Performance keeps the current surface flags. Unbuilt modes are empty
#: until those contracts exist. Membership is not availability: APP_MODES
#: rows stay available:false regardless of this table.
APP_MODE_FEATURE_FLAGS: dict[str, frozenset[str]] = {
    "performance": frozenset({"usb.export", "local_stems.executor"}),
    "library-management": frozenset(),
    "library": frozenset(),
    "music-player": frozenset(),
}


def _check_mode_feature_flags(
    *,
    defs: tuple[FlagDef, ...] = FLAGS,
    table: dict[str, frozenset[str]] = APP_MODE_FEATURE_FLAGS,
) -> None:
    declared = {definition.flag_id for definition in defs}
    if set(table) != set(APP_MODE_IDS):
        raise KeyError(
            f"APP_MODE_FEATURE_FLAGS keys {sorted(table)} must equal "
            f"APP_MODE_IDS {list(APP_MODE_IDS)}"
        )
    for _mode_id, flag_ids in table.items():
        unknown = sorted(flag_ids - declared)
        if unknown:
            raise KeyError(
                f"undeclared feature flag {unknown[0]!r}: add a FlagDef to "
                "apps.feature_flags.store.FLAGS before reading it. Declared: "
                f"{sorted(declared)}"
            )


_check_mode_feature_flags()


@dataclass(frozen=True)
class FlagRefusal:
    """The fourth refusal shape (SAND-01), independent of any wire model.

    Lives beside :class:`FlagState` rather than in ``apps.engine_core.account.api``
    so a route enforcing a flag (a USB gate) and a route disclosing it
    (``/api/v1/flags``) compute the SAME refusal from the SAME inputs instead
    of each guessing at attribution on its own (SAND-01 review, PR #1668).
    """

    code: str
    message: str
    ui_title: str


def store_build_refusal(
    flag: FlagState, *, from_store_profile: bool, sandboxed: bool
) -> FlagRefusal | None:
    """The fourth refusal for a flag the sandbox blocks, else None.

    Two independent paths to the SAME refusal (SAND-04): the shipped App
    Store profile turned the flag off (a CONFIG fact, checked below), or this
    process is genuinely inside the sandbox right now regardless of what the
    flag says (a RUNTIME fact, checked first). The second path exists because
    a mis-packaged bundle can ship the FULL profile -- so the flag reads
    "on" -- while still running inside Apple's sandbox, and the capability is
    exactly as dead either way; deriving the refusal from ``flag.enabled``
    alone would report the panel as fully available while the daemon's own
    USB routes 503.

    Returns ``None`` for every other reason a flag can be off (a plain local
    override, an explicit ``MDT_FEATURE_FLAGS_FILE``): a caller must not
    blame Apple's sandbox for a decision nobody but this machine made.
    """
    if flag.sandbox_gated and sandboxed:
        return FlagRefusal(
            code=STORE_BUILD_REFUSAL_CODE,
            message=store_build_refusal_message(
                flag.flag_id,
                because=(
                    "this process is running inside the macOS App Sandbox, "
                    "which does not permit it."
                ),
            ),
            ui_title=STORE_BUILD_REFUSAL_TITLE,
        )
    if flag.enabled or not flag.overridden or not from_store_profile:
        return None
    return FlagRefusal(
        code=STORE_BUILD_REFUSAL_CODE,
        message=store_build_refusal_message(
            flag.flag_id,
            because=(
                "the macOS App Sandbox does not permit it, so the "
                f"{STORE_PROFILE!r} build profile ships with this flag off."
            ),
        ),
        ui_title=STORE_BUILD_REFUSAL_TITLE,
    )


class FlagStore:
    """The resolved flag set for this process.

    Immutable after construction: the whole point of "read at startup" is that
    every call in one boot gets the same answer.
    """

    def __init__(
        self,
        *,
        defs: tuple[FlagDef, ...],
        overrides: dict[str, bool],
        path: Path,
        file_present: bool,
    ) -> None:
        self._defs: dict[str, FlagDef] = {
            definition.flag_id: definition for definition in defs
        }
        self._overrides = dict(overrides)
        self._path = path
        self._file_present = file_present

    @property
    def path(self) -> Path:
        """The file this store was resolved from, present or not."""
        return self._path

    @property
    def file_present(self) -> bool:
        """False when every flag is sitting at its declared default."""
        return self._file_present

    def enabled(self, flag_id: str) -> bool:
        """Is this code path on?

        ``KeyError`` for an undeclared flag, never False. A typo that reads as
        "off" disables a branch silently and is unfindable by grep.
        """
        definition = self._defs.get(flag_id)
        if definition is None:
            declared = sorted(self._defs) or ["<none declared>"]
            raise KeyError(
                f"undeclared feature flag {flag_id!r}: add a FlagDef to "
                f"apps/feature_flags/store.FLAGS before reading it. Declared: "
                f"{declared}"
            )
        return self._overrides.get(flag_id, definition.default)

    def enabled_for_mode(self, mode_id: str, flag_id: str) -> bool:
        """Is this flag in-scope for the mode and on for this process?

        ``KeyError`` for an undeclared flag (via ``enabled``) or mode id.
        A declared flag missing from the mode's set returns ``False``.
        """
        process_on = self.enabled(flag_id)
        try:
            in_scope = APP_MODE_FEATURE_FLAGS[mode_id]
        except KeyError:
            raise KeyError(
                f"undeclared app mode {mode_id!r}: must be one of "
                f"{list(APP_MODE_IDS)}"
            ) from None
        if flag_id not in in_scope:
            return False
        return process_on

    def state(self, flag_id: str) -> FlagState:
        """The resolved state of one declared flag. ``KeyError`` if undeclared."""
        definition = self._defs.get(flag_id)
        if definition is None:
            declared = sorted(self._defs) or ["<none declared>"]
            raise KeyError(
                f"undeclared feature flag {flag_id!r}: add a FlagDef to "
                f"apps/feature_flags/store.FLAGS before reading it. Declared: "
                f"{declared}"
            )
        return FlagState(
            flag_id=definition.flag_id,
            enabled=self._overrides.get(definition.flag_id, definition.default),
            default=definition.default,
            overridden=definition.flag_id in self._overrides,
            owner=definition.owner,
            note=definition.note,
            retire_by=definition.retire_by,
            sandbox_gated=definition.sandbox_gated,
        )

    def snapshot(self) -> tuple[FlagState, ...]:
        """Every declared flag and where its value came from."""
        return tuple(self.state(flag_id) for flag_id in self._defs)


def load_flags(
    data_dir: Path | str, *, defs: tuple[FlagDef, ...] = FLAGS
) -> FlagStore:
    """Resolve the flag set for this boot. No network, ever (FLAG-02).

    ``defs`` is injectable so the loader is testable without fabricating a
    production flag nothing uses.
    """
    path = flags_path(data_dir)
    declared = frozenset(definition.flag_id for definition in defs)
    file_present = path.is_file()
    overrides = read_overrides(path, declared) if file_present else {}
    return FlagStore(
        defs=defs,
        overrides=overrides,
        path=path,
        file_present=file_present,
    )


def store_profile_is_source(store: FlagStore) -> bool:
    """Did the shipped App Store profile supply this process's flag values?

    THREE conditions, and each rules out a way of blaming Apple for something
    else. The profile must be the store one BY NAME, because the SAND-01
    sentence names Apple's sandbox and a future non-store profile would make
    that a fresh lie in the same shape. The resolved file must actually BE
    that profile's file, because ``MDT_FEATURE_FLAGS_FILE`` beats a named
    profile (see apps/feature_flags/profiles.py) and a lane pointing at a
    scratch file is not a store build. And the caller checks ``overridden``
    per flag, so a flag merely sitting at an off default is not attributed to
    the profile either.

    Lives here rather than in ``apps.engine_core.account.api`` so any future
    reader of the flag store can attribute a value to the shipped profile
    without duplicating this reasoning.
    """
    if selected_profile() != STORE_PROFILE:
        return False
    return Path(store.path) == profile_path(STORE_PROFILE)


__all__ = [
    "APP_MODE_FEATURE_FLAGS",
    "APP_MODE_IDS",
    "FLAGS",
    "FLAGS_FILENAME",
    "FLAGS_FILE_ENV",
    "FlagDef",
    "FlagFileError",
    "FlagRefusal",
    "FlagState",
    "FlagStore",
    "flags_path",
    "load_flags",
    "store_build_refusal",
    "store_profile_is_source",
]
