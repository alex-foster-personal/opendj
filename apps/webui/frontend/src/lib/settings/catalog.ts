/**
 * Warp-style settings catalog: working prefs only (SETSTUB-01).
 * Search filters this list in-place (results ARE the settings).
 *
 * Lazy /admin and /settings routes must dynamic-import this module on mount
 * or first overlay open, not static-import it from their route entries
 * (issue #11467); the overlay chunk already loads it behind import().
 */
import { APP_POSTURE_SETTING } from './app-posture-setting';
import { GIG_HELPER_SETTING } from './gig-helper-setting';
import { USB_AUTO_OPEN_PANEL_SETTING, USB_TOAST_ENABLED_SETTING } from './usb-detect-setting';
import { AUDIO_ENGINE_SETTING } from './audio-engine-setting';
import { PREVIEW_BEAT_SYNC_SETTING } from './preview-beat-sync-setting';
import {
	DRAG_BASE_MAX,
	DRAG_BASE_MIN,
	DRAG_BASE_STEP,
	DRAG_DEFAULTS,
	DRAG_FALLOFF_MAX_PX,
	DRAG_FALLOFF_MIN_PX,
	DRAG_FALLOFF_STEP_PX
} from '$lib/rb/drag-sensitivity.svelte';
import { AUTO_GAIN_ENABLED_SETTING, AUTO_GAIN_TARGET_SETTING } from './auto-gain-setting';
import { FX_TAIL_DUCK_SETTING } from './fx-tail-duck-setting';
import { MIDI_ENABLED_SETTING } from './midi-enabled-setting';
import { CONFIRMATION_SETTINGS } from './confirmation-settings';
import {
	LIBRARY_LAYOUT_SETTING,
	PERFORMANCE_LAYOUT_SETTING,
	LIBRARY_FIRST_VARIANT_SETTING,
	UI_SKIN_SETTING,
	WAVE_PALETTE_SETTING,
	WAVE_SPLIT_MASTER_SETTING
} from './wave-palette-setting';
import { WAVE_EQ_REFLECT_SETTING } from './wave-eq-reflect-setting';
import { WAVE_HEIGHT_SETTING } from './wave-height-setting';
import { WAVE_GRID_LINES_SETTING } from './wave-grid-lines-setting';
import { WAVE_ZOOM_SETTINGS } from './wave-zoom-setting';
import { DEV_UI_SETTING, HIDE_TODO_SETTING } from './dev-ui-setting';
import { VARIANT_REGISTRY } from './variant-setting';
import './variant-families';
import { ANALYSIS_SETTINGS } from './analysis-settings';
import { SHOW_SECTIONS_SETTING } from './show-sections-setting';
import { SEGMENT_DISPLAY_SETTINGS } from './segment-display-settings';
import { COMPACT_DECKS_SETTING } from './compact-decks-setting';
import { STREAMING_SETTING } from './streaming-setting';
import { START_MENU_SKIP_SETTING } from './start-menu-skip-setting';
import { FADER_START_SETTING } from './fader-start-setting';
import { DECK_NUMBER_ART_SETTING } from './deck-number-art-setting';
import { SPEAKER_AUTO_RECOVER_SETTING } from './speaker-link-setting';
import { TEMPO_LANE_SETTINGS } from './tempo-lane-setting';
import { CUE_MARKER_SETTINGS } from './cue-marker-settings';
import { VOCAL_LANE_SETTING } from './vocal-lane-setting';
import { CLICK_TRACK_BEATS_SETTING, CLICK_TRACK_PHRASES_SETTING } from './click-track-settings';
import {
	PIN_VISIBLE_DAYS_DEFAULT,
	PIN_VISIBLE_DAYS_MAX,
	PIN_VISIBLE_DAYS_MIN
} from '$lib/rb/feedback-pin-age';
import {
	WHEEL_SENSITIVITY,
	WHEEL_SENSITIVITY_MAX,
	WHEEL_SENSITIVITY_MIN,
	WHEEL_SENSITIVITY_STEP
} from '$lib/rb/wheel-adjust';
import {
	LIBRARY_LIST_WHEEL_DEFAULTS,
	LIBRARY_LIST_WHEEL_MAX,
	LIBRARY_LIST_WHEEL_MIN,
	LIBRARY_LIST_WHEEL_STEP
} from '$lib/rb/library-wheel-scroll';

export type { LinkSettingDef, SettingDef, SettingGroupId } from './catalog-types';
import type {
	LinkSettingDef,
	SettingControl,
	SettingDef,
	SettingGroup,
	SettingGroupId
} from './catalog-types';

export const SETTING_GROUPS: readonly SettingGroup[] = [
	{ id: 'appearance', label: 'Appearance' },
	{ id: 'library', label: 'Library' },
	{ id: 'performance', label: 'Performance' },
	{ id: 'mixer', label: 'Mixer' },
	{ id: 'analysis', label: 'Analysis' },
	{ id: 'confirmations', label: 'Confirmations' },
	{ id: 'sync', label: 'Sync' },
	{ id: 'cloudsync', label: 'CloudSync' },
	{ id: 'keyboard', label: 'Keyboard' },
	{ id: 'advanced', label: 'Advanced' }
];

/** Every row is a working setting (SETSTUB-01: the catalog ships no
 * implemented:false placeholder rows). */
export const SETTINGS_CATALOG: readonly SettingDef[] = [
	// ----- working --------------------------------------------------------
	{
		id: 'theme',
		label: 'Theme',
		group: 'appearance',
		keywords: ['dark', 'light', 'chrome', 'appearance', 'mode'],
		title: 'App chrome theme (dark or light)',
		detail: 'Applies to the shell and /performance. Instant; persisted locally and to ui-prefs.',
		implemented: true,
		control: {
			kind: 'enum',
			options: [
				{ value: 'dark', label: 'Dark' },
				{ value: 'light', label: 'Light' }
			]
		}
	},
	{
		id: 'reduce_motion',
		label: 'Reduce motion',
		group: 'appearance',
		keywords: [
			'motion',
			'animation',
			'animations',
			'reduce',
			'reduced',
			'transition',
			'accessibility',
			'a11y',
			'vestibular'
		],
		title: 'Make transitions and animations instant',
		detail:
			'On: fades, slides and pulses become instant everywhere; progress bars and meters still move. Also on whenever your OS asks for reduced motion. Saved to ui-prefs. Default off.',
		implemented: true,
		control: { kind: 'boolean' }
	},
	{
		id: 'pin_visible_days',
		label: 'How many days should pins be visible?',
		group: 'appearance',
		keywords: ['pin', 'pins', 'comment', 'comments', 'feedback', 'days', 'visible', 'hide', 'age'],
		title: 'Hide comment pins older than this many days',
		detail:
			'0 shows every pin. Any other number hides comment pins older than that many days. The same number is on the comment-pin hover. Saved in this browser only.',
		implemented: true,
		control: {
			kind: 'number',
			min: PIN_VISIBLE_DAYS_MIN,
			max: PIN_VISIBLE_DAYS_MAX,
			step: 1,
			defaultValue: PIN_VISIBLE_DAYS_DEFAULT,
			unit: ' days'
		}
	},
	{
		id: 'library_sidebar_art',
		label: 'Playlist art in the sidebar',
		group: 'library',
		keywords: ['thumbnail', 'cover', 'artwork', 'mosaic', 'spotify', 'tiles', 'grid', 'image', 'compact', 'cosy', 'density'],
		title: 'Show a cover tile beside each playlist in the sidebar',
		detail:
			'Cosy: each playlist row shows a 48 px tile (a 2x2 mosaic of its first four different covers, its one cover, or a note when it has no art). Off is the compact list of text rows. The icon at the top of the playlist pane flips the same setting. Works in every skin. Default on.',
		implemented: true,
		control: { kind: 'boolean' }
	},
	{
		id: 'hide_broken_links',
		label: 'Hide broken links',
		group: 'library',
		keywords: ['missing', 'file', 'gray', 'unavailable', 'broken'],
		title: 'Hide tracks whose audio file is missing',
		detail:
			'When on, missing-file rows and empty playlists leave the browser lists. Default off (grayed but visible).',
		implemented: true,
		control: { kind: 'boolean' }
	},
	{
		id: 'library_watcher_folders',
		label: 'Watched folders',
		group: 'library',
		keywords: ['watcher', 'watch', 'folder', 'import', 'auto', 'monitor', 'ingest'],
		title: 'Folders Open DJ checks for new audio while it runs',
		detail: 'One absolute path per line, checked to exist on save. Rescanned about once a minute.',
		implemented: true,
		control: {
			kind: 'path_lines',
			notice:
				'Checked about every 60 s while Open DJ runs. New audio files join the library; a file that disappears is marked missing and comes back on its own. Open DJ only reads these folders and never changes your files.'
		}
	},
	{
		id: 'recording_quality',
		label: 'Recording quality',
		group: 'performance',
		keywords: ['record', 'recording', 'rec', 'set', 'quality', 'flac', 'wav', 'size', 'format'],
		title: 'The format a set recording is written in',
		detail:
			'Each choice shows its predicted size per hour. Applies to the next recording; recordings already on disk are never changed.',
		implemented: true,
		control: { kind: 'recording_quality' }
	},
	STREAMING_SETTING,
	{
		id: 'library_density',
		label: 'Library density',
		group: 'library',
		keywords: ['compact', 'cosy', 'cozy', 'row', 'height', 'table'],
		title: 'Track table row height',
		detail: 'Compact keeps tight rows; Cosy adds vertical padding in the browser track list only.',
		implemented: true,
		control: {
			kind: 'enum',
			options: [
				{ value: 'compact', label: 'Compact' },
				{ value: 'cosy', label: 'Cosy' }
			]
		}
	},
	{
		id: 'key_notation',
		label: 'Key notation',
		group: 'library',
		keywords: ['key', 'camelot', 'open key', 'musical', 'notation', 'traktor', 'mik'],
		title: 'How every key is written',
		detail:
			'One notation for every key: Camelot and musical together (8A \u2022 Am, the default), Camelot (8A), Open Key (1m) or musical (Am). Applies to the library table, deck headers and the inspector. Keys stored in any notation are converted, so nothing mixes them.',
		implemented: true,
		control: {
			kind: 'enum',
			options: [
				{ value: 'camelot_musical', label: 'Camelot + musical (8A \u2022 Am)' },
				{ value: 'camelot', label: 'Camelot (8A)' },
				{ value: 'open_key', label: 'Open Key (1m)' },
				{ value: 'musical', label: 'Musical (Am)' }
			]
		}
	},
	{
		id: 'next_only_filter',
		label: 'Compatible-only library filter',
		group: 'library',
		keywords: ['next', 'camelot', 'bpm', 'tab', 'suggest', 'compatible'],
		title:
			'Show only tracks compatible with the reference deck (master, else playing, else any loaded with key and BPM)',
		detail:
			"Shown as the 'compatible' checkbox in the library header. Filters the library list vs the master, else playing, else any loaded with key and BPM (the mode's key rule with any allowed key shift, the BPM window, half/double folds). Also toggled with Tab on /performance.",
		implemented: true,
		control: { kind: 'boolean' }
	},
	{
		id: 'compatible_filter.mode',
		label: 'Compatible filter mode',
		group: 'library',
		keywords: ['compatible', 'mashup', 'transition', 'key', 'camelot', 'acapella', 'harmonic'],
		title: 'Which key rule the compatible filter uses: Transition or Mashup',
		detail:
			'Transition: the Camelot rules ticked in the compatible dropdown (by default the same key, ±1 on the same letter and the relative major/minor), good for a 16 to 32 bar blend. Mashup: the exact same key, for an acapella or a lead layered over a whole track, where small clashes add up. Both allow the key shift set below. Also switched from the compatible dropdown in the library header.',
		implemented: true,
		control: {
			kind: 'enum',
			options: [
				{ value: 'transition', label: 'Transition' },
				{ value: 'mashup', label: 'Mashup' }
			]
		}
	},
	{
		id: 'compatible_filter.mashup_relative',
		label: 'Mashup: also allow relative major/minor',
		group: 'library',
		keywords: ['compatible', 'mashup', 'relative', 'major', 'minor', 'key', 'acapella'],
		title: 'Mashup mode also matches the relative major/minor (8A with 8B)',
		detail:
			'Off (default): Mashup needs the exact same key, because a mashup layers two parts for minutes rather than bars. On: the relative major/minor counts too.',
		implemented: true,
		control: { kind: 'boolean' }
	},
	{
		id: 'compatible_filter.key_shift_max',
		label: 'Allowed key shift',
		group: 'library',
		keywords: [
			'compatible',
			'key',
			'shift',
			'semitone',
			'pitch',
			'transpose',
			'mashup',
			'master tempo',
			'key lock'
		],
		title: 'How many semitones a track may be shifted to count as compatible',
		detail:
			'A track that matches only after a shift shows the shift as a superscript on its key (8A⁻¹) and loads shifted by it. 1 semitone is about a 6% stretch and sounds clean with key lock (Mashup: 3 of 24 keys match, Transition with the default rules: 11 of 24). 2 is about 12%: vocals start to color (Mashup: 5 of 24, Transition with the default rules: 17 of 24). 3 is about 19%: vocals sound chipmunky or muddy and transients smear (Mashup: 7 of 24). Why a semitone: private-path-redacted.',
		implemented: true,
		control: {
			kind: 'enum',
			options: [
				{ value: '0', label: 'Off' },
				{ value: '1', label: '1 semitone' },
				{ value: '2', label: '2 semitones' },
				{ value: '3', label: '3 semitones' }
			]
		}
	},
	{
		id: 'compatible_filter.energy_mode',
		label: 'Compatible filter energy',
		group: 'library',
		keywords: ['compatible', 'energy', 'boost', 'drop', 'mik', 'mixed in key'],
		title: 'Keep tracks by energy against the reference track',
		detail:
			"Off checks no energy. Within 1 keeps tracks one Mixed In Key energy level either side of the reference track; Boost keeps one or two levels above it (Mixed In Key's Energy Boost); Drop keeps one or two levels below it. A track with no energy is left out while the rule is on, and the rule is skipped when the reference track has no energy.",
		implemented: true,
		control: {
			kind: 'enum',
			options: [
				{ value: 'off', label: 'Off' },
				{ value: 'within_1', label: 'Within 1' },
				{ value: 'boost', label: 'Boost +1 to +2' },
				{ value: 'drop', label: 'Drop -1 to -2' }
			]
		}
	},
	{
		id: 'remixes_filter',
		label: 'Remixes library filter',
		group: 'library',
		keywords: ['remix', 'bootleg', 'rework', 'vip', 'edit', 'version', 'filter'],
		title: 'Keep only remixes (title version markers)',
		detail:
			'Title-marker heuristic (remix/bootleg/rework/VIP/non-radio edit); the lyric repair signal joins it after the full-library alignment run. Checkbox in the library toolbar.',
		implemented: true,
		control: { kind: 'boolean' }
	},
	{
		id: 'vocals_filter',
		label: 'Vocals library filter',
		group: 'library',
		keywords: ['vocals', 'lyrics', 'lines', 'singing', 'filter', 'acapella'],
		title: 'Keep only tracks with >5 lines of lyrics',
		detail:
			'Requires real word-level lyrics from the pipeline; unprocessed tracks are excluded. Checkbox in the library toolbar.',
		implemented: true,
		control: { kind: 'boolean' }
	},
	{
		id: 'available_offline_filter',
		label: 'Available offline library filter',
		group: 'library',
		keywords: ['offline', 'local', 'cloud', 'streaming', 'download', 'filter'],
		title: 'Keep only tracks with local audio present',
		detail:
			'Excludes cloud-only and streaming-only rows. Checkbox in the library header; distinct from the CAT-07 download action.',
		implemented: true,
		control: { kind: 'boolean' }
	},
	{
		id: 'beat_sync_max',
		label: 'Beat Sync Max',
		group: 'performance',
		keywords: ['beatsync', 'bar', 'phase', 'seek', 'sync', 'master'],
		title: 'Turn Beat Sync on for every loaded deck, BAR downbeat lock held',
		detail:
			'Turning it on turns Beat Sync on for every deck with a track loaded in an open performance view (otherwise each deck syncs on its next load), and for each deck as a track loads; synced playing decks then keep PQTZ n=1 aligned on every relocate and over playback. A deck SYNC press still turns that deck off until its next load. Turning it off changes no deck; followers then sync on seek using their own BEAT/BAR mode and the master free-seeks.',
		implemented: true,
		control: { kind: 'boolean' }
	},
	{
		id: 'deck_default_quantize',
		label: 'Quantize on new decks',
		group: 'performance',
		keywords: ['quantize', 'grid', 'snap', 'default', 'deck', 'q'],
		title: 'Quantize state each deck starts with',
		detail:
			'The Q button state a deck starts with when the page opens or the deck is ejected; changing it updates every deck with no track loaded. A loaded deck keeps its own Q. Default on.',
		implemented: true,
		control: { kind: 'boolean' }
	},
	{
		id: 'deck_needle_lock',
		label: 'Needle Lock',
		group: 'performance',
		keywords: ['needle', 'lock', 'overview', 'strip', 'seek', 'search', 'touch'],
		title: 'A playing deck ignores clicks on its overview strip',
		detail:
			"On: a click on a playing deck's overview strip does not seek, and a short hint says why; a paused deck still seeks. The main scrolling waveform and keyboard jumps are not affected. Default off.",
		implemented: true,
		control: { kind: 'boolean' }
	},
	{
		id: 'deck_autocue_level',
		label: 'Auto Cue level',
		group: 'performance',
		keywords: ['auto cue', 'autocue', 'au', 'cue', 'silence', 'level', 'db', 'memory', 'load'],
		title: 'Where a loaded track parks while AU is on',
		detail:
			'MEMORY (default): the first memory cue, else the first beat. A dB level: the first point where the track reaches that level, -36 dB (loudest) to -78 dB (quietest).',
		implemented: true,
		control: {
			kind: 'enum',
			options: [
				{ value: 'memory', label: 'MEMORY' },
				{ value: '-36', label: '-36 dB' },
				{ value: '-42', label: '-42 dB' },
				{ value: '-48', label: '-48 dB' },
				{ value: '-54', label: '-54 dB' },
				{ value: '-60', label: '-60 dB' },
				{ value: '-66', label: '-66 dB' },
				{ value: '-72', label: '-72 dB' },
				{ value: '-78', label: '-78 dB' }
			]
		}
	},
	{
		id: 'hot_cue_auto_load',
		label: 'Hot Cue Auto Load',
		group: 'performance',
		keywords: ['hot cue', 'hotcue', 'pads', 'auto load', 'load', 'stored', 'rekordbox'],
		title: "A loaded track's stored hot cues fill its pads",
		detail:
			'On (default): loading a track puts its stored hot cues on the pads. Off: the pads start empty and the stored cues stay saved; a pad you save then works as normal. A change applies from the next load.',
		implemented: true,
		control: { kind: 'boolean' }
	},
	PREVIEW_BEAT_SYNC_SETTING,
	AUDIO_ENGINE_SETTING,
	{
		id: 'perf_tier',
		label: 'Performance tier',
		group: 'performance',
		keywords: ['tier', 'performance', 'machine', 'ram', 'cpu', 'cache', 'scalability'],
		title: 'Machine performance tier (Auto, or an explicit Low/Standard/High)',
		detail:
			'Latency budgets never relax on weak machines; features scale instead. Auto uses the engine psutil host read (never the webview). Low shrinks prefetch and ANLZ caches; High allows more.',
		implemented: true,
		control: {
			kind: 'enum',
			options: [
				{ value: 'auto', label: 'Auto' },
				{ value: 'low', label: 'Low' },
				{ value: 'standard', label: 'Standard' },
				{ value: 'high', label: 'High' }
			]
		}
	},
	APP_POSTURE_SETTING,
	GIG_HELPER_SETTING,
	USB_TOAST_ENABLED_SETTING,
	USB_AUTO_OPEN_PANEL_SETTING,
	{
		id: 'auto_play_enabled',
		label: 'AutoPlay',
		group: 'performance',
		keywords: ['autoplay', 'auto', 'next', 'handoff', 'suggest', 'follower'],
		title: 'Auto-load next track onto a free deck near end',
		detail:
			'When on, in the last ~16s of the playing source deck, load the next playlist track onto a free/stopped follower and play (hard-cut). Default pick: earliest unplayed key+-1 within Beat Sync BPM range. Hover AutoPlay for enforce-order.',
		implemented: true,
		control: { kind: 'boolean' }
	},
	{
		id: 'auto_play_enforce_order',
		label: 'AutoPlay enforce play order',
		group: 'performance',
		keywords: ['autoplay', 'order', 'playlist', 'sequential'],
		title: 'AutoPlay walks strict playlist order',
		detail:
			'When on, AutoPlay takes the next membership row after the current track. When off (default), picks the earliest unplayed playlist track with Camelot key +-1 and BPM inside Beat Sync pitch bounds.',
		implemented: true,
		control: { kind: 'boolean' }
	},
	{
		id: 'auto_play_maximize_reach',
		label: 'AutoPlay maximize reach',
		group: 'performance',
		keywords: ['autoplay', 'reach', 'slack', 'path', 'strand'],
		title: 'AutoPlay prefers fewer-outward candidates to avoid stranding',
		detail:
			'Smart mode only (ignored when enforce play order is on). When on (default), among key+-1 / BPM-compatible next tracks, pick the one with the fewest onward options so later tracks stay reachable. Cap ~50k compatibility checks per pick; over budget falls back to earliest.',
		implemented: true,
		control: { kind: 'boolean' }
	},
	{
		id: 'technically_working_animate',
		label: 'Technically-working mode animation',
		group: 'performance',
		keywords: ['technically', 'working', 'overlay', 'animate', 'fade', 'edge', 'reveal'],
		title: 'Fade regions in/out on edge-reveal (Ctrl+R overlay mode)',
		detail:
			'When on (default), revealing/hiding a region in overlay mode cross-fades. Off swaps instantly, no transition.',
		implemented: true,
		control: { kind: 'boolean' }
	},
	{
		id: 'jog_radial_waveform',
		label: 'Jog dial radial waveform',
		group: 'performance',
		keywords: ['radial', 'jog', 'waveform', 'wheel', 'polar', 'dial', 'preview'],
		title: 'Show preview waveform as a polar plot on jog dials',
		detail:
			'When on, each loaded deck paints its 400-point preview waveform radially on the jog wheel face and hides the red position tick. The white progress trail still shows playback position. Default off.',
		implemented: true,
		control: { kind: 'boolean' }
	},
	MIDI_ENABLED_SETTING,
	AUTO_GAIN_ENABLED_SETTING,
	AUTO_GAIN_TARGET_SETTING,
	FX_TAIL_DUCK_SETTING,
	...ANALYSIS_SETTINGS,
	SHOW_SECTIONS_SETTING,
	...SEGMENT_DISPLAY_SETTINGS,
	DECK_NUMBER_ART_SETTING,
	COMPACT_DECKS_SETTING,
	START_MENU_SKIP_SETTING,
	FADER_START_SETTING,
	SPEAKER_AUTO_RECOVER_SETTING,
	{
		id: 'keyboard_preset',
		label: 'Keyboard layout',
		group: 'keyboard',
		keywords: [
			'keyboard',
			'shortcut',
			'shortcuts',
			'hotkey',
			'hotkeys',
			'keymap',
			'layout',
			'preset',
			'rekordbox',
			'serato'
		],
		title: 'Performance keyboard layout preset',
		detail:
			'rekordbox and Serato presets bind deck 1 and deck 2 only; the library selector stays on the arrow keys. Overrides are kept when you switch. Also settable with PUT /api/v1/ui-prefs (keyboard.preset).',
		implemented: true,
		control: {
			kind: 'enum',
			options: [
				{ value: 'opendj', label: 'Open DJ' },
				{ value: 'rekordbox', label: 'rekordbox' },
				{ value: 'serato', label: 'Serato DJ Pro' }
			]
		}
	},
	...TEMPO_LANE_SETTINGS,
	...CUE_MARKER_SETTINGS,
	VOCAL_LANE_SETTING,
	CLICK_TRACK_BEATS_SETTING,
	CLICK_TRACK_PHRASES_SETTING,
	{
		id: 'show_stems',
		label: 'Stem mini-waveforms',
		group: 'performance',
		keywords: ['stem', 'stems', 'mini', 'waveform', 'wavestack', 'demucs', 'vocals'],
		title: 'Show per-stem mini-waveforms under deck waveforms',
		detail:
			'When on, each loaded deck paints one mini-waveform row per stem control (VOCAL, INST, DRUMS) using server peak envelopes. Default off. Same path as the show_stems performance command.',
		implemented: true,
		control: { kind: 'boolean' }
	},
	{
		id: 'stem_row_mode',
		label: 'Stem button mode',
		group: 'performance',
		keywords: ['stem', 'stems', 'mute', 'solo', 'active stem', 'vocal', 'acapella'],
		title: 'What a plain click on a deck stem button does: mute it, or solo it',
		detail:
			'Mute (default): a click mutes or unmutes that stem, Shift+click solos it. Solo: a click plays only that stem, a second click on it goes back to all stems, Shift+click mutes. The MUTE / SOLO button at the start of each deck stem row switches it too. Also settable with PUT /api/v1/ui-prefs (stem_row_mode).',
		implemented: true,
		control: {
			kind: 'enum',
			options: [
				{ value: 'mute', label: 'Mute' },
				{ value: 'solo', label: 'Solo' }
			]
		}
	},
	{
		id: 'wave_stem_follow',
		label: 'Main waveform follows soloed stem',
		group: 'performance',
		keywords: ['stem', 'stems', 'solo', 'active stem', 'waveform', 'follow'],
		title: 'Paint the soloed stem on the main waveform',
		detail:
			'When on and exactly one stem is audible on a deck, the main waveform paints that stem envelope in its colour (rekordbox ACTIVE STEM waveform, mimicked). Default off.',
		implemented: true,
		control: { kind: 'boolean' }
	},
	{
		id: 'deck_hover_link',
		label: 'Deck hover link highlight',
		group: 'performance',
		keywords: ['hover', 'mixer', 'tick'],
		title: 'Hovering a deck marks its waveform, mixer and library rows',
		detail: "Off hides the accent tick on the hovered deck's panels.",
		implemented: true,
		control: { kind: 'boolean' }
	},
	{
		id: 'waveform_design',
		label: 'Waveform design',
		group: 'performance',
		keywords: [
			'waveform',
			'design',
			'auto',
			'skin',
			'tri-band',
			'mono',
			'line',
			'blocks',
			'rgb',
			'wavestack',
			'strip'
		],
		title: 'Deck and library waveform paint style',
		detail:
			'Auto (default) follows the skin: Gothic paints blocks, Default and Light paint tri-band. Tri-band matches rekordbox-style stacked frequency bands. Mono draws a single envelope. Line draws a stroke outline. Blocks draws bars stacked in the band colors (shades of gray in the Mono palette). RGB draws one envelope colored by frequency balance: red lows, green mids, blue highs, as rekordbox RGB does. The preview shows the effective design for the current skin, painted by the deck renderer itself on a real 12 s track sample.',
		implemented: true,
		preview: 'waveform',
		control: {
			kind: 'enum',
			options: [
				{ value: 'auto', label: 'Auto (follows skin)' },
				{ value: 'tri-band', label: 'Tri-band bars' },
				{ value: 'mono', label: 'Mono envelope' },
				{ value: 'line', label: 'Line outline' },
				{ value: 'blocks', label: 'Blocks (mono bars)' },
				{ value: 'rgb', label: 'RGB (frequency color)' }
			]
		}
	},
	WAVE_PALETTE_SETTING,
	WAVE_HEIGHT_SETTING,
	WAVE_EQ_REFLECT_SETTING,
	WAVE_GRID_LINES_SETTING,
	UI_SKIN_SETTING,
	PERFORMANCE_LAYOUT_SETTING,
	LIBRARY_FIRST_VARIANT_SETTING,
	LIBRARY_LAYOUT_SETTING,
	WAVE_SPLIT_MASTER_SETTING,
	...WAVE_ZOOM_SETTINGS,
	{
		id: 'deck_layout',
		label: 'Deck layout (MORE/LESS)',
		group: 'performance',
		keywords: ['deck', 'layout', 'more', 'less', '2 deck', '4 deck', 'library', 'space', 'toggle'],
		title: 'Two vs four deck performance view',
		detail:
			'LESS collapses deck 3/4 chrome (mixer strips + waveform rows) and gives the library more room. Decks 3/4 keep playing and stay controllable over IPC - chrome only. Cmd/Ctrl+2 = less, Cmd/Ctrl+4 = more.',
		implemented: true,
		control: {
			kind: 'enum',
			options: [
				{ value: 'more', label: 'More (4 deck)' },
				{ value: 'less', label: 'Less (2 deck)' }
			]
		}
	},
	{
		id: 'master_mono',
		label: 'Master output mono',
		group: 'mixer',
		keywords: ['mono', 'stereo', 'master', 'output', 'pa', 'sum', 'speaker'],
		title: 'Sum the master output to mono for a mono PA or a single speaker',
		detail:
			'On, both master output channels carry half the left plus half the right (club mixer MONO). The headphones and cue stay stereo. Default off (stereo).',
		implemented: true,
		control: { kind: 'boolean' }
	},
	{
		id: 'bass_clash_auto_duck',
		label: 'Bass clash auto-duck (LD)',
		group: 'mixer',
		keywords: ['bass', 'clash', 'low', 'duck', 'eq', 'bassline', 'overlap', 'mud', 'auto'],
		title: 'Turn the non-master deck\'s LOW down while two basslines clash',
		detail:
			'The mixer always shows BASS CLASH when two audible decks both carry a strong bassline for 4 beats. On, the non-master deck\'s LOW is also ramped down while the clash lasts and restored when it clears; the master deck is never touched, and moving that LOW knob hands it back to you. Default off, every launch. Same as the LD button and ui-pref bass_clash_auto_duck.',
		implemented: true,
		control: { kind: 'boolean' }
	},
	{
		id: 'eq_voicing',
		label: 'EQ voicing',
		group: 'mixer',
		keywords: ['eq', 'voicing', 'corner', 'frequency', 'djm', 'hi', 'mid', 'low', 'isolator'],
		title: 'Which corner frequencies the channel HI / MID / LOW dials work at',
		detail:
			'Current keeps 250 Hz / 1.2 kHz / 5 kHz (the default). DJM uses reference corners of 70 Hz / 1 kHz / 13 kHz. Both cut to -26 dB and boost to +6 dB; changing the set never moves a dial. Same as the eq_voicing performance command.',
		implemented: true,
		control: {
			kind: 'enum',
			options: [
				{ value: 'current', label: 'Current (250 Hz / 1.2 kHz / 5 kHz)' },
				{ value: 'djm', label: 'DJM (70 Hz / 1 kHz / 13 kHz)' }
			]
		}
	},
	{
		id: 'mic_talkover_mode',
		label: 'MIC talk over mode',
		group: 'mixer',
		keywords: ['mic', 'microphone', 'talk over', 'talkover', 'duck', 'ducking', 'mode'],
		title: 'How TALK OVER ducks the music while the mic is heard',
		detail:
			'Normal turns every channel other than the mic down by the talk over level while the mic carries signal; advanced turns down only their mid range (around 1 kHz). Default normal.',
		implemented: true,
		control: {
			kind: 'enum',
			options: [
				{ value: 'normal', label: 'Normal' },
				{ value: 'advanced', label: 'Advanced (mid range)' }
			]
		}
	},
	{
		id: 'mic_talkover_level_db',
		label: 'MIC talk over level',
		group: 'mixer',
		keywords: ['mic', 'microphone', 'talk over', 'talkover', 'duck', 'level', 'db'],
		title: 'How far TALK OVER turns the music down',
		detail: '-6, -12, -18 (default) or -24 dB while the mic carries signal; it engages in 10 ms, holds 300 ms and releases over 500 ms.',
		implemented: true,
		control: {
			kind: 'enum',
			options: [
				{ value: '-6', label: '-6 dB' },
				{ value: '-12', label: '-12 dB' },
				{ value: '-18', label: '-18 dB' },
				{ value: '-24', label: '-24 dB' }
			]
		}
	},
	{
		id: 'master_attenuator_db',
		label: 'Master attenuator',
		group: 'mixer',
		keywords: ['attenuator', 'master', 'output', 'level', 'gain', 'db', 'amp', 'hot'],
		title: 'A fixed cut under the master volume for a hot amplifier',
		detail:
			'0 dB (default), -6 dB or -12 dB applied after the master volume and the calibrated ceiling, so the master slider keeps its resolution. The master meter reads after it.',
		implemented: true,
		control: {
			kind: 'enum',
			options: [
				{ value: '0', label: '0 dB' },
				{ value: '-6', label: '-6 dB' },
				{ value: '-12', label: '-12 dB' }
			]
		}
	},
	{
		id: 'trim_range_db',
		label: 'TRIM range',
		group: 'mixer',
		keywords: ['trim', 'gain', 'range', 'headroom', 'db', 'rekordbox', 'djm'],
		title: 'How far the channel TRIM knob boosts above its centre',
		detail:
			'+6 dB (default) keeps the TRIM linear in gain, silence to +6 dB. +9 dB matches rekordbox and the DJM mixers: silence to unity at the centre, then linear in dB to +9 dB. Both engines apply the same law; the knob hover reads the trim in dB.',
		implemented: true,
		control: {
			kind: 'enum',
			options: [
				{ value: '6', label: '+6 dB' },
				{ value: '9', label: '+9 dB (rekordbox, DJM)' }
			]
		}
	},
	{
		id: 'mixer_stems',
		label: 'Mixer stem dials (S)',
		group: 'mixer',
		keywords: [
			'stem',
			'stems',
			'mixer',
			'vocal',
			'inst',
			'bass',
			'drums',
			'dial',
			'knob',
			's button'
		],
		title: 'Stem level dials beside the EQ on every channel with stems',
		detail:
			'The S button left of MORE/LESS. On: each channel whose track has stems shows VOCAL, INST and BASS dials beside HI, MID and LOW, and DRUMS beside FILTER, and the mixer widens 20%. Channels without stems are unchanged. Same as the mixer_stems performance command.',
		implemented: true,
		control: { kind: 'boolean' }
	},
	{
		id: 'mixer_placement',
		label: 'Mixer placement',
		group: 'performance',
		keywords: ['mixer', 'placement', 'position', 'center', 'side', 'sides', 'mirror', 'mirrored', 'layout'],
		title: 'Mixer in one center column, or split into mirrored halves beside the decks',
		detail:
			'Center keeps the mixer as one column between the decks. Sides splits it into mirrored halves, each beside its own deck. Same as the mixer_placement performance command.',
		implemented: true,
		control: {
			kind: 'enum',
			options: [
				{ value: 'center', label: 'Center' },
				{ value: 'sides', label: 'Sides (mirrored)' }
			]
		}
	},
	{
		id: 'sampler_reveal',
		label: 'Edge sampler reveal',
		group: 'performance',
		keywords: ['sampler', 'edge', 'reveal', 'option', 'alt', 'hold', 'hover', 'hide', 'shortcut'],
		title: 'Wake the edge sampler only while Left Option is held, or on hover alone',
		detail:
			'Hold Left Option: an edge wakes only while Left Option is held with the pointer at the window edge, and a deck loop drag still wakes it. Hover: the pointer alone wakes it. Same as the sampler_reveal performance command.',
		implemented: true,
		control: {
			kind: 'enum',
			options: [
				{ value: 'hold_option', label: 'Hold Left Option' },
				{ value: 'hover', label: 'Hover' }
			]
		}
	},
	{
		id: 'feature_icon_single_click',
		label: 'Feature icons: single click',
		group: 'performance',
		keywords: [
			'icon',
			'cluster',
			'top bar',
			'toggle',
			'feature',
			'component',
			'single click',
			'row'
		],
		title: 'Click each top-bar feature icon on its own',
		detail:
			'The performance top-bar icon strip toggles components on and off. By default the strip is one button: click it and pick components from the list. Core icons stay on the first row of the top bar. More components wrap onto a second row, then a third. Turn this on when each icon should toggle on a single click instead. Saved in this browser only.',
		implemented: true,
		control: { kind: 'boolean' }
	},
	{
		id: 'deck_layout_animate',
		label: 'Animate deck layout switch',
		group: 'performance',
		keywords: ['deck', 'layout', 'animate', 'transition', 'more', 'less'],
		title: 'Animate the MORE/LESS deck layout switch',
		detail:
			'When on (default), switching MORE/LESS cross-fades and shrinks the collapsing panels. Off swaps instantly. prefers-reduced-motion always forces instant regardless.',
		implemented: true,
		control: { kind: 'boolean' }
	},
	{
		id: 'deck_right_mirror',
		label: 'Mirror deck 2 and 4 controls',
		group: 'performance',
		keywords: ['deck', 'mirror', 'symmetry', 'deck 2', 'layout', 'right column'],
		title: 'Mirror deck 2 and 4 main control rows for mixer-facing symmetry',
		detail:
			'When on (default), deck 2 and 4 control row order is reversed horizontally so their core controls sit toward the centre (block order inside each cluster stays the same).',
		implemented: true,
		control: { kind: 'boolean' }
	},
	{
		id: 'deck_left_mirror',
		label: 'Mirror deck 1 and 3 controls',
		group: 'performance',
		keywords: ['deck', 'mirror', 'symmetry', 'deck 1', 'deck 3', 'layout', 'left column'],
		title: 'Mirror deck 1 and 3 main control rows',
		detail:
			'When on, deck 1 and 3 control row order is reversed horizontally (block order inside each cluster stays the same). Default off.',
		implemented: true,
		control: { kind: 'boolean' }
	},
	{
		id: 'playlist_tree_view',
		label: 'Playlist sidebar layout',
		group: 'library',
		keywords: ['playlist', 'tree', 'column', 'browser', 'library', 'sidebar'],
		title: 'Playlist sidebar tree vs column browser',
		detail:
			'Tree shows the playlist list; column browser shows genre/artist/album columns. Persisted across sessions.',
		implemented: true,
		control: {
			kind: 'enum',
			options: [
				{ value: 'tree', label: 'Tree list' },
				{ value: 'column', label: 'Column browser' }
			]
		}
	},
	{
		id: 'deck_layout_duration_ms',
		label: 'Deck layout switch duration',
		group: 'performance',
		keywords: ['deck', 'layout', 'duration', 'ms', 'speed', 'transition'],
		title: 'MORE/LESS transition duration',
		detail:
			'How long the MORE/LESS deck layout transition takes when animation is on. Default 200ms.',
		implemented: true,
		control: {
			kind: 'enum',
			options: [
				{ value: '0', label: '0ms' },
				{ value: '100', label: '100ms' },
				{ value: '200', label: '200ms' },
				{ value: '300', label: '300ms' },
				{ value: '400', label: '400ms' }
			]
		}
	},
	{
		id: 'wheel_sensitivity.mouse',
		label: 'Wheel sensitivity: mouse',
		group: 'performance',
		keywords: [
			'wheel',
			'scroll',
			'scroll wheel',
			'mouse',
			'sensitivity',
			'notch',
			'detent',
			'dial',
			'knob',
			'fader',
			'crossfader',
			'pitch'
		],
		title: 'How far one notched mouse-wheel detent moves a dial or fader (1x = the declared step)',
		detail:
			'Multiplier applied to every wheel-adjustable control: the mixer dials, the channel level faders, the crossfader, the pitch faders, the headphone mix/level, and the shift-selected dial driven by the page-level wheel. 1x is the reference the rest of the app was built around. Persisted locally, so it survives a reload.',
		implemented: true,
		control: _wheelSensitivityControl(WHEEL_SENSITIVITY.mouse)
	},
	{
		id: 'wheel_sensitivity.trackpad',
		label: 'Wheel sensitivity: trackpad',
		group: 'performance',
		keywords: [
			'wheel',
			'scroll',
			'trackpad',
			'touchpad',
			'two finger',
			'macbook',
			'sensitivity',
			'hypersensitive',
			'dial',
			'knob',
			'fader'
		],
		title:
			'Multiplier for a trackpad two-finger scroll, which emits many events where a mouse emits one detent',
		detail:
			'A macOS trackpad sends a dense burst of wheel events for a single finger movement, so it is scaled separately from a mouse: 1x here means "as sensitive as the mouse". The shipped 1/3 value is an initial starting estimate, derived from WHEEL_TRACKPAD_EVENTS_PER_DETENT in lib/rb/wheel-adjust.ts; tune it for your hardware. Same controls and same persistence as the mouse factor.',
		implemented: true,
		control: _wheelSensitivityControl(WHEEL_SENSITIVITY.trackpad)
	},
	{
		id: 'wheel_sensitivity.library_mouse',
		label: 'Library scroll: mouse',
		group: 'performance',
		keywords: ['library', 'track list', 'wheel', 'scroll', 'mouse', 'sensitivity', 'title', 'rows'],
		title: 'How far one mouse-wheel detent scrolls the library track list (1 = browser default)',
		detail:
			'Applied when the wheel moves over the track list. 1 leaves native scrolling; lower values move fewer rows per notch. Persisted locally and through GET/PUT /api/v1/ui-prefs.',
		implemented: true,
		control: _libraryListWheelControl(LIBRARY_LIST_WHEEL_DEFAULTS.mouse)
	},
	{
		id: 'wheel_sensitivity.library_trackpad',
		label: 'Library scroll: trackpad',
		group: 'performance',
		keywords: ['library', 'track list', 'wheel', 'scroll', 'trackpad', 'touchpad', 'sensitivity'],
		title: 'Trackpad scroll distance in the library track list',
		detail:
			'Separate from the mouse factor because trackpads emit many small wheel events per gesture. 1 is native browser scrolling.',
		implemented: true,
		control: _libraryListWheelControl(LIBRARY_LIST_WHEEL_DEFAULTS.trackpad)
	},
	{
		id: 'drag_sensitivity.base',
		label: 'Drag sensitivity',
		group: 'performance',
		keywords: [
			'drag',
			'click drag',
			'sensitivity',
			'mouse',
			'knob',
			'dial',
			'fader',
			'eq',
			'group',
			'gain'
		],
		title:
			'How far a click-drag moves a mixer knob or channel fader, as a multiple of the original scale',
		detail:
			'Applies to every knob and channel fader drag, single or grouped; the crossfader keeps its direct pointer mapping. 0.70x is the default ("30% lower as base"). Changes apply at once, no reload. Try it on the test knobs and faders below: they use the same drag code, shift-select groups and the Opt flip, and are wired to nothing.',
		implemented: true,
		tester: 'drag',
		control: {
			kind: 'number',
			min: DRAG_BASE_MIN,
			max: DRAG_BASE_MAX,
			step: DRAG_BASE_STEP,
			defaultValue: DRAG_DEFAULTS.base,
			unit: 'x'
		}
	},
	{
		id: 'drag_sensitivity.falloff_px',
		label: 'Drag falloff distance',
		group: 'performance',
		keywords: ['drag', 'falloff', 'distance', 'fine', 'sensitivity', 'knob', 'fader'],
		title: 'Pointer distance from the press at which a drag moves half as fast',
		detail:
			'The further the pointer gets from where you pressed, the gentler the drag: gain = base / (1 + distance / this). Moving back toward the press gives fine control back, with no jump. Default 150 px.',
		implemented: true,
		control: {
			kind: 'number',
			min: DRAG_FALLOFF_MIN_PX,
			max: DRAG_FALLOFF_MAX_PX,
			step: DRAG_FALLOFF_STEP_PX,
			defaultValue: DRAG_DEFAULTS.falloffPx,
			unit: ' px'
		}
	},
	...CONFIRMATION_SETTINGS,
	{
		id: 'auto_sync',
		label: 'Auto-sync destinations',
		group: 'sync',
		keywords: ['rekordbox', 'djay', 'opendj', 'open-dj', 'ratings', 'writeback', 'vendor'],
		title: 'Preferred destinations for rating/metadata writeback',
		detail:
			'Saves which vendors you want auto-sync to target. Manual sync runs through POST /api/v1/rb-djay-sync/* or python -m apps.sync (dry-run by default). Preference + plumbing only.',
		implemented: true,
		control: {
			kind: 'multi_bool',
			keys: [
				{
					id: 'rekordbox',
					label: 'Rekordbox',
					title: 'Prefer rekordbox as an auto-sync destination (writeback still CLI)'
				},
				{
					id: 'djay',
					label: 'djay',
					title: 'Prefer djay as an auto-sync destination (writeback still CLI)'
				},
				{
					id: 'open_dj',
					label: 'OpenDJ',
					title: 'Prefer OpenDJ as an auto-sync destination (writeback not implemented)'
				}
			]
		}
	},
	{
		id: 'library.title_fix',
		label: 'Fix broken track metadata',
		group: 'library',
		keywords: [
			'title',
			'artist',
			'metadata',
			'broken',
			'fix',
			'cleanup',
			'junk',
			'remix',
			'tags',
			'openrouter',
			'api key',
			'auto-apply',
			'spend',
			'cap'
		],
		title: 'Open the Title fixes admin pane (/admin?tab=title-fix)',
		detail:
			'Scan for tracks whose artist, key or version sits in the title, then review raw -> proposed diffs and apply or undo them. Config there: enabled, OpenRouter key (masked), auto-apply policy (off / safe tier / gate-approved), spend cap per scan, tag families. GET+PUT /api/v1/title-fix/config; CLI python -m apps.webui.title_fix_cli.',
		implemented: true,
		control: { kind: 'link', href: '/admin?tab=title-fix' }
	},
	{
		id: 'sync.ratings_sync_status',
		label: 'Ratings sync status',
		group: 'sync',
		keywords: ['ratings', 'stars', 'sync', 'status', 'diff', 'djay', 'rekordbox', 'writeback'],
		title: 'GET /api/v1/rb-djay-sync/status: ratings diff and writeback gate',
		detail:
			'Reads where ratings-diff.csv lives, when it was last built, and whether the rekordbox writeback gate is on. Read only.',
		implemented: true,
		control: { kind: 'action', action: 'ratings_sync_status' }
	},
	{
		id: 'assistant.oj',
		label: 'OJ, the assistant',
		group: 'advanced',
		keywords: ['oj', 'assistant', 'ai', 'chat', 'model', 'openrouter', 'agent'],
		title: 'Says whether OJ has a model connected (GET /api/v1/assistant/status). Read only.',
		detail:
			'OJ is the app\'s assistant; open him with the OJ button in the top bar. Chat needs a model connected: an OpenRouter key or the Open DJ gateway address and install token in the engine environment.',
		implemented: true,
		control: { kind: 'action', action: 'assistant_status' }
	},
	{
		id: 'sync.run_ratings_writeback',
		label: 'Ratings sync dry run',
		group: 'sync',
		keywords: ['apply_ratings', 'ratings', 'stars', 'writeback', 'sync', 'dry run', 'preview', 'cli'],
		title: 'POST /api/v1/rb-djay-sync/ratings/apply with live off (dry run only)',
		detail:
			'Counts the ratings-diff.csv rows per resolution without writing anything. Live writes stay on python -m apps.sync apply-ratings behind explicit risk acknowledgement and the rekordbox writeback gate.',
		implemented: true,
		control: { kind: 'action', action: 'ratings_sync_dry_run' }
	},
	{
		id: 'lyrics_global',
		label: 'Lyrics overlays (master)',
		group: 'performance',
		keywords: ['lyrics', 'global', 'master', 'overlay', 'karaoke', 'hide', 'all'],
		title: 'Master switch for every lyric overlay',
		detail:
			'One switch (also the LYR icon, top-left) that hides the waveform word lanes, deck lyric lines and scrub-hover words everywhere at once. Per-surface toggles below keep their state and return when this comes back on. The library Lyrics column is data, not an overlay - it has its own setting.',
		implemented: true,
		control: { kind: 'boolean' }
	},
	{
		id: 'lyrics_library_col',
		label: 'Lyrics column',
		group: 'library',
		keywords: ['lyrics', 'column', 'karaoke', 'words', 'tooltip'],
		title: 'Lyrics column in the library table',
		detail:
			'Adds a Lyrics column: verdict + sync quality at a glance, full text with line breaks and source on hover. Off removes the column and its hover fetches.',
		implemented: true,
		control: { kind: 'boolean' }
	},
	{
		id: 'lyrics_hover_scrub',
		label: 'Lyric scrub on vocal bars',
		group: 'library',
		keywords: ['lyrics', 'scrub', 'hover', 'vocal', 'bars', 'preview'],
		title: 'Word readout while hover-scrubbing a preview strip',
		detail:
			'Hovering the blue vocal bars shows the word under the pointer and lets you click a word to audition from it. Off keeps strips as plain seek bars.',
		implemented: true,
		control: { kind: 'boolean' }
	},
	{
		id: 'lyrics_load_strategy',
		label: 'Lyric loading',
		group: 'library',
		keywords: ['lyrics', 'memory', 'performance', 'load', 'debounce', 'ram'],
		title: 'When word timings are fetched into memory',
		detail:
			'A playlist of word timings is too heavy to preload. In-view loads rows as they scroll in (fastest hovers, most RAM); Hover waits for a 500ms hover (default); Off never loads in the library - deck and stage still load their own.',
		implemented: true,
		control: {
			kind: 'enum',
			options: [
				{ value: 'hover', label: 'On hover (500ms)' },
				{ value: 'in-view', label: 'Rows in view' },
				{ value: 'off', label: 'Off in library' }
			]
		}
	},
	{
		id: 'lyrics_waveform_overlay',
		label: 'Word-aligned waveform lyrics',
		group: 'performance',
		keywords: [
			'lyrics',
			'waveform',
			'overlay',
			'deck',
			'karaoke',
			'lanes',
			'alignment',
			'words',
			'zoom'
		],
		title: 'Words on the main waveforms, each at its sung time',
		detail:
			'Places each word on the deck waveform at its sung onset. Words spread over two rows, and a third row only when two rows would overlap. The default waveform zoom keeps that spacing on the row width you have. This switch is the global default.',
		implemented: true,
		control: { kind: 'boolean' }
	},
	{
		id: 'lyrics_deck_line',
		label: 'Deck lyric line',
		group: 'performance',
		keywords: ['lyrics', 'deck', 'line', 'karaoke', 'now playing'],
		title: 'Current lyric line in the deck panel',
		detail:
			'Shows the sounding line (and the inbound one when space allows) under the hot cues. Lines the witness distrusts render dimmed rather than confidently.',
		implemented: true,
		control: { kind: 'boolean' }
	},
	HIDE_TODO_SETTING,
	DEV_UI_SETTING,
	// Taste variants (epic #10045): family modules register via defineVariantSetting and
	// are imported through ./variant-families above, so ESM evaluates them before this array.
	...VARIANT_REGISTRY,
	{
		id: 'variant.export_picks',
		label: 'Export variant picks',
		group: 'advanced',
		devOnly: true,
		keywords: ['variant', 'picks', 'dwell', 'export', 'json', 'taste', 'dev'],
		title: 'Download the local variant pick log and dwell seconds JSON',
		detail:
			'Writes variant_picks from rb-ui-prefs plus dwell_s counted only while a deck was playing. Local file only; nothing is sent to the server.',
		implemented: true,
		control: { kind: 'action', action: 'variant_picks_export' }
	},

	// ----- cloudsync (private-path-redacted D5) -------------------------
	// Navigation entries to the policy matrix / pin list / overview on /cloudsync.
	// Full CRUD backing every row there is live at /api/v1/cloudsync/*
	// (apps/webui/server/routes/cloudsync.py).
	{
		id: 'cloud_offload.credentials',
		label: 'Cloud offload',
		group: 'cloudsync',
		keywords: ['cloud', 'offload', 'r2', 'credentials', 'key', 'secret', 'bucket', 'account', 'keychain'],
		title: 'R2 account, keys and bucket used to offload tracks to the cloud',
		detail:
			'Account ID, key ID and bucket are saved in app settings; the secret goes to the macOS Keychain and is never shown again. Test connection makes one real call to the bucket.',
		implemented: true,
		control: { kind: 'cloud_offload_credentials' }
	},
	{
		id: 'cloudsync.machines',
		label: 'CloudSync: machines & asset policy',
		group: 'cloudsync',
		keywords: [
			'cloudsync',
			'cloud',
			'sync',
			'r2',
			'stem',
			'stems',
			'policy',
			'machine',
			'pin',
			'pinned',
			'cache',
			'cached',
			'stream',
			'excluded'
		],
		title: 'Open the CloudSync policy matrix (/cloudsync)',
		detail:
			'Per-machine, per-asset-kind sync policy (pinned/cached/stream/excluded) for audio, stem bundles, ANLZ cache, vocal cache, lyrics cache, and karaoke word timings. GET+PUT /api/v1/cloudsync/policies.',
		implemented: true,
		control: { kind: 'link', href: '/cloudsync?tab=policies' }
	},
	{
		id: 'cloudsync.playlist_pins',
		label: 'CloudSync: playlist pins',
		group: 'cloudsync',
		keywords: ['cloudsync', 'playlist', 'pin', 'gig', 'crate', 'local', 'set'],
		title: 'Open CloudSync playlist pins (/cloudsync)',
		detail:
			'Pin specific playlists pinned/cached/stream per machine, e.g. keep a gig crate fully local. GET+PUT /api/v1/cloudsync/playlist-pins.',
		implemented: true,
		control: { kind: 'link', href: '/cloudsync?tab=pins' }
	},
	{
		id: 'cloudsync.overview',
		label: 'CloudSync: fleet overview',
		group: 'cloudsync',
		keywords: ['cloudsync', 'overview', 'fleet', 'hydrate', 'hydrated', 'unhydrated', 'last sync'],
		title: 'Open the CloudSync fleet overview (/cloudsync)',
		detail:
			'Per-machine pinned/cached/stream track counts, unhydrated-pinned count, and last sync time. GET /api/v1/cloudsync/overview.',
		implemented: true,
		control: { kind: 'link', href: '/cloudsync?tab=overview' }
	},
	{
		id: 'crossfade_curve',
		label: 'Crossfader curve',
		group: 'mixer',
		keywords: ['crossfader', 'curve', 'magic', 'xfade'],
		title: 'Crossfader blend curve',
		detail:
			'Magic (default): equal power, each side -3 dB at centre. Linear: each side falls straight to silence, -6 dB at centre. Sharp cut (scratch): full level to 97 percent of the travel, then a cut by the end. THRU channels ignore the crossfader under either.',
		implemented: true,
		control: {
			kind: 'enum',
			options: [
				{ value: 'magic', label: 'magic crossfader' },
				{ value: 'linear', label: 'linear' },
				{ value: 'sharp_cut', label: 'sharp cut' }
			]
		}
	},
	{
		id: 'channel_fader_curve',
		label: 'Channel fader curve',
		group: 'mixer',
		keywords: ['fader', 'channel', 'curve', 'volume', 'djm'],
		title: 'Channel fader gain curve',
		detail:
			'Linear (default): gain follows the fader straight. Slow rise: the level stays low and comes in near the top. Fast rise: the level comes in early and levels off near the top. Applies to every channel at once.',
		implemented: true,
		control: {
			kind: 'enum',
			options: [
				{ value: 'slow', label: 'slow rise' },
				{ value: 'linear', label: 'linear' },
				{ value: 'fast', label: 'fast rise' }
			]
		}
	},
	{
		id: 'mixer_mode',
		label: 'Mixer mode',
		group: 'mixer',
		keywords: ['mixer', 'mode', 'external', 'internal', 'usb', 'djm', 'outputs', 'extroute', 'routing'],
		title: 'Internal software mixer, or each deck on its own output pair for a hardware mixer',
		detail:
			'External sends each deck in the saved map (Audio I/O panel) to its own USB pair, past the crossfader. Applies at the next engine start; ?extroute= in the address still overrides it for one load. Default internal.',
		implemented: true,
		control: {
			kind: 'enum',
			options: [
				{ value: 'internal', label: 'Internal' },
				{ value: 'external', label: 'External' }
			]
		}
	},
	{
		id: 'horizontal_wheel_knob',
		label: 'Horizontal wheel adjusts',
		group: 'performance',
		keywords: ['wheel', 'horizontal', 'filter', 'color', 'knob'],
		title: 'Which knob horizontal mouse wheel turns on selected channels',
		detail: 'Filter is the channel FILTER dial. Color routes to FILTER until color FX is built.',
		implemented: true,
		control: {
			kind: 'enum',
			options: [
				{ value: 'filter', label: 'Filter' },
				{ value: 'color', label: 'Color' }
			]
		}
	}
];

/**
 * Both wheel-sensitivity rows share one control shape; only the persisted
 * entry each one writes differs. Bounds and step are read from the module that
 * validates them, so a slider can never offer a factor `setWheelSensitivity`
 * would reject, and widening the validator widens the slider in one edit.
 */
function _wheelSensitivityControl(defaultValue: number): SettingControl {
	return {
		kind: 'number',
		min: WHEEL_SENSITIVITY_MIN,
		max: WHEEL_SENSITIVITY_MAX,
		step: WHEEL_SENSITIVITY_STEP,
		defaultValue,
		unit: 'x'
	};
}

function _libraryListWheelControl(defaultValue: number): SettingControl {
	return {
		kind: 'number',
		min: LIBRARY_LIST_WHEEL_MIN,
		max: LIBRARY_LIST_WHEEL_MAX,
		step: LIBRARY_LIST_WHEEL_STEP,
		defaultValue,
		unit: 'x'
	};
}

export function groupLabel(id: SettingGroupId): string {
	return SETTING_GROUPS.find((g) => g.id === id)?.label ?? id;
}

/** Implemented link-kind rows in catalog order for a settings group. */
export function catalogLinkSettings(group: SettingGroupId): LinkSettingDef[] {
	return SETTINGS_CATALOG.filter(
		(def): def is LinkSettingDef =>
			def.group === group && def.implemented && def.control.kind === 'link'
	);
}
