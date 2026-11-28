/**
 * LIBUX-02 / LIBUX-11716: four-deck view goes compact on its own when the window
 * is too short for full decks plus library rows. At 1280x800 the full deck floor
 * (497px) left the library 0 rows; compact (452px) leaves room for the 3-row floor.
 */

/** Windows shorter than this get compact decks even with the setting off. */
export const AUTO_COMPACT_DECKS_BELOW_HEIGHT_PX = 850;

export function compactDecksActive(settingOn: boolean, windowHeightPx: number): boolean {
	if (!Number.isFinite(windowHeightPx)) {
		throw new TypeError('compactDecksActive: window height must be a finite number');
	}
	return settingOn || windowHeightPx < AUTO_COMPACT_DECKS_BELOW_HEIGHT_PX;
}
