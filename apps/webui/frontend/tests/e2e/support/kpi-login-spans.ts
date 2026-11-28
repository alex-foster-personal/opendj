import type { Page, Request } from '@playwright/test';
import {
	CLIENT_EVENTS_PATH,
	FRONTEND_ORIGIN,
	sleep,
	TIMEOUT_S,
	writeResult
} from '../kpi-login-capture-helpers';

export function isLoginPerfSpan(body: Record<string, unknown> | null | undefined): boolean {
	return body?.kind === 'perf-span' && body?.name === 'login-submit-to-library-usable';
}

/**
 * The page's own `Date.now()` at the moment it built the span, or null.
 *
 * `recordPerfSpan` writes `client_timestamp` as an ISO string from that
 * clock. Anything else -- absent, not a string, unparseable -- yields null,
 * and a null is treated as "cannot prove this span is ours".
 */
export function spanClientTimestampMs(body: Record<string, unknown>): number | null {
	const raw = body.client_timestamp;
	if (typeof raw !== 'string') return null;
	const parsed = Date.parse(raw);
	return Number.isFinite(parsed) ? parsed : null;
}

// ----- budget ------------------------------------------------------------

export interface Budget {
	/** Milliseconds left, floored at 0. Zero means the deadline has passed. */
	remainingMs(): number;
	expired(): boolean;
	/**
	 * A timeout to hand Playwright. Never 0, because Playwright reads 0 as
	 * "no timeout" -- which is why callers must check `expired()` FIRST rather
	 * than relying on a small number to fail fast for them.
	 */
	waitMs(): number;
}

/**
 * ONE deadline across every phase of the capture.
 *
 * The config's Playwright test timeout is this budget plus fixed headroom
 * (see kpi-capture-timeouts.mjs), so the spec always reaches its own withhold
 * path before the context is torn down. That only holds if no phase can run
 * PAST the deadline: an earlier version floored every remaining-time at
 * 1000ms, so each of a dozen waits could overrun by a second and a short
 * budget drifted well beyond what the operator asked for.
 */
export function makeBudget(totalMs: number): Budget {
	const deadline = Date.now() + totalMs;
	const remainingMs = (): number => Math.max(0, deadline - Date.now());
	return {
		remainingMs,
		expired: () => remainingMs() === 0,
		waitMs: () => Math.max(1, remainingMs())
	};
}

/** Withhold naming the phase that ran out, so a short --timeout-s is legible. */
export function withholdExpired(phase: string): void {
	writeResult({
		ok: false,
		span: null,
		reason: `capture budget of ${TIMEOUT_S}s expired before ${phase}`
	});
}

// ----- span collection ---------------------------------------------------

export interface SpanCollector {
	take(): Record<string, unknown> | null;
	/**
	 * Accept only spans the page itself stamped at or after `gatePageMs`.
	 *
	 * Arming the listener early is what makes the span impossible to MISS;
	 * this gate is what makes it impossible to attribute the WRONG one. A
	 * restored session's own library load posts a span from the PREVIOUS
	 * login, and the window between arming and the click is seconds long
	 * (waitForSignInReady, the sign-out dance, clearing the mark). A stale
	 * span scored as this run's KPI would be a wrong NUMBER, which is worse
	 * than the UNKNOWN this capture exists to remove.
	 *
	 * The gate is the span's OWN `client_timestamp`, not the order in which
	 * Playwright delivered it. Request events cross CDP asynchronously, so a
	 * POST the page issued microseconds BEFORE the gate opened can still be
	 * handed to this listener after it: a flag flipped in the driver is a
	 * fact about the driver, never about the span. `recordPerfSpan` stamps
	 * `client_timestamp` from the page's `Date.now()` at the moment it
	 * builds the payload, and `gatePageMs` is read from that same clock
	 * immediately before the click, so the comparison is total and
	 * monotonic. A span with no usable stamp is REJECTED rather than
	 * guessed at; withholding is the safe direction.
	 */
	openAtClick(gatePageMs: number): void;
	/**
	 * How many login spans were seen but refused as older than the gate.
	 *
	 * Nonzero means the telemetry lifecycle WORKED and the only spans on the
	 * wire belonged to an earlier login, which is a different fault from
	 * telemetry never firing. Reporting one as the other sends the next
	 * reader to the wrong file.
	 */
	staleRejected(): number;
}

/**
 * Arm span collection BEFORE the click that can produce one.
 *
 * The span is posted the moment the library reaches first paint, which is
 * inside the post-login boot -- earlier than any code that runs after
 * `waitForURL` resolves. A one-shot `page.waitForRequest` registered after the
 * fact therefore misses a span that DID fire and reports missing-telemetry.
 * A page-level listener armed before the click cannot miss it: page events
 * survive navigation, including the round trip through Google.
 */
export function armLoginSpanCollector(page: Page): SpanCollector {
	let captured: Record<string, unknown> | null = null;
	let gatePageMs: number | null = null;
	let staleRejected = 0;
	page.on('request', (request: Request) => {
		if (gatePageMs === null) return;
		if (request.method() !== 'POST') return;
		if (!request.url().includes(CLIENT_EVENTS_PATH)) return;
		let body: Record<string, unknown>;
		try {
			body = request.postDataJSON() as Record<string, unknown>;
		} catch {
			return;
		}
		if (!isLoginPerfSpan(body)) return;
		const stampedAt = spanClientTimestampMs(body);
		if (stampedAt === null || stampedAt < gatePageMs) {
			staleRejected += 1;
			return;
		}
		captured = body;
	});
	return {
		take: () => captured,
		staleRejected: () => staleRejected,
		openAtClick: (openedAtPageMs: number) => {
			captured = null;
			staleRejected = 0;
			gatePageMs = openedAtPageMs;
		}
	};
}

export async function waitForCollectedSpan(
	page: Page,
	collector: SpanCollector,
	budget: Budget
): Promise<Record<string, unknown> | null> {
	for (;;) {
		const span = collector.take();
		if (span !== null) return span;
		if (page.isClosed()) return null;
		if (budget.expired()) return null;
		await sleep(Math.min(100, budget.waitMs()));
	}
}

// ----- navigation evidence -----------------------------------------------

export interface NavigationLog {
	/** A main-frame navigation to an origin OTHER than the SPA's. */
	reachedOffOrigin(): boolean;
	lastOffOrigin(): string | null;
}

/**
 * Record every main-frame navigation from arming onward.
 *
 * Same discipline as the login POST below, one hop later: waiting for the SPA
 * URL to come BACK cannot prove the page ever left, because the predicate is
 * already satisfied by the URL the page is sitting on. A discarded
 * `waitForURL(google)` left that hole open -- a login POST whose client-side
 * redirect never fired fell straight through to the span wait and was
 * misreported as restored-session or missing-telemetry. An OFF-ORIGIN hop is
 * the positive evidence; "some navigation happened" is not, because a reload
 * or an in-app navigation would satisfy it while the page never left.
 */
export function armNavigationLog(page: Page): NavigationLog {
	const seen: string[] = [];
	page.on('framenavigated', (frame) => {
		if (frame !== page.mainFrame()) return;
		seen.push(frame.url());
	});
	const offOrigin = (): string[] =>
		seen.filter((raw) => {
			try {
				return new URL(raw).origin !== FRONTEND_ORIGIN;
			} catch {
				return false;
			}
		});
	return {
		reachedOffOrigin: () => offOrigin().length > 0,
		lastOffOrigin: () => offOrigin().at(-1) ?? null
	};
}

/** Wait for the post-login redirect to actually leave the SPA. */
export async function waitForRedirectAway(
	navLog: NavigationLog,
	page: Page,
	budget: Budget,
	windowMs: number
): Promise<boolean> {
	const deadline = Date.now() + windowMs;
	for (;;) {
		// Only an off-origin hop counts. Every sign-in goes through Google's
		// authorize endpoint even when consent is already granted and Google
		// bounces straight back, so nothing legitimate is lost by refusing to
		// accept a navigation that stayed on the SPA.
		if (navLog.reachedOffOrigin()) return true;
		if (page.isClosed()) return false;
		if (budget.expired() || Date.now() >= deadline) return false;
		await sleep(100);
	}
}
