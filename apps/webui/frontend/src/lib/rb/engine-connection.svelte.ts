/**
 * Is the backend (engine) reachable right now? (ENGINE-RECONNECT-WEBUI)
 *
 * Two sources, either can flip it:
 *   - shell: the Electron supervisor pushes its state over
 *     `opendjShell.engine` (bridge version 6) while it restarts the engine
 *     with backoff (INSTALL-16792).
 *   - probe: a caller that saw a network-level failure calls
 *     `noteEngineUnreachable()`; GET /api/v1/health is then retried with
 *     backoff (1 s, 2 s, 4 s ... capped at 30 s) until it answers. This is the
 *     path in a plain browser tab or an older shell.
 * When it is back, `onEngineBack` callbacks run (the comment outbox flushes).
 *
 * Rune module: only $state, so the node:test harness can bundle it.
 *
 * Requirements (mini-PRD):
 *   ✔︎ 🎯 probeDelayMs: 1000, 2000, 4000 ... capped at 30000.
 *     [if] the probe hammers a dead engine or waits minutes after it is back [then ⛔️] broken
 *   ✔︎ 🎯 noteEngineUnreachable: flips to reconnecting and probes until health answers,
 *     then flips to ok and runs onEngineBack callbacks once.
 *     [if] a network failure leaves the UI claiming the backend is fine [then ⛔️] broken
 *   ✔︎ 🎯 shell state: a pushed 'restarting' shows reconnecting with attempt and nextRetryAt;
 *     'running' flips back to ok and runs onEngineBack.
 *     [if] the shell restarts the engine and the page shows nothing [then ⛔️] broken
 */

import { API_BASE } from '../api/base';

export type EngineConnectionStatus = 'ok' | 'reconnecting';

export interface EngineShellState {
	phase: 'running' | 'restarting' | 'waiting-disk';
	attempt: number;
	nextRetryAt: number | null;
	reason: string | null;
	failedAttempts: number;
}

interface EngineConnection {
	status: EngineConnectionStatus;
	source: 'shell' | 'probe' | null;
	attempt: number;
	nextRetryAt: number | null;
	reason: string | null;
}

export const engineConnection: EngineConnection = $state({
	status: 'ok',
	source: null,
	attempt: 0,
	nextRetryAt: null,
	reason: null
});

export const PROBE_INITIAL_MS = 1_000;
export const PROBE_MAX_MS = 30_000;

/** Delay before health probe `attempt` (0-based). */
export function probeDelayMs(attempt: number): number {
	if (!Number.isInteger(attempt) || attempt < 0)
		throw new Error(`probe attempt must be a non-negative integer, got ${attempt}`);
	return Math.min(PROBE_MAX_MS, PROBE_INITIAL_MS * 2 ** attempt);
}

/** True for a failure that means "nobody answered", not "the backend said no". */
export function isNetworkFailure(error: unknown, status?: number): boolean {
	if (status === 502 || status === 503 || status === 504) return true;
	return error instanceof TypeError;
}

const backCallbacks = new Set<() => void>();

/** Run `callback` every time the backend comes back. Returns an unsubscribe. */
export function onEngineBack(callback: () => void): () => void {
	backCallbacks.add(callback);
	return () => backCallbacks.delete(callback);
}

function _markBack(): void {
	const wasDown = engineConnection.status === 'reconnecting';
	engineConnection.status = 'ok';
	engineConnection.source = null;
	engineConnection.attempt = 0;
	engineConnection.nextRetryAt = null;
	engineConnection.reason = null;
	if (!wasDown) return;
	for (const callback of [...backCallbacks]) {
		try {
			callback();
		} catch (error) {
			console.error('[engine-connection] onEngineBack callback failed', error);
		}
	}
}

// ----- probe path ---------------------------------------------------------------
let probeTimer: ReturnType<typeof setTimeout> | null = null;

async function _probeOnce(attempt: number): Promise<void> {
	probeTimer = null;
	if (engineConnection.source === 'shell') return; // the shell is authoritative while it reports
	let ok = false;
	try {
		const response = await globalThis.fetch(`${API_BASE}/api/v1/health`, { cache: 'no-store' });
		ok = response.ok;
	} catch {
		ok = false;
	}
	if (ok) {
		_markBack();
		return;
	}
	_scheduleProbe(attempt + 1);
}

function _scheduleProbe(attempt: number): void {
	const delay = probeDelayMs(Math.min(attempt, 30));
	engineConnection.attempt = attempt + 1;
	engineConnection.nextRetryAt = Date.now() + delay;
	probeTimer = setTimeout(() => void _probeOnce(attempt), delay);
	// Node (unit tests, SSR) must not be kept alive by a background probe; browsers ignore this.
	(probeTimer as unknown as { unref?: () => void }).unref?.();
}

/** A request got no answer: show "reconnecting" and probe health until it answers. */
export function noteEngineUnreachable(reason = 'the backend is not answering'): void {
	if (engineConnection.status === 'reconnecting') return;
	engineConnection.status = 'reconnecting';
	engineConnection.source = 'probe';
	engineConnection.reason = reason;
	if (probeTimer === null) _scheduleProbe(0);
}

/** Tests only: drop timers and state. */
export function resetEngineConnectionForTests(): void {
	if (probeTimer !== null) clearTimeout(probeTimer);
	probeTimer = null;
	backCallbacks.clear();
	engineConnection.status = 'ok';
	engineConnection.source = null;
	engineConnection.attempt = 0;
	engineConnection.nextRetryAt = null;
	engineConnection.reason = null;
}

// ----- shell path ---------------------------------------------------------------
/** Apply one state pushed by the desktop shell supervisor. */
export function applyShellEngineState(state: EngineShellState): void {
	if (state.phase === 'running') {
		if (engineConnection.source === 'shell' || engineConnection.status === 'reconnecting')
			_markBack();
		return;
	}
	if (probeTimer !== null) clearTimeout(probeTimer);
	probeTimer = null;
	engineConnection.status = 'reconnecting';
	engineConnection.source = 'shell';
	engineConnection.attempt = Math.max(1, state.attempt + (state.nextRetryAt === null ? 0 : 1));
	engineConnection.nextRetryAt = state.nextRetryAt;
	engineConnection.reason =
		state.phase === 'waiting-disk' ? 'waiting for disk space' : state.reason;
}

interface EngineBridge {
	current(): Promise<unknown>;
	onState(listener: (state: unknown) => void): () => void;
}

function _isShellState(value: unknown): value is EngineShellState {
	if (typeof value !== 'object' || value === null) return false;
	const phase = (value as { phase?: unknown }).phase;
	return phase === 'running' || phase === 'restarting' || phase === 'waiting-disk';
}

/** Subscribe to the desktop shell's engine state when this page runs inside it. */
export function connectShellEngineState(scope: unknown = globalThis): () => void {
	const bridge = (scope as { opendjShell?: { engine?: EngineBridge } }).opendjShell?.engine;
	if (bridge === undefined) return () => {};
	const unsubscribe = bridge.onState((state) => {
		if (_isShellState(state)) applyShellEngineState(state);
	});
	void bridge.current().then((state) => {
		if (_isShellState(state)) applyShellEngineState(state);
	});
	return unsubscribe;
}
