/**
 * PERFMODE-16526: the one light player instance. Library's preview bar and the
 * Gig handover both use it, so a track Gig hands over is the same playback the
 * library shows. It lives here, not in the library desk's module, so the Gig
 * route can hand over without loading the desk.
 */
import { fetchAudioArrayBuffer } from '$lib/rb/api-rb';
import { pushToast } from '$lib/stores.svelte';
import {
	createLibraryPreviewPlayer,
	type LibraryPreviewSnapshot
} from '$lib/library/library-preview-player';

export const libraryPreview: LibraryPreviewSnapshot = $state({
	stable_id: null,
	status: 'idle',
	position_ms: 0,
	duration_ms: 0,
	error: null
});

/** Owners that report the light player's errors themselves (Player's AutoPlay
 * toasts a skipped track); while any holds, a failure is not toasted twice. */
let _errorToastHolds = 0;

/** PERFMODE-16543: the caller reports failures itself until the release runs. */
export function holdLightPlayerErrorToasts(): () => void {
	_errorToastHolds += 1;
	let released = false;
	return () => {
		if (released) return;
		released = true;
		_errorToastHolds -= 1;
	};
}

export const lightPlayer = createLibraryPreviewPlayer({
	fetchAudio: fetchAudioArrayBuffer,
	createContext: () => new AudioContext({ latencyHint: 'playback' }),
	onchange: (next) => {
		const failed = next.status === 'error' && libraryPreview.status !== 'error';
		Object.assign(libraryPreview, next);
		if (failed && next.error !== null && _errorToastHolds === 0) pushToast(next.error, 'error');
	},
	setInterval: (fn, ms) => setInterval(fn, ms),
	clearInterval: (h) => clearInterval(h as ReturnType<typeof setInterval>),
	setTimeout: (fn, ms) => setTimeout(fn, ms),
	clearTimeout: (h) => clearTimeout(h as ReturnType<typeof setTimeout>)
});
