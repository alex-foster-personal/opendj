/**
 * B2BDEMO-01..05: the B2B demo partner's page state (backend: routes/b2b_demo.py).
 *
 * The demo is a scripted DEMO peer inside this laptop's own engine. The page never fakes
 * a peer: the PEER row, shout bubbles, Link session and drop banner read the demo through
 * their normal routes. This store only starts, stops and describes the demo, so the
 * "Try a demo" button and the DEMO chip by the LINK button agree.
 *
 * Agent parity: `opendj b2b_demo start|stop|status` and the MCP tools
 * `b2b_demo_start`, `b2b_demo_stop`, `b2b_demo_status` call the same route.
 */
import { api, unwrap } from '$lib/api/rb-http';

export interface B2bDemoCue {
	at_s?: number;
	kind: string;
	detail: string;
}

export interface B2bDemoStatus {
	active: boolean;
	machine: string;
	link: 'simulated' | null;
	link_note?: string;
	speed?: number;
	script_s?: number;
	length_s?: number;
	finished?: boolean;
	now?: B2bDemoCue;
	next?: B2bDemoCue | null;
	dropped?: boolean;
	session_bpm?: number;
	summary?: string | null;
	restored?: {
		link_joined: boolean;
		link_port: number | null;
		peer_source: string | null;
		role: string | null;
	} | null;
	restore_error?: string | null;
}

/** How often the page re-reads a RUNNING demo; with no demo it checks every B2B_DEMO_IDLE_POLL_MS. */
export const B2B_DEMO_POLL_MS = 1000;
export const B2B_DEMO_IDLE_POLL_MS = 5000;

export const b2bDemo = $state<{ status: B2bDemoStatus | null; error: string | null }>({
	status: null,
	error: null
});

function _parse(raw: unknown): B2bDemoStatus {
	if (
		typeof raw !== 'object' ||
		raw === null ||
		typeof (raw as { active?: unknown }).active !== 'boolean'
	) {
		throw new Error(
			`b2b demo: the engine answered without an active flag: ${JSON.stringify(raw).slice(0, 200)}`
		);
	}
	return raw as B2bDemoStatus;
}

export async function refreshB2bDemo(): Promise<B2bDemoStatus> {
	const status = _parse(await unwrap(api.GET('/api/v1/b2b/demo')));
	b2bDemo.status = status;
	return status;
}

/** Real time from the top of the script, unless a test or agent asks otherwise. */
export const B2B_DEMO_DEFAULT_START = { speed: 1, start_at_s: 0 } as const;

/** B2BDEMO-06: `leaveActive` is "Leave and start demo" (the demo disconnects Link and the
 * paired partner, never forgetting it; Exit restores both). Without it a live session is
 * refused 409 `live_session` with `detail.active`. */
export async function startB2bDemo(
	options: { speed: number; start_at_s: number } = B2B_DEMO_DEFAULT_START,
	leaveActive = false
): Promise<B2bDemoStatus> {
	const body = { action: 'start' as const, ...options, leave_active: leaveActive };
	const status = _parse(await unwrap(api.POST('/api/v1/b2b/demo', { body })));
	b2bDemo.status = status;
	return status;
}

export async function stopB2bDemo(): Promise<B2bDemoStatus> {
	const status = _parse(
		await unwrap(
			api.POST('/api/v1/b2b/demo', {
				body: { action: 'stop', ...B2B_DEMO_DEFAULT_START, leave_active: false }
			})
		)
	);
	b2bDemo.status = status;
	return status;
}

let _subscribers = 0;
let _timer: ReturnType<typeof setInterval> | null = null;

let _lastPollMs = 0;

async function _poll(): Promise<void> {
	const now = Date.now();
	// An idle demo is a cheap 5 s check, so a gig with Link on pays almost nothing for it.
	if (b2bDemo.status?.active !== true && now - _lastPollMs < B2B_DEMO_IDLE_POLL_MS) return;
	_lastPollMs = now;
	try {
		await refreshB2bDemo();
		b2bDemo.error = null;
	} catch (error) {
		b2bDemo.error = error instanceof Error ? error.message : String(error);
	}
}

/** Poll while at least one component shows the demo; returns the unsubscribe. */
export function watchB2bDemo(): () => void {
	_subscribers += 1;
	if (_timer === null) {
		void _poll();
		_timer = setInterval(() => void _poll(), B2B_DEMO_POLL_MS);
	}
	return () => {
		_subscribers -= 1;
		if (_subscribers === 0 && _timer !== null) {
			clearInterval(_timer);
			_timer = null;
		}
	};
}
