/**
 * DIALQ: queued and running ramps as the controls and waveform show them.
 *
 * Regression lines:
 * - if a ramp queued for the next bar shows no ghost (target) before it starts then broken
 * - if two controls queued one after the other do not both stay scheduled then broken
 * - if the refresh timer stays armed with nothing scheduled (idle frames) then broken
 * - if the waveform overlay for a deck ignores a queued EQ move on it then broken
 * - if an older ramp's end removes a newer ramp on the same control then broken
 */
import assert from 'node:assert/strict';
import { afterEach, before, test } from 'node:test';

import { loadTypeScriptModule } from './load-typescript.mjs';

let rs;

before(async () => {
	rs = await loadTypeScriptModule('src/lib/rb/ramp-schedule.svelte.ts');
});

afterEach(() => rs._resetRampScheduleForTests());

const grid = Array.from({ length: 200 }, (_, i) => ({ n: (i % 4) + 1, time_ms: 1000 + i * 500 }));
const clockAt = (position_ms) => () => ({ position_ms, beatgrid: grid, speed: 1 });

function entry(key, over = {}) {
	return {
		key,
		deck: 1,
		command_type: 'eq',
		part: 'low',
		from: 0.5,
		to: 0.25,
		unit: 'beats',
		start_ms: 5000,
		end_ms: 7000,
		deck_span: { start_ms: 5000, end_ms: 7000 },
		readClock: clockAt(3250),
		...over
	};
}

test('a queued ramp shows its ghost target and a beat countdown before it starts', () => {
	rs.beginScheduledRamp(entry('1:low'));
	assert.deepEqual(rs.scheduledRampPresentation('1:low'), { from: 0.5, target: 0.25, progress: 0 });
	const countdown = rs.scheduledRampCountdown('1:low');
	assert.equal(countdown.left, 4);
	assert.equal(countdown.label, '4');
	assert.equal(countdown.unit, 'beats');
	assert.equal(countdown.period_ms, 500);
});

test('two controls queued one after the other both stay scheduled', () => {
	rs.beginScheduledRamp(entry('1:low'));
	rs.beginScheduledRamp(entry('2:high', { deck: 2, part: 'high', to: 0.75 }));
	assert.equal(rs.scheduledRamps().length, 2);
	assert.equal(rs.scheduledRampPresentation('1:low').target, 0.25);
	assert.equal(rs.scheduledRampPresentation('2:high').target, 0.75);
});

test('an older ramp ending does not remove a newer ramp on the same control', () => {
	const older = rs.beginScheduledRamp(entry('1:low'));
	const newer = rs.beginScheduledRamp(entry('1:low', { to: 1 }));
	rs.endScheduledRamp('1:low', older);
	assert.equal(rs.scheduledRampPresentation('1:low').target, 1);
	rs.endScheduledRamp('1:low', newer);
	assert.equal(rs.scheduledRampPresentation('1:low'), null);
});

test('nothing scheduled means no armed timer', () => {
	assert.equal(rs._rampScheduleTimerArmedForTests(), false);
	const token = rs.beginScheduledRamp(entry('1:low'));
	assert.equal(rs._rampScheduleTimerArmedForTests(), true);
	rs.endScheduledRamp('1:low', token);
	assert.equal(rs._rampScheduleTimerArmedForTests(), false);
});

test('a running ramp has no countdown but keeps its ghost', () => {
	rs.beginScheduledRamp(entry('1:low', { readClock: clockAt(6000) }));
	assert.equal(rs.scheduledRampCountdown('1:low'), null);
	assert.equal(rs.scheduledRampPresentation('1:low').progress, 0.5);
});

test('seconds mode counts whole seconds with an s label', () => {
	rs._setRampScheduleNowForTests(() => 1000);
	rs.beginScheduledRamp(
		entry('1:low', { unit: 'seconds', start_ms: 4500, end_ms: 8500, readClock: null })
	);
	const countdown = rs.scheduledRampCountdown('1:low');
	assert.equal(countdown.label, '4s');
	assert.equal(countdown.period_ms, 1000);
});

test('the deck overlay carries the queued EQ move as an incoming plan span with its curve', () => {
	rs.beginScheduledRamp(entry('1:low'));
	rs.beginScheduledRamp(
		entry('1:trim', {
			command_type: 'trim',
			part: null,
			deck_span: { start_ms: 9000, end_ms: 9500 }
		})
	);
	const overlay = rs.scheduledRampDeckOverlay(1);
	assert.equal(overlay.role, 'incoming');
	assert.equal(overlay.start_ms, 5000);
	assert.equal(overlay.end_ms, 9500);
	assert.deepEqual(overlay.curves, [
		{
			name: 'eq_low',
			points: [
				[5000, 0.5],
				[7000, 0.25]
			]
		}
	]);
	assert.equal(rs.scheduledRampDeckOverlay(2), null);
});
