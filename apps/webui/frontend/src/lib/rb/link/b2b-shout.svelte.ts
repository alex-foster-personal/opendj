/**
 * LINK-29..31 B2B shout bubbles, live half: polls `GET /api/v1/b2b/shouts`
 * (this engine pulls the other laptop's outbox server-side, same peer URL and
 * token as the PEER row) at the PEER row's cadence while Link is joined, and
 * sends shouts, replies and acks. Pure decisions live in `b2b-shout.ts`.
 *
 * Agent parity: every action here is one HTTP call, and `opendj b2b_shout`
 * wraps the same calls (send / reply / ack / list / presets).
 */
import { API_BASE } from '$lib/api/base';
import { PEER_POLL_IDLE_MS, PEER_POLL_MS } from './b2b-peer';
import type { Shout, ShoutFeed, ShoutReply } from './b2b-shout';

export const shoutStore: { feed: ShoutFeed | null; error: string | null } = $state({
	feed: null,
	error: null
});

let _timer: ReturnType<typeof setTimeout> | null = null;
let _running = false;

async function _call<T>(method: 'GET' | 'POST', path: string, body?: unknown): Promise<T> {
	const init: RequestInit = { method, cache: 'no-store' };
	if (body !== undefined) {
		init.headers = { 'Content-Type': 'application/json' };
		init.body = JSON.stringify(body);
	}
	const response = await fetch(`${API_BASE}/api/v1/b2b${path}`, init);
	if (!response.ok) {
		let message = `HTTP ${response.status}`;
		try {
			const detail = (await response.json())?.detail;
			if (typeof detail === 'string') message = detail;
			else if (detail && typeof detail.message === 'string') message = detail.message;
		} catch {
			// a non-JSON error body keeps the HTTP status as the message
		}
		throw Object.assign(new Error(message), { status: response.status });
	}
	return (await response.json()) as T;
}

/** One feed fetch; exported so a send/reply can refresh at once instead of waiting a tick. */
export async function refreshShouts(): Promise<void> {
	try {
		shoutStore.feed = await _call<ShoutFeed>('GET', '/shouts');
		shoutStore.error = null;
	} catch (error) {
		shoutStore.error = error instanceof Error ? error.message : String(error);
		if ((error as { status?: number }).status === 403) shoutStore.feed = null;
	}
}

async function _poll(): Promise<void> {
	await refreshShouts();
	const idle = shoutStore.feed === null || shoutStore.feed.peer.url === null;
	if (_running) _timer = setTimeout(() => void _poll(), idle ? PEER_POLL_IDLE_MS : PEER_POLL_MS);
}

/** Start polling (idempotent); returns the stop function. */
export function startShoutPolling(): () => void {
	if (!_running) {
		_running = true;
		void _poll();
	}
	return stopShoutPolling;
}

export function stopShoutPolling(): void {
	_running = false;
	if (_timer !== null) clearTimeout(_timer);
	_timer = null;
}

/** Send a preset; a track preset takes the selected browser row, else a stopped deck (server picks). */
export async function sendShout(presetId: string): Promise<Shout> {
	const shout = await _call<Shout>('POST', '/shout', { preset_id: presetId });
	await refreshShouts();
	return shout;
}

/** LINK-94, TEMPORARY R&D capture: a free-text shout (up to 80 characters), answered like any other. */
export async function sendFreeTextShout(text: string): Promise<Shout> {
	const shout = await _call<Shout>('POST', '/shout', { preset_id: 'free_text', text });
	await refreshShouts();
	return shout;
}

export async function replyToShout(shoutId: string, reply: ShoutReply): Promise<void> {
	await _call('POST', `/shout/${encodeURIComponent(shoutId)}/reply`, { reply });
	await refreshShouts();
}

/** Close the sender-side bubble of one of this laptop's own shouts. */
export async function ackShout(shoutId: string): Promise<void> {
	await _call('POST', `/shout/${encodeURIComponent(shoutId)}/ack`);
	await refreshShouts();
}
