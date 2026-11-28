import assert from 'node:assert/strict';
import { before, test } from 'node:test';

import { loadTypeScriptModule } from './load-typescript.mjs';

/**
 * #15372 (#11130 part 2) - loop projection and natural end for the scheduler
 * machine (src/lib/player/transport/scheduler-loop-projection.ts).
 *
 * Regression lines:
 * - if a loop wrap does not land on the loop start's beat-in-bar after N wraps then broken
 * - if a BAR sync projection aligns beats but not downbeats after start, seek, loop, tempo change, pause or master switch then broken
 * - if the natural end fires more than once at the track end, or again after a seek back, then broken
 * - if the Quantize, Beat Sync or Master Tempo default of a fresh deck changes then broken
 */

let projection;
let deckState;

before(async () => {
	projection = await loadTypeScriptModule('src/lib/player/transport/scheduler-loop-projection.ts');
	deckState = await loadTypeScriptModule('src/lib/player/state.svelte.ts');
});

/** A 4/4 grid: `count` beats every `intervalSec` from `firstSec`, the first on `firstN`. */
function grid(firstSec, intervalSec, count, firstN = 1) {
	return Array.from({ length: count }, (_, i) => ({
		n: ((firstN - 1 + i) % 4) + 1,
		bpm: 60 / intervalSec,
		t: firstSec + i * intervalSec
	}));
}

const GRID_120 = grid(1, 0.5, 400);
const GRID_125 = grid(0.3, 0.48, 400, 3);

function segment(over) {
	return {
		active: true,
		loop: null,
		startContextTime: 0,
		startPositionSec: 0,
		tempoRatio: 1,
		...over
	};
}

function loop(inSec, outSec) {
	return { in_ms: inSec * 1000, out_ms: outSec * 1000, engaged: true, beat_length: null };
}

function phaseDistance(a, b) {
	const d = Math.abs(a - b) % 4;
	return Math.min(d, 4 - d);
}

for (const [label, loopIn, beats, tempoRatio] of [
	['4-beat loop from beat 2', 1.5, 4, 1],
	['8-beat loop from beat 3', 3, 8, 1],
	['4-beat loop from beat 4 at double rate', 2.5, 4, 2]
]) {
	test(`a loop wrap keeps bar phase: ${label}`, () => {
		const span = beats * 0.5;
		const seg = segment({
			loop: loop(loopIn, loopIn + span),
			startPositionSec: loopIn,
			tempoRatio
		});
		const startPhase = projection.barPhaseAt(GRID_120, loopIn);
		for (let wraps = 1; wraps <= 6; wraps++) {
			const at = (wraps * span) / tempoRatio;
			const landed = projection.projectSegment(seg, at, 300);
			assert.equal(landed.wraps, wraps, `wraps after ${wraps}`);
			assert.equal(landed.positionSec, loopIn, `position after ${wraps} wraps`);
			assert.equal(projection.barPhaseAt(GRID_120, landed.positionSec), startPhase);
			const mid = projection.projectSegment(seg, at + 0.75 / tempoRatio, 300);
			assert.equal(mid.wraps, wraps);
			assert.ok(
				phaseDistance(
					projection.barPhaseAt(GRID_120, mid.positionSec),
					projection.barPhaseAt(GRID_120, loopIn + 0.75)
				) < 1e-9,
				`mid-loop phase after ${wraps} wraps`
			);
		}
	});
}

const BAR_SYNC_CASES = [
	{
		name: 'start',
		master: segment({ startContextTime: 2, startPositionSec: 1 }),
		syncAt: 3.3
	},
	{
		name: 'seek',
		master: segment({ startContextTime: 10, startPositionSec: 37.3 }),
		syncAt: 10.7
	},
	{
		name: 'loop',
		master: segment({ loop: loop(9.5, 11.5), startPositionSec: 10 }),
		syncAt: 7.3,
		wraps: 3
	},
	{
		name: 'tempo change',
		master: segment({ startContextTime: 4, startPositionSec: 20, tempoRatio: 1.06 }),
		syncAt: 6.1
	},
	{
		name: 'pause',
		master: segment({ active: false, startPositionSec: 33.75 }),
		syncAt: 1
	},
	{
		name: 'master switch',
		master: segment({ startContextTime: 1, startPositionSec: 15.2 }),
		masterGrid: GRID_125,
		syncAt: 1.9
	}
];

for (const c of BAR_SYNC_CASES) {
	test(`BAR sync projection aligns downbeats after ${c.name}`, () => {
		const masterGrid = c.masterGrid ?? GRID_120;
		const projected = projection.projectSegment(c.master, c.syncAt, 300);
		if (c.wraps !== undefined) assert.equal(projected.wraps, c.wraps);
		const plan = projection.planBarSyncProjection({
			master: c.master,
			masterGrid,
			masterDurationSec: 300,
			followerGrid: GRID_120,
			followerPositionSec: 50.1,
			currentContextTimeSec: c.syncAt - 0.2,
			syncAtContextTimeSec: c.syncAt,
			minFollowerTempoRatio: 0.5,
			maxFollowerTempoRatio: 2
		});
		assert.equal(plan.mode, 'bar');
		assert.equal(plan.masterPositionSec, projected.positionSec);
		const masterPhase = projection.barPhaseAt(masterGrid, projected.positionSec);
		const followerPhase = projection.barPhaseAt(GRID_120, plan.followerPositionSec);
		assert.equal(GRID_120[plan.followerBeatIndex].n, plan.masterBeatNumber, 'same beat-in-bar');
		assert.ok(
			phaseDistance(masterPhase, followerPhase) < 1e-9,
			`bar phase ${followerPhase} matches master ${masterPhase}`
		);
	});
}

test('natural end emits one end effect at the track end and none after a seek back', () => {
	const duration = 180;
	let state = projection.NATURAL_END_IDLE;
	const effects = [];
	for (const positionSec of [178, 179.5, 180, 180, 180, 60, 61, 62]) {
		const step = projection.stepNaturalEnd(state, positionSec, duration, null);
		state = step.state;
		effects.push(step.effect);
	}
	assert.deepEqual(effects, [null, null, 'natural-end', null, null, null, null, null]);
	const looped = projection.stepNaturalEnd(
		projection.NATURAL_END_IDLE,
		180,
		duration,
		loop(170, 172)
	);
	assert.equal(looped.effect, null, 'an engaged loop is not a natural end');
});

test('Quantize, Beat Sync and Master Tempo defaults of a fresh deck are unchanged', () => {
	const fresh = deckState._emptyDeckState(1);
	assert.equal(fresh.quantize_enabled, true);
	assert.equal(fresh.quantize_grid_beats, 1);
	assert.equal(fresh.beat_sync_enabled, true);
	assert.equal(fresh.sync_mode, 'bar');
	assert.equal(fresh.master_tempo_enabled, true);
});
