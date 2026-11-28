/**
 * Fail-fast parsers for the nested-object fields of the localStorage prefs
 * blob, split out of prefs.svelte.ts's _load() (a distinct concern from the
 * reactive singleton and the primitive-field checks that stay inline there).
 *
 * Plain module (no runes): pure parse functions over an already-parsed
 * blob, so they need no .svelte.ts extension.
 */
import type {
	AutoSyncPrefs,
	LastPlaylistPref,
	LevelCalibrationPrefs,
	SpotifyLibraryPref
} from './prefs-types';
import { PICKS_CAP, type CommandPick } from '../palette/rank';
import { checkVariantValue, isVariantSettingId } from '../settings/variant-setting';
import {
	SPOTIFY_PINNED_CAP,
	SPOTIFY_RECENT_CAP,
	spotifyPreferenceKey
} from './spotify-playlist-rank';
import { VARIANT_PICKS_CAP, type VariantPick } from './variant-picks-core';

/** Bounds mirror `_CAL_MIN_DBFS`/`_CAL_MAX_DBFS`/`_CAL_CEILING_MAX_DBFS` in
 * `ui_prefs.py`: -60 is the meter's floor, +12 covers loudness-war true peaks
 * above 0 dBFS for the red anchor. ceiling_dbfs gets the tighter 0 dBFS upper
 * bound: min(1, 10**(dbfs/20)) is a no-op for any dbfs above 0, so a wider
 * range would let M read enabled while the master gain stays untouched.
 * Exported so a capture can be rejected at the source
 * (level-calibration-prefs.ts) instead of persisting a value this same
 * module's parser will refuse to load back, which would brick the whole
 * prefs singleton on next reload. */
export const CAL_MIN_DBFS = -60;
export const CAL_MAX_DBFS = 12;
export const CAL_CEILING_MAX_DBFS = 0;

export function parseAutoSync(
	raw: unknown,
	storageKey: string,
	defaults: AutoSyncPrefs
): AutoSyncPrefs {
	if (raw === undefined) return { ...defaults };
	if (raw === null || typeof raw !== 'object') {
		throw new Error(
			`${storageKey}: malformed prefs blob (auto_sync must be an object) - ` +
				'clear the localStorage key to recover'
		);
	}
	const obj = raw as Partial<AutoSyncPrefs>;
	for (const key of ['rekordbox', 'djay', 'open_dj'] as const) {
		if (obj[key] !== undefined && typeof obj[key] !== 'boolean') {
			throw new Error(
				`${storageKey}: malformed prefs blob (auto_sync.${key} is not a boolean) - ` +
					'clear the localStorage key to recover'
			);
		}
	}
	return {
		rekordbox: obj.rekordbox ?? defaults.rekordbox,
		djay: obj.djay ?? defaults.djay,
		open_dj: obj.open_dj ?? defaults.open_dj
	};
}

/** Absent (old blob written before this field existed) is the real first-run
 * state and yields null; present but the wrong shape throws, same as every
 * other field here - a half-valid pane identity would restore into a load
 * against an id that is not a string. */
export function parseLastPlaylist(raw: unknown, storageKey: string): LastPlaylistPref | null {
	if (raw === undefined || raw === null) return null;
	if (typeof raw !== 'object') {
		throw new Error(
			`${storageKey}: malformed prefs blob (last_playlist must be an object or null) - ` +
				'clear the localStorage key to recover'
		);
	}
	const obj = raw as Partial<LastPlaylistPref>;
	if (typeof obj.playlist_id !== 'string' || obj.playlist_id === '') {
		throw new Error(
			`${storageKey}: malformed prefs blob (last_playlist.playlist_id must be a non-empty string) - ` +
				'clear the localStorage key to recover'
		);
	}
	if (typeof obj.name !== 'string') {
		throw new Error(
			`${storageKey}: malformed prefs blob (last_playlist.name must be a string) - ` +
				'clear the localStorage key to recover'
		);
	}
	if (obj.kind !== 'all_tracks' && obj.kind !== 'playlist') {
		throw new Error(
			`${storageKey}: malformed prefs blob (last_playlist.kind must be 'all_tracks'|'playlist') - ` +
				'clear the localStorage key to recover'
		);
	}
	return { playlist_id: obj.playlist_id, name: obj.name, kind: obj.kind };
}

/** Absent is the pre-#1475 first-run state and yields the defaults (never
 * calibrated); present but malformed throws, same as every other nested
 * field here. Mirrors `_parse_level_calibration` in `ui_prefs.py` exactly,
 * including the "enabling with no captured level" invariant. */
export function parseLevelCalibration(
	raw: unknown,
	storageKey: string,
	defaults: LevelCalibrationPrefs
): LevelCalibrationPrefs {
	if (raw === undefined) return { ...defaults };
	if (raw === null || typeof raw !== 'object') {
		throw new Error(
			`${storageKey}: malformed prefs blob (level_calibration must be an object) - ` +
				'clear the localStorage key to recover'
		);
	}
	const obj = raw as Partial<LevelCalibrationPrefs>;
	for (const key of ['red_dbfs', 'ceiling_dbfs'] as const) {
		const val = obj[key];
		if (val === undefined || val === null) continue;
		const max = key === 'ceiling_dbfs' ? CAL_CEILING_MAX_DBFS : CAL_MAX_DBFS;
		if (typeof val !== 'number' || !Number.isFinite(val) || val < CAL_MIN_DBFS || val > max) {
			throw new Error(
				`${storageKey}: malformed prefs blob (level_calibration.${key} must be a finite number ` +
					`between ${CAL_MIN_DBFS} and ${max}) - clear the localStorage key to recover`
			);
		}
	}
	for (const key of ['red_enabled', 'ceiling_enabled'] as const) {
		if (obj[key] !== undefined && typeof obj[key] !== 'boolean') {
			throw new Error(
				`${storageKey}: malformed prefs blob (level_calibration.${key} is not a boolean) - ` +
					'clear the localStorage key to recover'
			);
		}
	}
	const result: LevelCalibrationPrefs = {
		red_dbfs: obj.red_dbfs ?? defaults.red_dbfs,
		red_enabled: obj.red_enabled ?? defaults.red_enabled,
		ceiling_dbfs: obj.ceiling_dbfs ?? defaults.ceiling_dbfs,
		ceiling_enabled: obj.ceiling_enabled ?? defaults.ceiling_enabled
	};
	for (const [flag, level] of [
		['red_enabled', 'red_dbfs'],
		['ceiling_enabled', 'ceiling_dbfs']
	] as const) {
		if (result[flag] && result[level] === null) {
			throw new Error(
				`${storageKey}: malformed prefs blob (level_calibration.${flag} requires ${level} to be ` +
					'set) - clear the localStorage key to recover'
			);
		}
	}
	return result;
}

function _parseSpotifyIdList(
	raw: unknown,
	storageKey: string,
	field: 'pinned_ids' | 'recent_ids',
	cap: number,
	onMigrated?: () => void
): string[] {
	if (raw === undefined) return [];
	if (!Array.isArray(raw)) {
		throw new Error(
			`${storageKey}: malformed prefs blob (spotify_library.${field} must be an array of non-empty strings) - ` +
				'clear the localStorage key to recover'
		);
	}
	const seen = new Set<string>();
	const out: string[] = [];
	for (const item of raw) {
		if (typeof item !== 'string' || item === '') {
			throw new Error(
				`${storageKey}: malformed prefs blob (spotify_library.${field} must be an array of non-empty strings) - ` +
					'clear the localStorage key to recover'
			);
		}
		const key = spotifyPreferenceKey(item);
		if (key !== item) onMigrated?.();
		if (seen.has(key)) continue;
		seen.add(key);
		out.push(key);
	}
	return out.slice(0, cap);
}

/** Absent (old blob written before #315) yields empty lists; present but the
 * wrong shape throws, same fail-fast as last_playlist. A too-long but
 * well-typed list loads truncated to the pin/recent caps. Old-form ids load
 * as their preference key (#9685). */
export function parseSpotifyLibrary(
	raw: unknown,
	storageKey: string,
	onMigrated?: () => void
): SpotifyLibraryPref {
	if (raw === undefined) return { pinned_ids: [], recent_ids: [], shrink_main_for_player: true };
	if (raw === null || typeof raw !== 'object') {
		throw new Error(
			`${storageKey}: malformed prefs blob (spotify_library must be an object) - ` +
				'clear the localStorage key to recover'
		);
	}
	const obj = raw as Partial<SpotifyLibraryPref>;
	const shrink = obj.shrink_main_for_player;
	if (shrink !== undefined && typeof shrink !== 'boolean') {
		throw new Error(
			`${storageKey}: malformed prefs blob (spotify_library.shrink_main_for_player must be a boolean) - ` +
				'clear the localStorage key to recover'
		);
	}
	return {
		shrink_main_for_player: shrink ?? true,
		pinned_ids: _parseSpotifyIdList(
			obj.pinned_ids,
			storageKey,
			'pinned_ids',
			SPOTIFY_PINNED_CAP,
			onMigrated
		),
		recent_ids: _parseSpotifyIdList(
			obj.recent_ids,
			storageKey,
			'recent_ids',
			SPOTIFY_RECENT_CAP,
			onMigrated
		)
	};
}

/** CMDK-9465: local-only Cmd K command picks for frecency ranking. */
export function parseCmdkCommandPicks(raw: unknown, storageKey: string): CommandPick[] {
	if (raw === undefined) return [];
	if (!Array.isArray(raw)) {
		throw new Error(
			`${storageKey}: malformed prefs blob (cmdk_command_picks must be an array of {key, weight, at}) - clear the localStorage key to recover`
		);
	}
	const out: CommandPick[] = [];
	const seen = new Set<string>();
	for (const entry of raw) {
		if (entry === null || typeof entry !== 'object') {
			throw new Error(
				`${storageKey}: malformed prefs blob (cmdk_command_picks must be an array of {key, weight, at}) - clear the localStorage key to recover`
			);
		}
		const obj = entry as Record<string, unknown>;
		if (typeof obj.key !== 'string' || obj.key.length === 0) {
			throw new Error(
				`${storageKey}: malformed prefs blob (cmdk_command_picks must be an array of {key, weight, at}) - clear the localStorage key to recover`
			);
		}
		if (typeof obj.weight !== 'number' || !Number.isFinite(obj.weight) || obj.weight < 0) {
			throw new Error(
				`${storageKey}: malformed prefs blob (cmdk_command_picks must be an array of {key, weight, at}) - clear the localStorage key to recover`
			);
		}
		if (typeof obj.at !== 'number' || !Number.isFinite(obj.at)) {
			throw new Error(
				`${storageKey}: malformed prefs blob (cmdk_command_picks must be an array of {key, weight, at}) - clear the localStorage key to recover`
			);
		}
		if (seen.has(obj.key)) continue;
		seen.add(obj.key);
		out.push({ key: obj.key, weight: obj.weight, at: obj.at });
	}
	return out.slice(0, PICKS_CAP);
}

export function parseVariantPicks(raw: unknown, storageKey: string): VariantPick[] {
	if (raw === undefined) return [];
	if (!Array.isArray(raw)) {
		throw new Error(
			`${storageKey}: malformed prefs blob (variant_picks must be an array) - clear the localStorage key to recover`
		);
	}
	const out: VariantPick[] = [];
	for (let i = 0; i < raw.length; i++) {
		const entry = raw[i];
		if (entry === null || typeof entry !== 'object' || Array.isArray(entry)) {
			throw new Error(
				`${storageKey}: variant_picks[${i}] must be an object with id, from, to, at, any_deck_playing - clear the localStorage key to recover`
			);
		}
		const obj = entry as Record<string, unknown>;
		if (typeof obj.id !== 'string' || obj.id.length === 0) {
			throw new Error(
				`${storageKey}: variant_picks[${i}].id must be a non-empty string - clear the localStorage key to recover`
			);
		}
		if (typeof obj.from !== 'string' || obj.from.length === 0) {
			throw new Error(
				`${storageKey}: variant_picks[${i}].from must be a non-empty string - clear the localStorage key to recover`
			);
		}
		if (typeof obj.to !== 'string' || obj.to.length === 0) {
			throw new Error(
				`${storageKey}: variant_picks[${i}].to must be a non-empty string - clear the localStorage key to recover`
			);
		}
		if (typeof obj.at !== 'string' || obj.at.length === 0) {
			throw new Error(
				`${storageKey}: variant_picks[${i}].at must be a string - clear the localStorage key to recover`
			);
		}
		if (typeof obj.any_deck_playing !== 'boolean') {
			throw new Error(
				`${storageKey}: variant_picks[${i}].any_deck_playing must be a boolean - clear the localStorage key to recover`
			);
		}
		out.push({
			id: obj.id,
			from: obj.from,
			to: obj.to,
			at: obj.at,
			any_deck_playing: obj.any_deck_playing
		});
	}
	return out.slice(-VARIANT_PICKS_CAP);
}

export function parseVariants(raw: unknown, storageKey: string): Record<string, string> {
	if (raw === undefined) return {};
	if (raw === null || typeof raw !== 'object' || Array.isArray(raw)) {
		throw new Error(
			`${storageKey}: malformed prefs blob (variants must be an object of strings) - clear the localStorage key to recover`
		);
	}
	const out: Record<string, string> = {};
	for (const [id, value] of Object.entries(raw as Record<string, unknown>)) {
		if (typeof value !== 'string') {
			throw new Error(
				`${storageKey}: malformed prefs blob (variants.${id} must be a string) - clear the localStorage key to recover`
			);
		}
		// Unknown ids are kept: a retired row must not brick prefs; a family that
		// registers after load is validated at read time by readVariant().
		if (isVariantSettingId(id)) {
			checkVariantValue(id, value, storageKey);
		}
		out[id] = value;
	}
	return out;
}
