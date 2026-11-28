/**
 * Empty library search state: when an active text query and header filters
 * settle to zero visible rows, offer a single Clear filters control (not
 * vocals-filter guidance; that copy stays separate).
 */

export interface LibrarySearchFilterPrefs {
	remixes_filter: boolean;
	vocals_filter: boolean;
	available_offline_filter: boolean;
	library_key_filter: readonly string[];
	next_only_filter: boolean;
}

/** True when any library header filter the empty-state clear action resets is on. */
export function hasActiveLibrarySearchFilters(
	prefs: LibrarySearchFilterPrefs,
	hideBrokenForActivePane: boolean
): boolean {
	return (
		hideBrokenForActivePane ||
		prefs.next_only_filter ||
		prefs.remixes_filter ||
		prefs.vocals_filter ||
		prefs.available_offline_filter ||
		prefs.library_key_filter.length > 0
	);
}

export interface EmptySearchClearOfferInput {
	searchMode: 'filter' | 'find' | 'collection';
	loading: boolean;
	searching: boolean;
	searchFilterFallbackActive: boolean;
	visibleCount: number;
	searchError: string | null;
	searchText: string;
	hasActiveFilters: boolean;
	emptyMessage: string | null;
}

const VOCALS_EMPTY_PREFIX = 'No tracks with known vocals';

function isSearchZeroHitMessage(message: string): boolean {
	if (message === 'no tracks match the search') return true;
	if (message === 'no tracks match the selected keys') return true;
	if (message.startsWith('no remixes in this list')) return true;
	if (message.startsWith('next-only:')) return true;
	if (message.startsWith('all tracks in this list are broken links')) return true;
	return false;
}

/** Whether the track table should render the Clear filters recovery control. */
export function shouldOfferEmptySearchClearFilters(input: EmptySearchClearOfferInput): boolean {
	if (input.searchFilterFallbackActive) return false;
	if (input.loading || input.searching) return false;
	if (input.visibleCount > 0) return false;
	if (input.searchError !== null) return false;
	if (input.searchMode === 'find') return false;
	if (!input.hasActiveFilters) return false;
	if (input.searchText.trim() === '') return false;
	if (input.emptyMessage === null) return false;
	if (input.emptyMessage.startsWith(VOCALS_EMPTY_PREFIX)) return false;
	return isSearchZeroHitMessage(input.emptyMessage);
}
