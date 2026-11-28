// requirement: OPS-10
// requirement: OPS-33
// requirement: PERF-UI-03
import assert from 'node:assert/strict';
import { test } from 'node:test';

import { loadTypeScriptModule } from './load-typescript.mjs';

const timing = await loadTypeScriptModule('src/lib/launch/launch-timing.ts');
const progress = await loadTypeScriptModule('src/lib/launch/launch-progress.ts');
const enable = await loadTypeScriptModule('src/lib/launch/launch-enable.ts');

const done = (overrides = {}) => ({ ...progress.initialMilestones(), ...overrides });

test('if the three timing variants are not about 1.6, 2.4 and 3.2 s with medium shipping, then broken', () => {
	const { LAUNCH_VARIANTS, launchBeatsMs, LAUNCH_VARIANT_DEFAULT, LAUNCH_BEATS_MAX_MS } = timing;
	assert.equal(launchBeatsMs(LAUNCH_VARIANTS.short, false), 1600);
	assert.equal(launchBeatsMs(LAUNCH_VARIANTS.medium, false), 2400);
	assert.equal(launchBeatsMs(LAUNCH_VARIANTS.slow, false), 3200);
	assert.equal(LAUNCH_VARIANT_DEFAULT, 'medium');
	for (const v of Object.values(LAUNCH_VARIANTS)) {
		assert.ok(launchBeatsMs(v, false) <= LAUNCH_BEATS_MAX_MS, `${v.id} beats within the ceiling`);
		assert.ok(
			Number.isInteger(v.spinTurns) && v.spinTurns >= 1,
			`${v.id} spin lands on whole turns`
		);
	}
});

test('if the beats do not run spin, close, wordmark, fill in that order, then broken', () => {
	const v = timing.LAUNCH_VARIANTS.medium;
	const at = (ms) => timing.launchBeatAt(ms, v, false);
	assert.equal(at(0), 'spin');
	assert.equal(at(v.spinMs - 1), 'spin');
	assert.equal(at(v.spinMs), 'close');
	assert.equal(at(v.spinMs + v.closeMs), 'wordmark');
	assert.equal(at(2400), 'fill');
	assert.equal(
		timing.launchBeatAt(0, v, true),
		'fill',
		'reduced motion skips straight to the static frame'
	);
	assert.equal(timing.launchBeatsMs(v, true), 0);
});

test('if an unknown launch_variant is accepted silently, then broken', () => {
	assert.equal(timing.parseLaunchVariant(null), 'medium');
	assert.equal(timing.parseLaunchVariant('slow'), 'slow');
	assert.throws(() => timing.parseLaunchVariant('fast'), /short, medium or slow/);
});

test('if the launch glass reads full at the lift, then broken (the rest is still loading)', () => {
	const ready = done({
		engine_origin: 'done',
		engine_health: 'done',
		ui_prefs: 'done',
		library_rows: 'done'
	});
	assert.equal(progress.launchScreenLevel(ready), progress.LAUNCH_LIFT_LEVEL);
	assert.ok(progress.LAUNCH_LIFT_LEVEL < 1);
	assert.ok(
		progress.bootGlassLevel(ready) < 1,
		'small glass not full until the index, sampler and OJ are in'
	);
	const all = { ...ready, library_index: 'done', sampler: 'done', oj: 'done' };
	assert.equal(progress.bootGlassLevel(all), 1);
	assert.equal(
		progress.launchScreenLevel(done()),
		0,
		'nothing in, nothing shown: no fake progress'
	);
});

test('if a not-needed milestone holds the glass below full, then broken', () => {
	const all = done({
		engine_origin: 'done',
		engine_health: 'done',
		ui_prefs: 'done',
		library_rows: 'done',
		library_index: 'done',
		oj: 'done',
		sampler: 'not_needed'
	});
	assert.equal(progress.bootGlassLevel(all), 1);
	assert.deepEqual(progress.pendingMilestones(all), []);
});

test('if the level ever goes down as milestones arrive, then broken', () => {
	let m = done();
	let last = 0;
	for (const id of [
		'engine_origin',
		'engine_health',
		'ui_prefs',
		'library_rows',
		'library_index',
		'oj'
	]) {
		m = { ...m, [id]: 'done' };
		const level = progress.bootGlassLevel(m);
		assert.ok(level > last, `${id} raises the level`);
		last = level;
	}
});

const liftInput = (o) => ({
	elapsedMs: 0,
	beatsMs: 2400,
	milestones: done(),
	engineAnsweredAtMs: null,
	skipRequested: false,
	...o
});

test('if it lifts before beats 1 to 3 have played on a fast start, then broken', () => {
	const rows = done({ engine_health: 'done', library_rows: 'done' });
	assert.equal(
		progress.launchLiftReason(
			liftInput({ elapsedMs: 2399, milestones: rows, engineAnsweredAtMs: 0 })
		),
		null
	);
	assert.equal(
		progress.launchLiftReason(
			liftInput({ elapsedMs: 2400, milestones: rows, engineAnsweredAtMs: 0 })
		),
		'ready'
	);
});

test('if it lifts before the first library rows on a slow start, then broken', () => {
	const noRows = done({ engine_health: 'done' });
	assert.equal(
		progress.launchLiftReason(
			liftInput({ elapsedMs: 9000, milestones: noRows, engineAnsweredAtMs: 100 })
		),
		null
	);
});

test('if a skip is honoured before the engine answers, or refused after, then broken', () => {
	const before = liftInput({ elapsedMs: 500, skipRequested: true });
	assert.equal(progress.launchLiftReason(before), null);
	assert.equal(progress.launchWaitingFor(before.milestones), 'Waiting for the engine to start');
	const after = liftInput({
		elapsedMs: 500,
		skipRequested: true,
		milestones: done({ engine_health: 'done' }),
		engineAnsweredAtMs: 400
	});
	assert.equal(progress.launchLiftReason(after), 'skipped');
});

test('if the screen can trap the user (no 45 s or 60 s escape), then broken', () => {
	const answered = done({ engine_health: 'done' });
	assert.equal(
		progress.launchLiftReason(
			liftInput({ elapsedMs: 45_099, milestones: answered, engineAnsweredAtMs: 100 })
		),
		null
	);
	assert.equal(
		progress.launchLiftReason(
			liftInput({ elapsedMs: 45_100, milestones: answered, engineAnsweredAtMs: 100 })
		),
		'no_rows_timeout'
	);
	assert.equal(progress.launchLiftReason(liftInput({ elapsedMs: 59_999 })), null);
	assert.equal(progress.launchLiftReason(liftInput({ elapsedMs: 60_000 })), 'no_engine_timeout');
});

test('if the controller would need a frame loop (no single next check time), then broken', () => {
	assert.equal(progress.launchNextCheckMs(liftInput({ elapsedMs: 10 })), 2400);
	const rows = done({ engine_health: 'done', library_rows: 'done' });
	assert.equal(
		progress.launchNextCheckMs(
			liftInput({ elapsedMs: 2400, milestones: rows, engineAnsweredAtMs: 0 })
		),
		null
	);
	assert.equal(
		progress.launchNextCheckMs(
			liftInput({
				elapsedMs: 3000,
				milestones: done({ engine_health: 'done' }),
				engineAnsweredAtMs: 1000
			})
		),
		46_000
	);
});

test('if the launch screen shows in a plain browser tab without ?launch=1 (e2e would stall), then broken', () => {
	const r = enable.resolveLaunchEnable;
	assert.deepEqual(r({ shellKind: 'electron', search: '', mainWindow: true }), {
		enabled: true,
		enabledBy: 'shell',
		variant: 'medium'
	});
	assert.equal(r({ shellKind: null, search: '', mainWindow: true }).enabled, false);
	assert.equal(
		r({ shellKind: null, search: '?launch=1&launch_variant=slow', mainWindow: true }).variant,
		'slow'
	);
	assert.equal(r({ shellKind: null, search: '?launch=1', mainWindow: true }).enabled, true);
	assert.equal(r({ shellKind: 'electron', search: '?launch=0', mainWindow: true }).enabled, false);
	assert.equal(r({ shellKind: 'electron', search: '', mainWindow: false }).enabled, false);
	assert.throws(
		() => r({ shellKind: null, search: '?launch=yes', mainWindow: true }),
		/launch must be 0 or 1/
	);
});
