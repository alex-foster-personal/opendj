/** Reactive window height for compactDecksActive; one resize listener per page. */
import { compactDecksActive } from './compact-decks-auto';
import { uiPrefs } from './prefs.svelte';

let _windowHeightPx = $state(
	typeof window === 'undefined' ? Number.MAX_SAFE_INTEGER : window.innerHeight
);

if (typeof window !== 'undefined') {
	window.addEventListener('resize', () => {
		_windowHeightPx = window.innerHeight;
	});
}

export function isCompactDecksActive(): boolean {
	return compactDecksActive(uiPrefs.compact_decks, _windowHeightPx);
}
