/**
 * TRACKDRAWER-16488: the library's in-place track detail drawer. Opening a
 * track's full record from the Crate Desk (the inspector's link, the Track
 * information overlay's link) shows it in a drawer over the library instead
 * of navigating to /track/[stable_id]: the library, its scroll, its
 * selection and the preview player all stay mounted, so the music keeps
 * playing and Back (or Esc) returns to exactly where the user was.
 *
 * Only the Crate Desk mounts the drawer. `trackDetailDrawerMounted()` tells
 * a link whether to open the drawer or to follow its href (Gig parks its
 * engine for /track, PERFMODE-16116, so the page stays correct there).
 *
 * Agents drive the same drawer through window.musicDjToolsTrackDetail.
 */

export const trackDetailDrawer = $state<{ stable_id: string | null }>({ stable_id: null });

let _hostCount = 0;
let _opener: HTMLElement | null = null;

export interface TrackDetailDrawerSnapshot {
	open: boolean;
	stable_id: string | null;
}

export interface TrackDetailBrowserIpc {
	readonly version: 1;
	open(stable_id: unknown): TrackDetailDrawerSnapshot;
	close(): TrackDetailDrawerSnapshot;
	query(): TrackDetailDrawerSnapshot;
}

declare global {
	interface Window {
		musicDjToolsTrackDetail?: TrackDetailBrowserIpc;
	}
}

export function trackDetailDrawerMounted(): boolean {
	return _hostCount > 0;
}

export function openTrackDetail(stableId: string): void {
	if (stableId.trim() === '') throw new Error('openTrackDetail: empty stable id');
	if (_hostCount === 0) throw new Error('openTrackDetail: no track detail drawer is mounted');
	const active = typeof document === 'undefined' ? null : document.activeElement;
	if (trackDetailDrawer.stable_id === null) {
		_opener = active instanceof HTMLElement ? active : null;
	}
	trackDetailDrawer.stable_id = stableId;
}

/** Close the drawer; focus goes back to whatever opened it. */
export function closeTrackDetail(): void {
	if (trackDetailDrawer.stable_id === null) return;
	trackDetailDrawer.stable_id = null;
	const opener = _opener;
	_opener = null;
	if (opener !== null && opener.isConnected) opener.focus({ preventScroll: true });
}

export function trackDetailSnapshot(): TrackDetailDrawerSnapshot {
	return { open: trackDetailDrawer.stable_id !== null, stable_id: trackDetailDrawer.stable_id };
}

/** A link's click: open in the drawer when one is mounted, else let the href navigate. */
export function openTrackDetailFromLink(event: MouseEvent, stableId: string): boolean {
	if (!trackDetailDrawerMounted()) return false;
	if (event.metaKey || event.ctrlKey || event.shiftKey || event.button !== 0) return false;
	event.preventDefault();
	openTrackDetail(stableId);
	return true;
}

/** The drawer host's mount: counts the host and installs the agent IPC. */
export function mountTrackDetailDrawer(): () => void {
	if (typeof window === 'undefined')
		throw new Error('Track detail drawer requires a browser window');
	if (window.musicDjToolsTrackDetail !== undefined) {
		throw new Error('Track detail IPC is already installed');
	}
	const ipc: TrackDetailBrowserIpc = Object.freeze({
		version: 1 as const,
		open(stable_id: unknown) {
			if (typeof stable_id !== 'string') throw new Error('open: stable_id must be a string');
			openTrackDetail(stable_id);
			return trackDetailSnapshot();
		},
		close() {
			closeTrackDetail();
			return trackDetailSnapshot();
		},
		query: trackDetailSnapshot
	});
	_hostCount += 1;
	window.musicDjToolsTrackDetail = ipc;
	return () => {
		_hostCount -= 1;
		trackDetailDrawer.stable_id = null;
		_opener = null;
		if (window.musicDjToolsTrackDetail !== ipc) {
			throw new Error('Track detail IPC ownership changed before cleanup');
		}
		delete window.musicDjToolsTrackDetail;
	};
}
