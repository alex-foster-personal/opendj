// requirement: B2BBOOTH-21
// requirement: B2BBOOTH-28
// requirement: B2BBOOTH-34
// requirement: B2BBOOTH-112
// [if] a play op commits [then] it is placed on the audio clock at its at_link_us (B2BBOOTH-112): a start time, and a seek first only when the deck sits over 1 ms off
// [if] at_link_us is still ahead of the engine's schedule time [then] the start is exactly that instant and the position is the committed one
// [if] it has already passed [then] the start is the earliest schedule time and the position moves on by the lateness times the rate, counted late
// [if] pause, seek or hot cue commits [then] the same command a click sends, run when at_link_us is heard
// [if] fader/EQ/filter/trim/tempo/crossfader/master controls arrive [then] they become the same commands a local knob dispatches
// [if] an older cseq arrives after a newer one on the same (unit, ctl) [then] it is dropped; a different pair is unaffected
// [if] a load commits [then] it asks the binding to resolve the track, never loads another one
import assert from 'node:assert/strict';
import { before, describe, test } from 'node:test';

import { loadTypeScriptModule } from './load-typescript.mjs';

let a;
before(async () => {
	a = await loadTypeScriptModule('src/lib/rb/link/booth/booth-apply.ts');
});

const at = (positions) => ({ deckPositionMs: (deck) => positions[deck] ?? 0 });
const cmd = (command) => ({ kind: 'command', command });

describe('B2BBOOTH-21 committed ops become the local commands', () => {
	test('play is placed on the audio clock at its committed time (B2BBOOTH-112)', () => {
		assert.deepEqual(
			a.planCommittedOp(
				{ op: 'play', deck: 2, at_link_us: 7_000_000, pos_frames: 96_000 },
				at({ 2: 2000 })
			),
			[{ kind: 'timed_play', deck: 2, at_link_us: 7_000_000, pos_ms: 2000 }]
		);
	});

	test('pause, cue, seek, hotcue and loop', () => {
		const p = at({});
		const timed = (deck, at_link_us, command) => ({
			kind: 'at',
			deck,
			at_link_us,
			step: cmd(command)
		});
		assert.deepEqual(a.planCommittedOp({ op: 'pause', deck: 3, at_link_us: 1, pos_frames: 0 }, p), [
			timed(3, 1, { type: 'play', deck: 3, playing: false })
		]);
		assert.deepEqual(a.planCommittedOp({ op: 'cue', deck: 3, at_link_us: 1, pos_frames: 0 }, p), [
			cmd({ type: 'cue', deck: 3 })
		]);
		assert.deepEqual(
			a.planCommittedOp({ op: 'seek', deck: 4, at_link_us: 1, pos_frames: 48_000 }, p),
			[timed(4, 1, { type: 'seek', deck: 4, position_ms: 1000 })]
		);
		assert.deepEqual(
			a.planCommittedOp({ op: 'hotcue', deck: 4, at_link_us: 1, pos_frames: 96_000 }, p),
			[timed(4, 1, { type: 'seek', deck: 4, position_ms: 2000 })]
		);
		assert.deepEqual(
			a.planCommittedOp(
				{ op: 'loop', deck: 1, at_link_us: 1, pos_frames: 0, loop: { in: 48_000, out: 96_000 } },
				p
			),
			[cmd({ type: 'loop', deck: 1, loop: { in_ms: 1000, out_ms: 2000 } })]
		);
	});

	test('load asks the binding to resolve the track', () => {
		const track = {
			sha256: 'ab',
			bytes: 1,
			title: 't',
			artist: 'a',
			bpm: 120,
			key: '8A',
			duration_s: 300,
			owner_track_id: 'o1'
		};
		assert.deepEqual(a.planCommittedOp({ op: 'load', deck: 2, track }, at({})), [
			{ kind: 'resolve_load', deck: 2, track }
		]);
	});

	test("lease, ON AIR, setting and end ops are the core store's, nothing for the engine", () => {
		for (const op of [
			{ op: 'grab', unit: 'deck:1', phase: 'granted', reason: 'unheld' },
			{ op: 'yield', unit: 'deck:1' },
			{ op: 'refuse', unit: 'deck:1' },
			{ op: 'release', unit: 'deck:1' },
			{ op: 'locked', unit: 'deck:1' },
			{ op: 'onair', side: 'joiner' },
			{ op: 'setting', side: 'joiner', two_outputs: true },
			{ op: 'end' }
		]) {
			assert.deepEqual(a.planCommittedOp(op, at({})), [], op.op);
		}
	});

	test('B2BBOOTH-34: a committed loop_off is exactly the local loop exit', () => {
		assert.deepEqual(a.planCommittedOp({ op: 'loop_off', deck: 3 }, at({})), [
			cmd({ type: 'loop', deck: 3, loop: null })
		]);
		assert.throws(() => a.planCommittedOp({ op: 'loop_off', deck: 9 }, at({})), /deck/);
	});

	test('an unknown op or a bad deck throws loudly', () => {
		assert.throws(() => a.planCommittedOp({ op: 'warp', deck: 1 }, at({})), /op/);
		assert.throws(
			() => a.planCommittedOp({ op: 'play', deck: 7, at_link_us: 1, pos_frames: 0 }, at({})),
			/deck/
		);
		assert.throws(
			() =>
				a.planCommittedOp({ op: 'seek', deck: 1, at_link_us: 1, pos_frames: Number.NaN }, at({})),
			/pos_frames/
		);
	});
});

describe('B2BBOOTH-21 controls become the local commands', () => {
	const c = (unit, ctl, value) => ({ unit, ctl, value, cseq: 1, at_link_us: 1 });
	test('each control maps to the command a local knob sends', () => {
		assert.deepEqual(
			a.planControl(c('deck:1', 'tempo', 1.03)),
			cmd({ type: 'tempo', deck: 1, ratio: 1.03 })
		);
		assert.deepEqual(
			a.planControl(c('strip:2', 'trim', 0.6)),
			cmd({ type: 'trim', deck: 2, value: 0.6 })
		);
		assert.deepEqual(
			a.planControl(c('strip:3', 'eq.low', 0)),
			cmd({ type: 'eq', deck: 3, band: 'low', value: 0 })
		);
		assert.deepEqual(
			a.planControl(c('strip:3', 'eq.mid', 0.2)),
			cmd({ type: 'eq', deck: 3, band: 'mid', value: 0.2 })
		);
		assert.deepEqual(
			a.planControl(c('strip:3', 'eq.high', 0.9)),
			cmd({ type: 'eq', deck: 3, band: 'high', value: 0.9 })
		);
		assert.deepEqual(
			a.planControl(c('strip:4', 'filter', 0.1)),
			cmd({ type: 'filter', deck: 4, value: 0.1 })
		);
		assert.deepEqual(
			a.planControl(c('strip:1', 'fader', 0.4)),
			cmd({ type: 'fader', deck: 1, value: 0.4 })
		);
		assert.deepEqual(
			a.planControl(c('xfader', 'xfader', 0.25)),
			cmd({ type: 'crossfader', value: 0.25 })
		);
		assert.deepEqual(
			a.planControl(c('master', 'master_gain', 0.8)),
			cmd({ type: 'master_volume', value: 0.8 })
		);
	});
	test('a pitch bend is the jog bend offset on the deck', () => {
		assert.deepEqual(a.planControl(c('deck:2', 'pitch_bend', 1.04)), {
			kind: 'bend',
			deck: 2,
			offset: 1.04
		});
	});
	test('scratch (jog delta frames) and FX are reported unsupported, never guessed', () => {
		assert.equal(a.planControl(c('deck:1', 'jog', 120)).kind, 'unsupported');
		assert.equal(a.planControl(c('master', 'fx.1.on', 1)).kind, 'unsupported');
	});
	test('a ctl on the wrong unit throws', () => {
		assert.throws(() => a.planControl(c('strip:1', 'tempo', 1)), /unit/);
		assert.throws(() => a.planControl(c('deck:1', 'fader', 1)), /unit/);
		assert.throws(() => a.planControl(c('xfader', 'master_gain', 1)), /unit/);
	});
});

describe('B2BBOOTH-28 newest control wins', () => {
	test('older or equal cseq on the same (unit, ctl) is dropped', () => {
		const ap = a.createControlApplier();
		const c = (unit, ctl, cseq) => ({ unit, ctl, value: 0.5, cseq, at_link_us: 1 });
		assert.equal(ap.accept(c('strip:1', 'fader', 2)), true);
		assert.equal(ap.accept(c('strip:1', 'fader', 1)), false);
		assert.equal(ap.accept(c('strip:1', 'fader', 2)), false);
		assert.equal(ap.accept(c('strip:1', 'fader', 3)), true);
		assert.equal(ap.dropped(), 2);
	});
	test('control: other pairs keep their own counters', () => {
		const ap = a.createControlApplier();
		const c = (unit, ctl, cseq) => ({ unit, ctl, value: 0.5, cseq, at_link_us: 1 });
		ap.accept(c('strip:1', 'fader', 9));
		assert.equal(ap.accept(c('strip:1', 'eq.low', 1)), true);
		assert.equal(ap.accept(c('strip:2', 'fader', 1)), true);
	});
	test('reset (new epoch) starts every counter over', () => {
		const ap = a.createControlApplier();
		const c = { unit: 'xfader', ctl: 'xfader', value: 0.5, cseq: 50, at_link_us: 1 };
		ap.accept(c);
		ap.reset();
		assert.equal(ap.accept({ ...c, cseq: 1 }), true);
	});
});

describe('B2BBOOTH-112 committed transport is placed on the audio clock at its at_link_us', () => {
	// Heard now: Link 10 s is context 4 s; a change issued now takes effect at context 4.05 s.
	const clock = { heardNowLinkUs: 10_000_000, heardNowContextSec: 4, landingContextSec: 4.05 };
	const near = (x, y) => Math.abs(x - y) < 1e-9;

	test('ahead of the schedule time: exactly that instant, the committed position, not late', () => {
		const t = a.planTransportTiming(10_100_000, 2000, 1, clock);
		assert.ok(near(t.startContextSec, 4.1), String(t.startContextSec));
		assert.deepEqual([t.posMs, t.lateMs], [2000, 0]);
	});

	test('already passed: the earliest start plus the apply lead, the position moved on by lateness x rate', () => {
		assert.equal(a.BOOTH_LATE_APPLY_LEAD_MS, 10);
		const t = a.planTransportTiming(10_000_000, 2000, 1.5, clock);
		assert.ok(near(t.startContextSec, 4.06), String(t.startContextSec));
		assert.ok(near(t.lateMs, 60), String(t.lateMs));
		assert.ok(near(t.posMs, 2090), String(t.posMs));
	});

	test('the boundary: inside the apply lead is late (the seek that runs first would push the start past it)', () => {
		assert.ok(a.planTransportTiming(10_055_000, 0, 1, clock).lateMs > 0, 'inside the lead');
		assert.equal(a.planTransportTiming(10_060_000, 0, 1, clock).lateMs, 0, 'exactly at the lead');
	});

	test('a timed play seeks first only when the deck sits over 1 ms from the start position', () => {
		assert.equal(a.BOOTH_PLAY_POS_TOLERANCE_MS, 1);
		const step = { kind: 'timed_play', deck: 2, at_link_us: 10_100_000, pos_ms: 2000 };
		const play = cmd({
			type: 'play',
			deck: 2,
			playing: true,
			start_at_context_sec: a.planTransportTiming(10_100_000, 2000, 1, clock).startContextSec
		});
		assert.deepEqual(a.planTimedPlay(step, clock, 1, 2000.9).steps, [play]);
		assert.deepEqual(a.planTimedPlay(step, clock, 1, 1998.9).steps, [
			{ kind: 'lock_seek', deck: 2, ms: 2000 },
			play
		]);
		const late = a.planTimedPlay({ ...step, at_link_us: 10_000_000 }, clock, 1, 2000);
		assert.deepEqual(
			late.steps[0],
			{ kind: 'lock_seek', deck: 2, ms: 2060 },
			'late: the deck starts where it would be had it started on time'
		);
		assert.ok(late.lateMs > 0);
	});
});
