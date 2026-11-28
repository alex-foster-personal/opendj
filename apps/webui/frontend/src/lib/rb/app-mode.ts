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
 */

import type { AppModeIconId } from './app-mode-icons';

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
	gain: string;
	lose: string;
	available: boolean;
	group: AppModeGroup;
}

export const APP_MODES: readonly AppMode[] = [
	{
		id: 'performance',
		label: 'Gig',
		href: '/performance',
		iconId: 'gig',
		gain: 'The full live surface: four decks with the full audio engine',
		lose: 'Highest RAM and CPU',
		available: true,
		group: 'performance'
	},
	{
		id: 'library-management',
		label: 'Practice',
		href: PRACTICE_HREF,
		iconId: 'gig',
		gain: 'The same live surface as Gig, for rehearsing: plays and captures are not counted as gigs',
		lose: 'Highest RAM and CPU, like Gig',
		available: true,
		group: 'performance'
	},
	{
		id: 'library',
		label: 'Library',
		href: '/',
		iconId: 'library',
		gain: 'Browse, search and manage: the most management features',
		lose: 'No decks, no workers; lowest RAM and CPU',
		available: true,
		group: 'library'
	},
	{
		id: 'music-player',
		label: 'Player',
		href: '/music-player',
		iconId: 'trackify',
		gain: 'Plays your own music without the heavy engine, with nice transitions: a Spotify alternative for your own library',
		lose: 'None of the expensive options: no mixer, no stems',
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
