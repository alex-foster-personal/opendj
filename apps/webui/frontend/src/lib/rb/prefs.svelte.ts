/**
 * localStorage-backed UI prefs for the /performance browser (FR-1).
 *
 * Rune module - the .svelte.ts extension is REQUIRED for $state
 * (RECON-FRONTEND 10.1). One JSON blob under STORAGE_KEY.
 *
 * Fail-fast policy: a MISSING key is the real first-run state and yields
 * the documented defaults; a PRESENT but malformed blob throws loudly
 * (no silent reset - clear the key to recover). The app is SPA-only
 * (ssr=false in +layout.ts) so localStorage always exists in the browser;
 * the typeof guard only protects unit tests.
 */

import { announceMasterMono } from './master-mono';
import { announceEqVoicing, assertEqVoicing } from './eq-voicing';
import { setCrossfaderCurveLaw } from './crossfader-gain-law';
import {
	isChannelFaderCurve,
	setChannelFaderCurveLaw,
	type ChannelFaderCurve
} from './channel-fader-gain-law';
import {
	announceTalkoverSettings,
	type TalkoverSettingsLevelDb,
	type TalkoverSettingsMode
} from './talkover-settings';
import {
	announceMasterAttenuator,
	assertMasterAttenuatorDb,
	type MasterAttenuatorDb
} from './master-attenuator';
import {
	DEFAULT_TRIM_RANGE_DB,
	TRIM_RANGE_DB_VALUES,
	announceTrimRange,
	assertTrimRangeDb,
	type TrimRangeDb
} from './trim-law';
import {
	externalOutputsProblem,
	isMixerMode,
	validateExternalOutputs,
	type ExternalOutputs,
	type MixerMode
} from './mixer-mode';
import {
	beatJumpSizesFromPrefs,
	beatJumpSizesToPrefs,
	onBeatJumpSizeChange,
	restoreBeatJumpSizes,
	type BeatJumpSizesByDeck
} from './beat-jump-size.svelte';
import {
	DRAG_DEFAULTS,
	applyDragSensitivity,
	validateDragSensitivity,
	type DragSensitivityPrefs
} from './drag-sensitivity.svelte';
import {
	validateDeckLayoutFields,
	makeDeckLayoutSetters,
	DECK_LAYOUT_DURATIONS_MS,
	type DeckLayoutDurationMs,
	type DeckLayoutMode
} from './deck-layout-prefs';
import {
	makeTopbarViewSetters,
	TOPBAR_VIEW_DEFAULTS,
	validateTopbarViewFields,
	type TopbarViewPrefsState
} from './topbar-view-prefs';
import {
	makePlaylistTreeViewSetters,
	validatePlaylistTreeViewField,
	type PlaylistTreeViewMode
} from './playlist-tree-view-prefs';
import {
	PIN_VISIBLE_DAYS_DEFAULT,
	PIN_VISIBLE_DAYS_MAX,
	PIN_VISIBLE_DAYS_MIN,
	isPinVisibleDays
} from '$lib/rb/feedback-pin-age';
import type { PreviewBeatSync } from '$lib/player/preview-beat-sync';
import { isAutoCueLevel, type AutoCueLevel } from '$lib/player/auto-cue-level';
import { DEFAULT_DECIDE_AFTER_S } from '$lib/rb/auto-play-early';
import {
	parseWaveHeight,
	validateWaveHeightPrefFields,
	WAVE_HEIGHT_DEFAULT,
	WAVE_HEIGHT_PREF_DEFAULTS,
	type WaveHeight
} from '$lib/rb/wave-height';
import {
	parseWaveformDesignPref,
	WAVEFORM_DESIGN_PREF_DEFAULT,
	type WaveformDesignPref
} from '$lib/rb/waveform-design';
import {
	parseWavePalettePref,
	WAVE_PALETTE_PREF_DEFAULT,
	type WavePaletteChoice,
	type WavePalettePref
} from '$lib/rb/wave-palette';
import { makeJogRadialWaveformSetters } from './jog-radial-prefs';
import {
	WAVE_ZOOM_PREF_DEFAULTS,
	deckWaveZoom,
	parseWavePlayheadMode,
	parseWaveZoom,
	stepWaveZoom,
	validateWaveZoomPrefFields,
	type WavePlayheadMode,
	type WaveZoom,
	type WaveZoomPrefsState
} from './wave-zoom';
import { EQ_VOICING_DEFAULT, type DeckId, type EqVoicing } from '$lib/player/constants';
// Re-exported for the performance IPC, which is at its import fan-out limit.
export { deckWaveZoom, parseWavePlayheadMode, parseWaveZoom, type WavePlayheadMode, type WaveZoom };
import {
	DECK_NUMBER_ART_PREF_DEFAULTS,
	DECK_NUMBER_ART_VALUES,
	parseDeckNumberArt,
	requireDeckNumberArt,
	validateDeckNumberArtPrefFields,
	type DeckNumberArt,
	type DeckNumberArtPrefsState
} from './deck-number-art';
// Re-exported for the performance IPC (import fan-out limit).
export { requireDeckNumberArt, type DeckNumberArt };
import {
	AUTO_ANALYZE_PREF_DEFAULTS,
	makeAutoAnalyzeSetters,
	validateAutoAnalyzePrefFields,
	type AutoAnalyzePrefsState
} from './auto-analyze-prefs';
import {
	ANALYSIS_CHOICE_PREF_DEFAULTS,
	makeAnalysisChoiceSetters,
	validateAnalysisChoicePrefFields,
	type AnalysisChoicePrefsState
} from './analysis-choice-prefs';
import {
	SECTION_OVERLAY_PREF_DEFAULTS,
	makeSectionOverlaySetters,
	validateSectionOverlayPrefFields,
	type SectionOverlayPrefsState
} from './section-overlay-prefs';
import {
	SPEAKER_LINK_PREF_DEFAULTS,
	makeSpeakerLinkSetters,
	validateSpeakerLinkPrefFields,
	type SpeakerLinkPrefsState
} from './speaker-link-prefs';
import { DEFAULT_STEM_ROW_MODE, type StemRowMode } from './stem-row-mode';
import {
	KEYBOARD_PREF_DEFAULTS,
	makeKeyboardSetters,
	validateKeyboardPrefFields,
	type KeyboardPrefsState
} from '$lib/keyboard/keyboard-prefs';
import {
	TEMPO_LANE_PREF_DEFAULTS,
	makeTempoLaneSetters,
	validateTempoLanePrefFields,
	type TempoLanePrefsState
} from './tempo-lane-prefs';
import {
	CUE_MARKER_PREF_DEFAULTS,
	makeCueMarkerSetters,
	validateCueMarkerPrefFields,
	type CueMarkerPrefsState
} from './cue-marker-prefs';
import {
	VOCAL_LANE_PREF_DEFAULTS,
	makeVocalLaneSetters,
	validateVocalLanePrefFields,
	type VocalLanePrefsState
} from './vocal-lane-prefs';
import {
	CLICK_TRACK_PREF_DEFAULTS,
	makeClickTrackSetters,
	validateClickTrackPrefFields,
	type ClickTrackPrefsState
} from './click-track-prefs';
import {
	WAVE_GRID_LINES_PREF_DEFAULTS,
	makeWaveGridLinesSetter,
	validateWaveGridLinesPrefFields,
	type WaveGridLinesPrefsState
} from './wave-grid-lines';
import {
	LIBRARY_FILTER_PREF_DEFAULTS,
	makeLibraryFilterSetters,
	validateLibraryFilterPrefFields
} from './library-filter-prefs';
import {
	COMPATIBLE_FILTER_DEFAULTS,
	validateCompatibleFilterPrefs,
	type CompatibleFilterPrefs
} from './compatible-filter-prefs';
import {
	RELATED_CRITERIA_DEFAULTS,
	validateRelatedCriteriaPrefs,
	type RelatedCriteriaPrefs
} from './related-criteria-prefs';
import { canonicalizeLibraryKeyFilter, validateLibraryKeyFilterField } from './library-key-filter';
import { isPageGoingAway } from '$lib/api/lifecycle-abort';
import { reportSettingSaveError } from '$lib/settings/setting-save-errors';
import { DECK_OFFSETS, type DeckOffset } from '$lib/rb/midi/deck-offset';
import { makeLevelCalibrationSetters } from './level-calibration-prefs';
import {
	LYRICS_PREF_DEFAULTS,
	makeLyricsPrefSetters,
	validateLyricsPrefFields,
	type LyricsLoadStrategy,
	type LyricsPrefs
} from './lyrics-prefs';
import {
	APP_MODE_PREF_DEFAULTS,
	appModePosture,
	bindAppModePrefSetters,
	mergeAppModePrefsFromParsed,
	type AppModePrefs
} from './app-mode-prefs';
import type { AppModeId } from './app-mode';
import {
	GIG_HELPER_PREF_DEFAULTS,
	bindGigHelperPrefSetters,
	mergeGigHelperPrefsFromParsed,
	type GigHelperPrefs
} from './gig-helper-prefs';
import {
	DEV_UI_PREF_DEFAULTS,
	makeDevUiPrefSetters,
	mergeDevUiPrefsFromParsed,
	type DevUiPrefs
} from './dev-ui-prefs';
import { makeVariantPrefAccessors, onVariantChange, type VariantPrefs } from './variant-prefs';
import {
	DECK_DEFAULT_PREF_DEFAULTS,
	announceDeckDefaults,
	makeDeckDefaultPrefSetters,
	mergeDeckDefaultPrefsFromParsed,
	type DeckDefaultPrefs
} from './deck-default-prefs';
import {
	APP_POSTURE_PREF_DEFAULTS,
	bindAppPosturePrefSetters,
	mergeAppPosturePrefsFromParsed,
	type AppPosturePref,
	type AppPosturePrefs
} from './app-posture-prefs';
import {
	PERF_TIER_PREF_DEFAULTS,
	bindPerfTierPrefSetters,
	mergePerfTierPrefsFromParsed,
	type PerfTierPrefs
} from './perf-tier-prefs';
import { setReduceMotionPref } from '$lib/motion/reduced-motion';
import {
	makeAutoCueRefresher,
	makeReduceMotionRefresher,
	makePrefsHydrator,
	makeLibraryKeyFilterRehydrator,
	parseMidiDeckOffsets,
	setLibraryBrowserDiskPref,
	setTopbarDiskPref,
	putDiskPrefsVerified,
	syncDiskPrefs,
	type DiskPrefsPatch
} from './prefs-hydrate';
import { notePick, type CommandPick } from '../palette/rank';
import {
	parseAutoSync,
	parseCmdkCommandPicks,
	parseLastPlaylist,
	parseLevelCalibration,
	parseSpotifyLibrary,
	parseVariantPicks,
	parseVariants
} from './prefs-fields';
import type {
	AutoSyncPrefs,
	LastPlaylistPref,
	LevelCalibrationPrefs,
	SpotifyLibraryPref
} from './prefs-types';
import { makeSpotifyLibrarySetters } from './spotify-library-prefs';
import { validateActiveScheme } from './theme-tokens';
import { DEFAULT_KEY_NOTATION, installKeyNotationSource, type KeyNotation } from './key-notation';
import {
	DEFAULT_HIDDEN_LIBRARY_COLUMNS,
	toggleHiddenColumn,
	type HideableColumn
} from './library-columns';
import {
	applyUiSkinDom,
	effectiveWavePalette,
	nextUiSkin,
	parseUiSkin,
	parseWaveSplitMaster,
	UI_SKIN_DEFAULT,
	UI_SKIN_PRE_GOTHIC_DEFAULT,
	WAVE_SPLIT_MASTER_DEFAULT,
	type UiSkin,
	type WaveSplitMaster
} from './ui-skin';
import {
	LAYOUT_OVERRIDE_DEFAULT,
	LIBRARY_FIRST_VARIANT_DEFAULT,
	parseLibraryFirstVariant,
	type LibraryFirstVariant,
	parseLayoutOverride,
	parseLayoutPreset,
	parseLayoutSurface,
	type LayoutOverride,
	type LayoutSurface
} from './skin-layout';
import { tryOfferGigHelperPromptOnPostureChange } from './gig-helper-prompt.svelte';
import { announceBeatSyncMaxChange } from './beat-sync-max-enable';
import { isSamplerReveal, type SamplerReveal } from '$lib/player/sampler/sampler-reveal';
// Re-exported so the bus types and guards reach the reveal mode through their prefs import (max fan-out).
export { isSamplerReveal, type SamplerReveal } from '$lib/player/sampler/sampler-reveal';
// Re-exported so performance-ipc (at the frontend.max_fan_out ceiling) reaches
// the enabler through the prefs import it already has.
export { enableBeatSyncAfterLoad, installBeatSyncMaxEnabler } from './beat-sync-max-enable';
export {
	DECK_LAYOUT_DURATIONS_MS,
	type DeckLayoutDurationMs,
	type DeckLayoutMode
} from './deck-layout-prefs';
// The top bar's 2-deck toggle copy, re-exported beside setDeckLayoutMode so
// TopBar reads both from this one module (quality ratchet: max fan-out).
export { describeTwoDeckToggle } from './two-deck-toggle';
export { type LyricsLoadStrategy } from './lyrics-prefs';
export type { AppModeId } from './app-mode';
export type { GigHelperPref } from './gig-helper-prefs';
export type { AppPosturePref } from './app-posture-prefs';
export type { PerfTierPref } from './perf-tier-prefs';
export type { AutoSyncPrefs, LastPlaylistPref } from './prefs-types';

import {
	MIXER_PLACEMENT_VALUES,
	isMixerPlacement,
	validateAutomationPrefs,
	validateLibraryPrefs,
	validatePerformanceTogglePrefs,
	validateThemeAndDevicePrefs,
	type LibraryPrefsValidated,
	type MixerPlacement,
	type ThemePrefsValidated
} from './prefs-load-validate';
export { MIXER_PLACEMENT_VALUES, isMixerPlacement, type MixerPlacement };

const STORAGE_KEY = 'mdt.rb.ui-prefs.v1';

/** Playlist tree width bounds in CSS pixels (220-520). */
export const PLAYLIST_TREE_WIDTH_MIN = 220;
export const PLAYLIST_TREE_WIDTH_MAX = 520;
export const PLAYLIST_TREE_WIDTH_DEFAULT = 300;

/** Library track-table row density (browser list only - not decks/mixer). */
export type LibraryDensity = 'compact' | 'cosy';

/** The two optional suggestion panels below the library table. */
export type LibraryPanel = 'next' | 'recommended';

export type { PreviewBeatSync };

/** App + /performance chrome theme. Default dark. */
export type UiTheme = 'dark' | 'light';

/** Preferred vendor writeback targets (preference only; CLI writeback today). */
export type AutoSyncDestination = 'rekordbox' | 'djay' | 'open_dj';

/** Crossfader curve selection (MIXUX-08). Only magic is live today. */
export type CrossfadeCurve = 'magic' | 'bass_swap' | 'linear' | 'sharp_cut';

/** Issue #9773: channel fader curve (DJM slow rise, linear, fast rise). */
export type { ChannelFaderCurve };

/** Horizontal wheel target on /performance (MIXUX-08). Color routes to FILTER until built. */
export type HorizontalWheelKnob = 'filter' | 'color';

export interface RbUiPrefs
	extends
		PerfTierPrefs,
		AppPosturePrefs,
		GigHelperPrefs,
		AppModePrefs,
		LyricsPrefs,
		DevUiPrefs,
		VariantPrefs,
		TopbarViewPrefsState,
		DeckDefaultPrefs,
		SectionOverlayPrefsState,
		AutoAnalyzePrefsState,
		AnalysisChoicePrefsState,
		DeckNumberArtPrefsState,
		SpeakerLinkPrefsState,
		KeyboardPrefsState,
		TempoLanePrefsState,
		CueMarkerPrefsState,
		VocalLanePrefsState,
		ClickTrackPrefsState,
		WaveGridLinesPrefsState,
		WaveZoomPrefsState {
	/** Width, in CSS pixels, of the resizable playlist tree (220 through 520). */
	playlist_tree_width: number;
	/** LIBUX-9743: single-column library; hides the playlist tree, keeps playlist_tree_width for the way back. */
	library_single_column: boolean;
	/** LIBUX-9754: split-column library; two track tables side by side, each on its own pane. */
	library_split_column: boolean;
	/** Issue #10026: the My Tag pane docked right of the track table (rekordbox My Tag, mimicked). */
	library_mytag_pane: boolean;
	/** Per-deck beat jump size in beats (DECKUX-10470), restored on boot. */
	beat_jump_sizes: BeatJumpSizesByDeck;
	/** FR-1: hide missing-file tracks and playlists with available_count == 0. Default OFF. */
	hide_broken_links: boolean;
	/** Track-table row height: compact = current tight rows; cosy = taller. */
	library_density: LibraryDensity;
	/** Sort inside each playlist section instead of hiding the sections (D7). */
	sort_within_sections: boolean;
	/** Edge sampler on/off (spec edge-sampler 7.4); off = edges never wake, no gutter. */
	sampler_enabled: boolean;
	/** How an edge wakes (#14912): `hold_option` = only while Left Option is held, `hover` = pointer alone. */
	sampler_reveal: SamplerReveal;
	/** Section ids shown collapsed on this machine. */
	collapsed_sections: string[];
	/** How every key cell is written (keys are stored as canonical Camelot). */
	key_notation: KeyNotation;
	/** LIBUX-54: track-table columns hidden from the header chooser, in table order. */
	library_hidden_columns: HideableColumn[];
	/** When true, every transport relocate (including master) uses BAR
	 * phase-preserving sync so bar 1 stays aligned across synced decks. */
	beat_sync_max: boolean;
	/** Issue #10095: master output MONO (both channels 0.5 L + 0.5 R) or STEREO (false, the default). */
	master_mono: boolean;
	/** Issue #10127: channel EQ corner set, `current` (250 / 1200 / 5000 Hz, the default) or `djm`. */
	eq_voicing: EqVoicing;
	/** Issue #10098: master attenuator under the master volume, 0 (default), -6 or -12 dB. */
	master_attenuator_db: MasterAttenuatorDb;
	/** Issue #10108: TRIM range, +6 dB (default, linear in gain) or +9 dB (rekordbox, DJM). */
	trim_range_db: TrimRangeDb;
	/** Issue #10113: TALK OVER mode (normal ducks the whole non-mic sum, advanced its mid range only). */
	mic_talkover_mode: TalkoverSettingsMode;
	/** Issue #10113: TALK OVER level, -6, -12, -18 (default) or -24 dB. */
	mic_talkover_level_db: TalkoverSettingsLevelDb;
	/** DECKCTL-6235 (alpha status I11): the deck AU button. On: a loaded track
	 * parks at its first memory cue (else its first beat), and a finished
	 * track restarts from its cue rather than 0:00. */
	deck_autocue: boolean;
	/** DECKCTL-9768: where AU parks a load: 'memory' (default, the rule above) or a dB level the mix first reaches. */
	deck_autocue_level: AutoCueLevel;
	/**
	 * CUEOUT-15 R6: tempo of the library preview voice. 'tempo' matches a
	 * playing master deck when the match fits the preview pitch range (half and
	 * double time count); 'off' plays every preview at its own tempo.
	 */
	preview_beat_sync: PreviewBeatSync;
	/** Library list: keep only tracks appropriate as next (Camelot + BPM
	 * window vs master / loaded reference). Toggle with Tab. */
	next_only_filter: boolean;
	/** Library list: keep only remixes (title-marker heuristic, backend
	 * is_remix; the lyric repair signal joins it after the library run). */
	remixes_filter: boolean;
	/** Library list: keep only tracks with vocals (VOCALS-FILTER-01, the rule
	 * is browser/vocals-filter.ts rowVocalsVerdict). */
	vocals_filter: boolean;
	/** Library list: keep only tracks with local audio present. */
	available_offline_filter: boolean;
	/** Library list: exact canonical Camelot multi-select (issue #7599). */
	library_key_filter: string[];
	/** Persisted independently so either collapsed rail entry can restore its panel. */
	next_panel_collapsed: boolean;
	recommended_panel_collapsed: boolean;
	/**
	 * Auto-play next track onto a free/stopped follower when the playing
	 * source enters the remaining-time window (~16s). Hard-cut v1.
	 */
	auto_play_enabled: boolean;
	/**
	 * When true, AutoPlay walks strict playlist order after the current track.
	 * When false (default), picks earliest un-played membership row with
	 * Camelot key +-1 and BPM inside Beat Sync pitch bounds.
	 */
	auto_play_enforce_order: boolean;
	/**
	 * Smart AutoPlay only: prefer the compatible next track with the fewest
	 * onward options (slack / maximize reachable chain). Off = greedy earliest.
	 */
	auto_play_maximize_reach: boolean;
	/** AUTOPLAN-01: decide around the soft target and plan the handoff; off restores the end-of-track handoff alone. */
	auto_play_early_planning: boolean;
	/** AUTOPLAN-01: the soft target, seconds on the master. Taste, to calibrate by ear. */
	auto_play_decide_after_s: number;
	/** Light/dark chrome. Default dark. Applied to documentElement. */
	theme: UiTheme;
	/** Hide grayed PARITY-TODO rows in the settings overlay. */
	hide_todo_settings: boolean;
	/**
	 * Preferred auto-sync destinations. Persisted for setup/settings;
	 * vendor DB writeback is still manual CLI (apps/sync/apply_ratings.py).
	 */
	auto_sync: AutoSyncPrefs;
	/** #328 USB tracker: toast when a new stick is detected. */
	usb_toast_enabled: boolean;
	/** Dismiss delay for that toast, in milliseconds. */
	usb_toast_ms: number;
	/** Open the USB panel as soon as a new stick is detected (off by default). */
	usb_auto_open_panel: boolean;
	/**
	 * LIBUX-05: "Technically-working mode" edge-reveal overlay. True = smooth
	 * fade transitions (default); false = instant appear/disappear.
	 */
	technically_working_animate: boolean;
	/** DECKUX-02: polar preview waveform on jog dials instead of the red tick. */
	jog_radial_waveform: boolean;
	/** PIN-AGENT-01: agent findings stay independently visible from operator pins. */
	show_agent_pins: boolean;
	/**
	 * How many days comment pins stay drawn. 0 shows every pin. Local-only:
	 * the daemon ui-prefs schema does not have this field.
	 */
	pin_visible_days: number;
	/**
	 * CMDK-9465: Cmd K command picks for frecency ranking. Local-only: the daemon
	 * ui-prefs schema does not have this field.
	 */
	cmdk_command_picks: CommandPick[];
	/** DECKUX-19: per-stem mini-waveforms under deck wavestack rows. Default off. */
	show_stems: boolean;
	/** STEMPERF-11755: deck stem row MUTE / SOLO mode. Default mute. */
	stem_row_mode: StemRowMode;
	/** STEMPERF: main waveform paints the sole audible stem's envelope. Default off. */
	wave_stem_follow: boolean;
	/** A11Y-11811: Appearance > Reduce motion. OR'd with the OS media query by $lib/motion/reduced-motion. */
	reduce_motion: boolean;
	/** Mixer S button (the maintainer, Mon 2 Nov 2026): stem level dials VOCAL/INST/BASS
	 * beside HI/MID/LOW and DRUMS beside FILTER, on every channel whose track
	 * has stems; the mixer column widens 20% while on. Default off. */
	mixer_stems: boolean;
	/**
	 * Where the mixer sits (#9371): `center` is one column between the decks
	 * (today's layout); `sides` is mirrored halves beside each deck. Default
	 * `center`. Saved in this browser like `mixer_stems`.
	 */
	mixer_placement: MixerPlacement;
	/** DECKUX-5917b: hovering a deck, wavestack row or mixer strip highlights its linked panels. Default on. */
	deck_hover_link: boolean;
	/** LIBUX-11716: shrink 4-deck view so the library shows more rows. Default off. */
	compact_decks: boolean;
	/** LAUNCH-MON16: open the last app mode directly after the launch screen, no start menu. Default off. */
	start_menu_skip: boolean;
	/** Compatible-filter range knobs (LIBUX-32). */
	compatible_filter: CompatibleFilterPrefs;
	/** Related Tracks criteria (LIBUX-10046). */
	library_related_criteria: RelatedCriteriaPrefs;
	/** LIBM-129 v2: configured watcher folders (no daemon yet). */
	library_watcher_folders: string[];
	/** Issue #10076: port names whose first-run MIDI setup prompt was dismissed or completed. */
	midi_setup_dismissed_ports: string[];
	/** Issue #15312: port names whose MIDI messages are ignored but still learn-logged. */
	midi_ignored_ports: string[];
	/** Issue #10105: port name -> deck offset (2 = the device drives decks 3-4). An absent
	 * key means decks 1-2; the record stays sparse (setMidiDeckOffset deletes 0). */
	midi_deck_offsets: Record<string, DeckOffset>;
	/** DECKUX-20: tri-band, mono envelope, line outline or blocks, or 'auto'
	 * (default) to follow the skin (ui-skin.ts SKIN_WAVE_LOOK). */
	waveform_design: WaveformDesignPref;
	/** WAVEQS-11733: 'full' mirrors about the centre line; 'half' is single-sided from the bottom baseline. */
	wave_height: WaveHeight;
	/** WAVE-EQ-5230: deck waveforms follow each deck's live EQ and filter, as the
	 * audio engine reports them. Default on. */
	wave_eq_reflect: boolean;
	/** Issue #4219: waveform band colors. 'rekordbox' (default) is CDJ 3Band:
	 * dark blue low, amber mid, white high; 'legacy' is the pre-#4219 orange
	 * low, blue mid, near-white high. 'auto' (default) follows the skin. The
	 * EFFECTIVE palette is applied as html[data-wave-palette]. */
	wave_palette: WavePalettePref;
	/** Chrome skin layered over the theme, applied as html[data-skin]. */
	ui_skin: UiSkin;
	/** Issue #10199: each surface's layout preset, or 'auto' to follow SKIN_LAYOUT. */
	layout_override: LayoutOverride;
	/** SKINLAYOUT-10207: Settings id layout_variant.library_first. */
	layout_variant_library_first: LibraryFirstVariant;
	/** Split main waveform (master on top); 'auto' follows the skin. */
	wave_split_master: WaveSplitMaster;
	/** One-time defaults migrations already applied to this blob (PREFS_DEFAULTS_MIGRATION). */
	defaults_migration: number;
	/** Migration 2's false is not yet acknowledged by the daemon copy: until it
	 * is, the disk value cannot hydrate over it and every boot resends it. */
	radial_off_pending: boolean;
	/** A local AutoPlay choice the daemon has not acknowledged: until it does, the disk value
	 * cannot hydrate over it and every boot resends it (#10717). */
	auto_play_unsaved: boolean;
	/**
	 * Destructive / move confirms: false = skip the prompt forever.
	 * Missing keys mean "ask". Persisted under the same blob.
	 */
	confirm: {
		delete_playlist?: boolean;
		playlist_drop_mode?: 'add' | 'move';
		/** false = skip double-click Load+play confirm (do this every time). */
		dblclick_load_play?: boolean;
	};
	/**
	 * Identity of the playlist the first browser pane last held, restored on
	 * the next boot of /performance so the track table does not open blank.
	 * null = nothing remembered yet (first run), which resolves to All Tracks
	 * when the library is non-empty. Identity only - counts are re-fetched,
	 * never restored, so a stale number can never reach the screen.
	 */
	last_playlist: LastPlaylistPref | null;
	spotify_library: SpotifyLibraryPref;
	/** Pin 862cd3: MORE/LESS two-deck performance layout. Default 'more'. */
	deck_layout: DeckLayoutMode;
	/** Animate the deck_layout switch. Off = instant swap (reduced-motion always 0ms). */
	deck_layout_animate: boolean;
	/** Transition duration in ms when deck_layout_animate is true. */
	deck_layout_duration_ms: DeckLayoutDurationMs;
	/** Mirror deck 2 control row horizontally for mixer-facing symmetry (issue #3983). */
	deck_right_mirror: boolean;
	/** Mirror deck 1 and 3 control rows (local-only pref). */
	deck_left_mirror: boolean;
	/** Playlist sidebar: tree list vs column browser (issue #3983). */
	playlist_tree_view: PlaylistTreeViewMode;
	level_calibration: LevelCalibrationPrefs;
	/** Crossfader curve name; unbuilt curves stay disabled in the UI. */
	crossfade_curve: CrossfadeCurve;
	/** Issue #9773: the curve every channel fader's gain runs through; linear is the old law. */
	channel_fader_curve: ChannelFaderCurve;
	/** Issue #10119: Mixer Mode; external sends each deck in `external_outputs` to its own output pair. */
	mixer_mode: MixerMode;
	/** Issue #10119: saved deck to 1-based LEFT output channel map (odd, distinct, 1..31), read at engine start. */
	external_outputs: ExternalOutputs;
	/** Horizontal mouse wheel adjusts filter or color knob on selected channels. */
	horizontal_wheel_knob: HorizontalWheelKnob;
	/** R6: click-drag base gain and distance falloff (local-only pref). */
	drag_sensitivity: DragSensitivityPrefs;
}

/** Version of the one-time defaults migration (Mon 5 Oct 2026): Gothic becomes
 * the default skin and both waveform prefs become 'auto' (follow the skin).
 * Every write persists the whole blob, so a stored value that equals an old
 * default cannot be told apart from an explicit pick of it. A blob below this
 * version therefore migrates exactly the OLD DEFAULT values (or absent keys)
 * once; anything else was an explicit choice and is kept. The blob then
 * carries this version, so a later explicit pick of an old default sticks. */
export const PREFS_DEFAULTS_MIGRATION = 2;

/** Migration 1 (above): the Gothic skin and Auto waveform defaults. */
const _SKIN_DEFAULTS_MIGRATION = 1;
/** Migration 2 (Wed 7 Oct 2026, the maintainer: "set radial waveforms to default off"):
 * the code default was already false, but every blob that ever persisted kept
 * an old true. A blob below this version gets jog_radial_waveform = false ONCE;
 * a later explicit true then sticks. */
const _RADIAL_OFF_MIGRATION = 2;

/** Pre-migration defaults, matched exactly (see PREFS_DEFAULTS_MIGRATION). */
const _PRE_GOTHIC_WAVEFORM_DESIGN: WaveformDesignPref = 'tri-band';
const _PRE_GOTHIC_WAVE_PALETTE: WavePalettePref = 'rekordbox';

const DEFAULTS: RbUiPrefs = {
	playlist_tree_width: PLAYLIST_TREE_WIDTH_DEFAULT,
	library_single_column: false,
	library_split_column: false,
	library_mytag_pane: false,
	beat_jump_sizes: beatJumpSizesToPrefs(),
	hide_broken_links: false,
	library_density: 'compact',
	sort_within_sections: false,
	sampler_enabled: true,
	sampler_reveal: 'hold_option',
	collapsed_sections: [],
	key_notation: DEFAULT_KEY_NOTATION,
	library_hidden_columns: [...DEFAULT_HIDDEN_LIBRARY_COLUMNS],
	beat_sync_max: true,
	master_mono: false,
	eq_voicing: EQ_VOICING_DEFAULT,
	master_attenuator_db: 0,
	trim_range_db: DEFAULT_TRIM_RANGE_DB,
	mic_talkover_mode: 'normal',
	mic_talkover_level_db: -18,
	deck_autocue: false,
	deck_autocue_level: 'memory',
	// CUEOUT-6060 (the maintainer's recommended default, fleet-af #335 1A): a preview
	// snaps onto the master's bar in phase. A stored 'tempo' is kept.
	preview_beat_sync: 'phase',
	next_panel_collapsed: false,
	recommended_panel_collapsed: false,
	auto_play_enabled: false,
	auto_play_enforce_order: false,
	auto_play_maximize_reach: true,
	auto_play_early_planning: true,
	auto_play_decide_after_s: DEFAULT_DECIDE_AFTER_S,
	theme: 'dark',
	hide_todo_settings: false,
	auto_sync: { rekordbox: false, djay: false, open_dj: false },
	usb_toast_enabled: true,
	usb_toast_ms: 60_000,
	usb_auto_open_panel: false,
	technically_working_animate: true,
	jog_radial_waveform: false,
	show_agent_pins: true,
	pin_visible_days: PIN_VISIBLE_DAYS_DEFAULT,
	cmdk_command_picks: [],
	show_stems: false,
	stem_row_mode: DEFAULT_STEM_ROW_MODE,
	wave_stem_follow: false,
	reduce_motion: false,
	mixer_stems: false,
	mixer_placement: 'center',
	deck_hover_link: true,
	compact_decks: false,
	start_menu_skip: false,
	compatible_filter: { ...COMPATIBLE_FILTER_DEFAULTS },
	library_related_criteria: { ...RELATED_CRITERIA_DEFAULTS },
	library_key_filter: [],
	library_watcher_folders: [],
	midi_setup_dismissed_ports: [],
	midi_ignored_ports: [],
	midi_deck_offsets: {},
	waveform_design: WAVEFORM_DESIGN_PREF_DEFAULT,
	wave_height: WAVE_HEIGHT_DEFAULT,
	wave_eq_reflect: true,
	wave_palette: WAVE_PALETTE_PREF_DEFAULT,
	ui_skin: UI_SKIN_DEFAULT,
	layout_override: { performance: 'auto', library: 'auto' },
	layout_variant_library_first: LIBRARY_FIRST_VARIANT_DEFAULT,
	wave_split_master: WAVE_SPLIT_MASTER_DEFAULT,
	defaults_migration: PREFS_DEFAULTS_MIGRATION,
	radial_off_pending: false,
	auto_play_unsaved: false,
	confirm: {},
	last_playlist: null,
	spotify_library: { pinned_ids: [], recent_ids: [], shrink_main_for_player: true },
	deck_layout: 'more',
	deck_layout_animate: true,
	deck_layout_duration_ms: 200,
	...TOPBAR_VIEW_DEFAULTS,
	deck_right_mirror: true,
	deck_left_mirror: false,
	playlist_tree_view: 'tree',
	level_calibration: {
		red_dbfs: null,
		red_enabled: false,
		ceiling_dbfs: null,
		ceiling_enabled: false
	},
	crossfade_curve: 'magic',
	channel_fader_curve: 'linear',
	mixer_mode: 'internal',
	external_outputs: {},
	horizontal_wheel_knob: 'filter',
	drag_sensitivity: { base: DRAG_DEFAULTS.base, falloff_px: DRAG_DEFAULTS.falloffPx },
	...SECTION_OVERLAY_PREF_DEFAULTS,
	...AUTO_ANALYZE_PREF_DEFAULTS,
	...ANALYSIS_CHOICE_PREF_DEFAULTS,
	...DECK_NUMBER_ART_PREF_DEFAULTS,
	...SPEAKER_LINK_PREF_DEFAULTS,
	keyboard: { ...KEYBOARD_PREF_DEFAULTS },
	...TEMPO_LANE_PREF_DEFAULTS,
	...CUE_MARKER_PREF_DEFAULTS,
	...VOCAL_LANE_PREF_DEFAULTS,
	...CLICK_TRACK_PREF_DEFAULTS,
	...WAVE_GRID_LINES_PREF_DEFAULTS,
	...WAVE_ZOOM_PREF_DEFAULTS,
	...LYRICS_PREF_DEFAULTS,
	...LIBRARY_FILTER_PREF_DEFAULTS,
	...PERF_TIER_PREF_DEFAULTS,
	...APP_POSTURE_PREF_DEFAULTS,
	...GIG_HELPER_PREF_DEFAULTS,
	...APP_MODE_PREF_DEFAULTS,
	...DEV_UI_PREF_DEFAULTS,
	variants: {},
	variant_picks: [],
	...DECK_DEFAULT_PREF_DEFAULTS
};

// ----------------------------------------------------------- _helpers

function _storage(): Storage | null {
	return typeof window === 'undefined' ? null : window.localStorage;
}

function _applyThemeDom(theme: UiTheme): void {
	if (typeof document === 'undefined') return;
	document.documentElement.dataset.theme = theme;
	document.documentElement.style.colorScheme = theme;
	// Dev builds only: the contrast tables (theme-tokens + color-contrast) are a
	// developer diagnostic that logs to the console, and in a production build
	// they cost the library first paint about 3 KB gzip for no visible effect.
	// The same rules gate CI statically (theme-tokens.test.mjs and the contrast
	// tests), so a failing shipped scheme is still caught before release.
	if (import.meta.env.DEV) validateActiveScheme(theme);
}

/** theme.css keys the legacy waveform override blocks on this attribute;
 * the default palette needs no attribute, so it is removed rather than set. */
function _applyWavePaletteDom(choice: WavePaletteChoice): void {
	if (typeof document === 'undefined') return;
	if (choice === 'rekordbox') delete document.documentElement.dataset.wavePalette;
	else if (choice === 'legacy' || choice === 'mono' || choice === 'blue')
		document.documentElement.dataset.wavePalette = choice;
}

/** True when _load migrated a stored blob, so boot persists the new version. */
let _bootMigrated = false;

type SkinLookPrefs = Pick<
	RbUiPrefs,
	'ui_skin' | 'waveform_design' | 'wave_palette' | 'defaults_migration'
>;

/** Apply PREFS_DEFAULTS_MIGRATION to a stored blob's skin-look fields. */
function _migrateSkinDefaults(
	skin: UiSkin | undefined,
	design: WaveformDesignPref | undefined,
	palette: WavePalettePref | undefined,
	version: unknown
): SkinLookPrefs {
	if (
		version !== undefined &&
		(typeof version !== 'number' || !Number.isInteger(version) || version < 0)
	) {
		throw new Error(
			`${STORAGE_KEY}: malformed prefs blob (defaults_migration must be a non-negative integer) - ` +
				'clear the localStorage key to recover'
		);
	}
	if (version !== undefined && version >= _SKIN_DEFAULTS_MIGRATION) {
		return {
			ui_skin: skin ?? DEFAULTS.ui_skin,
			waveform_design: design ?? DEFAULTS.waveform_design,
			wave_palette: palette ?? DEFAULTS.wave_palette,
			defaults_migration: version
		};
	}
	_bootMigrated = true;
	return {
		ui_skin: skin === undefined || skin === UI_SKIN_PRE_GOTHIC_DEFAULT ? DEFAULTS.ui_skin : skin,
		waveform_design:
			design === undefined || design === _PRE_GOTHIC_WAVEFORM_DESIGN
				? DEFAULTS.waveform_design
				: design,
		wave_palette:
			palette === undefined || palette === _PRE_GOTHIC_WAVE_PALETTE
				? DEFAULTS.wave_palette
				: palette,
		defaults_migration: _SKIN_DEFAULTS_MIGRATION
	};
}

/** True when a stored blob carries an unacknowledged migration 2, so boot resends it. */
let _radialBootWrite = false;

/** Apply migration 2 on top of the skin step; returns the radial value, the
 * new version and whether the daemon copy still has to learn the false. */
function _migrateRadialOff(
	radial: boolean | undefined,
	version: number,
	pending: boolean
): { jog_radial_waveform: boolean; defaults_migration: number; radial_off_pending: boolean } {
	if (version >= _RADIAL_OFF_MIGRATION) {
		return {
			jog_radial_waveform: radial ?? DEFAULTS.jog_radial_waveform,
			defaults_migration: version,
			radial_off_pending: pending
		};
	}
	_bootMigrated = true;
	return {
		jog_radial_waveform: false,
		defaults_migration: PREFS_DEFAULTS_MIGRATION,
		radial_off_pending: true
	};
}

type SkinMixerDeckPrefsParsed = {
	skinLook: SkinLookPrefs;
	radialOff: ReturnType<typeof _migrateRadialOff>;
	waveSplitMaster: ReturnType<typeof parseWaveSplitMaster>;
	crossfadeCurve: RbUiPrefs['crossfade_curve'] | undefined;
	channelFaderCurve: RbUiPrefs['channel_fader_curve'] | undefined;
	horizontalWheelKnob: RbUiPrefs['horizontal_wheel_knob'] | undefined;
	deckLayout: ReturnType<typeof validateDeckLayoutFields>['deck_layout'];
	deckLayoutAnimate: ReturnType<typeof validateDeckLayoutFields>['deck_layout_animate'];
	deckLayoutDurationMs: ReturnType<typeof validateDeckLayoutFields>['deck_layout_duration_ms'];
	deckRightMirror: ReturnType<typeof validateDeckLayoutFields>['deck_right_mirror'];
	deckLeftMirror: boolean;
	playlistTreeView: ReturnType<typeof validatePlaylistTreeViewField>;
	lastPlaylist: ReturnType<typeof parseLastPlaylist>;
	autoSync: ReturnType<typeof parseAutoSync>;
	layoutOverride: LayoutOverride;
};

function _parseSkinMixerAndDeckPrefs(parsed: Partial<RbUiPrefs>): SkinMixerDeckPrefsParsed {
	const skinLook = _migrateSkinDefaults(
		parseUiSkin(parsed.ui_skin),
		parseWaveformDesignPref(parsed.waveform_design),
		parseWavePalettePref(parsed.wave_palette),
		parsed.defaults_migration
	);
	if (parsed.radial_off_pending !== undefined && typeof parsed.radial_off_pending !== 'boolean') {
		throw new Error(
			`${STORAGE_KEY}: malformed prefs blob (radial_off_pending is not a boolean) - ` +
				'clear the localStorage key to recover'
		);
	}
	const radialOff = _migrateRadialOff(
		parsed.jog_radial_waveform,
		skinLook.defaults_migration,
		parsed.radial_off_pending ?? false
	);
	_radialBootWrite = radialOff.radial_off_pending;
	skinLook.defaults_migration = radialOff.defaults_migration;
	const waveSplitMaster = parseWaveSplitMaster(parsed.wave_split_master);
	let layoutOverride: LayoutOverride = {
		performance: LAYOUT_OVERRIDE_DEFAULT.performance,
		library: LAYOUT_OVERRIDE_DEFAULT.library
	};
	if (parsed.layout_override !== undefined) {
		try {
			layoutOverride = parseLayoutOverride(parsed.layout_override);
		} catch (err) {
			const msg = err instanceof Error ? err.message : String(err);
			throw new Error(
				`${STORAGE_KEY}: malformed prefs blob (layout_override: ${msg}) - ` +
					'clear the localStorage key to recover'
			);
		}
	}
	const crossfadeCurve = parsed.crossfade_curve;
	if (
		crossfadeCurve !== undefined &&
		crossfadeCurve !== 'magic' &&
		crossfadeCurve !== 'bass_swap' &&
		crossfadeCurve !== 'linear' &&
		crossfadeCurve !== 'sharp_cut'
	) {
		throw new Error(
			`${STORAGE_KEY}: malformed prefs blob (crossfade_curve must be magic|bass_swap|linear|sharp_cut) - ` +
				'clear the localStorage key to recover'
		);
	}
	const channelFaderCurve = parsed.channel_fader_curve;
	if (channelFaderCurve !== undefined && !isChannelFaderCurve(channelFaderCurve)) {
		throw new Error(
			`${STORAGE_KEY}: malformed prefs blob (channel_fader_curve must be slow|linear|fast) - ` +
				'clear the localStorage key to recover'
		);
	}
	const horizontalWheelKnob = parsed.horizontal_wheel_knob;
	if (
		horizontalWheelKnob !== undefined &&
		horizontalWheelKnob !== 'filter' &&
		horizontalWheelKnob !== 'color'
	) {
		throw new Error(
			`${STORAGE_KEY}: malformed prefs blob (horizontal_wheel_knob must be filter|color) - ` +
				'clear the localStorage key to recover'
		);
	}
	const {
		deck_layout: deckLayout,
		deck_layout_animate: deckLayoutAnimate,
		deck_layout_duration_ms: deckLayoutDurationMs,
		deck_right_mirror: deckRightMirror
	} = validateDeckLayoutFields(parsed, STORAGE_KEY);
	if (parsed.deck_left_mirror !== undefined && typeof parsed.deck_left_mirror !== 'boolean') {
		throw new Error(
			`${STORAGE_KEY}: malformed prefs blob (deck_left_mirror is not a boolean) - ` +
				'clear the localStorage key to recover'
		);
	}
	const deckLeftMirror = parsed.deck_left_mirror ?? DEFAULTS.deck_left_mirror;
	const playlistTreeView = validatePlaylistTreeViewField(parsed.playlist_tree_view, STORAGE_KEY);
	const lastPlaylist = parseLastPlaylist(parsed.last_playlist, STORAGE_KEY);
	const autoSync = parseAutoSync(parsed.auto_sync, STORAGE_KEY, DEFAULTS.auto_sync);
	return {
		skinLook,
		radialOff,
		waveSplitMaster,
		crossfadeCurve,
		channelFaderCurve,
		horizontalWheelKnob,
		deckLayout,
		deckLayoutAnimate,
		deckLayoutDurationMs,
		deckRightMirror,
		deckLeftMirror,
		playlistTreeView,
		lastPlaylist,
		autoSync,
		layoutOverride
	};
}

function _parseConfirmPrefs(parsed: Partial<RbUiPrefs>): RbUiPrefs['confirm'] {
	const confirm = parsed.confirm ?? DEFAULTS.confirm;
	if (confirm !== null && typeof confirm !== 'object') {
		throw new Error(
			`${STORAGE_KEY}: malformed prefs blob (confirm must be an object) - ` +
				'clear the localStorage key to recover'
		);
	}
	const dropMode = (confirm as RbUiPrefs['confirm']).playlist_drop_mode;
	if (dropMode !== undefined && dropMode !== 'add' && dropMode !== 'move') {
		throw new Error(
			`${STORAGE_KEY}: malformed prefs blob (confirm.playlist_drop_mode must be 'add'|'move') - ` +
				'clear the localStorage key to recover'
		);
	}
	return confirm as RbUiPrefs['confirm'];
}

function _assembleLoadedPrefs(
	parsed: Partial<RbUiPrefs>,
	library: LibraryPrefsValidated,
	themePrefs: ThemePrefsValidated,
	skinMixerDeck: SkinMixerDeckPrefsParsed,
	confirm: RbUiPrefs['confirm']
): RbUiPrefs {
	const { theme } = themePrefs;
	const {
		skinLook,
		waveSplitMaster,
		crossfadeCurve,
		channelFaderCurve,
		horizontalWheelKnob,
		deckLayout,
		deckLayoutAnimate,
		deckLayoutDurationMs,
		deckRightMirror,
		deckLeftMirror,
		playlistTreeView,
		lastPlaylist,
		autoSync,
		radialOff,
		layoutOverride
	} = skinMixerDeck;
	return {
		playlist_tree_width: library.playlist_tree_width ?? DEFAULTS.playlist_tree_width,
		library_single_column: parsed.library_single_column ?? DEFAULTS.library_single_column,
		library_split_column: parsed.library_split_column ?? DEFAULTS.library_split_column,
		library_mytag_pane: parsed.library_mytag_pane ?? DEFAULTS.library_mytag_pane,
		hide_broken_links: library.hide_broken_links,
		library_density: library.library_density ?? DEFAULTS.library_density,
		sort_within_sections: parsed.sort_within_sections === true,
		sampler_enabled: parsed.sampler_enabled !== false,
		sampler_reveal: isSamplerReveal(parsed.sampler_reveal) ? parsed.sampler_reveal : DEFAULTS.sampler_reveal,
		collapsed_sections: Array.isArray(parsed.collapsed_sections)
			? parsed.collapsed_sections
			: DEFAULTS.collapsed_sections,
		key_notation: library.key_notation ?? DEFAULTS.key_notation,
		library_hidden_columns: library.library_hidden_columns ?? DEFAULTS.library_hidden_columns,
		beat_sync_max: parsed.beat_sync_max ?? DEFAULTS.beat_sync_max,
		master_mono: parsed.master_mono ?? DEFAULTS.master_mono,
		eq_voicing: parsed.eq_voicing ?? DEFAULTS.eq_voicing,
		master_attenuator_db: parsed.master_attenuator_db ?? DEFAULTS.master_attenuator_db,
		trim_range_db: parsed.trim_range_db ?? DEFAULTS.trim_range_db,
		mic_talkover_mode: parsed.mic_talkover_mode ?? DEFAULTS.mic_talkover_mode,
		mic_talkover_level_db: parsed.mic_talkover_level_db ?? DEFAULTS.mic_talkover_level_db,
		deck_autocue: parsed.deck_autocue ?? DEFAULTS.deck_autocue,
		deck_autocue_level: parsed.deck_autocue_level ?? DEFAULTS.deck_autocue_level,
		next_panel_collapsed: parsed.next_panel_collapsed ?? DEFAULTS.next_panel_collapsed,
		recommended_panel_collapsed:
			parsed.recommended_panel_collapsed ?? DEFAULTS.recommended_panel_collapsed,
		auto_play_enabled: parsed.auto_play_enabled ?? DEFAULTS.auto_play_enabled,
		auto_play_unsaved: parsed.auto_play_unsaved ?? DEFAULTS.auto_play_unsaved,
		auto_play_enforce_order: parsed.auto_play_enforce_order ?? DEFAULTS.auto_play_enforce_order,
		auto_play_maximize_reach: parsed.auto_play_maximize_reach ?? DEFAULTS.auto_play_maximize_reach,
		auto_play_early_planning: parsed.auto_play_early_planning ?? DEFAULTS.auto_play_early_planning,
		auto_play_decide_after_s: parsed.auto_play_decide_after_s ?? DEFAULTS.auto_play_decide_after_s,
		theme: theme ?? DEFAULTS.theme,
		hide_todo_settings: parsed.hide_todo_settings ?? DEFAULTS.hide_todo_settings,
		auto_sync: autoSync,
		usb_toast_enabled: parsed.usb_toast_enabled ?? DEFAULTS.usb_toast_enabled,
		usb_toast_ms: parsed.usb_toast_ms ?? DEFAULTS.usb_toast_ms,
		usb_auto_open_panel: parsed.usb_auto_open_panel ?? DEFAULTS.usb_auto_open_panel,
		technically_working_animate:
			parsed.technically_working_animate ?? DEFAULTS.technically_working_animate,
		preview_beat_sync: parsed.preview_beat_sync ?? DEFAULTS.preview_beat_sync,
		jog_radial_waveform: radialOff.jog_radial_waveform,
		radial_off_pending: radialOff.radial_off_pending,
		show_agent_pins: parsed.show_agent_pins ?? DEFAULTS.show_agent_pins,
		pin_visible_days: isPinVisibleDays(parsed.pin_visible_days)
			? parsed.pin_visible_days
			: DEFAULTS.pin_visible_days,
		show_stems: parsed.show_stems ?? DEFAULTS.show_stems,
		stem_row_mode: parsed.stem_row_mode ?? DEFAULTS.stem_row_mode,
		wave_stem_follow: parsed.wave_stem_follow ?? DEFAULTS.wave_stem_follow,
		reduce_motion: parsed.reduce_motion ?? DEFAULTS.reduce_motion,
		mixer_stems: parsed.mixer_stems ?? DEFAULTS.mixer_stems,
		mixer_placement: parsed.mixer_placement ?? DEFAULTS.mixer_placement,
		deck_hover_link: parsed.deck_hover_link ?? DEFAULTS.deck_hover_link,
		compact_decks: parsed.compact_decks ?? DEFAULTS.compact_decks,
		start_menu_skip: parsed.start_menu_skip ?? DEFAULTS.start_menu_skip,
		...skinLook,
		layout_override: { ...layoutOverride },
		layout_variant_library_first:
			parsed.layout_variant_library_first === undefined
				? DEFAULTS.layout_variant_library_first
				: parseLibraryFirstVariant(parsed.layout_variant_library_first),
		wave_eq_reflect: parsed.wave_eq_reflect ?? DEFAULTS.wave_eq_reflect,
		wave_split_master: waveSplitMaster ?? DEFAULTS.wave_split_master,
		confirm: { ...confirm },
		last_playlist: lastPlaylist,
		spotify_library: parseSpotifyLibrary(parsed.spotify_library, STORAGE_KEY, () => {
			_bootMigrated = true;
		}),
		cmdk_command_picks: parseCmdkCommandPicks(parsed.cmdk_command_picks, STORAGE_KEY),
		deck_layout: deckLayout ?? DEFAULTS.deck_layout,
		deck_layout_animate: deckLayoutAnimate ?? DEFAULTS.deck_layout_animate,
		deck_layout_duration_ms: deckLayoutDurationMs ?? DEFAULTS.deck_layout_duration_ms,
		deck_right_mirror: deckRightMirror ?? DEFAULTS.deck_right_mirror,
		deck_left_mirror: deckLeftMirror,
		..._topbarViewFromParsed(parsed),
		playlist_tree_view: playlistTreeView ?? DEFAULTS.playlist_tree_view,
		level_calibration: parseLevelCalibration(
			parsed.level_calibration,
			STORAGE_KEY,
			DEFAULTS.level_calibration
		),
		crossfade_curve: crossfadeCurve ?? DEFAULTS.crossfade_curve,
		channel_fader_curve: channelFaderCurve ?? DEFAULTS.channel_fader_curve,
		..._parseMixerModePrefs(parsed),
		horizontal_wheel_knob: horizontalWheelKnob ?? DEFAULTS.horizontal_wheel_knob,
		drag_sensitivity:
			parsed.drag_sensitivity === undefined
				? { ...DEFAULTS.drag_sensitivity }
				: validateDragSensitivity(parsed.drag_sensitivity, STORAGE_KEY),
		...SECTION_OVERLAY_PREF_DEFAULTS,
		...validateSectionOverlayPrefFields(parsed, STORAGE_KEY),
		...AUTO_ANALYZE_PREF_DEFAULTS,
		...validateAutoAnalyzePrefFields(parsed, STORAGE_KEY),
		...ANALYSIS_CHOICE_PREF_DEFAULTS,
		...validateAnalysisChoicePrefFields(parsed, STORAGE_KEY),
		...DECK_NUMBER_ART_PREF_DEFAULTS,
		...validateDeckNumberArtPrefFields(parsed as Record<string, unknown>, STORAGE_KEY),
		...SPEAKER_LINK_PREF_DEFAULTS,
		...validateSpeakerLinkPrefFields(parsed, STORAGE_KEY),
		keyboard: {
			...KEYBOARD_PREF_DEFAULTS,
			...validateKeyboardPrefFields(parsed, STORAGE_KEY).keyboard
		},
		...TEMPO_LANE_PREF_DEFAULTS,
		...validateTempoLanePrefFields(parsed, STORAGE_KEY),
		...CUE_MARKER_PREF_DEFAULTS,
		...validateCueMarkerPrefFields(parsed as Record<string, unknown>, STORAGE_KEY),
		...VOCAL_LANE_PREF_DEFAULTS,
		...validateVocalLanePrefFields(parsed, STORAGE_KEY),
		...CLICK_TRACK_PREF_DEFAULTS,
		...validateClickTrackPrefFields(parsed as Record<string, unknown>, STORAGE_KEY),
		...WAVE_HEIGHT_PREF_DEFAULTS,
		...validateWaveHeightPrefFields(parsed, STORAGE_KEY),
		...WAVE_GRID_LINES_PREF_DEFAULTS,
		...validateWaveGridLinesPrefFields(parsed as Record<string, unknown>, STORAGE_KEY),
		...WAVE_ZOOM_PREF_DEFAULTS,
		...validateWaveZoomPrefFields(parsed as Record<string, unknown>, STORAGE_KEY),
		...LYRICS_PREF_DEFAULTS,
		...validateLyricsPrefFields(parsed, STORAGE_KEY),
		...LIBRARY_FILTER_PREF_DEFAULTS,
		...validateLibraryFilterPrefFields(parsed, STORAGE_KEY),
		...mergePerfTierPrefsFromParsed(parsed, STORAGE_KEY),
		...APP_POSTURE_PREF_DEFAULTS,
		...mergeAppPosturePrefsFromParsed(parsed, STORAGE_KEY),
		...GIG_HELPER_PREF_DEFAULTS,
		...mergeGigHelperPrefsFromParsed(parsed, STORAGE_KEY),
		...APP_MODE_PREF_DEFAULTS,
		...mergeAppModePrefsFromParsed(parsed, STORAGE_KEY),
		compatible_filter: {
			...COMPATIBLE_FILTER_DEFAULTS,
			...validateCompatibleFilterPrefs(parsed.compatible_filter, STORAGE_KEY)
		},
		library_related_criteria: {
			...RELATED_CRITERIA_DEFAULTS,
			...validateRelatedCriteriaPrefs(parsed.library_related_criteria, STORAGE_KEY)
		},
		library_key_filter: validateLibraryKeyFilterField(parsed.library_key_filter, STORAGE_KEY),
		library_watcher_folders: Array.isArray(parsed.library_watcher_folders)
			? parsed.library_watcher_folders.filter((p): p is string => typeof p === 'string')
			: DEFAULTS.library_watcher_folders,
		midi_setup_dismissed_ports: Array.isArray(parsed.midi_setup_dismissed_ports)
			? [...new Set(parsed.midi_setup_dismissed_ports.filter((p): p is string => typeof p === 'string'))]
			: DEFAULTS.midi_setup_dismissed_ports,
		midi_ignored_ports: Array.isArray(parsed.midi_ignored_ports)
			? [
					...new Set(
						parsed.midi_ignored_ports.filter(
							(p): p is string => typeof p === 'string' && p.trim() !== ''
						)
					)
				]
			: DEFAULTS.midi_ignored_ports,
		midi_deck_offsets: parseMidiDeckOffsets(parsed.midi_deck_offsets),
		...mergeDevUiPrefsFromParsed(parsed, STORAGE_KEY),
		variants: parseVariants(parsed.variants, STORAGE_KEY),
		variant_picks: parseVariantPicks(parsed.variant_picks, STORAGE_KEY),
		...mergeDeckDefaultPrefsFromParsed(parsed, STORAGE_KEY),
		// A malformed stored value throws (fail fast), like the merges above.
		beat_jump_sizes:
			parsed.beat_jump_sizes === undefined
				? DEFAULTS.beat_jump_sizes
				: beatJumpSizesFromPrefs(parsed.beat_jump_sizes)
	};
}

/** TOPVIEW-01..06: the top-bar view fields, each falling back to its default. */
function _topbarViewFromParsed(
	parsed: Parameters<typeof validateTopbarViewFields>[0]
): TopbarViewPrefsState {
	const v = validateTopbarViewFields(parsed, STORAGE_KEY);
	return {
		perf_view: v.perf_view ?? DEFAULTS.perf_view,
		show_pads: v.show_pads ?? DEFAULTS.show_pads,
		auto_play_two_deck: v.auto_play_two_deck ?? DEFAULTS.auto_play_two_deck
	};
}

function _load(): RbUiPrefs {
	const storage = _storage();
	if (storage === null) return { ...DEFAULTS };
	const raw = storage.getItem(STORAGE_KEY);
	// First run in this storage. The daemon copy may still hold a true a
	// pre-migration build wrote, so migration 2 supersedes it here too; the
	// hydrator rewrites it only if disk really holds true (Sol P1, PR #6829).
	if (raw === null) return { ...DEFAULTS, radial_off_pending: true };
	const parsed = JSON.parse(raw) as Partial<RbUiPrefs>; // malformed JSON throws - intended
	const library = validateLibraryPrefs(parsed, PLAYLIST_TREE_WIDTH_MIN, PLAYLIST_TREE_WIDTH_MAX);
	validateAutomationPrefs(parsed);
	const themePrefs = validateThemeAndDevicePrefs(parsed);
	validatePerformanceTogglePrefs(parsed);
	const skinMixerDeck = _parseSkinMixerAndDeckPrefs(parsed);
	const confirm = _parseConfirmPrefs(parsed);
	return _assembleLoadedPrefs(parsed, library, themePrefs, skinMixerDeck, confirm);
}

function _persist(): void {
	_storage()?.setItem(STORAGE_KEY, JSON.stringify($state.snapshot(uiPrefs)));
}

/** One shared write queue (issue #1578) - see disk-write-chain.ts. */
const _syncDiskPrefs = syncDiskPrefs;

// -------------------------------------------------------- public API

/** Reactive prefs singleton. Read anywhere; write ONLY via the setters
 * below so every change persists. */
export const uiPrefs = $state<RbUiPrefs>(_load());
installKeyNotationSource(() => uiPrefs.key_notation);

_applyThemeDom(uiPrefs.theme);
_applyWavePaletteDom(effectiveWavePalette(uiPrefs.wave_palette, uiPrefs.ui_skin));
applyUiSkinDom(uiPrefs.ui_skin);
setReduceMotionPref(uiPrefs.reduce_motion);
if (_bootMigrated) _persist();
applyDragSensitivity(uiPrefs.drag_sensitivity);
/** The DJ picked the radial waveform this session, so no disk read may undo it. */
let _radialPicked = false;

/** Bumped on every local AutoPlay write; the hydrator skips a body read before it. */
let _autoPlayRev = 0;

/** Migration 2's claim on the radial value is over: disk agrees or the DJ picked. */
function _clearRadialOffPending(): void {
	if (!uiPrefs.radial_off_pending) return;
	uiPrefs.radial_off_pending = false;
	_persist();
}

/** Push migration 2 to the daemon copy, or the next ui-prefs GET would hand
 * the old true straight back. The marker clears only when the daemon
 * acknowledges; a failed write leaves it set, so the next boot resends it and
 * the hydrator keeps skipping the disk value meanwhile, and the failure is
 * reported, never swallowed (Sol P1 x2, PR #6829). */
function _settleRadialOff(): void {
	_syncDiskPrefs({ jog_radial_waveform: false }, putDiskPrefsVerified)
		.then(_clearRadialOffPending)
		.catch((cause) =>
			reportSettingSaveError(
				'Could not save the radial waveform default to disk; retrying next launch',
				cause
			)
		);
}
if (_radialBootWrite) _settleRadialOff();

/** Library-browser prefs: this browser keeps the new value at once, and a
 * refused disk save is shown to the DJ through the settings save-error sink
 * (an error toast) instead of being swallowed; a reload would otherwise drop
 * it without a word (issue #13208). The shared queue still moves on. */
function _syncLibraryBrowserPref(patch: Partial<DiskPrefsPatch>): void {
	_syncDiskPrefs(patch, putDiskPrefsVerified).catch((err: unknown) =>
		reportSettingSaveError(`Library setting not saved to disk; it resets on reload: ${err}`, err)
	);
}

export function setHideBrokenLinks(next: boolean): void {
	setLibraryBrowserDiskPref(uiPrefs, _persist, _syncLibraryBrowserPref, 'hide_broken_links', next);
}

/** #328 / USB-328: show a toast when a new USB stick mounts. */
export function setUsbToastEnabled(next: boolean): void {
	uiPrefs.usb_toast_enabled = next;
	_persist();
}

/** #328 / USB-328: steal focus by opening the USB panel on detect. */
export function setUsbAutoOpenPanel(next: boolean): void {
	uiPrefs.usb_auto_open_panel = next;
	_persist();
}

/** Never offer first-run setup for this port again (Not now, or setup completed). Idempotent. */
export function addMidiSetupDismissedPort(portName: string): string[] {
	if (typeof portName !== 'string' || portName.trim() === '') {
		throw new Error('addMidiSetupDismissedPort: port name must be a non-empty string');
	}
	const current = uiPrefs.midi_setup_dismissed_ports;
	if (current.includes(portName)) return current;
	const next = [...current, portName];
	uiPrefs.midi_setup_dismissed_ports = next;
	_persist();
	_syncDiskPrefs({ midi_setup_dismissed_ports: next }).catch((err: unknown) =>
		reportSettingSaveError(`Could not save MIDI setup dismissal to disk: ${err}`, err)
	);
	return next;
}

/** CTRL-16281: ignore or restore a port by its exact name, without detaching it. */
export function setMidiPortIgnored(portName: string, ignored: boolean): void {
	if (typeof portName !== 'string' || portName.trim() === '') {
		throw new Error('setMidiPortIgnored: port name must be a non-empty string');
	}
	if (typeof ignored !== 'boolean') {
		throw new TypeError('setMidiPortIgnored: ignored must be boolean');
	}
	const current = uiPrefs.midi_ignored_ports;
	const present = current.includes(portName);
	if (present === ignored) return;
	const next = ignored ? [...current, portName] : current.filter((name) => name !== portName);
	uiPrefs.midi_ignored_ports = next;
	_persist();
	_syncDiskPrefs({ midi_ignored_ports: next }, putDiskPrefsVerified).catch((err: unknown) =>
		reportSettingSaveError(`Could not save MIDI ignored port setting to disk: ${err}`, err)
	);
}

/** Issue #10105: assign a port's decks (0 = decks 1-2, 2 = decks 3-4) by its exact name. */
export function setMidiDeckOffset(portName: string, offset: DeckOffset): void {
	if (typeof portName !== 'string' || portName.trim() === '') {
		throw new Error('setMidiDeckOffset: port name must be a non-empty string');
	}
	if (!(DECK_OFFSETS as readonly unknown[]).includes(offset)) {
		throw new RangeError(`setMidiDeckOffset: offset must be 0 or 2, got ${String(offset)}`);
	}
	const current = uiPrefs.midi_deck_offsets;
	if ((current[portName] ?? 0) === offset) return;
	const next = { ...current };
	if (offset === 0) delete next[portName];
	else next[portName] = offset;
	uiPrefs.midi_deck_offsets = next;
	_persist();
	_syncDiskPrefs({ midi_deck_offsets: next }, putDiskPrefsVerified).catch((err: unknown) =>
		reportSettingSaveError(`Could not save MIDI deck offset setting to disk: ${err}`, err)
	);
}

/** Persist the tree width after clamping it to its documented 220-520px range. */
export function setPlaylistTreeWidth(next: number): void {
	if (!Number.isFinite(next)) {
		throw new Error('playlist tree width must be a finite number');
	}
	uiPrefs.playlist_tree_width = Math.round(
		Math.min(PLAYLIST_TREE_WIDTH_MAX, Math.max(PLAYLIST_TREE_WIDTH_MIN, next))
	);
	_persist();
}

/** LIBUX-9743: hide (true) or show (false) the playlist tree; the tree width pref is left as it was. */
export function setLibrarySingleColumn(next: boolean): void {
	if (typeof next !== 'boolean') throw new TypeError('setLibrarySingleColumn: next must be boolean');
	uiPrefs.library_single_column = next;
	_persist();
}

/** Issue #10026: show (true) or hide (false) the My Tag pane right of the track table. */
export function setLibraryMyTagPane(next: boolean): void {
	if (typeof next !== 'boolean') throw new TypeError('setLibraryMyTagPane: next must be boolean');
	uiPrefs.library_mytag_pane = next;
	_persist();
}

/** LIBUX-9754: show (true) or leave (false) the two side-by-side track tables. */
export function setLibrarySplitColumn(next: boolean): void {
	if (typeof next !== 'boolean') throw new TypeError('setLibrarySplitColumn: next must be boolean');
	uiPrefs.library_split_column = next;
	_persist();
}

/** Remember which playlist the first browser pane holds, so the next boot of
 * /performance restores it instead of opening on a blank track table. Writes
 * only when the identity actually changed - every pane load calls this. */
export function setLastPlaylist(next: LastPlaylistPref | null): void {
	const current = uiPrefs.last_playlist;
	if (next === null) {
		if (current === null) return;
		uiPrefs.last_playlist = null;
		_persist();
		return;
	}
	if (
		current !== null &&
		current.playlist_id === next.playlist_id &&
		current.name === next.name &&
		current.kind === next.kind
	) {
		return;
	}
	uiPrefs.last_playlist = { ...next };
	_persist();
}

export const { toggleSpotifyPinned, rememberSpotifyRecent, adoptSpotifyPreferenceKeys, setSpotifyShrinkMain } =
	makeSpotifyLibrarySetters(uiPrefs, _persist, (patch) => void _syncDiskPrefs(patch));
export function setSortWithinSections(next: boolean): void {
	setLibraryBrowserDiskPref(
		uiPrefs,
		_persist,
		_syncLibraryBrowserPref,
		'sort_within_sections',
		next
	);
}

/** Edge sampler on/off (spec edge-sampler 7.4). */
export function setSamplerEnabledPref(next: boolean): void {
	uiPrefs.sampler_enabled = next;
	_persist();
}

/** How the edge sampler wakes (#14912); throws on an unknown mode. */
export function setSamplerRevealPref(next: SamplerReveal): void {
	if (!isSamplerReveal(next)) throw new TypeError(`sampler_reveal must be hover|hold_option, got ${String(next)}`);
	uiPrefs.sampler_reveal = next;
	_persist();
}

export function setSectionCollapsed(sectionId: string, collapsed: boolean): void {
	const rest = uiPrefs.collapsed_sections.filter((id) => id !== sectionId);
	const next = collapsed ? [...rest, sectionId] : rest;
	setLibraryBrowserDiskPref(uiPrefs, _persist, _syncLibraryBrowserPref, 'collapsed_sections', next);
}

export function setLibraryDensity(next: LibraryDensity): void {
	setLibraryBrowserDiskPref(uiPrefs, _persist, _syncLibraryBrowserPref, 'library_density', next);
}
export function setKeyNotation(next: KeyNotation): void {
	setLibraryBrowserDiskPref(uiPrefs, _persist, _syncLibraryBrowserPref, 'key_notation', next);
}
/** LIBUX-54: show or hide one track-table column (the header chooser's checkbox). */
export function toggleLibraryColumn(col: HideableColumn): void {
	setLibraryBrowserDiskPref(
		uiPrefs,
		_persist,
		_syncLibraryBrowserPref,
		'library_hidden_columns',
		toggleHiddenColumn(uiPrefs.library_hidden_columns, col)
	);
}
/** LIBUX-54: the chooser's "Show all columns". */
export function showAllLibraryColumns(): void {
	setLibraryBrowserDiskPref(
		uiPrefs,
		_persist,
		_syncLibraryBrowserPref,
		'library_hidden_columns',
		[]
	);
}

/** DECKUX-37: turning Max ON also turns Beat Sync ON for loaded decks (through
 * the deck SYNC command); turning it OFF leaves every deck as it is. */
/** Issue #10095: master MONO / STEREO, disk-backed; the live stage follows at once. */
export function setMasterMono(next: boolean): void {
	if (typeof next !== 'boolean') throw new TypeError(`master_mono must be a boolean, got ${String(next)}`);
	setTopbarDiskPref(uiPrefs, _persist, _syncDiskPrefs, 'master_mono', next);
	announceMasterMono(next);
}

/** Issue #10127: the channel EQ voicing, disk-backed; the live band corners ramp to it at once. */
export function setEqVoicing(next: unknown): void {
	assertEqVoicing(next, 'setEqVoicing');
	uiPrefs.eq_voicing = next;
	_persist();
	void _syncDiskPrefs({ eq_voicing: next });
	announceEqVoicing(next);
}

/** Issue #10098: the master attenuator, disk-backed; the live master gain follows at once. */
export function setMasterAttenuatorDb(next: unknown): void {
	assertMasterAttenuatorDb(next);
	uiPrefs.master_attenuator_db = next;
	_persist();
	void _syncDiskPrefs({ master_attenuator_db: next });
	announceMasterAttenuator();
}

/** Issue #10108: the TRIM range, disk-backed; every live trim stage follows at once. */
export function setTrimRangeDb(next: unknown): void {
	assertTrimRangeDb(next);
	uiPrefs.trim_range_db = next;
	_persist();
	void _syncDiskPrefs({ trim_range_db: next });
	announceTrimRange();
}

/** DECKCTL-9768: the Auto Cue Level, disk-backed; the next load parks by it. */
export function setAutoCueLevel(next: unknown): void {
	if (!isAutoCueLevel(next)) throw new RangeError(`deck_autocue_level must be memory or -36..-78 in 6 dB steps; got ${String(next)}`);
	uiPrefs.deck_autocue_level = next;
	_persist();
	void _syncDiskPrefs({ deck_autocue_level: next });
}

/** Issue #10113: TALK OVER mode and level, disk-backed; the live detector follows at once. */
export function setMicTalkover(update: { mode?: unknown; level_db?: unknown }): void {
	if (update.mode !== undefined && update.mode !== 'normal' && update.mode !== 'advanced')
		throw new RangeError(`talkover mode must be one of normal|advanced; got ${String(update.mode)}`);
	if (update.level_db !== undefined && ![-6, -12, -18, -24].includes(update.level_db as number))
		throw new RangeError(`talkover level_db must be one of -6|-12|-18|-24; got ${String(update.level_db)}`);
	if (update.mode !== undefined) uiPrefs.mic_talkover_mode = update.mode;
	if (update.level_db !== undefined) uiPrefs.mic_talkover_level_db = update.level_db as TalkoverSettingsLevelDb;
	_persist();
	void _syncDiskPrefs({ mic_talkover_mode: uiPrefs.mic_talkover_mode, mic_talkover_level_db: uiPrefs.mic_talkover_level_db });
	announceTalkoverSettings(uiPrefs.mic_talkover_mode, uiPrefs.mic_talkover_level_db);
}

export function setBeatSyncMax(next: boolean): void {
	const previous = uiPrefs.beat_sync_max;
	setTopbarDiskPref(uiPrefs, _persist, _syncDiskPrefs, 'beat_sync_max', next);
	announceBeatSyncMaxChange(previous, next).catch((error: unknown) => {
		console.error('[beat-sync-max] enabling Beat Sync on loaded decks failed', error);
	});
}

/** Local-only: the engine holds no preview voice, so this never leaves the page. */
export function setPreviewBeatSync(next: PreviewBeatSync): void {
	uiPrefs.preview_beat_sync = next;
	_persist();
}

/** DECKCTL-6235: an agent's PUT of `deck_autocue` reaches an open page. */
export const refreshAutoCueFromDisk = makeAutoCueRefresher(
	uiPrefs,
	_persist,
	reportSettingSaveError
);

/** A11Y-11811: an agent's PUT of `reduce_motion` reaches an open page. */
export const refreshReduceMotionFromDisk = makeReduceMotionRefresher(
	uiPrefs,
	_persist,
	reportSettingSaveError
);

/** DECKCTL-6235: the deck AU button. The write runs on the shared disk chain
 * with the verified (throwing) PUT, so the command confirms only a saved
 * choice (Codex P2, PR #6235). A failed save rejects; when it is the newest
 * choice, the live value goes back to the last one disk accepted, which is
 * the value before the first unsaved choice unless a queued save landed
 * since, so a run of failed choices never leaves an unsaved one showing.
 * Either way the newest choice ends by re-reading disk, since another client
 * may have saved a value this page only learned through an event it already
 * consumed (Codex P2, #6235). */
let _autoCueRev = 0;
let _autoCuePending = 0;
let _autoCueSaved = false;
export async function setAutoCue(next: boolean): Promise<void> {
	if (_autoCuePending === 0) _autoCueSaved = uiPrefs.deck_autocue;
	_autoCuePending += 1;
	const rev = ++_autoCueRev;
	let reread: Promise<boolean> | null = null;
	uiPrefs.deck_autocue = next;
	_persist();
	try {
		await _syncDiskPrefs({}, () => putDiskPrefsVerified({ deck_autocue: next }));
		_autoCueSaved = next;
		// A ui_prefs re-read that ran while this PUT was pending may have put
		// the older disk value back, and another client may have written after
		// this PUT landed, its event already consumed. So the newest choice
		// shows what it saved, then settles on what disk holds now before the
		// command confirms (Codex P2s, #6235).
		if (rev === _autoCueRev) {
			if (uiPrefs.deck_autocue !== next) {
				uiPrefs.deck_autocue = next;
				_persist();
			}
			reread = refreshAutoCueFromDisk();
		}
	} catch (error) {
		if (rev === _autoCueRev) {
			uiPrefs.deck_autocue = _autoCueSaved;
			_persist();
			void refreshAutoCueFromDisk();
		}
		throw error;
	} finally {
		_autoCuePending -= 1;
	}
	// Outside the try: the save landed, so a failed re-read must not roll it back.
	if (reread !== null && !(await reread)) {
		throw new Error('Auto cue (AU) was saved, but this page could not re-read it to confirm');
	}
}

/** Save AutoPlay to disk; the unsaved marker clears only when the daemon
 * acknowledges the latest write, and a failure is reported (#10717). */
function _saveAutoPlay(next: boolean, rev: number): void {
	_syncDiskPrefs({ auto_play_enabled: next }, putDiskPrefsVerified)
		.then(() => {
			if (rev !== _autoPlayRev || !uiPrefs.auto_play_unsaved) return;
			uiPrefs.auto_play_unsaved = false;
			_persist();
		})
		.catch((cause) =>
			reportSettingSaveError(
				'Could not save AutoPlay to disk; this browser keeps it and retries next launch',
				cause
			)
		);
}

export function setAutoPlayEnabled(next: boolean): void {
	uiPrefs.auto_play_enabled = next;
	uiPrefs.auto_play_unsaved = true;
	_persist();
	_saveAutoPlay(next, ++_autoPlayRev);
}

if (uiPrefs.auto_play_unsaved) _saveAutoPlay(uiPrefs.auto_play_enabled, _autoPlayRev);

/** AutoPlay prefs slice used by boot-state unit tests (issue #700, #11216). */
export type AutoPlayDefaultConfigMountPrefs = Pick<
	RbUiPrefs,
	'auto_play_enabled' | 'auto_play_enforce_order' | 'auto_play_maximize_reach'
>;

/** Shipped DEFAULTS for cold local boot (PLAY-5907: fresh profiles start with AutoPlay off). */
export function readShippedAutoPlayMountPrefs(): AutoPlayDefaultConfigMountPrefs {
	return {
		auto_play_enabled: DEFAULTS.auto_play_enabled,
		auto_play_enforce_order: DEFAULTS.auto_play_enforce_order,
		auto_play_maximize_reach: DEFAULTS.auto_play_maximize_reach
	};
}

/**
 * Parent #700 default-config fixture: enabled at mount with enforce/maximize still
 * at shipped defaults. Guards the Sep 2026 empty-feed snapshot incident when a new
 * state machine lands under an on-at-mount configuration (PLAY-04 / PLAY-06).
 */
export function readAutoPlayDefaultConfigBootPrefs(): AutoPlayDefaultConfigMountPrefs {
	return {
		auto_play_enabled: true,
		auto_play_enforce_order: DEFAULTS.auto_play_enforce_order,
		auto_play_maximize_reach: DEFAULTS.auto_play_maximize_reach
	};
}

export function setAutoPlayEnforceOrder(next: boolean): void {
	setTopbarDiskPref(uiPrefs, _persist, _syncDiskPrefs, 'auto_play_enforce_order', next);
}

export function setAutoPlayMaximizeReach(next: boolean): void {
	setTopbarDiskPref(uiPrefs, _persist, _syncDiskPrefs, 'auto_play_maximize_reach', next);
}

/** AUTOPLAN-01: local to this page, like the other AutoPlay menu choices that no engine reads. */
export function setAutoPlayEarly(change: { enabled?: boolean; decide_after_s?: number }): void {
	if (change.enabled !== undefined) uiPrefs.auto_play_early_planning = change.enabled;
	if (change.decide_after_s !== undefined) uiPrefs.auto_play_decide_after_s = change.decide_after_s;
	_persist();
}

/** Collapse one suggestion panel while retaining the other panel's state. */
export function setLibraryPanelCollapsed(panel: LibraryPanel, collapsed: boolean): void {
	if (panel === 'next') uiPrefs.next_panel_collapsed = collapsed;
	else uiPrefs.recommended_panel_collapsed = collapsed;
	_persist();
}

/** The Next / Remixes / Vocals library filter setters, built against this
 * module's own uiPrefs/_persist (library-filter-prefs.ts). */
export const { setNextOnlyFilter, setRemixesFilter, setVocalsFilter, setAvailableOfflineFilter } =
	makeLibraryFilterSetters(uiPrefs, _persist, _syncLibraryBrowserPref);

export function setTheme(next: UiTheme): void {
	uiPrefs.theme = next;
	_applyThemeDom(next);
	_persist();
	void _syncDiskPrefs({ theme: next });
}

export function toggleTheme(): void {
	setTheme(uiPrefs.theme === 'dark' ? 'light' : 'dark');
}

export function setHideTodoSettings(next: boolean): void {
	uiPrefs.hide_todo_settings = next;
	_persist();
	void _syncDiskPrefs({ hide_todo_settings: next });
}

export function setTechnicallyWorkingAnimate(next: boolean): void {
	uiPrefs.technically_working_animate = next;
	_persist();
	void _syncDiskPrefs({ technically_working_animate: next });
}

// The DJ's own pick is queued behind any pending migration write, so it lands
// last on disk and ends the migration's claim on the value.
export const { setJogRadialWaveform } = makeJogRadialWaveformSetters(
	uiPrefs,
	() => {
		_radialPicked = true;
		uiPrefs.radial_off_pending = false;
		_persist();
	},
	(patch) => void _syncDiskPrefs(patch)
);

/** STRUCT-05 / STRUCTUI-12787: segment display prefs over the waveforms. */
export const {
	setShowSections,
	toggleShowSections,
	setSectionsMainStyle,
	setSectionsStickyTitle,
	setSectionsNextCountdown,
	setSectionsOverviewStyle,
	setSectionsLibraryStructureColumn,
	setSectionsPreviewCursorLabel,
	setSectionsUncertain
} = makeSectionOverlaySetters(uiPrefs, _persist, (patch) => void _syncDiskPrefs(patch));

/** ANALYSIS-11724: which lanes the analyze-on-import drain runs automatically. */
export const {
	setAutoAnalyzeGrid,
	setAutoAnalyzeKey,
	setAutoAnalyzeSections,
	setAutoAnalyzeVocals
} = makeAutoAnalyzeSetters(uiPrefs, _persist, (patch) => void _syncDiskPrefs(patch));

/** #10256: the BPM range preset and grid mode the own beatgrid producer reads per job. */
export const { setAnalysisBpmRange, setAnalysisGridMode } = makeAnalysisChoiceSetters(
	uiPrefs,
	_persist,
	(patch) => void _syncDiskPrefs(patch)
);

/** AUDIO-DEVICE-06: auto-reconnect a stalled Bluetooth main speaker (default auto). */
export const { setSpeakerAutoRecover } = makeSpeakerLinkSetters(
	uiPrefs,
	_persist,
	(patch) => void _syncDiskPrefs(patch)
);

export const { setKeyboardPreset, setKeyboardOverrides } = makeKeyboardSetters(
	uiPrefs,
	_persist,
	(patch) => void _syncDiskPrefs(patch)
);

/** Tempo-change lane (PR #8342): lane visibility and curve scale (default on, fixed_10). */
export const { setShowTempoLane, setTempoLaneScale } = makeTempoLaneSetters(
	uiPrefs,
	_persist,
	(patch) => void _syncDiskPrefs(patch)
);

/** Hot, memory and loop cue markers on deck waveforms (issue #10248). */
export const { setShowHotCueMarkers, setShowMemoryCueMarkers, setShowLoopMarkers } =
	makeCueMarkerSetters(uiPrefs, _persist, (patch) => void _syncDiskPrefs(patch));

/** Vocal lane visibility (issue #10238): blue vocal bars on deck rows and overview strip (default on). */
export const { setShowVocalLane } = makeVocalLaneSetters(
	uiPrefs,
	_persist,
	(patch) => void _syncDiskPrefs(patch)
);

/** Master click track (DECKUX-16564): MASTER beat and phrase lines behind every deck row (default on). */
export const { setWaveClickBeats, setWaveClickPhrases } = makeClickTrackSetters(
	uiPrefs,
	_persist,
	(patch) => void _syncDiskPrefs(patch)
);

/** Beat grid lines (issue #10244): beats_bars (default), bars, off. */
export const { setWaveGridLines } = makeWaveGridLinesSetter(
	uiPrefs,
	_persist,
	(patch) => void _syncDiskPrefs(patch)
);

/** Persist the agent-pin layer through both local state and its HTTP twin. */
export function setShowAgentPins(next: boolean): void {
	uiPrefs.show_agent_pins = next;
	_persist();
	void _syncDiskPrefs({ show_agent_pins: next });
}

/** Local-only: how many days comment pins stay visible. 0 shows every pin. */
export function setPinVisibleDays(next: number): void {
	if (!isPinVisibleDays(next)) {
		throw new Error(
			`pin_visible_days must be an integer from ${PIN_VISIBLE_DAYS_MIN} to ${PIN_VISIBLE_DAYS_MAX}, got ${String(next)}`
		);
	}
	uiPrefs.pin_visible_days = next;
	_persist();
}

/** Local-only: remember a Cmd K command pick for frecency (CMDK-9465). */
export function noteCmdkCommandPick(key: string): void {
	uiPrefs.cmdk_command_picks = notePick(uiPrefs.cmdk_command_picks, key, Date.now());
	_persist();
}

export function setShowStems(next: boolean): void {
	uiPrefs.show_stems = next;
	_persist();
	void _syncDiskPrefs({ show_stems: next });
}

export function setStemRowMode(next: StemRowMode): void {
	uiPrefs.stem_row_mode = next;
	_persist();
	void _syncDiskPrefs({ stem_row_mode: next });
}

/** STEMPERF: main waveform follows the sole audible stem; synced to ui-prefs on disk. */
export function setWaveStemFollow(next: boolean): void {
	uiPrefs.wave_stem_follow = next;
	_persist();
	void _syncDiskPrefs({ wave_stem_follow: next });
}

/** A11Y-11811: Appearance > Reduce motion; also synced to ui-prefs on disk. */
export function setReduceMotion(next: boolean): void {
	uiPrefs.reduce_motion = next;
	setReduceMotionPref(next);
	_persist();
	void _syncDiskPrefs({ reduce_motion: next });
}

/** The mixer's S button and the `mixer_stems` command. Saved in this browser,
 * the same store the MORE/LESS layout reads first. */
export function setMixerStems(next: boolean): void {
	if (typeof next !== 'boolean')
		throw new TypeError(`mixer_stems must be boolean, got ${String(next)}`);
	uiPrefs.mixer_stems = next;
	_persist();
}

/** Where the mixer sits (#9371): one center column, or mirrored halves at the sides.
 * The `mixer_placement` command and Settings row. Saved in this browser, like mixer_stems. */
export function setMixerPlacement(next: MixerPlacement): void {
	if (!isMixerPlacement(next)) throw new TypeError(`mixer_placement must be center|sides, got ${String(next)}`);
	uiPrefs.mixer_placement = next;
	_persist();
}

export function setDeckHoverLink(next: boolean): void {
	uiPrefs.deck_hover_link = next;
	_persist();
	void _syncDiskPrefs({ deck_hover_link: next });
}

export function setCompactDecks(next: boolean): void {
	if (typeof next !== 'boolean')
		throw new TypeError(`compact_decks must be boolean, got ${String(next)}`);
	uiPrefs.compact_decks = next;
	_persist();
	void _syncDiskPrefs({ compact_decks: next });
}

/** LAUNCH-MON16: skip the start menu and open the last app mode directly. */
export function setStartMenuSkip(next: boolean): void {
	if (typeof next !== 'boolean')
		throw new TypeError(`start_menu_skip must be boolean, got ${String(next)}`);
	uiPrefs.start_menu_skip = next;
	_persist();
	void _syncDiskPrefs({ start_menu_skip: next });
}

/** 'auto' follows the active skin; a concrete design overrides it. */
export function setWaveformDesign(next: WaveformDesignPref): void {
	if (parseWaveformDesignPref(next) === undefined) {
		throw new Error('waveform_design must be auto|tri-band|mono|line|blocks|rgb, got undefined');
	}
	uiPrefs.waveform_design = next;
	_persist();
}

export function setWaveHeight(next: WaveHeight): void {
	if (parseWaveHeight(next) === undefined) {
		throw new Error(`wave_height must be full|half, got ${String(next)}`);
	}
	uiPrefs.wave_height = next;
	_persist();
	void _syncDiskPrefs({ wave_height: next });
}

export function setWaveEqReflect(next: boolean): void {
	if (typeof next !== 'boolean')
		throw new TypeError(`wave_eq_reflect must be a boolean, got ${String(next)}`);
	uiPrefs.wave_eq_reflect = next;
	_persist();
}

/** 'auto' follows the active skin; a concrete palette overrides it. */
export function setWavePalette(next: WavePalettePref): void {
	if (parseWavePalettePref(next) === undefined) {
		throw new Error('wave_palette must be auto|rekordbox|legacy|mono|blue, got undefined');
	}
	uiPrefs.wave_palette = next;
	_applyWavePaletteDom(effectiveWavePalette(next, uiPrefs.ui_skin));
	_persist();
}

/** Issue #10119: a blob without the fields migrates to internal with no map; a malformed one fails loudly. */
function _parseMixerModePrefs(
	parsed: Partial<RbUiPrefs>
): Pick<RbUiPrefs, 'mixer_mode' | 'external_outputs'> {
	const mode = (parsed as { mixer_mode?: unknown }).mixer_mode;
	if (mode !== undefined && !isMixerMode(mode)) {
		throw new Error(
			`${STORAGE_KEY}: malformed prefs blob (mixer_mode must be internal|external) - ` +
				'clear the localStorage key to recover'
		);
	}
	const outputs = (parsed as { external_outputs?: unknown }).external_outputs;
	let external_outputs: ExternalOutputs = {};
	if (outputs !== undefined) {
		const problem = externalOutputsProblem(outputs);
		if (problem !== null) {
			throw new Error(
				`${STORAGE_KEY}: malformed prefs blob (${problem}) - clear the localStorage key to recover`
			);
		}
		external_outputs = validateExternalOutputs(outputs);
	}
	return { mixer_mode: mode ?? DEFAULTS.mixer_mode, external_outputs };
}

/** Issue #10119: Mixer Mode; the engine wires it at its next start (graph build). */
export function setMixerMode(next: MixerMode): void {
	if (!isMixerMode(next)) throw new Error(`mixer_mode must be internal|external, got ${String(next)}`);
	uiPrefs.mixer_mode = next;
	_persist();
}

/** Issue #10119: the saved deck to output-pair map; validated whole, so a bad map writes nothing. */
export function setExternalOutputs(next: ExternalOutputs): void {
	uiPrefs.external_outputs = validateExternalOutputs(next);
	_persist();
}

export function setCrossfadeCurve(next: CrossfadeCurve): void {
	if (next !== 'magic' && next !== 'linear' && next !== 'sharp_cut') {
		throw new Error(`crossfade curve ${next} is not implemented - see PARITY-TODO`);
	}
	uiPrefs.crossfade_curve = next;
	_persist();
	setCrossfaderCurveLaw(next); // Issue #9771: the engine re-applies the crossfader at once
}

/** Issue #9773: pick the channel fader curve; the engine re-applies every channel at once. */
export function setChannelFaderCurve(next: ChannelFaderCurve): void {
	if (!isChannelFaderCurve(next)) {
		throw new Error(`channel_fader_curve must be slow, linear or fast, got ${String(next)}`);
	}
	uiPrefs.channel_fader_curve = next;
	_persist();
	setChannelFaderCurveLaw(next);
}

/** R6: base gain and falloff; applies live to every drag, then persists. */
export function setDragSensitivity(next: Partial<DragSensitivityPrefs>): void {
	if (next === null || typeof next !== 'object' || Array.isArray(next)) {
		throw new TypeError(
			`setDragSensitivity: expected an object with base and/or falloff_px, got ${String(next)}`
		);
	}
	const keys = Object.keys(next);
	const unknown = keys.filter((k) => k !== 'base' && k !== 'falloff_px');
	if (keys.length === 0 || unknown.length > 0) {
		throw new TypeError(
			`setDragSensitivity: only base and falloff_px may be set, got ${keys.length === 0 ? 'no fields' : unknown.join(', ')}`
		);
	}
	const merged = validateDragSensitivity(
		{ ...uiPrefs.drag_sensitivity, ...next },
		'setDragSensitivity'
	);
	uiPrefs.drag_sensitivity = merged;
	applyDragSensitivity(merged);
	_persist();
}

/** Agent parity (R6): the same store the Config slider writes. */
export interface DragSensitivityBridge {
	get: () => DragSensitivityPrefs;
	set: (next: Partial<DragSensitivityPrefs>) => void;
	reset: () => void;
}

if (typeof window !== 'undefined') {
	(window as Window & { __mdtDragSensitivity?: DragSensitivityBridge }).__mdtDragSensitivity = {
		get: () => ({ ...uiPrefs.drag_sensitivity }),
		set: (next) => setDragSensitivity(next),
		reset: () =>
			setDragSensitivity({ base: DRAG_DEFAULTS.base, falloff_px: DRAG_DEFAULTS.falloffPx })
	};
}

export function setHorizontalWheelKnob(next: HorizontalWheelKnob): void {
	if (next !== 'filter' && next !== 'color') {
		throw new Error(`horizontal_wheel_knob must be filter|color, got ${next}`);
	}
	uiPrefs.horizontal_wheel_knob = next;
	_persist();
}

export const {
	setDeckLayoutMode,
	toggleDeckLayoutMode,
	setDeckLayoutAnimate,
	setDeckLayoutDurationMs,
	setDeckRightMirror,
	setDeckLeftMirror
} = makeDeckLayoutSetters(uiPrefs, _persist, (patch) => void _syncDiskPrefs(patch));

export const { setPerfView, setShowPads, setAutoPlayTwoDeck } = makeTopbarViewSetters(
	uiPrefs,
	_persist,
	(patch) => void _syncDiskPrefs(patch)
);
export { PERF_VIEWS, isPerfView, type PerfView } from './topbar-view-prefs';

export const { setPlaylistTreeView, togglePlaylistTreeView } = makePlaylistTreeViewSetters(
	uiPrefs,
	_persist,
	(patch) => void _syncDiskPrefs(patch)
);

export const {
	setLyricsGlobal,
	toggleLyricsGlobal,
	setLyricsLibraryCol,
	setLyricsHoverScrub,
	setLyricsLoadStrategy,
	setLyricsWaveformOverlay,
	setLyricsDeckLine
} = makeLyricsPrefSetters(uiPrefs, _persist, (patch) => void _syncDiskPrefs(patch));

export const { setPerfTier } = bindPerfTierPrefSetters(
	uiPrefs,
	_persist,
	(p) => void _syncDiskPrefs(p)
);
const { setAppPosture: _setAppPostureRaw } = bindAppPosturePrefSetters(
	uiPrefs,
	_persist,
	(p) => void _syncDiskPrefs(p)
);
export function setAppPosture(next: AppPosturePref): void {
	const previous = uiPrefs.app_posture;
	_setAppPostureRaw(next);
	tryOfferGigHelperPromptOnPostureChange(previous, next, uiPrefs.gig_helper);
}
export const { setGigHelper } = bindGigHelperPrefSetters(
	uiPrefs,
	_persist,
	(p) => void _syncDiskPrefs(p)
);
/**
 * MODES-SAT5 (the maintainer, Sat 5 Dec 2026): the Prep | Gig toggle is gone; choosing a
 * mode sets its posture. Only choosing Gig offers the Gig helper.
 */
function _followModePosture(mode: AppModeId): void {
	const next = appModePosture(mode);
	if (uiPrefs.app_posture === next) return;
	if (mode === 'performance') setAppPosture(next);
	else _setAppPostureRaw(next);
}
export const { setAppMode } = bindAppModePrefSetters(
	uiPrefs,
	_persist,
	(p) => void _syncDiskPrefs(p),
	_followModePosture
);
/** "Show developer pages" - local-only, see dev-ui-prefs.ts. */
export const { setShowDevUi } = makeDevUiPrefSetters(uiPrefs, _persist);
/** Taste variant picks - local-only, see variant-prefs.ts. setVariant reassigns variants so each
 * instance gets a fresh object. */
export const { readVariant, setVariant } = makeVariantPrefAccessors(uiPrefs, _persist);
export { onVariantChange };
/** "Quantize on new decks" (SETSTUB-02) - see deck-default-prefs.ts. */
export const { setDeckDefaultQuantize, setDeckNeedleLock, setHotCueAutoLoad } = makeDeckDefaultPrefSetters(
	uiPrefs,
	_persist,
	(p) => void _syncDiskPrefs(p)
);
// Seed the deck store from the stored value without it importing this module.
announceDeckDefaults(uiPrefs);
// Issue #9771: the stored crossfader curve (bass_swap is not built and runs as magic).
setCrossfaderCurveLaw(uiPrefs.crossfade_curve === 'bass_swap' ? 'magic' : uiPrefs.crossfade_curve);
// Issue #9773: the stored channel fader curve.
setChannelFaderCurveLaw(uiPrefs.channel_fader_curve);
// DECKUX-10470: restore the per-deck beat jump size, then persist every change
// the `beat_jump_size` command makes, without the leaf module importing this one.
restoreBeatJumpSizes(uiPrefs.beat_jump_sizes);
onBeatJumpSizeChange(() => {
	uiPrefs.beat_jump_sizes = beatJumpSizesToPrefs();
	_persist();
	void _syncDiskPrefs({ beat_jump_sizes: { ...uiPrefs.beat_jump_sizes } });
});

export function setAutoSyncDestination(dest: AutoSyncDestination, next: boolean): void {
	uiPrefs.auto_sync[dest] = next;
	_persist();
	void _syncDiskPrefs({ auto_sync: { ...uiPrefs.auto_sync } });
}

export const { setLevelCalibrationCapture, setLevelCalibrationDisabled } =
	makeLevelCalibrationSetters(uiPrefs, _persist, (patch) => void _syncDiskPrefs(patch));

/** Verified disk writes (PR #4014): each commits only after its PUT lands and
 * rejects otherwise; see verified-pref-writes.ts. Loaded on first use, since
 * nothing at first paint writes (library bundle budget). */
type VerifiedWriters = ReturnType<typeof import('./verified-pref-writes').makeVerifiedPrefWriters>;
let _verifiedLoad: Promise<VerifiedWriters> | null = null;
function _verified(): Promise<VerifiedWriters> {
	_verifiedLoad ??= import('./verified-pref-writes').then((m) =>
		m.makeVerifiedPrefWriters({
			uiPrefs,
			persist: _persist,
			sync: _syncDiskPrefs,
			put: putDiskPrefsVerified,
			unsavedConfirm: _unsavedConfirm,
			libraryKeyFilterUnsaved: _libraryKeyFilterUnsaved,
			markLibraryKeyFilterSaved: (writeRev) => {
				if (_libraryKeyFilterUnsaved.rev === writeRev) _libraryKeyFilterUnsaved.rev = 0;
			}
		})
	);
	return _verifiedLoad;
}
/** Confirm keys disk has not acknowledged yet, by write revision; hydration keeps them. */
const _unsavedConfirm = new Map<string, number>();
let _confirmRev = 0;
const _libraryKeyFilterUnsaved = { rev: 0 };
let _libraryKeyFilterWriteRev = 0;
export const patchCompatibleFilter = (patch: Partial<CompatibleFilterPrefs>): Promise<void> =>
	_verified().then((v) => v.patchCompatibleFilter(patch));
/** LIBUX-10046: Related Tracks criteria, committed after the PUT lands. */
export const patchRelatedCriteria = (patch: Partial<RelatedCriteriaPrefs>): Promise<void> =>
	_verified().then((v) => v.patchRelatedCriteria(patch));
/** LIBUX-10046: Reset restores the #9753 defaults. */
export const resetRelatedCriteria = (): Promise<void> =>
	patchRelatedCriteria({ ...RELATED_CRITERIA_DEFAULTS });
/** LIBM-129 v1 placeholder: paths must already pass syntax + existence checks. */
export const setLibraryWatcherFolders = (paths: readonly string[]): Promise<void> =>
	_verified().then((v) => v.setLibraryWatcherFolders(paths));
/** Issue #7599: multi-select Camelot key wheel filter (local state updates immediately). */
export function setLibraryKeyFilter(keys: readonly string[]): Promise<void> {
	const next = canonicalizeLibraryKeyFilter(keys);
	uiPrefs.library_key_filter = next;
	_persist();
	const writeRev = ++_libraryKeyFilterWriteRev;
	_libraryKeyFilterUnsaved.rev = writeRev;
	return _verified()
		.then((v) => v.setLibraryKeyFilterDisk(writeRev))
		.catch((err: unknown) => {
			// A failed PUT is not "pending" forever: release it and re-read disk, so
			// the table shows what is really saved and later agent writes apply
			// (Codex P2, #7743). The caller still gets the error.
			if (_libraryKeyFilterUnsaved.rev === writeRev) {
				_libraryKeyFilterUnsaved.rev = 0;
				_libraryKeyFilterRereadDeferred = true;
			}
			throw err;
		})
		.finally(() => {
			// A re-read skipped while this write was in flight runs now that it settled.
			if (_libraryKeyFilterRereadDeferred && _libraryKeyFilterUnsaved.rev === 0) {
				_libraryKeyFilterRereadDeferred = false;
				rereadLibraryKeyFilter();
			}
		});
}
let _libraryKeyFilterRereadDeferred = false;
const _hydrateLibraryKeyFilterFromDisk = makeLibraryKeyFilterRehydrator({
	uiPrefs,
	persist: () => _persist(),
	isUnsaved: () => _libraryKeyFilterUnsaved.rev !== 0,
	writeRev: () => _libraryKeyFilterWriteRev,
	onDeferred: () => {
		_libraryKeyFilterRereadDeferred = true;
	}
});
/** The last failed disk re-read of the key filter, shown on the Key control. */
export const libraryKeyFilterSync = $state({ error: null as string | null });
/** Issue #7599: adopt a key filter written elsewhere (agent POST, another
 * window). A failure is kept visible on the Key control, never swallowed. */
let _libraryKeyFilterRereadGen = 0;
export function rereadLibraryKeyFilter(): void {
	// Only the latest re-read may set or clear the error, so an older one that
	// resolves late cannot hide a newer failure (Sol P1, #7743).
	const gen = ++_libraryKeyFilterRereadGen;
	_hydrateLibraryKeyFilterFromDisk().then(
		() => {
			if (gen === _libraryKeyFilterRereadGen) libraryKeyFilterSync.error = null;
		},
		(err: unknown) => {
			if (isPageGoingAway()) return;
			console.error('[library-key-filter] disk re-read failed', err);
			if (gen !== _libraryKeyFilterRereadGen) return;
			const detail = err instanceof Error ? err.message : String(err);
			libraryKeyFilterSync.error = `Key filter could not be re-read from disk: ${detail}`;
		}
	);
}

/** Reset a remembered confirm choice to "ask". Rejects (and keeps the
 * remembered choice) when the disk delete fails, so the caller can show it. */
export function clearConfirmPref(key: keyof RbUiPrefs['confirm']): Promise<void> {
	const rev = _unsavedConfirm.get(key);
	return _verified().then((v) => v.clearConfirmPref(key, rev));
}

/** Remember a confirm choice (resetting to "ask" is `clearConfirmPref`): live at
 * once, and unsaved until disk acknowledges it, so a failed PUT is resent by
 * the next confirm write and hydration cannot drop it. A failed save is shown
 * through the settings save-error sink (an error toast; Sol P1, PR #4014). */
export function setConfirmPref<K extends keyof RbUiPrefs['confirm']>(
	key: K,
	value: Exclude<RbUiPrefs['confirm'][K], undefined>
): void {
	uiPrefs.confirm[key] = value;
	_persist();
	_unsavedConfirm.set(key, ++_confirmRev);
	_verified()
		.then((v) => v.saveUnsavedConfirm())
		.catch((err: unknown) =>
			reportSettingSaveError(`Confirmation choice not saved to disk: ${err}`, err)
		);
}

/** Pull on-disk confirm + theme prefs once (daemon may have remembered choices). */
export const hydrateConfirmPrefsFromDisk = makePrefsHydrator({
	uiPrefs,
	persist: _persist,
	applyThemeDom: _applyThemeDom,
	storageKey: STORAGE_KEY,
	defaults: DEFAULTS,
	isConfirmUnsaved: (key) => _unsavedConfirm.has(key),
	isDiskValueSuperseded: (key) =>
		(key === 'jog_radial_waveform' && uiPrefs.radial_off_pending) ||
		(key === 'auto_play_enabled' && uiPrefs.auto_play_unsaved),
	// Only a boolean or absence is a real answer: anything else is a broken
	// daemon response, reported, and the migration keeps its claim (Sol P1, #6829).
	onSupersededDiskValue: (key, diskValue) => {
		if (key === 'auto_play_enabled') return; // the queued save carries the local value
		// The DJ picked while the GET was in flight: their value stands.
		if (_radialPicked) return;
		if (diskValue === true && uiPrefs.jog_radial_waveform === true) return;
		if (diskValue === true) _settleRadialOff();
		else if (diskValue === false || diskValue === undefined) _clearRadialOffPending();
		else
			reportSettingSaveError(
				`Disk returned a malformed radial waveform setting (${JSON.stringify(diskValue)}); keeping it off`,
				new TypeError(`jog_radial_waveform must be a boolean, got ${typeof diskValue}`)
			);
	},
	isLibraryKeyFilterUnsaved: () => _libraryKeyFilterUnsaved.rev !== 0,
	localWriteRev: (key) => (key === 'auto_play_enabled' ? _autoPlayRev : 0)
});

export function setUiSkin(next: UiSkin): void {
	if (parseUiSkin(next) === undefined) throw new Error('ui_skin must be set, got undefined');
	uiPrefs.ui_skin = next;
	applyUiSkinDom(next);
	// An 'auto' palette follows the skin, so the CSS-var painters repaint too.
	_applyWavePaletteDom(effectiveWavePalette(uiPrefs.wave_palette, next));
	_persist();
}

/** Issue #10199: one surface's preset; 'auto' follows the skin. Same write path as
 * Settings > Performance/Library layout and the set_layout_preset command. */
export function setLayoutOverride(surface: LayoutSurface, preset: unknown): void {
	const s = parseLayoutSurface(surface);
	const p = parseLayoutPreset(s, preset);
	uiPrefs.layout_override = { ...uiPrefs.layout_override, [s]: p };
	_persist();
}

/** SKINLAYOUT-10207: library-first look variant. */
export function setLibraryFirstVariant(next: unknown): void {
	uiPrefs.layout_variant_library_first = parseLibraryFirstVariant(next);
	_persist();
}

/** Top-bar skin button: advance to the next skin in UI_SKIN_CHOICES order and
 * wrap. Same write path as Settings > UI skin and the set_skin command. */
export function cycleUiSkin(): UiSkin {
	const next = nextUiSkin(uiPrefs.ui_skin);
	setUiSkin(next);
	return next;
}

export function setWaveSplitMaster(next: WaveSplitMaster): void {
	if (parseWaveSplitMaster(next) === undefined)
		throw new Error('wave_split_master must be set, got undefined');
	uiPrefs.wave_split_master = next;
	_persist();
}

/** WAVEZOOM-6802: the main waveform's zoom step. With no deck, or while the
 * zoom is linked, it sets the shared step; an unlinked deck keeps its own. */
export function setWaveZoom(next: WaveZoom, deck?: DeckId): void {
	if (parseWaveZoom(next) === undefined) throw new Error('wave_zoom must be set, got undefined');
	if (deck === undefined || uiPrefs.wave_zoom_linked) uiPrefs.wave_zoom = next;
	else uiPrefs.wave_zoom_decks = { ...uiPrefs.wave_zoom_decks, [`${deck}`]: next };
	_persist();
}

/** WAVEZOOM-6802b: one ladder step in or out, for every deck or (unlinked) one. */
export function stepWaveZoomPref(direction: 'in' | 'out', deck?: DeckId): void {
	const from = deck === undefined ? uiPrefs.wave_zoom : deckWaveZoom(uiPrefs, deck);
	setWaveZoom(stepWaveZoom(from, direction === 'in' ? 1 : -1), deck);
}

/** WAVEZOOM-6802c: where the playhead sits once zoomed far out. */
export function setWaveZoomPlayhead(next: WavePlayheadMode): void {
	if (parseWavePlayheadMode(next) === undefined)
		throw new Error('wave_zoom_playhead must be set, got undefined');
	uiPrefs.wave_zoom_playhead = next;
	_persist();
}

/** WAVEZOOM-6802d: one zoom for every deck (true) or one per deck (false).
 * Unlinking starts every deck at the shared step. */
export function setWaveZoomLinked(next: boolean): void {
	if (typeof next !== 'boolean')
		throw new Error(`wave_zoom_linked must be a boolean, got ${String(next)}`);
	if (!next && uiPrefs.wave_zoom_linked) uiPrefs.wave_zoom_decks = {};
	uiPrefs.wave_zoom_linked = next;
	_persist();
}

// ------------------------------------------------- ?skin= URL override

/** Shareable skin link: `?skin=mono-dev` applies and persists the skin and
 * sets both waveform prefs to 'auto', so the link shows the skin's declared
 * waveform look (SKIN_WAVE_LOOK) in any browser. An
 * unknown value throws via parseUiSkin rather than silently ignoring it. */
function _applySkinFromUrl(): void {
	// SSR has no window; unit-test window stubs have no location. Neither has a URL to read.
	if (typeof window === 'undefined' || window.location === undefined) return;
	const raw = new URLSearchParams(window.location.search).get('skin');
	if (raw === null) return;
	const skin = parseUiSkin(raw) as UiSkin;
	setUiSkin(skin);
	setWavePalette('auto');
	setWaveformDesign('auto');
}

_applySkinFromUrl();

/** ARTNUM-9649: the deck number drawn over each deck's artwork (default off). */
export function setDeckNumberArt(next: DeckNumberArt): void {
	if (parseDeckNumberArt(next) === undefined)
		throw new Error(`deck_number_art must be ${DECK_NUMBER_ART_VALUES.join('|')}, got ${String(next)}`);
	uiPrefs.deck_number_art = next;
	_persist();
}
