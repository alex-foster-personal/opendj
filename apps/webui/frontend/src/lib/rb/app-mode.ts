/**
 * PERFMODE-07 / PERFMODE-13 app-mode selector contract.
 *
 * `/performance` remains the rekordbox Performance-mode UI route. The chooser
 * label for that route is Gig (issue #2039). Route rename is out of scope.
 * Mon 16 Nov 2026 (owner): `library-management` reads Practice (was Prep) and
 * `music-player` reads Player (was Trackify); ids, routes and icon ids are
 * unchanged because they are stored in ui-prefs.
 *
 * A mode transition is a same-origin route, rather than private component
 * state. That makes the human menu and an agent's HTTP navigation identical.
 *
 * PERFMODE-13 (#2699) advertises four selectable modes with gain/lose copy.
 * Removed app_mode.show_unbuildable in #2699; all modes advertised.
 *
 * v1 (issue #2041) adds per-mode feature-flag maps: performance keeps
 * usb.export and local_stems.executor in-scope; other modes are empty.
 * Maps cannot set APP_MODES.available.
 *
 * PERFMODE-16456 (owner, Fri 20 Nov 2026): Practice is a performance mode, not
 * prep. Gig and Practice share the one /performance surface and differ only in
 * config: Practice is `/performance?context=practice`, its plays do not count
 * and it does not stamp the last gig. The id stays `library-management`
 * because it is stored in ui-prefs.
 *
 * MODES-SAT5 (owner, Sat 5 Dec 2026): the modes are listed Practice, Gig,
 * Library, Player everywhere, with one line of copy each, and the separate
 * Prep | Gig posture toggle is gone: each mode carries its posture (Practice and
 * Gig run Gig's caps, Library and Player Prep's) and the shell applies it.
 */

import type { AppModeIconId } from './app-mode-icons';
import type { AppPosture } from './app-posture';

export type AppModeId = 'performance' | 'library-management' | 'library' | 'music-player';

/** Gig and Practice are both the performance surface; the start menu groups them. */
export type AppModeGroup = 'performance' | 'library';

export type PerformanceContext = 'gig' | 'practice';

export const PERFORMANCE_CONTEXT_PARAM = 'context';
export const PRACTICE_HREF = `/performance?${PERFORMANCE_CONTEXT_PARAM}=practice`;

export interface AppMode {
	id: AppModeId;
	label: string;
	href: string;
	iconId: AppModeIconId;
	/** The mode's one line of copy (MODES-SAT5: one concise line, no second grey line). */
	gain: string;
	/** The resource posture the mode runs in: it follows the mode (MODES-SAT5). */
	posture: AppPosture;
	available: boolean;
	group: AppModeGroup;
}

/**
 * MODES-SAT5 (the maintainer, Sat 5 Dec 2026): "Practice - Gig - Library - Player is the
 * right order", everywhere the modes are listed. The copy is his, one line each.
 */
export const APP_MODES: readonly AppMode[] = [
	{
		id: 'library-management',
		label: 'Practice',
		href: PRACTICE_HREF,
		iconId: 'practice',
		gain: 'Mac-first DJing, or ask OJ (or your Claude) to throw a set together and play it to you. Play counts not affected.',
		posture: 'gig',
		available: true,
		group: 'performance'
	},
	{
		id: 'performance',
		label: 'Gig',
		href: '/performance',
		iconId: 'gig',
		gain: 'Prioritises reliability, guards against crashes, records your set by default.',
		posture: 'gig',
		available: true,
		group: 'performance'
	},
	{
		id: 'library',
		label: 'Library',
		href: '/',
		iconId: 'library',
		gain: 'Browse, tag and manage your music, light on your Mac.',
		posture: 'prep',
		available: true,
		group: 'library'
	},
	{
		id: 'music-player',
		label: 'Player',
		href: '/music-player',
		iconId: 'trackify',
		gain: 'Play your music, without slowing down your Mac.',
		posture: 'prep',
		available: true,
		group: 'library'
	}
];

export const APP_MODE_FEATURE_FLAG_IDS: Readonly<Record<AppModeId, readonly string[]>> = {
	performance: ['usb.export', 'local_stems.executor'],
	'library-management': [],
	library: [],
	'music-player': []
};

export const LOCAL_STEMS_EXECUTOR_FLAG_ID = 'local_stems.executor';

export function modeFeatureEnabled(modeId: AppModeId, flagId: string): boolean {
	const known = new Set<string>();
	for (const ids of Object.values(APP_MODE_FEATURE_FLAG_IDS)) {
		for (const id of ids) known.add(id);
	}
	if (!known.has(flagId)) {
		throw new Error(
			`undeclared feature flag ${flagId}: ` +
				'add a FlagDef to apps/feature_flags/store.FLAGS before reading it.'
		);
	}
	return APP_MODE_FEATURE_FLAG_IDS[modeId].includes(flagId);
}

/** Issue #12949: `/library` is a stable alias for the Crate Desk at `/`. */
const MODE_ROUTE_ALIASES: Readonly<Record<string, string>> = { '/library': '/' };

/** Which config the /performance surface runs in: `?context=practice` is Practice, anything else Gig. */
export function performanceContextFromSearch(search: string | URLSearchParams): PerformanceContext {
	const params = typeof search === 'string' ? new URLSearchParams(search) : search;
	return params.get(PERFORMANCE_CONTEXT_PARAM) === 'practice' ? 'practice' : 'gig';
}

function _pathOf(href: string): string {
	const query = href.indexOf('?');
	return query < 0 ? href : href.slice(0, query);
}

/**
 * True when `location` (pathname plus search) already shows `href`, so a mode
 * switch needs no navigation. The search counts: Practice and Gig are both
 * /performance and differ only by `?context=practice`.
 */
export function modeHrefIsCurrent(href: string, location: string): boolean {
	return href === location;
}

export function isAppModeRoute(pathname: string): boolean {
	const path = MODE_ROUTE_ALIASES[pathname] ?? pathname;
	return APP_MODES.some((candidate) => _pathOf(candidate.href) === path);
}

/** The mode a location shows; `search` tells Practice from Gig on /performance. */
export function appModeForPath(pathname: string, search: string | URLSearchParams = ''): AppMode {
	const path = MODE_ROUTE_ALIASES[pathname] ?? pathname;
	if (path === '/performance') {
		return appModeForId(
			performanceContextFromSearch(search) === 'practice' ? 'library-management' : 'performance'
		);
	}
	const mode = APP_MODES.find((candidate) => candidate.href === path);
	if (mode === undefined) {
		throw new Error(`app mode has no route for pathname: ${pathname}`);
	}
	return mode;
}

/**
 * WEBUI-ADMIN-01: the mode a top bar shows. Backstage pages (Dedup, Sessions,
 * CloudSync, Prep...) are Library's More pages, so they read Library.
 */
export function shellModeForPath(pathname: string, search: string | URLSearchParams = ''): AppMode {
	return isAppModeRoute(pathname) ? appModeForPath(pathname, search) : appModeForId('library');
}

export function appModeForId(id: AppModeId): AppMode {
	const mode = APP_MODES.find((candidate) => candidate.id === id);
	if (mode === undefined) throw new Error(`unknown app mode id: ${String(id)}`);
	return mode;
}
