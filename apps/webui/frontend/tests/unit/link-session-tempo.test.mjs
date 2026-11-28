// requirement: LINK-40
// [if] this laptop is FOLLOWING, not connected, or not joined [then] the tempo controls are inert with the reason, never live
// [if] a ramp is set mid-bar [then] it starts on the next bar line and is linear in beats to the target
// [if] a nudge is pressed during a glide [then] it stacks on the glide's target over one beat
// [if] ON AIR is lost mid-move [then] the move stops and the tempo holds where it got to
// [if] a master deck is held by the session [then] the step moves the deck (tempo command), else Link gets a proposal
import assert from 'node:assert/strict';
import { before, describe, test } from 'node:test';

import { loadTypeScriptModule } from './load-typescript.mjs';

let m;

before(async () => {
	m = await loadTypeScriptModule('src/lib/rb/link/link-session-tempo-math.ts');
});

const ON_AIR = { enabled: true, connected: true, role: 'on_air', bpm: 124 };

describe('LINK-40 enable rules', () => {
	test('only a joined, connected ON AIR laptop with a known tempo may change it', () => {
		assert.equal(m.sessionTempoBlockReason(ON_AIR), null);
		assert.match(
			m.sessionTempoBlockReason({ ...ON_AIR, role: 'following' }),
			/^Switch to your turn to change tempo/
		);
		assert.match(m.sessionTempoBlockReason({ ...ON_AIR, connected: false }), /not connected/);
		assert.match(m.sessionTempoBlockReason({ ...ON_AIR, enabled: false }), /Join B2B Link/);
		assert.match(m.sessionTempoBlockReason({ ...ON_AIR, bpm: null }), /not reported/);
	});
	test('no reason string addresses the reader or exclaims', () => {
		for (const view of [
			{ ...ON_AIR, role: 'following' },
			{ ...ON_AIR, connected: false },
			{ ...ON_AIR, enabled: false },
			{ ...ON_AIR, bpm: null }
		]) {
			const reason = m.sessionTempoBlockReason(view);
			assert.doesNotMatch(reason, /\byou\b|!/i, reason);
		}
	});
	test('a running move stops when ON AIR or the connection is lost, and only then', () => {
		assert.equal(m.tempoMoveStopReason(ON_AIR), null);
		assert.match(m.tempoMoveStopReason({ ...ON_AIR, role: 'following' }), /took their turn/);
		assert.match(m.tempoMoveStopReason({ ...ON_AIR, connected: false }), /connection lost/);
	});
});

describe('LINK-40 ramp scheduling', () => {
	test('a ramp set mid-bar starts on the next bar line', () => {
		const ramp = m.planRamp(124, 128, 8, 4, 13.4);
		assert.equal(ramp.startBeat, 16);
		assert.equal(ramp.beats, 32);
		assert.equal(ramp.bars, 8);
	});
	test('a ramp set exactly on a bar line waits for the following bar', () => {
		assert.equal(m.nextBarBeat(16, 4), 20);
	});
	test('the tempo holds before the start and is linear in beats after it', () => {
		const ramp = m.planRamp(124, 128, 8, 4, 13.4);
		assert.deepEqual(m.tempoAtBeat(ramp, 15.9), { bpm: 124, started: false, done: false });
		assert.equal(m.tempoAtBeat(ramp, 16 + 8).bpm, 125);
		assert.equal(m.tempoAtBeat(ramp, 16 + 16).bpm, 126);
		assert.deepEqual(m.tempoAtBeat(ramp, 16 + 40), { bpm: 128, started: true, done: true });
	});
	test('progress reports the bar the ramp is in', () => {
		const ramp = m.planRamp(124, 128, 8, 4, 13.4);
		assert.equal(m.rampProgress(ramp, 16).bar, 1);
		assert.equal(m.rampProgress(ramp, 16 + 4 * 3 + 0.5).bar, 4);
		assert.equal(m.rampProgress(ramp, 99).bar, 8);
	});
	test('steps send nothing before the start, skip sub-epsilon moves, and always send the target', () => {
		const ramp = m.planRamp(124, 128, 8, 4, 13.4);
		assert.deepEqual(m.stepTempoMove(ramp, 15, null), { apply: null, done: false });
		const first = m.stepTempoMove(ramp, 16, null);
		assert.equal(first.apply, 124);
		assert.equal(m.stepTempoMove(ramp, 16.01, 124).apply, null);
		assert.deepEqual(m.stepTempoMove(ramp, 48, 127.999), { apply: 128, done: true });
	});
	test('bad input is refused loudly, never clamped', () => {
		assert.throws(() => m.planRamp(124, 5, 8, 4, 0), RangeError);
		assert.throws(() => m.planRamp(124, 128, 0, 4, 0), RangeError);
		assert.throws(() => m.planRamp(124, 128, 2.5, 4, 0), RangeError);
		assert.throws(() => m.planRamp(124, 128, 8, 0, 0), RangeError);
		assert.throws(() => m.planRamp(124, Number.NaN, 8, 4, 0), RangeError);
	});
});

describe('LINK-40 nudges', () => {
	test('a nudge glides over exactly one beat from now', () => {
		const n = m.planNudge(124, null, 0.1, 7.25);
		assert.deepEqual(n, {
			kind: 'nudge',
			from: 124,
			to: 124.1,
			startBeat: 7.25,
			beats: 1,
			bars: null
		});
		assert.equal(m.tempoAtBeat(n, 7.75).bpm, 124.05);
		assert.equal(m.tempoAtBeat(n, 8.25).done, true);
	});
	test('a nudge during a glide stacks on where the glide is heading', () => {
		assert.equal(m.planNudge(124.03, 124.1, 0.1, 8).to, 124.2);
		assert.equal(m.planNudge(124, null, -1, 8).to, 123);
	});
	test('a zero, non-finite or oversized nudge is refused', () => {
		assert.throws(() => m.planNudge(124, null, 0, 0), RangeError);
		assert.throws(() => m.planNudge(124, null, 50, 0), RangeError);
		assert.throws(() => m.planNudge(124, null, Number.POSITIVE_INFINITY, 0), RangeError);
	});
	test('the panel offers exactly the approved steps and bar lengths', () => {
		assert.deepEqual([...m.LINK_NUDGE_STEPS], [-1, -0.1, 0.1, 1]);
		assert.deepEqual([...m.LINK_RAMP_BAR_CHOICES], [4, 8, 16, 32]);
	});
});

describe('LINK-40 apply routing', () => {
	test('a held master deck is moved by ratio, so deck and session agree', () => {
		const plan = m.tempoApplyPlan(126, { deck: 1, pitch: 1.02, effectiveBpm: 124 });
		assert.equal(plan.kind, 'deck');
		assert.equal(plan.deck, 1);
		assert.ok(Math.abs(plan.ratio - (1.02 * 126) / 124) < 1e-12);
	});
	test('with no held deck (or no grid) Link gets a direct proposal', () => {
		assert.deepEqual(m.tempoApplyPlan(126, null), { kind: 'propose', bpm: 126 });
		assert.deepEqual(m.tempoApplyPlan(126, { deck: 2, pitch: 1, effectiveBpm: null }), {
			kind: 'propose',
			bpm: 126
		});
	});
	test('an out-of-range tempo is refused before anything is sent', () => {
		assert.throws(() => m.tempoApplyPlan(1200, null), RangeError);
	});
});
