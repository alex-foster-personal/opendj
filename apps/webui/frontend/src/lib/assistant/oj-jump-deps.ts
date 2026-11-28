/**
 * OJ3: the real moves behind runOjJump (oj-jump.ts). The page-bound moves (browser, track info)
 * come from performance-ipc's pageJumpDeps(); this file adds mode changes, navigation, the set
 * tab request and the existence check, none of which needs a page.
 */
import { API_BASE } from '$lib/api/base';
import { openAppMode } from '$lib/rb/app-mode-select';
import { modeHrefIsCurrent } from '$lib/rb/app-mode';
import { trackApiPath } from '$lib/rb/track-source';
import type { OjJumpDeps, OjJumpTarget } from './oj-jump';
import { requestOjSet } from './oj-set-request.svelte';

/** Set by the OJ door (AgentSidebarMount.svelte), which owns SvelteKit's goto on every route;
 * unit tests reach this module through the bus, where `$app/navigation` cannot load. */
let navigate: ((href: string) => Promise<void>) | null = null;

export function installOjNavigate(goTo: (href: string) => Promise<void>): () => void {
	navigate = goTo;
	return () => {
		if (navigate === goTo) navigate = null;
	};
}

function navigateInApp(href: string): Promise<void> {
	if (navigate === null)
		throw new Error('OJ cannot move the screen: its door has not supplied navigation');
	return navigate(href);
}

/** The window event the skill editor listens for; detail is `{ skill: string | null }`. */
export const OJ_SKILLS_OPEN_EVENT = 'opendj:skills-open';

function openSkills(skill: string | null): void {
	window.dispatchEvent(new CustomEvent(OJ_SKILLS_OPEN_EVENT, { detail: { skill } }));
}

export type PageJumpDeps = Pick<OjJumpDeps, 'selectPlaylist' | 'openTrackInfo' | 'openDeckInfo'>;

function targetPath(target: OjJumpTarget): string | null {
	const id = (value: string) => encodeURIComponent(value);
	switch (target.place) {
		case 'playlist':
			return `/api/v1/playlists/${id(target.playlist_id)}`;
		case 'set':
			return `/api/v1/playlists/${id(target.playlist_id)}/sets/${target.set_id}`;
		case 'track':
			// trackApiPath routes a USB stick id to its own route, never /api/v1/tracks/.
			return trackApiPath(target.stable_id);
		case 'deck':
		case 'mode':
		case 'skills':
			return null;
		default: {
			const _exhaustive: never = target;
			throw new Error(`unhandled place: ${JSON.stringify(_exhaustive)}`);
		}
	}
}

async function exists(target: OjJumpTarget): Promise<boolean> {
	const path = targetPath(target);
	if (path === null) return true;
	const response = await fetch(`${API_BASE}${path}`);
	if (response.status === 404) return false;
	if (!response.ok) throw new Error(`GET ${path} -> ${response.status}`);
	return true;
}

export function ojJumpDeps(page: PageJumpDeps): OjJumpDeps {
	return {
		...page,
		pathname: () => location.pathname + location.search,
		openMode: (mode) =>
			openAppMode(mode, (href) =>
				modeHrefIsCurrent(href, location.pathname + location.search)
					? undefined
					: navigateInApp(href)
			),
		navigate: async (href) => {
			await navigateInApp(href);
		},
		selectSet: requestOjSet,
		openSkills,
		exists
	};
}
