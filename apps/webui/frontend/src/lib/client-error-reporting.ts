import { api } from './api/client';
import { apiErrorFrom } from './api/errors';
import { _resetPageGoingAwayForTests, msSincePageGoingAway } from './api/lifecycle-abort';
import { type PerfEvent, setPerfEventEscalator } from './rb/perf-event-log';

export const EXPECTED_RESOURCE_ERROR_ATTR = 'data-expected-resource-error';
export const EXPECTED_ARTWORK_404_VALUE = 'artwork-404';

/** Matches ``BUG_REPORT_TEXT_MAX_BYTES`` in ``apps/shared/telemetry/scrub.py``. */
export const BUG_REPORT_TEXT_MAX_BYTES = 256 * 1024;

const QUEUE_KEY = 'music-dj-tools:client-errors:v1';
const MAX_QUEUE = 20;
const DEDUPE_MS = 10_000;
const CONSOLE_ERROR_SAMPLE_CUTOFF = 0.25;
const CONSOLE_WARN_SAMPLE_CUTOFF = 0.1;
/** How long after an unload signal a failure still counts as the unload's own doing. */
export const UNLOAD_NOISE_WINDOW_MS = 10_000;

type ContextValue = string | number | boolean | null;
export type ClientErrorContext = Record<string, ContextValue>;

export type ClientErrorKind =
	| 'window-error'
	| 'unhandled-rejection'
	| 'sveltekit'
	| 'ui-error'
	| 'console-error'
	| 'console-warn'
	| 'resource-error'
	| 'csp-violation'
	| 'webview-console'
	| 'webview-navigation';

interface ClientErrorPayload {
	client_event_id: string;
	kind: ClientErrorKind;
	message: string;
	name: string | null;
	stack: string | null;
	url: string;
	client_timestamp: string;
	user_agent: string;
	secure_context: boolean;
	audio_worklet_available: boolean;
	/**
	 * Was any deck playing or audible when this error fired? The engine holds
	 * the Sentry forward (never the local log) while this is true, which is
	 * the "never send while a deck is live" rule of the error-reporting
	 * policy. `null` means no transport probe is registered yet (the audio
	 * engine has not booted), so the engine falls back to its own UI-mirror
	 * read rather than trusting a default.
	 */
	any_deck_live: boolean | null;
	context: ClientErrorContext;
}

/**
 * The page's cheapest "is the set live" read, registered by app-init once the
 * audio engine module is loaded. Not imported here: this module runs from
 * hooks.client.ts on every boot, and pulling audio-engine.svelte.ts into
 * that path would load the whole graph before the first paint.
 */
let liveTransportProbe: (() => boolean) | null = null;

export function setLiveTransportProbe(probe: (() => boolean) | null): void {
	liveTransportProbe = probe;
}

function readAnyDeckLive(): boolean | null {
	if (liveTransportProbe === null) return null;
	try {
		return liveTransportProbe() === true;
	} catch {
		// A probe that throws is unknown, not "not live": let the engine fall
		// back to its mirror rather than send on the strength of a failure.
		return null;
	}
}

interface PendingShellError {
	kind: ClientErrorKind;
	message: string;
	context?: ClientErrorContext;
}

declare global {
	interface Window {
		__OPENDJ_PENDING_SHELL_ERRORS__?: PendingShellError[];
	}
}

const recent = new Map<string, number>();
let installed = false;
let flushing = false;
let fallbackId = 0;
let interceptingConsole = false;
let consoleSampleGate: () => number = () => Math.random();

export type ClientErrorAck = {
	client_event_id: string;
	server_event_id: string;
	error_id?: string | null;
	sentry_event_id?: string | null;
};

const ackListeners = new Set<(ack: ClientErrorAck) => void>();

/** Register for successful POST acks so toasts can attach telemetry ids. */
export function onClientErrorAck(listener: (ack: ClientErrorAck) => void): () => void {
	ackListeners.add(listener);
	return () => ackListeners.delete(listener);
}

function _notifyAck(ack: ClientErrorAck): void {
	for (const listener of ackListeners) listener(ack);
}

export function __resetClientErrorReportingForTests(): void {
	_resetPageGoingAwayForTests();
	installed = false;
	flushing = false;
	interceptingConsole = false;
	recent.clear();
}

export function __setConsoleSampleGateForTests(gate?: () => number): void {
	consoleSampleGate = gate ?? (() => Math.random());
}

function truncate(value: string, length: number): string {
	return value.length <= length ? value : value.slice(0, length);
}

/** The message as reported. An error carrying a typed daemon `code` (ApiError)
 * leads with `CODE: `, as RbApiError's own message already does, so the engine's
 * expected-refusal filter (OBS-5422) reads the code whichever class raised it. */
function messageWithTypedCode(cause: Error): string {
	const message = cause.message || String(cause);
	const code = (cause as { code?: unknown }).code;
	if (typeof code !== 'string' || code === '' || message.startsWith(`${code}: `)) return message;
	return `${code}: ${message}`;
}

function describe(cause: unknown): { message: string; name: string | null; stack: string | null } {
	if (cause instanceof Error) {
		return {
			message: truncate(messageWithTypedCode(cause), 4096),
			name: truncate(cause.name || 'Error', 256),
			stack: cause.stack ? truncate(cause.stack, 32768) : null
		};
	}
	if (typeof cause === 'string') return { message: truncate(cause, 4096), name: null, stack: null };
	try {
		return { message: truncate(JSON.stringify(cause), 4096), name: null, stack: null };
	} catch {
		return { message: truncate(String(cause), 4096), name: null, stack: null };
	}
}

function readQueue(): ClientErrorPayload[] {
	try {
		const raw = localStorage.getItem(QUEUE_KEY);
		if (raw === null) return [];
		const parsed = JSON.parse(raw);
		return Array.isArray(parsed) ? (parsed as ClientErrorPayload[]).slice(-MAX_QUEUE) : [];
	} catch {
		return [];
	}
}

function writeQueue(queue: ClientErrorPayload[]): void {
	try {
		localStorage.setItem(QUEUE_KEY, JSON.stringify(queue.slice(-MAX_QUEUE)));
	} catch {
		// Reporting must never replace the original application error.
	}
}

async function flushQueue(): Promise<void> {
	if (flushing || typeof window === 'undefined') return;
	flushing = true;
	try {
		for (;;) {
			const queue = readQueue();
			if (queue.length === 0) break;
			const sent = queue[0];
			const response = await api.POST('/api/v1/client-errors', {
				body: sent,
				keepalive: true
			});
			if (response.data !== undefined) {
				_notifyAck({
					client_event_id: sent.client_event_id,
					server_event_id: response.data.event_id,
					error_id: response.data.error_id ?? null,
					sentry_event_id: response.data.sentry_event_id ?? null
				});
			}
			const remaining = readQueue();
			const at = remaining.findIndex((row) => row.client_event_id === sent.client_event_id);
			if (at >= 0) remaining.splice(at, 1);
			writeQueue(remaining);
		}
	} catch {
		// The durable browser queue retries on the next report or page load.
	} finally {
		flushing = false;
	}
}

function shouldReport(kind: ClientErrorKind, fingerprint: string): boolean {
	const now = Date.now();
	if (now - (recent.get(fingerprint) ?? 0) < DEDUPE_MS) return false;
	recent.set(fingerprint, now);
	return true;
}

function formatConsoleArgs(args: unknown[]): string {
	const parts = args.map((value) => {
		if (typeof value === 'string') return value;
		if (value instanceof Error) return value.stack ?? value.message;
		try {
			return JSON.stringify(value);
		} catch {
			return String(value);
		}
	});
	return truncate(parts.join(' '), 4096);
}

/** Perf rows log through console.* for DevTools; they must not enter the sampled client-error sink. */
export function isPerfEventConsoleLine(message: string): boolean {
	return message.startsWith('[perf-event]');
}

function consolePassesSample(kind: 'console-error' | 'console-warn'): boolean {
	const cutoff =
		kind === 'console-error' ? CONSOLE_ERROR_SAMPLE_CUTOFF : CONSOLE_WARN_SAMPLE_CUTOFF;
	return consoleSampleGate() < cutoff;
}

/**
 * Is the document being torn down right now?
 *
 * A navigation, a reload or a window close makes the browser cancel every fetch
 * and module import the page still has in flight. WebKit does it as the
 * navigation starts, while the old page still runs, so each caller's catch
 * fires with `TypeError: Load failed` or `Importing a module script failed.`
 * and logs or toasts it. That is the unload's own doing, not a fault, and which
 * callers are caught mid-request differs on every load, so it is answered here,
 * at the one sink every caller's console line passes through, and not caller by
 * caller. The discriminator is the unload signal's ordering (lifecycle-abort),
 * never the message text. The window keeps a cancelled navigation from muting
 * the page for good. pushToast reads it too, to drop error toasts at source.
 */
export function pageIsUnloading(): boolean {
	const sinceSignalMs = msSincePageGoingAway();
	return sinceSignalMs !== null && sinceSignalMs < UNLOAD_NOISE_WINDOW_MS;
}

function patchConsole(kind: 'console-error' | 'console-warn'): void {
	const original =
		kind === 'console-error' ? console.error.bind(console) : console.warn.bind(console);
	const forward = (...args: unknown[]) => {
		if (pageIsUnloading()) {
			// Still readable in DevTools at the verbose level; not an error, not filed.
			console.debug(...args);
			return;
		}
		original(...args);
		if (interceptingConsole) return;
		const message = formatConsoleArgs(args);
		if (isPerfEventConsoleLine(message)) return;
		if (!consolePassesSample(kind)) return;
		interceptingConsole = true;
		try {
			reportClientError(message, { source: kind, console_level: kind }, kind);
		} finally {
			interceptingConsole = false;
		}
	};
	if (kind === 'console-error') {
		console.error = forward as typeof console.error;
	} else {
		console.warn = forward as typeof console.warn;
	}
}

function resourceTarget(event: Event): EventTarget | null {
	const target = event.target;
	if (target === null || target === undefined) return null;
	if (target === window) return null;
	if (typeof Element !== 'undefined') {
		if (target instanceof Element) {
			if (target === document.documentElement || target === document.body) return null;
			return target;
		}
		return null;
	}
	if (typeof target === 'object' && 'tagName' in target) {
		return target;
	}
	return null;
}

function artwork404MarkValue(target: EventTarget): string | null {
	const named = target as EventTarget & {
		getAttribute?: (name: string) => string | null;
		dataset?: DOMStringMap;
	};
	if (typeof named.getAttribute === 'function') {
		const value = named.getAttribute(EXPECTED_RESOURCE_ERROR_ATTR);
		return value === EXPECTED_ARTWORK_404_VALUE ? value : null;
	}
	if (named.dataset !== undefined && named.dataset !== null) {
		const value = named.dataset.expectedResourceError;
		return value === EXPECTED_ARTWORK_404_VALUE ? value : null;
	}
	return null;
}

/**
 * 404 codes that mean "this track has no cover", so a marked artwork <img>
 * failing on one is expected: the artwork chain's ARTWORK_NOT_FOUND, and
 * VUSB_NO_ARTWORK from a borrowed virtual USB track, whose artwork is not lent
 * in virtual USB v0 (apps/webui/server/routes/b2b_usb_peer.py; issues #16165,
 * #16148). Any other code or status is still reported.
 */
const EXPECTED_ARTWORK_404_CODES: ReadonlySet<string> = new Set([
	'ARTWORK_NOT_FOUND',
	'VUSB_NO_ARTWORK'
]);

async function confirmArtwork404Expected(source: string): Promise<boolean> {
	try {
		const response = await fetch(source, { credentials: 'same-origin' });
		if (response.status !== 404) return false;
		const err = await apiErrorFrom(response);
		return EXPECTED_ARTWORK_404_CODES.has(err.code);
	} catch {
		return false;
	}
}

function resourceSource(target: EventTarget): string | null {
	if (typeof Element !== 'undefined' && target instanceof Element) {
		if (target instanceof HTMLScriptElement) return target.src || null;
		if (target instanceof HTMLLinkElement) return target.href || null;
		if (target instanceof HTMLImageElement) return target.currentSrc || target.src || null;
		if (target instanceof HTMLMediaElement) return target.currentSrc || target.src || null;
	}
	const named = target as EventTarget & { tagName?: string; src?: string; href?: string };
	return named.src ?? named.href ?? null;
}

function postResourceError(target: EventTarget, source: string): void {
	const tagName =
		typeof Element !== 'undefined' && target instanceof Element
			? target.tagName
			: String((target as { tagName?: string }).tagName ?? 'unknown');
	const message = truncate(`Failed to load ${tagName.toLowerCase()}: ${source}`, 4096);
	reportClientError(
		message,
		{
			source: 'resource-error',
			tag: tagName,
			resource: source
		},
		'resource-error'
	);
}

function handleResourceError(event: Event): void {
	if (pageIsUnloading()) return;
	const target = resourceTarget(event);
	if (target === null) return;
	const source = resourceSource(target) ?? 'unknown';
	if (artwork404MarkValue(target) !== null) {
		void confirmArtwork404Expected(source)
			.then((skip) => {
				if (!skip) postResourceError(target, source);
			})
			.catch(() => {
				postResourceError(target, source);
			});
		return;
	}
	postResourceError(target, source);
}

function handleCspViolation(event: Event): void {
	if (!('violatedDirective' in event)) return;
	const violation = event as SecurityPolicyViolationEvent;
	const message = truncate(
		`${violation.violatedDirective}: ${violation.blockedURI || '(inline)'}`,
		4096
	);
	reportClientError(
		message,
		{
			source: 'csp-violation',
			violated_directive: violation.violatedDirective,
			effective_directive: violation.effectiveDirective,
			blocked_uri: violation.blockedURI,
			document_uri: violation.documentURI
		},
		'csp-violation'
	);
}

function drainPendingShellErrors(): void {
	if (typeof window === 'undefined') return;
	const pending = window.__OPENDJ_PENDING_SHELL_ERRORS__;
	if (!Array.isArray(pending) || pending.length === 0) return;
	for (const row of pending.splice(0, pending.length)) {
		reportClientError(row.message, row.context ?? { source: 'shell-webview' }, row.kind);
	}
}

export function reportClientError(
	cause: unknown,
	context: ClientErrorContext = {},
	kind: ClientErrorKind = 'ui-error'
): string | undefined {
	if (typeof window === 'undefined') return undefined;
	const described = describe(cause);
	const fingerprint = `${kind}:${context.source ?? ''}:${described.message}`;
	if (!shouldReport(kind, fingerprint)) return undefined;
	const now = Date.now();
	const clientEventId =
		typeof crypto !== 'undefined' && typeof crypto.randomUUID === 'function'
			? crypto.randomUUID()
			: `client-${now}-${++fallbackId}`;
	const payload: ClientErrorPayload = {
		client_event_id: clientEventId,
		kind,
		...described,
		url: truncate(window.location?.href ?? '', 4096),
		client_timestamp: new Date(now).toISOString(),
		user_agent: truncate(typeof navigator === 'undefined' ? '' : navigator.userAgent, 2048),
		secure_context: window.isSecureContext === true,
		audio_worklet_available: typeof AudioWorkletNode !== 'undefined',
		any_deck_live: readAnyDeckLive(),
		context: Object.fromEntries(
			Object.entries(context)
				.slice(0, 32)
				.map(([key, value]) => [
					truncate(key, 128),
					typeof value === 'string' ? truncate(value, 4096) : value
				])
		)
	};
	const queue = readQueue();
	queue.push(payload);
	writeQueue(queue);
	void flushQueue();
	return clientEventId;
}

/**
 * The browser's own ResizeObserver loop notice (issue #16149, fingerprint
 * be59b7c33ce9 on /performance). When an observer callback resizes an observed
 * element at the same or a shallower depth in the same frame, the browser
 * defers those notifications to the NEXT frame and fires a window `error`
 * event with this text and no error object (Resize Observer spec, "deliver
 * resize loop error notification"). Nothing threw and no notification is
 * lost, so it is not an app failure; the deck page's many layout observers
 * (pads, lyric strip, faders, waveform rows) hit it on a resize. Only that
 * exact browser-generated event is skipped: a script that throws an Error
 * with the same text, or any other message, is still reported.
 */
const RESIZE_OBSERVER_LOOP_NOTICE = 'ResizeObserver loop completed with undelivered notifications.';

function isResizeObserverLoopNotice(event: ErrorEvent): boolean {
	return (
		(event.error === null || event.error === undefined) &&
		event.message === RESIZE_OBSERVER_LOOP_NOTICE
	);
}

export function installClientErrorReporting(): void {
	if (installed || typeof window === 'undefined') return;
	installed = true;
	setPerfEventEscalator((event: PerfEvent) =>
		reportClientError(
			`${event.kind}: ${event.message}`,
			{
				source: 'perf-event',
				perf_kind: event.kind,
				deck: event.deck,
				...(event.id === undefined ? {} : { perf_event_id: event.id })
			},
			'ui-error'
		)
	);
	window.addEventListener('error', (event) => {
		if (isResizeObserverLoopNotice(event)) return;
		reportClientError(event.error ?? event.message, { source: 'window' }, 'window-error');
	});
	window.addEventListener('error', handleResourceError, true);
	window.addEventListener('securitypolicyviolation', handleCspViolation);
	window.addEventListener('unhandledrejection', (event) => {
		if (pageIsUnloading()) return;
		reportClientError(event.reason, { source: 'unhandledrejection' }, 'unhandled-rejection');
	});
	patchConsole('console-error');
	patchConsole('console-warn');
	drainPendingShellErrors();
	void flushQueue();
}
