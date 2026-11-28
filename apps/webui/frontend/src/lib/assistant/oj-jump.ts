/**
 * OJ3: take me there. The place a jump names, one parser for every surface (the `view_open` bus
 * order, OJ's `view_open` tool result, a reply button), and the runner that moves the screen.
 *
 * The runner works from any mode: the OJ panel lives on every route, so a jump OJ makes from
 * Practice opens Library first and then the playlist. Pure: every move goes through `OjJumpDeps`
 * (oj-jump-deps.ts wires the real ones), so tests run the same plan with fakes.
 */
import { isAppModeId } from '$lib/launch/start-menu';
import { appModeForPath, isAppModeRoute, type AppModeId } from '$lib/rb/app-mode';
import type { DeckId } from '$lib/rb/deck-slots';

export const OJ_JUMP_PLACES = ['playlist', 'set', 'track', 'deck', 'mode', 'skills'] as const;
export type OjJumpPlace = (typeof OJ_JUMP_PLACES)[number];

export type OjJumpTarget =
	| { place: 'playlist'; playlist_id: string }
	| { place: 'set'; playlist_id: string; set_id: number }
	| { place: 'track'; stable_id: string }
	| { place: 'deck'; deck: DeckId }
	| { place: 'mode'; mode: AppModeId }
	| { place: 'skills'; skill?: string };

/** The keys each place takes, in the order apps/engine_core/assistant/oj_tools/places.py lists them. */
const PLACE_KEYS: Record<OjJumpPlace, readonly string[]> = {
	playlist: ['playlist_id'],
	set: ['playlist_id', 'set_id'],
	track: ['stable_id'],
	deck: ['deck'],
	mode: ['mode'],
	skills: ['skill']
};
const DECKS = [1, 2, 3, 4];
/** Modes whose page carries the library browser, so a playlist opens in place. */
const BROWSER_MODES: readonly AppModeId[] = ['performance', 'library-management', 'library'];
const GONE: Record<'playlist' | 'set' | 'track', string> = {
	playlist: 'That playlist is gone.',
	set: 'That set is gone.',
	track: 'That track is gone.'
};

export type OjJumpOutcome =
	{ ok: true } | { ok: false; reason: 'gone' | 'failed'; message: string };

export interface OjJumpDeps {
	pathname: () => string;
	openMode: (mode: AppModeId) => Promise<void>;
	navigate: (href: string) => Promise<void>;
	/** Put a playlist in the browser on screen; waits for the browser after a mode change. */
	selectPlaylist: (playlistId: string) => Promise<void>;
	/** Ask the playlist's set tabs to pick this set. */
	selectSet: (playlistId: string, setId: number) => void;
	/** Gig only: the Track info overlay for a library track. */
	openTrackInfo: (stableId: string) => void;
	/** Gig only: that deck's track info, when it holds a track. */
	openDeckInfo: (deck: DeckId) => void;
	/** Open the skill editor, on one skill or (null) on its list; the editor itself listens. */
	openSkills: (skill: string | null) => void;
	/** False when the playlist, set or track no longer exists. */
	exists: (target: OjJumpTarget) => Promise<boolean>;
}

//----- parse

function text(record: Record<string, unknown>, key: string): string {
	const value = record[key];
	if (typeof value !== 'string' || value.trim() === '')
		throw new TypeError(`view_open ${key} must be a non-empty string`);
	return value;
}

function whole(record: Record<string, unknown>, key: string, allowed?: readonly number[]): number {
	const value = record[key];
	if (
		typeof value !== 'number' ||
		!Number.isInteger(value) ||
		value < 1 ||
		(allowed && !allowed.includes(value))
	)
		throw new TypeError(
			`view_open ${key} must be ${allowed ? allowed.join('|') : 'a whole number from 1'}, got ${String(value)}`
		);
	return value;
}

/**
 * The place `record` names, every key checked. `ignore` lists extra keys a source may carry
 * (the tool result's `name`); any other key, or a missing one, throws TypeError.
 */
export function parseOjJumpTarget(
	record: Record<string, unknown>,
	options: { ignore?: readonly string[] } = {}
): OjJumpTarget {
	const place = record.place;
	if (!OJ_JUMP_PLACES.includes(place as OjJumpPlace))
		throw new TypeError(
			`view_open place must be one of ${OJ_JUMP_PLACES.join('|')}, got ${String(place)}`
		);
	const kind = place as OjJumpPlace;
	const allowed = new Set(['type', 'place', ...PLACE_KEYS[kind], ...(options.ignore ?? [])]);
	const extra = Object.keys(record).filter((key) => !allowed.has(key) && record[key] !== undefined);
	if (extra.length > 0)
		throw new TypeError(`view_open place ${kind} does not take ${extra.join(', ')}`);
	switch (kind) {
		case 'playlist':
			return { place: kind, playlist_id: text(record, 'playlist_id') };
		case 'set':
			return {
				place: kind,
				playlist_id: text(record, 'playlist_id'),
				set_id: whole(record, 'set_id')
			};
		case 'track':
			return { place: kind, stable_id: text(record, 'stable_id') };
		case 'deck':
			return { place: kind, deck: whole(record, 'deck', DECKS) as DeckId };
		case 'mode': {
			if (!isAppModeId(record.mode))
				throw new TypeError(`view_open mode must be an app mode id, got ${String(record.mode)}`);
			return { place: kind, mode: record.mode };
		}
		case 'skills':
			// The only optional key: no skill opens the editor on its list.
			return record.skill === undefined
				? { place: kind }
				: { place: kind, skill: text(record, 'skill') };
		default: {
			const _exhaustive: never = kind;
			throw new TypeError(`unhandled place: ${String(_exhaustive)}`);
		}
	}
}

/** The place a finished `view_open` call moved to, or null when it offered a button instead. */
export function jumpFromToolResult(call: { name: string }, result: unknown): OjJumpTarget | null {
	if (call.name !== 'view_open' || typeof result !== 'object' || result === null) return null;
	const { place, jumped } = result as { place?: unknown; jumped?: unknown };
	if (jumped !== true || typeof place !== 'object' || place === null) return null;
	return parseOjJumpTarget(place as Record<string, unknown>, { ignore: ['name'] });
}

//----- run

/** `location` is a pathname with an optional `?search`, which tells Practice from Gig. */
function currentMode(location: string): AppModeId | null {
	const [pathname, search = ''] = location.split('?', 2);
	return isAppModeRoute(pathname) ? appModeForPath(pathname, search).id : null;
}

async function toMode(mode: AppModeId, deps: OjJumpDeps): Promise<void> {
	if (currentMode(deps.pathname()) !== mode) await deps.openMode(mode);
}

function onPerformanceSurface(deps: OjJumpDeps): boolean {
	const mode = currentMode(deps.pathname());
	return mode === 'performance' || mode === 'library-management';
}

async function toBrowser(playlistId: string, deps: OjJumpDeps): Promise<void> {
	const mode = currentMode(deps.pathname());
	if (mode === null || !BROWSER_MODES.includes(mode)) await deps.openMode('library');
	await deps.selectPlaylist(playlistId);
}

async function move(target: OjJumpTarget, deps: OjJumpDeps): Promise<void> {
	switch (target.place) {
		case 'playlist':
			return toBrowser(target.playlist_id, deps);
		case 'set':
			await toBrowser(target.playlist_id, deps);
			return deps.selectSet(target.playlist_id, target.set_id);
		case 'track':
			if (onPerformanceSurface(deps)) return deps.openTrackInfo(target.stable_id);
			return deps.navigate(`/track/${encodeURIComponent(target.stable_id)}`);
		case 'deck':
			// Gig and Practice share the decks (PERFMODE-16456): stay in whichever is open.
			if (!onPerformanceSurface(deps)) await toMode('performance', deps);
			return deps.openDeckInfo(target.deck);
		case 'mode':
			return toMode(target.mode, deps);
		case 'skills':
			return deps.openSkills(target.skill ?? null);
		default: {
			const _exhaustive: never = target;
			throw new Error(`unhandled place: ${JSON.stringify(_exhaustive)}`);
		}
	}
}

/** Move the screen to `target`; a gone target or a failed move comes back as an outcome, never thrown. */
export async function runOjJump(target: OjJumpTarget, deps: OjJumpDeps): Promise<OjJumpOutcome> {
	try {
		if (target.place === 'playlist' || target.place === 'set' || target.place === 'track') {
			if (!(await deps.exists(target)))
				return { ok: false, reason: 'gone', message: GONE[target.place] };
		}
		await move(target, deps);
		return { ok: true };
	} catch (error: unknown) {
		return {
			ok: false,
			reason: 'failed',
			message: error instanceof Error ? error.message : String(error)
		};
	}
}
