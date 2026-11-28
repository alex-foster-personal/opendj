import { test, type Page } from '@playwright/test';
import {
	AUTH_LOGIN_PATH,
	AUTH_ME_PATH,
	FRONTEND_ORIGIN,
	isResultWritten,
	LOGIN_POST_WAIT_MS,
	LOGIN_SUBMIT_KEY,
	RESULT_PATH,
	sleep,
	SIGN_IN_CLICK_ATTEMPTS,
	TIMEOUT_S,
	writeResult
} from './kpi-login-capture-helpers';
import { driveGoogleInterstitials } from './support/kpi-login-google';
import {
	armLoginSpanCollector,
	armNavigationLog,
	makeBudget,
	type SpanCollector,
	waitForCollectedSpan,
	waitForRedirectAway,
	withholdExpired,
	type Budget
} from './support/kpi-login-spans';

// ----- sign-in ------------------------------------------------------------

/**
 * Wait for the daemon's own answer about who is signed in.
 *
 * The bauble renders its SIGNED-OUT face while the deferred `refreshUser` is
 * still outstanding (UserBauble.svelte defers it out of the boot burst), so
 * "Sign in with Google" being visible does not mean `auth.user` is null yet.
 * Clicking inside that window opens the account menu instead of calling
 * `startLogin`. Returns a withhold reason when the engine never answers,
 * rather than proceeding into UI logic that cannot be right yet.
 */
async function waitForAuthSettled(page: Page, budget: Budget): Promise<string | null> {
	const response = await page
		.waitForResponse((candidate) => candidate.url().includes(AUTH_ME_PATH), {
			timeout: budget.waitMs()
		})
		.catch(() => null);
	if (response === null) {
		return `engine did not answer ${AUTH_ME_PATH} before the capture budget expired`;
	}
	if (!response.ok()) {
		return `engine answered ${AUTH_ME_PATH} with HTTP ${response.status()}`;
	}
	return null;
}

async function waitForSignInReady(page: Page, budget: Budget) {
	const signInButton = page.getByRole('button', { name: 'Sign in with Google' });
	const signedInButton = page.getByRole('button', { name: /^Signed in as / });
	await Promise.race([
		signInButton.waitFor({ state: 'visible', timeout: budget.waitMs() }),
		signedInButton.waitFor({ state: 'visible', timeout: budget.waitMs() })
	]);
	if (await signedInButton.isVisible()) {
		await signedInButton.click({ timeout: budget.waitMs() });
		await page.getByRole('menuitem', { name: 'Sign out' }).click({ timeout: budget.waitMs() });
		await signInButton.waitFor({ state: 'visible', timeout: budget.waitMs() });
	}
	await page.waitForFunction(
		() => {
			const button = document.querySelector(
				'button[aria-label="Sign in with Google"]'
			) as HTMLButtonElement | null;
			return button !== null && !button.disabled;
		},
		{ timeout: budget.waitMs() }
	);
	return signInButton;
}

// ----- submit marks -------------------------------------------------------

type SubmitMarks =
	| { state: 'read'; hasSubmit: boolean; hasNavigate: boolean }
	| { state: 'corrupt' }
	| { state: 'unreadable' };

/**
 * Read the client's login marks, tolerating the post-login navigation.
 *
 * `page.evaluate` throws "Execution context was destroyed" when the SPA
 * navigates mid-call, which used to crash the capture instead of withholding.
 * This runs on the DIAGNOSTIC path only -- a captured span already proves the
 * marks existed, because `completeLibraryUsable` returns early without them.
 *
 * `corrupt` is deliberately NOT folded into "absent": malformed stored state
 * means the sign-in lifecycle DID run and wrote something, so reporting
 * restored-session there would state the opposite of what happened.
 */
async function readSubmitMarks(page: Page, attempts = 5): Promise<SubmitMarks> {
	for (let attempt = 0; attempt < attempts; attempt += 1) {
		if (page.isClosed()) break;
		try {
			return await page.evaluate((key): SubmitMarks => {
				const raw = sessionStorage.getItem(key);
				if (raw === null) {
					return { state: 'read', hasSubmit: false, hasNavigate: false };
				}
				try {
					const parsed = JSON.parse(raw) as { t0?: number; tNavigate?: number };
					return {
						state: 'read',
						hasSubmit: typeof parsed.t0 === 'number',
						hasNavigate: typeof parsed.tNavigate === 'number'
					};
				} catch {
					return { state: 'corrupt' };
				}
			}, LOGIN_SUBMIT_KEY);
		} catch {
			await sleep(250);
		}
	}
	return { state: 'unreadable' };
}

/**
 * Drop any mark left over from an earlier lifecycle, so the span we accept can
 * only belong to the click this run drives. Returns a reason on failure: a
 * surviving stale mark would let `completeLibraryUsable` post a span timed
 * from the PREVIOUS login, and the capture would score it as this one.
 */
async function clearSubmitMark(page: Page): Promise<string | null> {
	try {
		await page.evaluate((key) => {
			sessionStorage.removeItem(key);
		}, LOGIN_SUBMIT_KEY);
		return null;
	} catch (exc) {
		const detail = exc instanceof Error ? exc.message.split('\n')[0] : String(exc);
		return `cannot isolate this run: ${LOGIN_SUBMIT_KEY} could not be cleared before the click (${detail})`;
	}
}

// ----- proof of submit ----------------------------------------------------

/**
 * Click Sign in and PROVE the click started a login, retrying the bauble race.
 *
 * `waitForURL` back to the SPA cannot carry this proof: when the click never
 * navigated, the current URL already satisfies the predicate and the wait
 * passes trivially, so a click that opened the account menu (or a daemon that
 * refused the login) was indistinguishable from a completed round trip and
 * withheld as "restored-session" -- the wrong reason, measured once in 14 runs.
 * The login POST is the presence-of-the-good-thing check: it exists only when
 * `startLogin` actually ran. Returns null on success, else a withhold reason.
 */
async function driveSignInClick(
	page: Page,
	budget: Budget,
	collector: SpanCollector
): Promise<string | null> {
	for (let attempt = 1; attempt <= SIGN_IN_CLICK_ATTEMPTS; attempt += 1) {
		if (budget.expired()) return `capture budget of ${TIMEOUT_S}s expired before the sign-in click`;
		const signInButton = await waitForSignInReady(page, budget);
		const clearReason = await clearSubmitMark(page);
		if (clearReason !== null) return clearReason;
		const waitMs = Math.min(budget.waitMs(), LOGIN_POST_WAIT_MS);
		const isLoginPost = (method: string, url: string): boolean =>
			method === 'POST' && url.includes(AUTH_LOGIN_PATH);
		// The REQUEST proves the click submitted; the RESPONSE proves the
		// daemon accepted it. Reading submission off the response conflates
		// "never submitted" with "submitted and the answer stalled", and the
		// retry below would then fire a SECOND login start for a click that
		// had already worked.
		const loginRequest = page
			.waitForRequest((request) => isLoginPost(request.method(), request.url()), {
				timeout: waitMs
			})
			.catch(() => null);
		const loginResponse = page
			.waitForResponse((response) => isLoginPost(response.request().method(), response.url()), {
				timeout: waitMs
			})
			.catch(() => null);
		// Read the gate from the PAGE's clock, the same one `recordPerfSpan`
		// stamps spans with, as the last thing before the click. Every span
		// the page had already built carries an earlier stamp and is refused
		// no matter when Playwright gets around to delivering it.
		collector.openAtClick(await page.evaluate(() => Date.now()));
		// Bounded by the capture budget, not Playwright's default action
		// timeout: a covered or permanently disabled control would otherwise
		// wait until the test deadline, where the teardown happens INSTEAD of
		// the catch block that writes a withheld result.
		await signInButton.click({ timeout: budget.waitMs() });
		const request = await loginRequest;
		if (request === null) {
			// No POST at all: the click hit the bauble in its signed-in state
			// and opened the account menu instead of calling startLogin.
			// Close it and retry -- this is the only retryable case.
			await page.keyboard.press('Escape').catch(() => null);
			continue;
		}
		const response = await loginResponse;
		if (response === null) {
			return `cannot start sign-in: ${AUTH_LOGIN_PATH} was submitted but the daemon did not answer within ${Math.round(waitMs / 1000)}s`;
		}
		if (!response.ok()) {
			return `cannot start sign-in: daemon refused the login start (HTTP ${response.status()})`;
		}
		return null;
	}
	return 'sign-in click did not start a login (the bauble stayed in its signed-in state)';
}

async function ensurePerformance(page: Page, budget: Budget): Promise<void> {
	if (new URL(page.url()).pathname !== '/performance') {
		await page.goto('/performance', { timeout: budget.waitMs() });
	}
}

// ----- capture ------------------------------------------------------------

test('capture S13 login submit-to-library-usable span', async ({ page }) => {
	if (!RESULT_PATH) {
		throw new Error('KPI_CAPTURE_RESULT is required');
	}
	const budget = makeBudget(TIMEOUT_S * 1000);
	try {
		// Arm span collection BEFORE the click that can produce one (see armLoginSpanCollector).
		const collector = armLoginSpanCollector(page);

		const authSettled = waitForAuthSettled(page, budget);
		await page.goto('/performance', { timeout: budget.waitMs() });
		const authReason = await authSettled;
		if (authReason !== null) {
			writeResult({ ok: false, span: null, reason: `cannot drive sign-in: ${authReason}` });
			return;
		}

		const navLog = armNavigationLog(page);
		const clickReason = await driveSignInClick(page, budget, collector);
		if (clickReason !== null) {
			writeResult({ ok: false, span: null, reason: clickReason });
			return;
		}

		// The POST proved the login STARTED. This proves the browser actually
		// left, which is what makes a later return to the SPA mean anything.
		const leftTheSpa = await waitForRedirectAway(
			navLog,
			page,
			budget,
			Math.min(budget.remainingMs(), LOGIN_POST_WAIT_MS)
		);
		if (!leftTheSpa) {
			writeResult({
				ok: false,
				span: null,
				reason:
					'cannot complete real Google login: the login started but the browser never navigated away from the SPA (no redirect to the consent URL)'
			});
			return;
		}
		const googleClickError = await driveGoogleInterstitials(page, budget);

		if (budget.expired()) {
			withholdExpired('the login round trip completed');
			return;
		}
		try {
			await page.waitForURL(
				(url) => {
					if (url.origin !== FRONTEND_ORIGIN) return false;
					return url.pathname === '/' || url.pathname === '/performance';
				},
				{ timeout: budget.waitMs() }
			);
		} catch {
			if (googleClickError !== null) {
				writeResult({
					ok: false,
					span: null,
					reason: `cannot complete real Google login: a consent control refused the click (${googleClickError})`
				});
				return;
			}
			const host = new URL(page.url()).hostname;
			if (host.includes('google.')) {
				const title = await page.title().catch(() => 'title unreadable');
				writeResult({
					ok: false,
					span: null,
					reason: `cannot complete real Google login: stuck on Google (${title})`
				});
				return;
			}
			writeResult({
				ok: false,
				span: null,
				reason: 'cannot complete real Google login: callback did not return to the SPA'
			});
			return;
		}

		await ensurePerformance(page, budget);

		const span = await waitForCollectedSpan(page, collector, budget);
		if (span !== null) {
			writeResult({ ok: true, span, reason: null });
			return;
		}

		// A span DID arrive, it just belonged to an earlier login. The
		// lifecycle is healthy; the mark reads below would describe a
		// telemetry fault that did not happen.
		const stale = collector.staleRejected();
		if (stale > 0) {
			writeResult({
				ok: false,
				span: null,
				reason: `stale-span-only: ${stale} login perf-span POST(s) arrived but every one was stamped before this run's sign-in click, so none can be scored as this login`
			});
			return;
		}

		// No span at all. Only now do the marks tell us anything: read them to say WHY.
		const marks = await readSubmitMarks(page);
		if (marks.state === 'unreadable') {
			writeResult({
				ok: false,
				span: null,
				reason:
					'missing-telemetry: no perf-span POST and the page context could not be read to classify it'
			});
			return;
		}
		if (marks.state === 'corrupt') {
			writeResult({
				ok: false,
				span: null,
				reason: `missing-telemetry: no perf-span POST and ${LOGIN_SUBMIT_KEY} held unparseable state (the sign-in lifecycle ran and wrote something)`
			});
			return;
		}
		if (!marks.hasSubmit || !marks.hasNavigate) {
			// NOT restored-session. We only reach here after driveSignInClick
			// observed POST /api/v1/auth/login, which proves startLogin ran and
			// therefore that markLoginSubmit was called. Saying the session was
			// restored without driving Sign in would assert the opposite of
			// something this run has already established.
			const missing = !marks.hasSubmit ? 'submit' : 'navigate';
			writeResult({
				ok: false,
				span: null,
				reason: `missing-telemetry: the login was submitted but the ${missing} mark is absent afterwards (client telemetry lifecycle broken, not a restored session)`
			});
			return;
		}
		writeResult({
			ok: false,
			span: null,
			reason:
				'missing-telemetry: login marks present but no perf-span POST (library-usable hooks absent or library did not reach first paint)'
		});
	} catch (exc) {
		// Every interaction above can throw -- a detached control, a timeout,
		// a closed context -- and an unwritten KPI_CAPTURE_RESULT would leave
		// capture_s13.py guessing from an exit code. The contract is that a
		// capture that cannot measure still says WHY, so say why here too.
		if (!isResultWritten()) {
			const detail = exc instanceof Error ? exc.message.split('\n')[0] : String(exc);
			writeResult({ ok: false, span: null, reason: `capture aborted before a verdict: ${detail}` });
		}
	}
});
