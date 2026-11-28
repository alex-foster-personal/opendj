import type { Locator, Page } from '@playwright/test';
import { sleep } from '../kpi-login-capture-helpers';
import type { Budget } from './kpi-login-spans';

/** Consent-screen affordances, by exact visible label. */
const GOOGLE_PROCEED = /^(continue|allow|next|confirm)$/i;
/** Chooser controls that are NOT an account row. `remove` is load-bearing:
 * the chooser carries a hidden "Yes, remove" dialog we must never click. */
const GOOGLE_CHOOSER_NOISE = /use another account|remove|cancel|done|sign out|forgot/i;
const GOOGLE_HOST_FRAGMENT = 'accounts.google.com';
/** Google's own screens are not the KPI; cap the time spent on them. */
const GOOGLE_DRIVE_MAX_MS = 45_000;
const GOOGLE_DRIVE_MAX_ROUNDS = 8;

export interface GoogleClickOutcome {
	clicked: boolean;
	/** Set when a control was FOUND but its click failed; null otherwise. */
	error: string | null;
}

/** Click `locator`, distinguishing "did not click" from "was not there". */
async function clickGoogleControl(locator: Locator, label: string): Promise<GoogleClickOutcome> {
	try {
		await locator.click({ timeout: 5_000 });
		return { clicked: true, error: null };
	} catch (exc) {
		const detail = exc instanceof Error ? exc.message.split('\n')[0] : String(exc);
		return { clicked: false, error: `${label}: ${detail}` };
	}
}

/**
 * Click through Google's account chooser and consent screen.
 *
 * `build_authorization_url` sends `prompt=consent` (apps/webui/server/auth.py),
 * which makes Google park on the chooser and then the consent screen on EVERY
 * sign-in, live session or not. So replaying a pre-consented storageState --
 * the only way this capture can run unattended -- stalls on a screen that
 * needs a click, and the capture withheld with "stuck on Google" while the
 * session was in fact perfectly valid.
 *
 * Driving these clicks does not touch the scored number: the KPI is
 * `pre_navigate_ms + post_navigate_ms`, which excludes Google by construction.
 */
async function clickOneGoogleAffordance(page: Page): Promise<GoogleClickOutcome> {
	const proceed = page.getByRole('button', { name: GOOGLE_PROCEED });
	const proceedCount = await proceed.count().catch(() => 0);
	for (let index = 0; index < proceedCount; index += 1) {
		const button = proceed.nth(index);
		if (!(await button.isVisible().catch(() => false))) continue;
		return clickGoogleControl(button, 'consent button');
	}
	// An account row is the one control carrying an email address; matching on
	// that rather than on a name keeps a real identity out of this repository.
	const rows = page.locator('[role="link"], [role="button"], li');
	const rowCount = Math.min(await rows.count().catch(() => 0), 40);
	for (let index = 0; index < rowCount; index += 1) {
		const row = rows.nth(index);
		if (!(await row.isVisible().catch(() => false))) continue;
		const text = (await row.innerText().catch(() => '')).trim();
		if (text === '' || !text.includes('@')) continue;
		if (GOOGLE_CHOOSER_NOISE.test(text)) continue;
		return clickGoogleControl(row, 'account row');
	}
	return { clicked: false, error: null };
}

/**
 * Returns the last FAILED click, if any, so the caller can name the real
 * cause instead of the generic "stuck on Google" it would otherwise reach.
 * A click that did not happen is never counted as a round of progress: a
 * blocked or detached control would otherwise burn the round budget while
 * looking like forward motion.
 */
export async function driveGoogleInterstitials(page: Page, budget: Budget): Promise<string | null> {
	const deadline = Date.now() + Math.min(budget.remainingMs(), GOOGLE_DRIVE_MAX_MS);
	let lastError: string | null = null;
	for (let round = 0; round < GOOGLE_DRIVE_MAX_ROUNDS; round += 1) {
		if (page.isClosed()) return lastError;
		if (budget.expired() || Date.now() >= deadline) return lastError;
		if (!page.url().includes(GOOGLE_HOST_FRAGMENT)) return null;
		await page
			.waitForLoadState('domcontentloaded', { timeout: Math.min(10_000, budget.waitMs()) })
			.catch(() => null);
		const outcome = await clickOneGoogleAffordance(page);
		if (outcome.error !== null) lastError = outcome.error;
		if (!outcome.clicked) {
			round -= 1;
			if (outcome.error === null) {
				// Nothing actionable on screen yet; wait for it to render.
				await sleep(1_000);
				continue;
			}
			// A control was there and refused the click. Retrying the same
			// control cannot help, so stop and let the caller report it.
			return lastError;
		}
		await sleep(1_500);
	}
	return lastError;
}
