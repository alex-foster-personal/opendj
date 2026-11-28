/**
 * @pytest.mark.requirement A11Y-14412
 * [if] a recoverable performance command failure is shown [then] role=status [else stop].
 * @pytest.mark.requirement A11Y-14412
 * [if] a successful performance command confirmation is shown [then] role=status [else stop].
 * @pytest.mark.requirement A11Y-14412
 * [if] a terminal performance command failure is shown [then] role=alert [else stop].
 */
import assert from 'node:assert/strict';
import { afterEach, before, test } from 'node:test';

import { loadTypeScriptModule } from './load-typescript.mjs';

let toasts;

before(async () => {
	toasts = await loadTypeScriptModule('src/lib/rb/toasts.svelte.ts');
});

afterEach(() => {
	toasts._resetPerformanceToastAnnouncementsForTests();
});

function sample(partial) {
	return {
		kind: 'info',
		headline: 'headline',
		message: 'message',
		logId: 't-test-1',
		groupKey: undefined,
		count: 1,
		...partial
	};
}

test('[if] a recoverable performance command failure is shown [then] it exposes status role semantics', () => {
	const built = toasts.buildPerformanceToastAnnouncement(
		sample({
			kind: 'warn',
			headline: 'Deck 1: no track loaded',
			message: 'Deck 1: no track loaded',
			groupKey: 'performance:1:play:'
		})
	);
	assert.equal(built?.status, 'recoverable-failure');
	assert.equal(built?.role, 'status');
	assert.equal(built?.ariaLive, 'polite');
	toasts.syncPerformanceToastAnnouncements([
		sample({
			kind: 'warn',
			headline: 'Deck 1: no track loaded',
			groupKey: 'performance:1:play:'
		})
	]);
	assert.equal(toasts.performanceToastAnnouncement.current?.status, 'recoverable-failure');
	assert.equal(toasts.performanceToastAnnouncement.current?.role, 'status');
});

test('[if] a successful performance command confirmation is shown [then] it exposes status role semantics', () => {
	const built = toasts.buildPerformanceToastAnnouncement(
		sample({
			kind: 'info',
			headline: 'Audio output restored',
			message: 'Audio output restored'
		})
	);
	assert.equal(built?.status, 'confirmation');
	assert.equal(built?.role, 'status');
	assert.equal(built?.ariaLive, 'polite');
	toasts.syncPerformanceToastAnnouncements([
		sample({
			kind: 'info',
			headline: 'Headphone output restored',
			message: 'Headphone output restored'
		})
	]);
	assert.equal(toasts.performanceToastAnnouncement.current?.status, 'confirmation');
});

test('[if] a terminal performance command failure is shown [then] it exposes alert role semantics', () => {
	const built = toasts.buildPerformanceToastAnnouncement(
		sample({
			kind: 'error',
			headline: 'Performance command failed - play: no track loaded on deck 1',
			message: 'Performance command failed - play: no track loaded on deck 1',
			groupKey: 'performance:1:play:'
		})
	);
	assert.equal(built?.status, 'terminal-failure');
	assert.equal(built?.role, 'alert');
	assert.equal(built?.ariaLive, 'assertive');
	toasts.syncPerformanceToastAnnouncements([
		sample({
			kind: 'error',
			headline: 'Performance command failed - cue: out of range',
			groupKey: 'performance:2:cue:1'
		})
	]);
	assert.equal(toasts.performanceToastAnnouncement.current?.status, 'terminal-failure');
	assert.equal(toasts.performanceToastAnnouncement.current?.role, 'alert');
});
