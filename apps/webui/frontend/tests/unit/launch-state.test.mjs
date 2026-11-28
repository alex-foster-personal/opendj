// requirement: OPS-10
// requirement: OPS-33
// requirement: PERF-UI-03
import assert from 'node:assert/strict';
import { beforeEach, test } from 'node:test';

import { loadTypeScriptModule } from './load-typescript.mjs';

const store = await loadTypeScriptModule('src/lib/launch/launch-state.svelte.ts');

/** A fake clock: timers fire only when the test advances time. */
function fakeClock() {
	let now = 0;
	let seq = 0;
	const timers = new Map();
	return {
		now: () => now,
		setTimeout: (fn, ms) => {
			const id = ++seq;
			timers.set(id, { at: now + ms, fn });
			return id;
		},
		clearTimeout: (id) => timers.delete(id),
		advance(ms) {
			const until = now + ms;
			for (;;) {
				const due = [...timers.entries()]
					.filter(([, t]) => t.at <= until)
					.sort((a, b) => a[1].at - b[1].at)[0];
				if (due === undefined) break;
				timers.delete(due[0]);
				now = due[1].at;
				due[1].fn();
			}
			now = until;
		},
		pending: () => timers.size
	};
}

let clock;
beforeEach(() => {
	store.resetLaunchForTests();
	clock = fakeClock();
	store.setLaunchClockForTests(clock);
});

const start = (o = {}) =>
	store.startLaunch({
		enabled: true,
		enabledBy: 'shell',
		variant: 'medium',
		reducedMotion: false,
		...o
	});

test('if the screen lifts when rows land mid-spin instead of after beat 3, then broken', () => {
	start();
	store.noteLaunchMilestone('engine_origin');
	store.noteLaunchMilestone('engine_health');
	store.noteLaunchMilestone('ui_prefs');
	clock.advance(500);
	store.noteLaunchMilestone('library_rows');
	assert.equal(store.launchPhase(), 'spin');
	clock.advance(1899);
	assert.equal(store.launch.lifted, false);
	clock.advance(1);
	assert.equal(store.launchPhase(), 'lifting');
	assert.equal(store.launch.liftReason, 'ready');
	clock.advance(300);
	assert.equal(store.launchPhase(), 'lifted');
});

test('if the screen does not lift within 300 ms of rows that land after beat 3, then broken', () => {
	start();
	store.noteLaunchMilestone('engine_health');
	clock.advance(6000);
	assert.equal(store.launchPhase(), 'fill');
	store.noteLaunchMilestone('library_rows');
	assert.equal(store.launchPhase(), 'lifting', 'fade starts on the same tick the rows land');
	clock.advance(300);
	assert.equal(store.launch.lifted, true);
});

test('if a skip lifts before the engine answers, or does not lift at once after, then broken', () => {
	start();
	assert.deepEqual(store.requestLaunchSkip(), { applied: false, reason: 'engine_not_answered' });
	assert.equal(store.launch.lifted, false);
	store.noteLaunchMilestone('engine_health');
	assert.equal(store.launchMirrorSnapshot().skip_allowed, true);
	assert.deepEqual(store.requestLaunchSkip(), { applied: true });
	assert.equal(store.launch.lifted, true, 'no fade wait on a skip');
	assert.equal(store.launch.liftReason, 'skipped');
	assert.deepEqual(store.requestLaunchSkip(), { applied: false, reason: 'not_showing' });
});

test('if heavy first-use work may start while the launch screen or another boot surface is up, then broken', () => {
	let menuOpen = false;
	store.registerBootSurface(() => menuOpen);
	start();
	assert.equal(store.bootSurfacesClear(), false);
	store.noteLaunchMilestone('engine_health');
	menuOpen = true;
	store.requestLaunchSkip();
	assert.equal(store.bootSurfacesClear(), false, 'the start menu still covers the app');
	menuOpen = false;
	store.bootSurfaceChanged();
	assert.equal(store.bootSurfacesClear(), true);
});

test('if the small glass hides before the full index and OJ are in, or never hides after, then broken', () => {
	start();
	store.noteLaunchMilestone('engine_origin');
	store.noteLaunchMilestone('engine_health');
	store.noteLaunchMilestone('ui_prefs');
	store.noteLaunchMilestone('library_rows');
	clock.advance(2700);
	assert.equal(store.loadingGlassMirrorSnapshot().visible, true);
	assert.deepEqual(store.loadingGlassMirrorSnapshot().pending, ['Full library', 'OJ']);
	store.noteLaunchMilestone('library_index');
	store.noteLaunchMilestone('oj');
	assert.equal(store.loadingGlassMirrorSnapshot().level, 1);
	assert.equal(store.loadingGlassMirrorSnapshot().visible, true, 'shows full first');
	clock.advance(store.BOOT_GLASS_FULL_HOLD_MS);
	assert.equal(store.loadingGlassMirrorSnapshot().visible, false);
});

test('if the sampler opening late does not hold the small glass up, then broken', () => {
	start();
	for (const id of [
		'engine_origin',
		'engine_health',
		'ui_prefs',
		'library_rows',
		'library_index',
		'oj'
	]) {
		store.noteLaunchMilestone(id);
	}
	clock.advance(2700);
	store.noteLaunchMilestone('sampler', 'pending');
	clock.advance(5000);
	assert.equal(store.loadingGlassMirrorSnapshot().visible, true);
	assert.deepEqual(store.loadingGlassMirrorSnapshot().pending, ['Sampler']);
	store.noteLaunchMilestone('sampler');
	clock.advance(store.BOOT_GLASS_FULL_HOLD_MS);
	assert.equal(store.loadingGlassMirrorSnapshot().visible, false);
});

test('if a disabled launch screen (plain browser tab) blocks anything, then broken', () => {
	store.startLaunch({
		enabled: false,
		enabledBy: 'browser',
		variant: 'medium',
		reducedMotion: false
	});
	assert.equal(store.launchPhase(), 'off');
	assert.equal(store.bootSurfacesClear(), true);
	assert.equal(store.loadingGlassMirrorSnapshot().visible, false);
	assert.equal(clock.pending(), 0, 'no timers at all');
});

test('if reduced motion still waits out the beats, then broken', () => {
	start({ reducedMotion: true });
	store.noteLaunchMilestone('engine_health');
	store.noteLaunchMilestone('library_rows');
	assert.equal(store.launchPhase(), 'lifting');
});

test('if the mirror misses phase, level, milestones or skip state, then broken', () => {
	start();
	const snap = store.launchMirrorSnapshot();
	for (const key of [
		'enabled',
		'enabled_by',
		'phase',
		'variant',
		'reduced_motion',
		'level',
		'milestones',
		'skip_allowed',
		'waiting_for',
		'lift_reason'
	]) {
		assert.ok(key in snap, key);
	}
	assert.equal(snap.waiting_for, 'Waiting for the engine to start');
	assert.equal(snap.phase, 'spin');
});
