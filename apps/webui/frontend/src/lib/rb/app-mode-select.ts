/**
 * The one way to switch app mode: the top-bar dropdown and the start menu
 * both call `applyAppModeSelection` and then navigate to the mode's route
 * (the dropdown through its link's href, the start menu through goto), so a
 * mode opened from the menu is exactly a mode chosen in the dropdown.
 */
import { appModeForId, type AppModeId } from './app-mode';
import { markLibraryModeExit } from './library-mode-runtime';
import { setAppMode } from './prefs.svelte';
import { hydrateFirstUseStems, releaseHeldStemsForFirstUse } from './stem-decode-policy';

/** Record the choice: the Library exit marker and the stored ui-prefs mode. Choosing Gig
 * builds the stems Practice left waiting for their first use; choosing Practice lets go of
 * the neutral stems Gig held built (PERFMODE-17229). */
export function applyAppModeSelection(modeId: AppModeId): void {
	if (modeId === 'library') markLibraryModeExit();
	if (modeId === 'performance') hydrateFirstUseStems();
	if (modeId === 'library-management') releaseHeldStemsForFirstUse();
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
