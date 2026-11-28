/**
 * Library mode keeps the track details (inspector) and OJ's panel open together.
 * OJ's full panel is a fixed dock on the right edge; the Library desk gives up that width
 * instead of sitting under it, so the details column stays visible beside OJ. When the room
 * left would squeeze the track list under its minimum, the details move under the list.
 */

/** The narrowest the track list may get while the details sit beside it. */
export const LIBRARY_LIST_MIN_PX = 560;
/** The details column's fixed width (CrateDeskView's grid). */
export const LIBRARY_INSPECTOR_PX = 300;

export type LibraryDeskArrangement = 'columns' | 'stacked';

/**
 * Two columns while the track list keeps its minimum beside the details, else details under
 * the list. `listInsetPx` is what the browser spends left of the list (rail and playlist tree).
 */
export function libraryDeskArrangement(
	deskWidthPx: number,
	listInsetPx: number
): LibraryDeskArrangement {
	const listWidthBesideDetails = deskWidthPx - listInsetPx - LIBRARY_INSPECTOR_PX;
	return listWidthBesideDetails >= LIBRARY_LIST_MIN_PX ? 'columns' : 'stacked';
}
