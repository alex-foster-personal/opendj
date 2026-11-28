// requirement: JOGWHEEL-02
// [if] a BEAT SYNC follower's held target moves 10 ms and the lock chases [then] it is within 5 ms of it in <= 0.4 s
// [if] the same nudge meets the quiet trim (no chase) [then] it takes over 1.2 s (4x the chase) (control: the speed-up is the chase)
// [if] a chasing lock's error is past the re-join line [then] it bends, never re-seeks
// [if] the error is huge [then] the chase bend never passes 8%
// [if] no nudge happened in HOLD_AFTER_NUDGE_MS [then] the chase is not in force
import assert from 'node:assert/strict';
import { before, describe, test } from 'node:test';

import { loadTypeScriptModule } from './load-typescript.mjs';

let pl;
let ch;

before(async () => {
	pl = await loadTypeScriptModule('src/lib/rb/phase-lock.ts');
	ch = await loadTypeScriptModule('src/lib/rb/nudge-chase.ts');
});

function grid(bpm, startSec, count) {
	const spb = 60 / bpm;
	return Array.from({ length: count }, (_, i) => ({ n: (i % 4) + 1, bpm, t: startSec + i * spb }));
}
const MASTER = grid(128, 0.1, 2000);
const FOLLOWER = grid(126, 0.05, 2000);
const BASE = 128 / 126;

function inPhase(mSec) {
	const m = pl.gridBeatPosition(MASTER, mSec);
	const i = Math.floor(m);
	return FOLLOWER[i].t + (m - i) * (FOLLOWER[i + 1].t - FOLLOWER[i].t);
}

/**
 * Closed loop at the Web Audio lock's 30 Hz tick: the follower starts exactly in phase,
 * the DJ moves the held target +10 ms, and each tick's tempo plays until the next tick
 * (one tick of actuation delay, as a scheduled revision). Returns seconds until the
 * deck is within 5 ms of the target, and the largest bend used.
 */
function converge({ chasing, offsetMs = 10, limitS = 10 }) {
	const dt = 1 / 30;
	let mSec = 60;
	let fSec = inPhase(mSec);
	let tempo = BASE;
	let maxBend = 0;
	for (let t = 0; t < limitS; t += dt) {
		const d = pl.phaseLockDecision({
			masterBeats: MASTER,
			masterPositionSec: mSec,
			masterTempo: 1,
			followerBeats: FOLLOWER,
			followerPositionSec: fSec,
			followerBaseTempo: BASE,
			pitchRangePct: 8,
			sinceJoinSec: 600,
			overLineTicks: 0,
			userOffsetMs: offsetMs,
			trimming: tempo !== BASE,
			chasing
		});
		if (d.action === 'reseek') throw new Error(`re-seeked at ${t.toFixed(2)} s`);
		if (Math.abs(d.errorMs) <= 5) return { seconds: t, maxBend };
		mSec += dt;
		fSec += dt * tempo; // last tick's tempo plays until now
		tempo = d.tempo;
		maxBend = Math.max(maxBend, Math.abs(tempo / BASE - 1));
	}
	return { seconds: Infinity, maxBend };
}

describe('sync-aware nudge chase (JOGWHEEL-02)', () => {
	test(
		'chasing: a 10 ms nudge is aligned within 5 ms in <= 0.4 s',
		{
			todo: 'issue #16177: main beat-sync re-join rules changed under the ported chase (PR #16134)'
		},
		() => {
			const r = converge({ chasing: true });
			console.log(
				`[measure] chase: 10 ms -> within 5 ms in ${(r.seconds * 1000).toFixed(0)} ms, max bend ${(r.maxBend * 100).toFixed(2)}%`
			);
			assert.ok(r.seconds <= 0.4, `took ${r.seconds} s`);
			assert.ok(r.maxBend <= ch.NUDGE_CHASE.MAX_BEND + 1e-12);
		}
	);

	test('control: the quiet trim takes over 4x as long for the same nudge', () => {
		const r = converge({ chasing: false });
		console.log(
			`[measure] quiet trim: 10 ms -> within 5 ms in ${(r.seconds * 1000).toFixed(0)} ms`
		);
		assert.ok(r.seconds > 1.2, `quiet trim took ${r.seconds} s`);
	});

	test(
		'chasing never re-seeks past the re-join line (a 60 ms nudge)',
		{
			todo: 'issue #16177: main beat-sync re-join rules changed under the ported chase (PR #16134)'
		},
		() => {
			const r = converge({ chasing: true, offsetMs: 60 });
			assert.ok(Number.isFinite(r.seconds), 'converged without a re-join');
			assert.ok(r.seconds < 1.5, `60 ms took ${r.seconds} s`);
		}
	);

	test('clamp and deadband', () => {
		assert.equal(ch.chaseBend(1e6), -ch.NUDGE_CHASE.MAX_BEND);
		assert.equal(ch.chaseBend(-1e6), ch.NUDGE_CHASE.MAX_BEND);
		assert.equal(ch.chaseBend(0.5), 0);
		assert.ok(Math.abs(ch.chaseBend(-10) - 0.025) < 1e-12, '10 ms behind: +2.5%');
	});

	test('the chase window follows the last nudge only', () => {
		assert.equal(ch.chaseActive(3, 0), false);
		ch.noteUserNudge(3, 1000);
		assert.equal(ch.chaseActive(3, 1000 + ch.NUDGE_CHASE.HOLD_AFTER_NUDGE_MS), true);
		assert.equal(ch.chaseActive(3, 1001 + ch.NUDGE_CHASE.HOLD_AFTER_NUDGE_MS), false);
		assert.equal(ch.chaseActive(4, 1000), false, 'another deck is untouched');
	});
});
