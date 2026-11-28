// Issue #15610 (R-FOLD-1, R-FOLD-2): folder expand and pin rules, pure.
// Clicking a folder selects its All and expands it; that expansion is
// transient and collapses when the user goes to a list outside the folder.
// The chevron pins a folder open or closed (the `playlist_folder_pins`
// ui-pref) and never changes the selection. The sidebar wiring child of
// #15601 calls these and stores `pins`.

export interface FolderExpandState {
	/** Folders opened by a click, not pinned; collapse on navigation away. */
	expanded: readonly string[];
	/** Folder id to pinned open (true) or closed (false); absent = not pinned. */
	pins: Readonly<Record<string, boolean>>;
}

export interface FolderExpandStep {
	state: FolderExpandState;
	selected: string;
}

export const EMPTY_FOLDER_EXPAND: FolderExpandState = { expanded: [], pins: {} };

/** A pin wins over the transient expansion. */
export function isExpanded(state: FolderExpandState, folderId: string): boolean {
	return state.pins[folderId] ?? state.expanded.includes(folderId);
}

/** R-FOLD-1: a folder click selects the folder's All and expands the folder. */
export function clickFolder(
	state: FolderExpandState,
	folderId: string,
	allId: string
): FolderExpandStep {
	const expanded = state.expanded.includes(folderId)
		? state.expanded
		: [...state.expanded, folderId];
	return { state: { ...state, expanded }, selected: allId };
}

/** R-FOLD-2: going to `playlistId` collapses every transient folder that is
 * not one of its ancestors (`parentOf` gives a list's parent, null at the root). */
export function navigateTo(
	state: FolderExpandState,
	playlistId: string,
	parentOf: (id: string) => string | null | undefined
): FolderExpandStep {
	const ancestors = new Set<string>();
	let parent = parentOf(playlistId) ?? null;
	while (parent !== null && !ancestors.has(parent)) {
		ancestors.add(parent);
		parent = parentOf(parent) ?? null;
	}
	const expanded = state.expanded.filter((id) => ancestors.has(id));
	return { state: { ...state, expanded }, selected: playlistId };
}

/** R-FOLD-2: the chevron pins the folder to the opposite of what shows now
 * and leaves the selection as it is. */
export function toggleChevron(
	state: FolderExpandState,
	folderId: string,
	selected: string
): FolderExpandStep {
	const pins = { ...state.pins, [folderId]: !isExpanded(state, folderId) };
	return { state: { ...state, pins }, selected };
}

/** Creating a list inside a folder pins that folder open (the caller saves
 * the pins), so the new row shows, its rename starts, and the folder stays
 * open until the user closes it, as Finder and rekordbox do. A transient
 * opening would collapse on the next navigation and hide the new list. */
export function openForNewChild(state: FolderExpandState, folderId: string): FolderExpandState {
	if (state.pins[folderId] === true) return state;
	return { ...state, pins: { ...state.pins, [folderId]: true } };
}
