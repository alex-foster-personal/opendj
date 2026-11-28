/**
 * DIALQ (private-path-redacted): a plain click selects a dial, a digit glides it,
 * Opt+digit queues the glide, and both moves keep running.
 *
 * the maintainer, Fri 20 Nov 2026: "I could eg click a dial hit 3 then another hit another and hit 7
 * and they'd keep playing ... The dial itself should have a ghost appear instantly".
 *
 * With no deck playing there is no master grid, so the queue counts seconds (Opt = 4 s)
 * and the countdown says so. That is the path this default-config run can reach; the
 * beat-counted path and the waveform band are pinned by the unit tests.
 *
 * Acceptance tests, "[if] <scenario> [then ⛔️]":
 * - [if] a plain click on a dial does not select it (colour class, no outline box) [then ⛔️]
 * - [if] 3 on the first dial shows no ghost at once [then ⛔️]
 * - [if] clicking a second dial does not move the selection to it [then ⛔️]
 * - [if] Opt+7 on the second dial shows no countdown before it moves, or the countdown is not in seconds [then ⛔️]
 * - [if] the first dial stops moving when the second is queued [then ⛔️]
 * - [if] the second dial never reaches its target after the countdown [then ⛔️]
 * - [if] Esc leaves the dial selected [then ⛔️]
 */
import { expect, test, type Locator, type Page } from '@playwright/test';

import { waitForPerformanceIpc } from './support/performance-ready';

const knob = (page: Page, id: string): Locator => page.locator(`[data-knob-id="${id}"]`);

async function _value(dial: Locator): Promise<number> {
	const raw = await dial.getAttribute('aria-valuenow');
	const value = raw === null ? Number.NaN : Number.parseFloat(raw);
	if (!Number.isFinite(value)) throw new Error(`knob aria-valuenow is not a number: ${raw}`);
	return value;
}

async function _open(page: Page): Promise<void> {
	test.setTimeout(120_000);
	await page.setViewportSize({ width: 1440, height: 1000 });
	await page.goto('/performance');
	await expect(knob(page, '1:low')).toBeVisible({ timeout: 60_000 });
	await waitForPerformanceIpc(page);
}

test('click a dial, 3, click another, Opt+7: both glide, the queued one shows its ghost and countdown first', async ({
	page
}) => {
	await _open(page);
	const low = knob(page, '1:low');
	const high = knob(page, '2:high');
	const lowStart = await _value(low);
	const highStart = await _value(high);

	await low.click();
	await expect(low).toHaveClass(/knob-selected/);
	await expect(low.locator('.dialq-glow')).toHaveCount(1);
	const outline = await low.evaluate((el) => getComputedStyle(el).outlineStyle);
	expect(outline, 'a selected dial is shown by colour and glow, never an outline box').toBe('none');

	await page.keyboard.press('3');
	await expect(page.getByTestId('commanded-ghost-1:low')).toBeVisible();

	await high.click();
	await expect(high).toHaveClass(/knob-selected/);
	await expect(low).not.toHaveClass(/knob-selected/);

	// Opt+7: code Digit7 with Alt held (macOS gives a different key, never a different code).
	await page.keyboard.down('Alt');
	await page.keyboard.press('Digit7');
	await page.keyboard.up('Alt');

	const countdown = page.getByTestId('dial-countdown-2:high');
	await expect(countdown).toBeVisible();
	await expect(countdown).toHaveAttribute('data-unit', 'seconds');
	await expect(page.getByTestId('commanded-ghost-2:high')).toBeVisible();
	expect(
		Math.abs((await _value(high)) - highStart),
		'the queued dial moved before its start'
	).toBeLessThan(0.02);

	// The first glide carries on while the second waits.
	await expect
		.poll(() => _value(low), {
			message: 'the first dial stopped when the second was queued',
			timeout: 8_000
		})
		.toBeLessThan(lowStart - 0.05);

	// After the 4 s wait the second glide runs to 7 = 0.75 over 4 s.
	await expect(countdown).toBeHidden({ timeout: 8_000 });
	await expect
		.poll(() => _value(high), { message: 'the queued dial never reached 7', timeout: 10_000 })
		.toBeGreaterThan(0.74);
	await expect.poll(() => _value(low), { timeout: 10_000 }).toBeLessThan(0.26);

	await page.keyboard.press('Escape');
	await expect(high).not.toHaveClass(/knob-selected/);
});

test('agent parity: dial_select, dial_queue in 8 and dial_cancel drive the same selection, countdown and stop', async ({
	page
}) => {
	await _open(page);
	const mid = knob(page, '1:mid');
	const dispatch = (command: Record<string, unknown>) =>
		page.evaluate(async (c) => {
			const ipc = window.musicDjToolsPerformance;
			if (ipc === undefined) throw new Error('performance IPC is not installed');
			await ipc.dispatch(c as never);
		}, command);

	await dispatch({ type: 'dial_select', control: '1:mid' });
	await expect(mid).toHaveClass(/knob-selected/);

	await dispatch({ type: 'dial_queue', control: '1:mid', digit: 9, at: 'now', in_beats: 8 });
	const countdown = page.getByTestId('dial-countdown-1:mid');
	await expect(countdown).toHaveAttribute('data-unit', 'seconds');
	await expect(countdown).toHaveAttribute('data-left', /^[78]$/);
	await expect(page.getByTestId('commanded-ghost-1:mid')).toBeVisible();

	await dispatch({ type: 'dial_cancel', control: '1:mid' });
	await expect(countdown).toBeHidden();
	await expect(page.getByTestId('commanded-ghost-1:mid')).toBeHidden();

	await dispatch({ type: 'dial_select', control: 'none' });
	await expect(mid).not.toHaveClass(/knob-selected/);
});
