/**
 * Load-time validation of a stored ui-prefs blob, split out of
 * prefs.svelte.ts so the reactive singleton's cyclomatic complexity
 * can drop without changing behaviour or the public API.
 *
 * Plain module (no runes): these checks are used by _load() and do
 * not touch $state. The STORAGE_KEY string matches the one in
 * prefs.svelte.ts.
 */

import type { RbUiPrefs } from './prefs.svelte';
import { isKeyNotation, KEY_NOTATIONS, type KeyNotation } from './key-notation';
import { validateHiddenColumns, type HideableColumn } from './library-columns';
import { MASTER_ATTENUATOR_DB_VALUES } from './master-attenuator';
import { TRIM_RANGE_DB_VALUES } from './trim-law';
import { isAutoCueLevel } from '$lib/player/auto-cue-level';
import { isEqVoicing } from '$lib/player/constants';
import { DECIDE_AFTER_MAX_S, DECIDE_AFTER_MIN_S } from '$lib/rb/auto-play-early';
import {
	PIN_VISIBLE_DAYS_MAX,
	PIN_VISIBLE_DAYS_MIN,
	isPinVisibleDays
} from '$lib/rb/feedback-pin-age';
import { isStemRowMode } from './stem-row-mode';

/** Same key as prefs.svelte.ts; kept here so this module stays a leaf at runtime. */
const STORAGE_KEY = 'mdt.rb.ui-prefs.v1';

/** Issue #9434 / epic #9371: where the mixer sits; layout rendering is MX-2/MX-3. */
export const MIXER_PLACEMENT_VALUES = ['center', 'sides'] as const;
export type MixerPlacement = (typeof MIXER_PLACEMENT_VALUES)[number];

export function isMixerPlacement(v: unknown): v is MixerPlacement {
	return v === 'center' || v === 'sides';
}

export type LibraryPrefsValidated = {
	hide_broken_links: boolean;
	library_density?: RbUiPrefs['library_density'] | undefined;
	key_notation?: KeyNotation | undefined;
	library_hidden_columns?: HideableColumn[] | undefined;
	playlist_tree_width?: number | undefined;
};

export type ThemePrefsValidated = {
	theme?: RbUiPrefs['theme'] | undefined;
};

export function validateLibraryPrefs(
	parsed: Partial<RbUiPrefs>,
	treeWidthMin: number,
	treeWidthMax: number
): LibraryPrefsValidated {
	if (typeof parsed.hide_broken_links !== 'boolean') {
		throw new Error(
			`${STORAGE_KEY}: malformed prefs blob (hide_broken_links is not a boolean) - ` +
				'clear the localStorage key to recover'
		);
	}
	const density = parsed.library_density;
	if (density !== undefined && density !== 'compact' && density !== 'cosy') {
		throw new Error(
			`${STORAGE_KEY}: malformed prefs blob (library_density must be 'compact'|'cosy') - ` +
				'clear the localStorage key to recover'
		);
	}
	const keyNotation = parsed.key_notation;
	if (keyNotation !== undefined && !isKeyNotation(keyNotation)) {
		throw new Error(
			`${STORAGE_KEY}: malformed prefs blob (key_notation must be ${KEY_NOTATIONS.join('|')}) - ` +
				'clear the localStorage key to recover'
		);
	}
	const treeWidth = parsed.playlist_tree_width;
	if (
		treeWidth !== undefined &&
		(typeof treeWidth !== 'number' ||
			!Number.isFinite(treeWidth) ||
			!Number.isInteger(treeWidth) ||
			treeWidth < treeWidthMin ||
			treeWidth > treeWidthMax)
	) {
		throw new Error(
			`${STORAGE_KEY}: malformed prefs blob (playlist_tree_width must be an integer from ` +
				`${treeWidthMin} through ${treeWidthMax}) - clear the localStorage key to recover`
		);
	}
	return {
		hide_broken_links: parsed.hide_broken_links,
		library_density: density,
		key_notation: keyNotation,
		library_hidden_columns:
			parsed.library_hidden_columns === undefined
				? undefined
				: validateHiddenColumns(
						parsed.library_hidden_columns,
						`${STORAGE_KEY}: malformed prefs blob (clear the localStorage key to recover)`
					),
		playlist_tree_width: treeWidth
	};
}

export function validateAutomationPrefs(parsed: Partial<RbUiPrefs>): void {
	if (
		parsed.mic_talkover_mode !== undefined &&
		parsed.mic_talkover_mode !== 'normal' &&
		parsed.mic_talkover_mode !== 'advanced'
	) {
		throw new Error(
			`${STORAGE_KEY}: malformed prefs blob (mic_talkover_mode is not normal|advanced) - clear the localStorage key to recover`
		);
	}
	if (
		parsed.mic_talkover_level_db !== undefined &&
		![-6, -12, -18, -24].includes(parsed.mic_talkover_level_db)
	) {
		throw new Error(
			`${STORAGE_KEY}: malformed prefs blob (mic_talkover_level_db is not -6|-12|-18|-24) - clear the localStorage key to recover`
		);
	}
	if (
		parsed.master_attenuator_db !== undefined &&
		!(MASTER_ATTENUATOR_DB_VALUES as readonly unknown[]).includes(parsed.master_attenuator_db)
	) {
		throw new Error(
			`${STORAGE_KEY}: malformed prefs blob (master_attenuator_db is not 0|-6|-12) - ` +
				'clear the localStorage key to recover'
		);
	}
	if (
		parsed.trim_range_db !== undefined &&
		!(TRIM_RANGE_DB_VALUES as readonly unknown[]).includes(parsed.trim_range_db)
	) {
		throw new Error(
			`${STORAGE_KEY}: malformed prefs blob (trim_range_db is not 6|9) - ` +
				'clear the localStorage key to recover'
		);
	}
	if (parsed.master_mono !== undefined && typeof parsed.master_mono !== 'boolean') {
		throw new Error(
			`${STORAGE_KEY}: malformed prefs blob (master_mono is not a boolean) - ` +
				'clear the localStorage key to recover'
		);
	}
	if (parsed.eq_voicing !== undefined && !isEqVoicing(parsed.eq_voicing)) {
		throw new Error(
			`${STORAGE_KEY}: malformed prefs blob (eq_voicing must be current|djm, got ${String(parsed.eq_voicing)}) - ` +
				'clear the localStorage key to recover'
		);
	}
	if (parsed.beat_sync_max !== undefined && typeof parsed.beat_sync_max !== 'boolean') {
		throw new Error(
			`${STORAGE_KEY}: malformed prefs blob (beat_sync_max is not a boolean) - ` +
				'clear the localStorage key to recover'
		);
	}
	if (parsed.deck_autocue !== undefined && typeof parsed.deck_autocue !== 'boolean') {
		throw new Error(
			`${STORAGE_KEY}: malformed prefs blob (deck_autocue is not a boolean) - ` +
				'clear the localStorage key to recover'
		);
	}
	if (parsed.deck_autocue_level !== undefined && !isAutoCueLevel(parsed.deck_autocue_level)) {
		throw new Error(
			`${STORAGE_KEY}: malformed prefs blob (deck_autocue_level is not memory|-36..-78) - clear the localStorage key to recover`
		);
	}
	if (
		parsed.library_single_column !== undefined &&
		typeof parsed.library_single_column !== 'boolean'
	) {
		throw new Error(
			`${STORAGE_KEY}: malformed prefs blob (library_single_column is not a boolean) - ` +
				'clear the key to recover'
		);
	}
	if (parsed.library_mytag_pane !== undefined && typeof parsed.library_mytag_pane !== 'boolean') {
		throw new Error(
			`${STORAGE_KEY}: malformed prefs blob (library_mytag_pane is not a boolean) - ` +
				'clear the key to recover'
		);
	}
	if (
		parsed.library_split_column !== undefined &&
		typeof parsed.library_split_column !== 'boolean'
	) {
		throw new Error(
			`${STORAGE_KEY}: malformed prefs blob (library_split_column is not a boolean) - ` +
				'clear the key to recover'
		);
	}
	if (
		parsed.next_panel_collapsed !== undefined &&
		typeof parsed.next_panel_collapsed !== 'boolean'
	) {
		throw new Error(
			`${STORAGE_KEY}: malformed prefs blob (next_panel_collapsed is not a boolean) - ` +
				'clear the key to recover'
		);
	}
	if (
		parsed.recommended_panel_collapsed !== undefined &&
		typeof parsed.recommended_panel_collapsed !== 'boolean'
	) {
		throw new Error(
			`${STORAGE_KEY}: malformed prefs blob (recommended_panel_collapsed is not a boolean) - ` +
				'clear the key to recover'
		);
	}
	if (parsed.auto_play_enabled !== undefined && typeof parsed.auto_play_enabled !== 'boolean') {
		throw new Error(
			`${STORAGE_KEY}: malformed prefs blob (auto_play_enabled is not a boolean) - ` +
				'clear the localStorage key to recover'
		);
	}
	if (parsed.auto_play_unsaved !== undefined && typeof parsed.auto_play_unsaved !== 'boolean') {
		throw new Error(
			`${STORAGE_KEY}: malformed prefs blob (auto_play_unsaved is not a boolean) - ` +
				'clear the localStorage key to recover'
		);
	}
	if (
		parsed.auto_play_early_planning !== undefined &&
		typeof parsed.auto_play_early_planning !== 'boolean'
	) {
		throw new Error(
			`${STORAGE_KEY}: malformed prefs blob (auto_play_early_planning is not a boolean) - ` +
				`${JSON.stringify(parsed.auto_play_early_planning)}`
		);
	}
	if (
		parsed.auto_play_decide_after_s !== undefined &&
		!(
			typeof parsed.auto_play_decide_after_s === 'number' &&
			parsed.auto_play_decide_after_s >= DECIDE_AFTER_MIN_S &&
			parsed.auto_play_decide_after_s <= DECIDE_AFTER_MAX_S
		)
	) {
		throw new Error(
			`${STORAGE_KEY}: malformed prefs blob (auto_play_decide_after_s is not ${DECIDE_AFTER_MIN_S}..${DECIDE_AFTER_MAX_S}) - ` +
				`${JSON.stringify(parsed.auto_play_decide_after_s)}`
		);
	}
	if (
		parsed.auto_play_enforce_order !== undefined &&
		typeof parsed.auto_play_enforce_order !== 'boolean'
	) {
		throw new Error(
			`${STORAGE_KEY}: malformed prefs blob (auto_play_enforce_order is not a boolean) - ` +
				'clear the localStorage key to recover'
		);
	}
	if (
		parsed.auto_play_maximize_reach !== undefined &&
		typeof parsed.auto_play_maximize_reach !== 'boolean'
	) {
		throw new Error(
			`${STORAGE_KEY}: malformed prefs blob (auto_play_maximize_reach is not a boolean) - ` +
				'clear the localStorage key to recover'
		);
	}
}

export function validateThemeAndDevicePrefs(parsed: Partial<RbUiPrefs>): ThemePrefsValidated {
	const theme = parsed.theme;
	if (theme !== undefined && theme !== 'dark' && theme !== 'light') {
		throw new Error(
			`${STORAGE_KEY}: malformed prefs blob (theme must be 'dark'|'light') - ` +
				'clear the localStorage key to recover'
		);
	}
	if (parsed.hide_todo_settings !== undefined && typeof parsed.hide_todo_settings !== 'boolean') {
		throw new Error(
			`${STORAGE_KEY}: malformed prefs blob (hide_todo_settings is not a boolean) - ` +
				'clear the localStorage key to recover'
		);
	}
	if (parsed.usb_toast_enabled !== undefined && typeof parsed.usb_toast_enabled !== 'boolean') {
		throw new Error(
			`${STORAGE_KEY}: malformed prefs blob (usb_toast_enabled is not a boolean) - ` +
				'clear the localStorage key to recover'
		);
	}
	if (
		parsed.usb_toast_ms !== undefined &&
		(typeof parsed.usb_toast_ms !== 'number' ||
			!Number.isFinite(parsed.usb_toast_ms) ||
			parsed.usb_toast_ms <= 0)
	) {
		throw new Error(
			`${STORAGE_KEY}: malformed prefs blob (usb_toast_ms must be a positive finite number) - ` +
				'clear the localStorage key to recover'
		);
	}
	if (parsed.usb_auto_open_panel !== undefined && typeof parsed.usb_auto_open_panel !== 'boolean') {
		throw new Error(
			`${STORAGE_KEY}: malformed prefs blob (usb_auto_open_panel is not a boolean) - ` +
				'clear the localStorage key to recover'
		);
	}
	if (
		parsed.technically_working_animate !== undefined &&
		typeof parsed.technically_working_animate !== 'boolean'
	) {
		throw new Error(
			`${STORAGE_KEY}: malformed prefs blob (technically_working_animate is not a boolean) - ` +
				'clear the localStorage key to recover'
		);
	}
	return { theme };
}

export function validatePerformanceTogglePrefs(parsed: Partial<RbUiPrefs>): void {
	if (
		parsed.preview_beat_sync !== undefined &&
		parsed.preview_beat_sync !== 'off' &&
		parsed.preview_beat_sync !== 'tempo' &&
		parsed.preview_beat_sync !== 'phase'
	) {
		throw new Error(
			`${STORAGE_KEY}: malformed prefs blob (preview_beat_sync is not off, tempo or phase) - ` +
				'clear the localStorage key to recover'
		);
	}
	if (parsed.jog_radial_waveform !== undefined && typeof parsed.jog_radial_waveform !== 'boolean') {
		throw new Error(
			`${STORAGE_KEY}: malformed prefs blob (jog_radial_waveform is not a boolean) - ` +
				'clear the localStorage key to recover'
		);
	}
	if (parsed.show_agent_pins !== undefined && typeof parsed.show_agent_pins !== 'boolean') {
		throw new Error(
			`${STORAGE_KEY}: malformed prefs blob (show_agent_pins is not a boolean) - ` +
				'clear the localStorage key to recover'
		);
	}
	if (parsed.pin_visible_days !== undefined && !isPinVisibleDays(parsed.pin_visible_days)) {
		throw new Error(
			`${STORAGE_KEY}: malformed prefs blob (pin_visible_days must be an integer from ` +
				`${PIN_VISIBLE_DAYS_MIN} to ${PIN_VISIBLE_DAYS_MAX}) - ` +
				'clear the localStorage key to recover'
		);
	}
	if (parsed.show_stems !== undefined && typeof parsed.show_stems !== 'boolean') {
		throw new Error(
			`${STORAGE_KEY}: malformed prefs blob (show_stems is not a boolean) - ` +
				'clear the localStorage key to recover'
		);
	}
	if (parsed.stem_row_mode !== undefined && !isStemRowMode(parsed.stem_row_mode)) {
		throw new Error(
			`${STORAGE_KEY}: malformed prefs blob (stem_row_mode must be mute|solo) - ` +
				'clear the localStorage key to recover'
		);
	}
	if (parsed.wave_stem_follow !== undefined && typeof parsed.wave_stem_follow !== 'boolean') {
		throw new Error(
			`${STORAGE_KEY}: malformed prefs blob (wave_stem_follow is not a boolean) - ` +
				'clear the localStorage key to recover'
		);
	}
	if (parsed.reduce_motion !== undefined && typeof parsed.reduce_motion !== 'boolean') {
		throw new Error(
			`${STORAGE_KEY}: malformed prefs blob (reduce_motion is not a boolean) - ` +
				'clear the localStorage key to recover'
		);
	}
	if (parsed.wave_eq_reflect !== undefined && typeof parsed.wave_eq_reflect !== 'boolean') {
		throw new Error(
			`${STORAGE_KEY}: malformed prefs blob (wave_eq_reflect is not a boolean) - ` +
				'clear the localStorage key to recover'
		);
	}
	if (parsed.mixer_stems !== undefined && typeof parsed.mixer_stems !== 'boolean') {
		throw new Error(
			`${STORAGE_KEY}: malformed prefs blob (mixer_stems is not a boolean) - ` +
				'clear the localStorage key to recover'
		);
	}
	if (parsed.mixer_placement !== undefined && !isMixerPlacement(parsed.mixer_placement)) {
		throw new Error(
			`${STORAGE_KEY}: malformed prefs blob (mixer_placement must be center|sides, got ${String(parsed.mixer_placement)}) - ` +
				'clear the localStorage key to recover'
		);
	}
	if (parsed.deck_hover_link !== undefined && typeof parsed.deck_hover_link !== 'boolean') {
		throw new Error(
			`${STORAGE_KEY}: malformed prefs blob (deck_hover_link is not a boolean) - ` +
				'clear the localStorage key to recover'
		);
	}
	if (parsed.compact_decks !== undefined && typeof parsed.compact_decks !== 'boolean') {
		throw new Error(
			`${STORAGE_KEY}: malformed prefs blob (compact_decks is not a boolean) - ` +
				'clear the localStorage key to recover'
		);
	}
	if (parsed.start_menu_skip !== undefined && typeof parsed.start_menu_skip !== 'boolean') {
		throw new Error(
			`${STORAGE_KEY}: malformed prefs blob (start_menu_skip is not a boolean) - ` +
				'clear the localStorage key to recover'
		);
	}
}
