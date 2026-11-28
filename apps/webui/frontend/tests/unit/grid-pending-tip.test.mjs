// requirement: WEBUI-16238
/**
 * Issue 16234: right after import the own beatgrid lane has not run yet, so
 * beat loop and Beat Sync must say the grid is still analysing, not that the
 * track has no beatgrid. A lane that failed or declined keeps "no beatgrid".
 */
import assert from 'node:assert/strict';
import { before, test } from 'node:test';

import { loadTypeScriptModule } from './load-typescript.mjs';

const PENDING_REASON = 'no own beatgrid record for this track yet';
let grid;
let loops;

before(async () => {
	grid = await loadTypeScriptModule('src/lib/player/grid-features.ts');
	loops = await loadTypeScriptModule('src/lib/components/rb/deck/loop-cluster-actions.ts');
});

function anlz(status, reason) {
	return {
		beatgrid: { source: 'own', status, reason, beat_count: 0, beats: [] },
		beatgrid_source: 'own',
		beatgrid_own_unavailable_reason: reason
	};
}

function deck(a) {
	return { stable_id: 't1', duration_ms: 200000, position_ms: 0, loop: null, anlz: a };
}

test('if an own grid with no record yet is not called pending then broken', () => {
	assert.equal(grid.ownBeatgridPending(anlz('missing', PENDING_REASON)), true);
});

test('if a failed or declined lane, or no payload, is called pending then broken', () => {
	assert.equal(grid.ownBeatgridPending(anlz('failed', 'beat tracker declined')), false);
	assert.equal(grid.ownBeatgridPending(anlz('missing', 'own beatgrid lane declined')), false);
	assert.equal(grid.ownBeatgridPending(null), false);
});

test('if beat loop and beat sync tips say no beatgrid while pending then broken', () => {
	const d = deck(anlz('missing', PENDING_REASON));
	assert.equal(
		loops.loopDisabledTip({ pending: false, deck: d, beatLength: 4 }),
		grid.GRID_PENDING_TIP
	);
	assert.equal(
		loops.intervalChoiceTip({
			n: 4,
			pending: false,
			deck: d,
			gridBeatCount: 0,
			engagedIntervalLength: null,
			canChoose: false
		}),
		grid.GRID_PENDING_TIP
	);
	assert.equal(grid.beatSyncInertTip(d), grid.GRID_PENDING_TIP);
	assert.match(grid.GRID_PENDING_TIP, /still analysing/);
});

test('if a failed lane loses the no beatgrid wording then broken', () => {
	const d = deck(anlz('failed', 'beat tracker declined'));
	assert.match(loops.loopDisabledTip({ pending: false, deck: d, beatLength: 4 }), /no beatgrid/);
	assert.equal(grid.beatSyncInertTip(d), 'beat tracker declined');
});

test('pending BPM loops share the estimate policy without enabling beat sync', () => {
	/** [if] a pending deck has BPM [then] Web Audio offers estimated loops, [else stop]. */
	const d = { ...deck(anlz('missing', PENDING_REASON)), bpm: 124 };
	const args = {
		n: 4,
		pending: false,
		deck: d,
		engaged: false,
		engagedIntervalLength: null,
		gridBeats: [],
		allowEstimate: true
	};
	assert.equal(loops.canChooseInterval(args), true);
	assert.equal(loops.canChooseInterval({ ...args, allowEstimate: false }), false);
	assert.match(
		loops.intervalChoiceTip({ ...args, gridBeatCount: 0, canChoose: true }),
		/BPM estimate/
	);
	assert.equal(grid.beatSyncInertTip(d), grid.GRID_PENDING_TIP);
	assert.deepEqual(d.anlz.beatgrid.beats, []);
	for (const bpm of [null, 0, -1, NaN, Infinity]) {
		assert.equal(loops.canChooseInterval({ ...args, deck: { ...d, bpm } }), false);
	}
});

test('estimated resizes honor start end and center without optimistic range writes', () => {
	/** [if] an estimated loop resizes [then] the chosen anchor stays fixed, [else stop]. */
	const d = {
		...deck(anlz('missing', PENDING_REASON)),
		bpm: 120,
		loop: { in_ms: 5000, out_ms: 7000, beat_length: 4, engaged: true, bpm_estimate: { bpm: 120 } }
	};
	for (const [anchor, startMs] of [
		['start', 5000],
		['end', 6000],
		['center', 5500]
	]) {
		assert.deepEqual(
			loops.reapplyEngageArgs({
				anchor,
				deck: d,
				gridBeats: [],
				beatLength: 2,
				allowEstimate: true
			}),
			{ beats: 2, startMs }
		);
	}
	assert.equal(d.loop.in_ms, 5000);
});

test('the active interval remains an exit after pending analysis fails', () => {
	/** [if] an engaged loop loses grid eligibility [then] its interval still exits, [else stop]. */
	const d = {
		...deck(anlz('failed', 'tracker failed')),
		bpm: null,
		loop: { in_ms: 100, out_ms: 2100, beat_length: 4, engaged: true, bpm_estimate: { bpm: 120 } }
	};
	const args = {
		n: 4,
		pending: false,
		deck: d,
		engaged: true,
		engagedIntervalLength: 4,
		gridBeats: [],
		allowEstimate: true
	};
	assert.equal(loops.canChooseInterval(args), true);
	assert.equal(
		loops.intervalChoiceTip({ ...args, gridBeatCount: 0, canChoose: true }),
		'exit loop'
	);
});

test('end-anchored estimated growth can fit when start growth exceeds duration', () => {
	/** [if] a loop ends at decoded duration [then] end-anchored growth fits, [else stop]. */
	const d = {
		...deck(anlz('missing', PENDING_REASON)),
		bpm: 120,
		duration_ms: 6000,
		loop: { in_ms: 4000, out_ms: 6000, beat_length: 4, engaged: true, bpm_estimate: { bpm: 120 } }
	};
	const args = { deck: d, gridBeats: [], beatLength: 8, allowEstimate: true };
	assert.equal(loops.reapplyEngageArgs({ ...args, anchor: 'start' }), null);
	assert.deepEqual(loops.reapplyEngageArgs({ ...args, anchor: 'end' }), {
		beats: 8,
		startMs: 2000
	});
	assert.equal(loops.reapplyEngageArgs({ ...args, anchor: 'center' }), null);
});
