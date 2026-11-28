/**
 * LINK-24..26 PEER decks, live half: polls this engine's peer proxy
 * (`GET /api/v1/b2b/peer/now-playing`, which fetches the other laptop
 * server-side) at about 3 Hz while the PEER row is mounted, and fetches each
 * track's overview once (`?with_overview=1`) when the server names a hash the
 * page does not hold. Pure decisions live in `b2b-peer.ts`.
 *
 * Fails closed: a failed poll keeps the last answer only as a stale record (the
 * row greys it out once the engine's liveness verdict lapses, LINKROLE-02) and names the reason.
 */
import { API_BASE } from '$lib/api/base';
import {
	PEER_OVERVIEW_RETRY_MS,
	PEER_POLL_IDLE_MS,
	PEER_POLL_MS,
	decksNeedingOverview,
	livenessOf,
	peerMirror,
	peerReasonFor,
	readdressOf,
	type PeerOverview,
	type PeerProxyAnswer,
	type PeerStoreView
} from './b2b-peer';
import { registerPeerMirror } from './b2b-peer-registry';

const PROXY_PATH = '/api/v1/b2b/peer/now-playing';

export const peerDecks: PeerStoreView = $state({
	reason: 'not_started',
	message: null,
	peerUrl: null,
	answer: null,
	receivedAtMs: null,
	rttMs: null,
	readdress: null,
	liveness: null,
	livenessAtMs: null,
	peerBuild: null
});

/** Overviews by stable_id. A Map is never deep-proxied, so the arrays stay plain. */
export const peerOverviews: { byId: ReadonlyMap<string, PeerOverview> } = $state({
	byId: new Map()
});

let _timer: ReturnType<typeof setTimeout> | null = null;
let _running = false;
/** B2BDECKS-01: the PEER row and the THEIR DECKS tab both read this store; polling stops with the last reader. */
let _readers = 0;
let _unregisterMirror: (() => void) | null = null;
let _overviewInFlight = false;
let _overviewFailedAtMs = -Infinity;

function _heldHashes(): Map<string, string> {
	const held = new Map<string, string>();
	for (const [id, ov] of peerOverviews.byId) held.set(id, ov.hash);
	return held;
}

async function _fetch(withOverview: boolean): Promise<PeerProxyAnswer> {
	const response = await fetch(`${API_BASE}${PROXY_PATH}?with_overview=${withOverview ? 1 : 0}`, {
		cache: 'no-store'
	});
	if (!response.ok) {
		let code: string | null = null;
		let detail: unknown = null;
		let message = `HTTP ${response.status}`;
		try {
			const body = await response.json();
			detail = body?.detail;
			if (detail && typeof detail === 'object') {
				const fields = detail as Record<string, unknown>;
				code = typeof fields.code === 'string' ? fields.code : null;
				message = typeof fields.message === 'string' ? fields.message : message;
			} else if (typeof detail === 'string') {
				message = detail;
			}
		} catch {
			// a non-JSON error body keeps the HTTP status as the message
		}
		throw Object.assign(new Error(message), { status: response.status, code, detail });
	}
	return (await response.json()) as PeerProxyAnswer;
}

function _accept(answer: PeerProxyAnswer): void {
	peerDecks.answer = answer.peer;
	peerDecks.peerUrl = answer.peer_url;
	peerDecks.rttMs = answer.rtt_ms;
	peerDecks.receivedAtMs = performance.now();
	peerDecks.liveness = answer.liveness;
	peerDecks.livenessAtMs = peerDecks.receivedAtMs;
	peerDecks.peerBuild = answer.peer_build ?? null;
	peerDecks.reason = null;
	peerDecks.message = null;
	peerDecks.readdress = readdressOf(answer);
	const next = new Map(peerOverviews.byId);
	let changed = false;
	for (const deck of answer.peer.decks) {
		if (deck.overview !== null) {
			next.set(deck.stable_id, deck.overview);
			changed = true;
		}
	}
	if (changed) peerOverviews.byId = next;
}

async function _maybeFetchOverview(): Promise<void> {
	const answer = peerDecks.answer;
	if (answer === null || _overviewInFlight) return;
	if (performance.now() - _overviewFailedAtMs < PEER_OVERVIEW_RETRY_MS) return;
	if (decksNeedingOverview(answer.decks, _heldHashes()).length === 0) return;
	_overviewInFlight = true;
	try {
		const full = await _fetch(true);
		if (!_running) return;
		_accept(full);
		if (full.peer.decks.some((d) => d.overview === null)) _overviewFailedAtMs = performance.now();
	} catch {
		_overviewFailedAtMs = performance.now();
	} finally {
		_overviewInFlight = false;
	}
}

async function _poll(): Promise<void> {
	let delay = PEER_POLL_MS;
	try {
		_accept(await _fetch(false));
		void _maybeFetchOverview();
	} catch (error) {
		const status = (error as { status?: number }).status ?? 0;
		const code = (error as { code?: string | null }).code ?? null;
		peerDecks.reason = status === 0 ? 'unreachable' : peerReasonFor(status, code);
		peerDecks.message = error instanceof Error ? error.message : String(error);
		// B2BREADDR-05: a refusal says whether the engine is searching; a fetch that never reached
		// the engine says nothing, so the last known state stands.
		if (status !== 0) peerDecks.readdress = readdressOf((error as { detail?: unknown }).detail);
		// LINKROLE-02: a refusal carries the engine's verdict on the last good answer; a fetch that
		// never reached this engine has none, so the peer cannot be shown as live.
		peerDecks.liveness = status === 0 ? null : livenessOf((error as { detail?: unknown }).detail);
		peerDecks.livenessAtMs = performance.now();
		if (peerDecks.reason === 'no_peer_url' || peerDecks.reason === 'flag_off')
			delay = PEER_POLL_IDLE_MS;
	}
	if (_running) _timer = setTimeout(() => void _poll(), delay);
}

/** Start polling (the PEER row and the THEIR DECKS tab call this on mount). Idempotent; the
 * returned stop ends polling only when no other reader is still mounted. */
export function startPeerPolling(): () => void {
	_readers += 1;
	if (!_running) {
		_running = true;
		void _poll();
	}
	// One registration for all readers: the registry holds a single reader, so a second
	// register/unregister pair would drop the first reader's agent mirror.
	if (_unregisterMirror === null)
		_unregisterMirror = registerPeerMirror(() =>
			peerMirror(peerDecks, _heldHashes(), performance.now())
		);
	let stopped = false;
	return () => {
		if (stopped) return;
		stopped = true;
		_readers = Math.max(0, _readers - 1);
		if (_readers > 0) return;
		_unregisterMirror?.();
		_unregisterMirror = null;
		stopPeerPolling();
	};
}

export function stopPeerPolling(): void {
	_running = false;
	if (_timer !== null) clearTimeout(_timer);
	_timer = null;
}

/** Point this engine at the other laptop (PUT /api/v1/b2b/peer); null clears. */
export async function setPeerUrl(
	url: string | null,
	token: string | null
): Promise<{ url: string | null; token_set: boolean; source: string }> {
	const response = await fetch(`${API_BASE}/api/v1/b2b/peer`, {
		method: 'PUT',
		headers: { 'Content-Type': 'application/json' },
		body: JSON.stringify({ url, token })
	});
	if (!response.ok)
		throw new Error(`PUT /api/v1/b2b/peer: HTTP ${response.status} ${await response.text()}`);
	return response.json();
}
