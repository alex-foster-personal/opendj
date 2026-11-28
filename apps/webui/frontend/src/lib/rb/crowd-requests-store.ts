/**
 * Crowd requests polling store for the performance page (issue #15753,
 * parent #10447, epic #10431). Plain TS, no runes: every effect (fetch,
 * timers, page visibility) is injected so a panel can render from the
 * snapshot and a unit test can drive it with fakes.
 *
 * Cadence: GET /api/v1/requests?status=new every OPEN_POLL_MS while the
 * panel is open, every CLOSED_POLL_MS (badge only) while it is closed, and
 * nothing while the page is hidden. At most one timer exists at a time.
 * dismiss/markLoaded POST once per id and drop the row only after the
 * call resolves; a failure keeps the row and names it in `error`.
 */

export type CrowdRequestRow = {
	id: string;
	created_at: string;
	kind: string;
	stable_id: string | null;
	text: string | null;
	requester_name: string;
	requester_key: string;
	votes: number;
	status: string;
	status_at: string;
	title: string;
	artist: string;
};

export type CrowdRequestsSnapshot = Readonly<{
	requests: readonly CrowdRequestRow[];
	badge: number;
	error: string | null;
}>;

export type CrowdRequestsDeps = {
	fetchJson: (path: string, init?: { method: 'GET' | 'POST' }) => Promise<unknown>;
	setTimer: (fn: () => void, ms: number) => unknown;
	clearTimer: (handle: unknown) => void;
	isHidden: () => boolean;
};

export type CrowdRequestsStore = {
	open(): void;
	close(): void;
	visibilityChanged(): void;
	stop(): void;
	dismiss(id: string): Promise<void>;
	markLoaded(id: string): Promise<void>;
	snapshot(): CrowdRequestsSnapshot;
	subscribe(listener: (snapshot: CrowdRequestsSnapshot) => void): () => void;
};

type CrowdRequestAction = 'dismiss' | 'loaded';

export const CROWD_REQUESTS_PATH = '/api/v1/requests';
export const OPEN_POLL_MS = 2000;
export const CLOSED_POLL_MS = 10000;

//-----------------------------------------------------------------------------

function _errorMessage(err: unknown): string {
	return err instanceof Error ? err.message : String(err);
}

function _parseRequests(body: unknown): CrowdRequestRow[] {
	const requests = (body as { requests?: unknown } | null)?.requests;
	if (!Array.isArray(requests)) {
		throw new Error('response has no requests array');
	}
	return requests as CrowdRequestRow[];
}

//-----------------------------------------------------------------------------

export function createCrowdRequestsStore(deps: CrowdRequestsDeps): CrowdRequestsStore {
	let isOpen = false;
	let stopped = false;
	let polling = false;
	let timer: unknown = null;
	let requests: CrowdRequestRow[] = [];
	let error: string | null = null;
	const inFlight = new Set<string>();
	const listeners = new Set<(snapshot: CrowdRequestsSnapshot) => void>();

	function snapshot(): CrowdRequestsSnapshot {
		return Object.freeze({ requests: Object.freeze([...requests]), badge: requests.length, error });
	}

	function _notify(): void {
		const current = snapshot();
		for (const listener of listeners) listener(current);
	}

	function _clearTimer(): void {
		if (timer === null) return;
		deps.clearTimer(timer);
		timer = null;
	}

	function _schedule(): void {
		_clearTimer();
		if (stopped || polling || deps.isHidden()) return;
		timer = deps.setTimer(
			() => {
				timer = null;
				void _poll();
			},
			isOpen ? OPEN_POLL_MS : CLOSED_POLL_MS
		);
	}

	async function _poll(): Promise<void> {
		if (stopped || polling || deps.isHidden()) return;
		_clearTimer();
		polling = true;
		try {
			const body = await deps.fetchJson(`${CROWD_REQUESTS_PATH}?status=new`, { method: 'GET' });
			requests = _parseRequests(body);
			error = null;
		} catch (err) {
			error = `crowd requests poll failed: ${_errorMessage(err)}`;
		} finally {
			polling = false;
			_notify();
			_schedule();
		}
	}

	async function _postAction(id: string, action: CrowdRequestAction): Promise<void> {
		if (inFlight.has(id)) return;
		inFlight.add(id);
		try {
			await deps.fetchJson(`${CROWD_REQUESTS_PATH}/${encodeURIComponent(id)}:${action}`, {
				method: 'POST'
			});
			requests = requests.filter((row) => row.id !== id);
			error = null;
		} catch (err) {
			error = `crowd request ${id} ${action} failed: ${_errorMessage(err)}`;
		} finally {
			inFlight.delete(id);
			_notify();
		}
	}

	return {
		open() {
			stopped = false;
			isOpen = true;
			void _poll();
		},
		close() {
			isOpen = false;
			_schedule();
		},
		visibilityChanged() {
			if (deps.isHidden()) {
				_clearTimer();
				return;
			}
			void _poll();
		},
		stop() {
			stopped = true;
			_clearTimer();
		},
		dismiss: (id) => _postAction(id, 'dismiss'),
		markLoaded: (id) => _postAction(id, 'loaded'),
		snapshot,
		subscribe(listener) {
			listeners.add(listener);
			return () => listeners.delete(listener);
		}
	};
}
