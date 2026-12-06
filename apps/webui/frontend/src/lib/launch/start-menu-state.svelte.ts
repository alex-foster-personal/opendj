/**
 * The start menu's one state (Mon 16 Nov 2026). It opens when the launch
 * screen lifts (unless ui-prefs `start_menu_skip` is on), and the menu's
 * keys, clicks and the agent `start_menu_choose` command all go through
 * `chooseStartMenuMode`, which calls the same mode switch as the top-bar
 * dropdown. While it is up the boot window stays protected: the sampler and
 * other heavy first-use work wait (bootSurfacesClear).
 */
import { openAppMode } from '$lib/rb/app-mode-select';
import { modeHrefIsCurrent, type AppModeId } from '$lib/rb/app-mode';
import { setStartMenuSkip, uiPrefs } from '$lib/rb/prefs.svelte';
import {
	bootSurfaceChanged,
	launch,
	onLaunchLifted,
	openLaunchModeGate,
	registerBootSurface
} from './launch-state.svelte';
import { isAppModeId, startMenuKey, START_MENU_ORDER } from './start-menu';

export const startMenu = $state({
	shown: false,
	highlighted: 'performance' as AppModeId,
	/** the last mode opened from the menu this page load, for agents */
	chosen: null as AppModeId | null
});

/** Set by the root layout (it owns SvelteKit's goto); unit tests import this
 * module through the UI mirror and the bus, where `$app/navigation` cannot load. */
let navigate: ((href: string) => Promise<void> | void) | null = null;

function _navigate(href: string): Promise<void> | void {
	if (navigate === null)
		throw new Error('start menu: installStartMenu() has not supplied navigation');
	return navigate(href);
}

/** Test seam: replace navigation. */
export function setStartMenuNavigateForTests(
	fn: ((href: string) => Promise<void> | void) | null
): void {
	navigate = fn;
}

registerBootSurface(() => startMenu.shown);

function _lastMode(): AppModeId {
	const id = uiPrefs.app_mode;
	return isAppModeId(id) ? id : 'performance';
}

/** Wire the menu to the launch screen: called once by the root layout. */
export function installStartMenu(
	currentPath: () => string,
	goTo: (href: string) => Promise<void> | void
): () => void {
	navigate = goTo;
	return onLaunchLifted(() => {
		if (!launch.enabled) return;
		if (uiPrefs.start_menu_skip) {
			const last = _lastMode();
			// RESCUE-17257: the skip pref chose the last mode; restore may start once its route is up.
			void openAppMode(last, (href) =>
				modeHrefIsCurrent(href, currentPath()) ? undefined : _navigate(href)
			).then(openLaunchModeGate);
			return;
		}
		startMenu.highlighted = _lastMode();
		startMenu.shown = true;
		bootSurfaceChanged();
	});
}

export function highlightStartMenuMode(mode: AppModeId): void {
	startMenu.highlighted = mode;
}

export type StartMenuChooseOutcome = { applied: true } | { applied: false; reason: 'not_showing' };

/** The one choose path: Enter, 1 to 4, a click and the agent command. */
export async function chooseStartMenuMode(
	mode: AppModeId,
	currentPath: string
): Promise<StartMenuChooseOutcome> {
	if (!startMenu.shown) return { applied: false, reason: 'not_showing' };
	startMenu.highlighted = mode;
	startMenu.chosen = mode;
	startMenu.shown = false;
	bootSurfaceChanged();
	await openAppMode(mode, (href) =>
		modeHrefIsCurrent(href, currentPath) ? undefined : _navigate(href)
	);
	// RESCUE-17257: only now, on the chosen mode's route, may restore load decks.
	openLaunchModeGate();
	return { applied: true };
}

/** One key on the menu; returns true when it was the menu's to handle. */
export function startMenuKeydown(key: string, currentPath: string): boolean {
	if (!startMenu.shown) return false;
	const result = startMenuKey(startMenu.highlighted, key);
	if (result.kind === 'highlight') {
		startMenu.highlighted = result.mode;
		return true;
	}
	if (result.kind === 'open') {
		void chooseStartMenuMode(result.mode, currentPath);
		return true;
	}
	return false;
}

/** The pref, through the same setter the Settings row uses. */
export function setStartMenuSkipPref(on: boolean): void {
	setStartMenuSkip(on);
}

/** UI mirror `start_menu` section. */
export function startMenuMirrorSnapshot(): Record<string, unknown> {
	return {
		shown: startMenu.shown,
		highlighted: startMenu.highlighted,
		order: [...START_MENU_ORDER],
		chosen: startMenu.chosen,
		skip_pref: uiPrefs.start_menu_skip
	};
}
