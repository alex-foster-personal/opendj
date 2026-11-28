/** Session addresses share the existing read-only History collection pane. */
import type { PlaylistNode } from '$lib/rb/library-types';
import type { HistorySessionAddress, HistorySessionSummary } from './history-api';

export type { HistorySessionAddress } from './history-api';

function validSetId(id: string): boolean {
	return id.trim() !== '' && id !== '.' && id !== '..' && !/[<>:"/\\|?*\u0000-\u001f]/.test(id);
}

/** Canonical, once-encoded pane address, also accepted by browser_select_playlist. */
export function historySessionId(address: HistorySessionAddress): string {
	if (address.source === 'current') return 'history-session:current';
	if (!validSetId(address.session_id)) throw new Error('history: invalid recorded session id');
	return `history-session:set:${encodeURIComponent(address.session_id)}`;
}

export function historySessionAddress(id: string | null): HistorySessionAddress | null {
	if (id === 'history-session:current') return { source: 'current' };
	if (!id?.startsWith('history-session:set:')) return null;
	try {
		const session_id = decodeURIComponent(id.slice('history-session:set:'.length));
		if (!validSetId(session_id)) return null;
		const address = { source: 'set' as const, session_id };
		return historySessionId(address) === id ? address : null;
	} catch {
		return null;
	}
}

export function historySessionLabel(summary: HistorySessionSummary): string {
	if (summary.source === 'current')
		return summary.expired ? 'Current session (expired)' : 'Current session';
	return summary.started_at === null
		? `Recorded session ${summary.session_id}`
		: `Session ${new Date(summary.started_at).toLocaleString(undefined, { dateStyle: 'medium', timeStyle: 'short' })}`;
}

export function historySessionNode(
	address: HistorySessionAddress,
	trackCount = 0,
	name = address.source === 'current' ? 'Current session' : `Recorded session ${address.session_id}`
): PlaylistNode {
	return {
		playlist_id: historySessionId(address),
		name,
		track_count: trackCount,
		broken_count: 0,
		kind: 'history',
		children: []
	};
}
