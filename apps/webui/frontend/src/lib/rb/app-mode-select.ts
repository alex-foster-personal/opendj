/**
 * The one way to switch app mode: the top-bar dropdown and the start menu
 * both call `applyAppModeSelection` and then navigate to the mode's route
 * (the dropdown through its link's href, the start menu through goto), so a
 * mode opened from the menu is exactly a mode chosen in the dropdown.
 */
import { appModeForId, type AppModeId } from './app-mode';
import { markLibraryModeExit } from './library-mode-runtime';
import { setAppMode } from './prefs.svelte';

/** Record the choice: the Library exit marker and the stored ui-prefs mode. */
export function applyAppModeSelection(modeId: AppModeId): void {
	if (modeId === 'library') markLibraryModeExit();
	setAppMode(modeId);
}

/** Choose a mode and go to its route, as clicking its dropdown card does. */
export async function openAppMode(
	modeId: AppModeId,
	navigate: (href: string) => Promise<void> | void
): Promise<void> {
	applyAppModeSelection(modeId);
	await navigate(appModeForId(modeId).href);
}
