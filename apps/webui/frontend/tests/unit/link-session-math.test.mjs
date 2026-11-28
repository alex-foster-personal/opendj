// requirement: LINK-12
// requirement: LINK-14
// requirement: LINK-15
// requirement: LINK-16
// requirement: PLAY-29
// requirement: LINK-119
// requirement: LINK-120
// [if] a big tempo change is read most of a second late [then] it is not a timeline jump (an ON AIR page would drop to FOLLOWING on its own proposal)
// [if] the timelines cannot have met between the two reads (a force with the tempo change) [then] it is still a jump
// [if] the page clock and Link's clock change rate (chrony slewing CLOCK_MONOTONIC, not RAW) [then] the offset follows within the newest ping's round trip, never holding a stale ping
// [if] newer pings are slower but can still hold the old offset [then] the least-delayed ping still wins (control for the re-anchor)
// [if] a 70 BPM track meets a 140 BPM session [then] it follows at half time by Beat Sync's own fold, never a 2x ratio
// [if] the raw ratio fits the pitch range [then] the raw ratio is used, not a fold (control)
// [if] pings have different round trips [then] the offset comes from the least-delayed one
// [if] per-ping offsets in the window spread [then] jitter is that spread, zero for a steady offset
// [if] Carabiner reports start and bpm [then] beat and time convert both ways on Link host time
// [if] the deck is behind the session [then] the nudge speeds it up, bounded; ahead slows it down
// [if] the error is inside the deadband [then] the base tempo plays (no hunting)
// [if] a deck is armed [then] its next downbeat lands on the next session bar boundary
// [if] a peer forces the timeline [then] a jump is reported; a tempo change alone is not one
import assert from 'node:assert/strict';
import { before, describe, test } from 'node:test';

import { loadTypeScriptModule } from './load-typescript.mjs';

let m;

before(async () => {
	m = await loadTypeScriptModule('src/lib/rb/link/link-session-math.ts');
});

/** A 120 BPM grid (0.5 s beats) whose first beat is beat `firstN` of its bar. */
function grid(count = 64, firstN = 1, offsetSec = 1.0) {
	return Array.from({ length: count }, (_, i) => ({
		n: ((firstN - 1 + i) % 4) + 1,
		bpm: 120,
		t: offsetSec + i * 0.5
	}));
}

describe('clock offset', () => {
	test('min RTT wins, and only the last LINK_PING_WINDOW count', () => {
		const samples = [
			{ sentMs: 0, recvMs: 10, linkUs: 1_000_000 + 9_000 }, // rtt 10, skewed
			{ sentMs: 100, recvMs: 102, linkUs: 1_000_000 + 101_000 } // rtt 2, true offset 1 s
		];
		const est = m.estimateClockOffset(samples);
		assert.equal(est.rttMs, 2);
		assert.equal(est.offsetUs, 1_000_000);
		// Control: drop the good sample out of the window and the estimate changes.
		const flooded = [
			samples[1],
			...Array.from({ length: m.LINK_PING_WINDOW }, (_, i) => ({
				sentMs: 200 + i,
				recvMs: 205 + i,
				linkUs: 1_000_000 + (202.5 + i) * 1000 + 777
			}))
		];
		assert.equal(m.estimateClockOffset(flooded).offsetUs, 1_000_777);
		assert.equal(m.estimateClockOffset([]), null);
		assert.throws(() => m.estimateClockOffset([{ sentMs: 5, recvMs: 1, linkUs: 0 }]), RangeError);
	});

	test('jitter is the spread of the per-ping offsets in the window, not the offset itself', () => {
		const samples = [
			{ sentMs: 0, recvMs: 10, linkUs: 1_000_000 + 9_000 }, // per-ping offset 1_004_000
			{ sentMs: 100, recvMs: 102, linkUs: 1_000_000 + 101_000 } // per-ping offset 1_000_000
		];
		assert.equal(m.estimateClockOffset(samples).jitterMs, 4);
		assert.equal(m.estimateClockOffset([samples[1]]).jitterMs, 0);
		// A huge, steady offset (two unrelated clock epochs) is zero jitter.
		const steady = Array.from({ length: 4 }, (_, i) => ({
			sentMs: i * 250,
			recvMs: i * 250 + 3,
			linkUs: 566_852_418_000 + (i * 250 + 1.5) * 1000
		}));
		assert.equal(m.estimateClockOffset(steady).jitterMs, 0);
		// Control: the jitter spread covers only the last LINK_JITTER_WINDOW pings, the offset the whole window.
		const flooded = [samples[0], ...Array.from({ length: m.LINK_JITTER_WINDOW }, () => samples[1])];
		assert.ok(m.LINK_JITTER_WINDOW < m.LINK_PING_WINDOW);
		assert.equal(m.estimateClockOffset(flooded).jitterMs, 0);
		const reaching = [
			samples[0],
			...Array.from({ length: m.LINK_JITTER_WINDOW - 1 }, () => samples[1])
		];
		assert.equal(
			m.estimateClockOffset(reaching).jitterMs,
			4,
			'an old ping still inside the jitter window counts'
		);
	});

	// Rehearsal round 2 (Sat 10 Oct 2026): under load every clock read for many seconds
	// queued in the browser (asymmetric delay), and a 16-ping (4 s) window let the offset
	// wander by up to ~200 ms. A good ping stays good for a minute (both clocks are monotonic).
	test('30 s of slow, asymmetric pings do not displace a good one', () => {
		const good = { sentMs: 0, recvMs: 2, linkUs: 1_000_000 + 1_000 }; // offset exactly 1 s
		const slow = Array.from({ length: 120 }, (_, i) => {
			const sentMs = 250 * (i + 1);
			return { sentMs, recvMs: sentMs + 900, linkUs: 1_000_000 + (sentMs + 800) * 1000 }; // queued 800 ms before sending
		});
		const est = m.estimateClockOffset([good, ...slow]);
		assert.equal(est.offsetUs, 1_000_000, 'the good ping still wins');
		assert.ok(m.LINK_PING_WINDOW >= 121, `window ${m.LINK_PING_WINDOW} must cover 30 s at 4 Hz`);
	});

	// LINK-119, B2B soak round 1 clean (Mon 12 Oct 2026): performance.now() runs on
	// CLOCK_MONOTONIC and Link on CLOCK_MONOTONIC_RAW. While chrony slewed an 8 s clock error
	// (up to 8.3%), the follower page's offset stayed on a minute-old ping and its stamps ran
	// about 2 s early, so three applied tempo changes were scored never applied.
	test('a clock rate change re-anchors the offset instead of holding a stale ping', () => {
		const DRIFT = 0.02; // the page clock gains 20 us per ms against Link's
		const trueOffsetUs = (perfMs) => 1_000_000 - DRIFT * perfMs * 1000;
		const ping = (sentMs, rttMs) => {
			const serverMs = sentMs + rttMs / 2;
			return { sentMs, recvMs: sentMs + rttMs, linkUs: serverMs * 1000 + trueOffsetUs(serverMs) };
		};
		const samples = [ping(0, 2), ...Array.from({ length: 200 }, (_, i) => ping(250 * (i + 1), 40))];
		const newest = samples[samples.length - 1];
		const est = m.estimateClockOffset(samples);
		const errMs = Math.abs(est.offsetUs - trueOffsetUs(newest.sentMs + 20)) / 1000;
		assert.ok(
			errMs <= 22,
			`offset ${errMs.toFixed(1)} ms off after a 2% rate change (the stale ping is ${(DRIFT * newest.sentMs).toFixed(0)} ms off)`
		);
		// A step (the page clock jumped 3 s against Link) re-anchors the same way.
		const stepped = [
			{ sentMs: 0, recvMs: 2, linkUs: 1_000 + 1_000_000 },
			{ sentMs: 250, recvMs: 252, linkUs: 251_000 + 1_000_000 },
			{ sentMs: 500, recvMs: 504, linkUs: 502_000 + 4_000_000 }
		];
		assert.ok(
			Math.abs(m.estimateClockOffset(stepped).offsetUs - 4_000_000) <= 2_000,
			'a 3 s step is followed'
		);
	});

	test('slower newer pings that can still hold the old offset keep the least-delayed one (control)', () => {
		const good = { sentMs: 0, recvMs: 2, linkUs: 1_000_000 + 1_000 }; // offset exactly 1 s
		const slower = Array.from({ length: 40 }, (_, i) => {
			const sentMs = 250 * (i + 1);
			return { sentMs, recvMs: sentMs + 30, linkUs: 1_000_000 + (sentMs + 5 + (i % 7) * 3) * 1000 }; // server anywhere inside the trip
		});
		const est = m.estimateClockOffset([good, ...slower]);
		assert.equal(
			est.offsetUs,
			1_000_000,
			'the newest ping must not displace a better one it agrees with'
		);
		assert.equal(est.rttMs, 2);
	});

	test('newer bounds clamp an older, tighter ping into what they allow', () => {
		const tight = { sentMs: 0, recvMs: 2, linkUs: 1_000 + 1_000_000 }; // offset 1 s, bounds +-1 ms (+-2 with slack)
		// Read late in its trip: it proves the offset is at least 1 s + 1.5 ms (after the 1 ms slack).
		const late = { sentMs: 250, recvMs: 290, linkUs: 1_000_000 + 2_500 + 290_000 };
		const est = m.estimateClockOffset([tight, late]);
		assert.equal(est.rttMs, 2, 'the tight ping still leads');
		assert.equal(
			est.offsetUs,
			1_001_500,
			'if the estimate leaves the bounds a newer read proved then broken'
		);
	});

	test('perf <-> link <-> audio round trip', () => {
		const off = { offsetUs: 5_000_000, rttMs: 1 };
		assert.equal(m.perfMsToLinkUs(1000, off), 6_000_000);
		assert.equal(m.linkUsToPerfMs(6_000_000, off), 1000);
		const stamp = { contextTime: 10, performanceTime: 2000 };
		assert.equal(m.audioTimeToPerfMs(10.5, stamp), 2500);
		assert.equal(m.perfMsToAudioTime(2500, stamp), 10.5);
	});
});

describe('timeline', () => {
	test("matches Carabiner's documented beat-at-time example", () => {
		const tl = { startUs: 73743731220, bpm: 120 };
		assert.equal(m.beatAtLinkUs(tl, 73746356220), 5.25);
		assert.equal(m.linkUsAtBeat(tl, 5.25), 73746356220);
		assert.equal(m.phaseOf(5.25), 1.25);
		assert.equal(m.phaseOf(-0.5), 3.5);
		assert.throws(() => m.beatAtLinkUs({ startUs: 0, bpm: 0 }, 1), RangeError);
	});

	test('wrapSigned and the bar phase error', () => {
		assert.equal(m.wrapSigned(3.5, 4), -0.5);
		assert.equal(m.wrapSigned(-2, 4), -2);
		// Deck on its downbeat (phase 0) while the session is at 3.9: deck is 0.1 beat AHEAD.
		assert.ok(Math.abs(m.phaseErrorBeats(0, 7.9) - 0.1) < 1e-9);
		// Session at 4.1, deck at 0: deck is behind.
		assert.ok(Math.abs(m.phaseErrorBeats(0, 4.1) + 0.1) < 1e-9);
	});

	test('deck bar phase reads PQTZ beat numbers', () => {
		const beats = grid(16, 3); // first beat is beat 3 of the bar
		assert.equal(m.deckBarPhase(beats, 1.0), 2);
		assert.equal(m.deckBarPhase(beats, 1.25), 2.5);
		assert.equal(m.deckBarPhase(beats, 2.0), 0); // index 2 -> n = 1
		assert.equal(m.deckBarPhase(beats, 0.5), null); // intro
	});
});

describe('nudge', () => {
	const nudge = (errorMs) =>
		m.decideLinkNudge({ errorMs, baseTempo: 1, sessionBpm: 120, pitchRangePct: 8 });

	test('behind speeds up, ahead slows down, both bounded by the fine cap', () => {
		const behind = nudge(-10);
		assert.equal(behind.action, 'trim');
		assert.ok(behind.tempo > 1 && behind.tempo <= 1.003 + 1e-12, String(behind.tempo));
		const ahead = nudge(10);
		assert.ok(ahead.tempo < 1 && ahead.tempo >= 0.997 - 1e-12, String(ahead.tempo));
	});

	test('inside the deadband plays the base exactly; just outside does not', () => {
		assert.deepEqual(nudge(1.9), { action: 'base', tempo: 1 });
		assert.equal(nudge(2.1).action, 'trim');
	});

	test('a large error gets the coarse cap, never more, never a seek', () => {
		const big = nudge(-200);
		assert.equal(big.action, 'trim');
		assert.ok(Math.abs(big.tempo - 1.02) < 1e-12, String(big.tempo));
		// Control: the fine cap still holds at the fine line.
		assert.ok(nudge(-15).tempo <= 1.003 + 1e-12);
		// And the pitch range clamps it.
		assert.equal(
			m.decideLinkNudge({ errorMs: -200, baseTempo: 1.075, sessionBpm: 120, pitchRangePct: 8 })
				.tempo,
			1.08
		);
	});
});

describe('quantized start', () => {
	test("the deck's next downbeat lands on the next session bar", () => {
		const beats = grid(64, 1, 1.0);
		const tl = { startUs: 0, bpm: 120 };
		// Now = session beat 2.5 (1.25 s); cue sits 1 beat before a downbeat (at 2.5 s, downbeat 3.0 s).
		const plan = m.planQuantizedStart({
			beats,
			cursorSec: 2.5,
			tempoRatio: 1,
			timeline: tl,
			nowLinkUs: 1_250_000,
			leadUs: 50_000,
			barPhaseBeats: 0
		});
		assert.equal(plan.atBeat, 4);
		// Downbeat 0.5 s after start must be at beat 4 = 2.0 s Link: start at 1.5 s.
		assert.equal(plan.startLinkUs, 1_500_000);
		// Control: not enough lead before bar 4 rolls to bar 8.
		const late = m.planQuantizedStart({
			beats,
			cursorSec: 2.5,
			tempoRatio: 1,
			timeline: tl,
			nowLinkUs: 1_480_000,
			leadUs: 50_000,
			barPhaseBeats: 0
		});
		assert.equal(late.atBeat, 8);
		assert.equal(late.startLinkUs, 3_500_000);
	});

	test('tempo ratio scales the travel to the downbeat', () => {
		const beats = grid(64, 1, 1.0);
		const plan = m.planQuantizedStart({
			beats,
			cursorSec: 2.5,
			tempoRatio: 0.5,
			timeline: { startUs: 0, bpm: 60 },
			nowLinkUs: 0,
			leadUs: 0,
			barPhaseBeats: 0
		});
		// Travel 0.5 s of track at half speed = 1 s of wall time; bar 4 at 60 BPM = 4 s.
		assert.equal(plan.atBeat, 4);
		assert.equal(plan.startLinkUs, 3_000_000);
		assert.throws(
			() =>
				m.planQuantizedStart({
					beats: [],
					cursorSec: 0,
					tempoRatio: 1,
					timeline: { startUs: 0, bpm: 120 },
					nowLinkUs: 0,
					leadUs: 0,
					barPhaseBeats: 0
				}),
			RangeError
		);
	});
});

describe('timeline jump', () => {
	const tl = { startUs: 0, bpm: 120 };

	test('a forced timeline is a jump; an unchanged one is not', () => {
		assert.equal(m.detectTimelineJump(tl, tl, 1_000_000, 1_250_000).kind, 'none');
		const forced = m.detectTimelineJump(tl, { startUs: 300_000, bpm: 120 }, 1_000_000, 1_250_000);
		assert.equal(forced.kind, 'jump');
		assert.ok(Math.abs(forced.jumpBeats + 0.6) < 1e-9);
	});

	test('a tempo change keeps beat continuity and is not a jump; a whole-bar shift is not either', () => {
		// Tempo 120 -> 130 at t = 1.1 s, beat continuous there.
		const tc = 1_100_000;
		const beatAtTc = m.beatAtLinkUs(tl, tc);
		const next = { startUs: tc - (beatAtTc * 60e6) / 130, bpm: 130 };
		assert.equal(m.detectTimelineJump(tl, next, 1_000_000, 1_250_000).kind, 'none');
		// A polite request with peers moves whole bars only.
		assert.equal(
			m.detectTimelineJump(tl, { startUs: 2_000_000, bpm: 120 }, 1_000_000, 1_250_000).kind,
			'none'
		);
		// A long gap with a tempo change gives no verdict.
		assert.equal(m.detectTimelineJump(tl, next, 0, 5_000_000).kind, 'unknown');
	});

	// LINK-120, soak Wed 14 Oct 2026 (diag2): the ON AIR page proposed 120 -> 130.56 BPM, read the
	// clock 0.89 s later under host load, saw 0.16 beat of "jump", called it another peer's force,
	// dropped to FOLLOWING, and then reverted every later tempo move (1 proposal in 4 minutes).
	test('a big tempo change read late is not a jump: the timelines met between the reads', () => {
		const tc = 1_100_000;
		const next = { startUs: tc - (m.beatAtLinkUs(tl, tc) * 60e6) / 130.56, bpm: 130.56 };
		const late = m.detectTimelineJump(tl, next, 1_000_000, 1_990_000);
		assert.equal(
			late.kind,
			'none',
			`if a tempo change read 0.89 s late reads as a jump then broken: ${JSON.stringify(late)}`
		);
	});

	test('a force that comes with a tempo change is still a jump (control)', () => {
		const tc = 1_100_000;
		const continuous = tc - (m.beatAtLinkUs(tl, tc) * 60e6) / 130.56;
		const forced = { startUs: continuous + 300_000, bpm: 130.56 }; // 0.65 beat off where they would meet
		assert.equal(
			m.detectTimelineJump(tl, forced, 1_000_000, 1_250_000).kind,
			'jump',
			'the timelines never meet in the window'
		);
		// Meeting only far outside the window does not excuse it either.
		const outside = { startUs: continuous - 1_500_000, bpm: 130.56 };
		assert.equal(m.detectTimelineJump(tl, outside, 1_000_000, 1_990_000).kind, 'jump');
	});
});

// LINK-15 (WP8 P1-3, Sat 10 Oct 2026): the lock trims beat phase only; a whole-beat bar offset
// is reported, never walked. if a 1-beat bar offset reaches the trim then broken.
describe('splitBarError: beat phase is trimmed, a bar offset is only reported', () => {
	test('a deck exactly one beat off its bar has no beat error and a +1 bar offset', () => {
		assert.deepEqual(m.splitBarError(1), { beatErrorBeats: 0, barOffsetBeats: 1 });
		assert.deepEqual(m.splitBarError(-1), { beatErrorBeats: 0, barOffsetBeats: -1 });
		assert.deepEqual(m.splitBarError(-2), { beatErrorBeats: 0, barOffsetBeats: -2 });
	});
	test('a small error stays a beat error with no bar offset (control: unchanged lock)', () => {
		const r = m.splitBarError(0.04);
		assert.ok(Math.abs(r.beatErrorBeats - 0.04) < 1e-12);
		assert.equal(r.barOffsetBeats, 0);
	});
	test('one beat plus a little splits into both parts, and the parts add back up', () => {
		for (const e of [1.03, -0.97, 1.6, -1.45, 0.49]) {
			const r = m.splitBarError(e);
			assert.ok(
				r.beatErrorBeats >= -0.5 && r.beatErrorBeats < 0.5,
				`beat part of ${e}: ${r.beatErrorBeats}`
			);
			assert.ok(Number.isInteger(r.barOffsetBeats), `bar part of ${e}`);
			assert.ok(Math.abs(r.beatErrorBeats + r.barOffsetBeats - e) < 1e-12, `sum of ${e}`);
		}
	});
	test('the nudge for a 1-beat bar offset is the base tempo, not a 2% walk', () => {
		const { beatErrorBeats } = m.splitBarError(1);
		const nudge = m.decideLinkNudge({
			errorMs: m.beatsToMs(beatErrorBeats, 128),
			baseTempo: 1,
			sessionBpm: 128,
			pitchRangePct: 8
		});
		assert.deepEqual(nudge, { action: 'base', tempo: 1 });
	});
});

// PLAY-29 / re-review P1-2 (Mon 12 Oct 2026): a Link start or hold reaches the session tempo by the
// SAME raw, half-time, double-time rule as Beat Sync (beat-sync-math), so a 70 BPM track under a
// 140 BPM session plays at its own tempo rather than being refused.
describe('linkFollowRatio: the Beat Sync half/double rule', () => {
	let bsm;
	before(async () => {
		bsm = await loadTypeScriptModule('src/lib/rb/beat-sync-math.ts');
	});
	test('70 BPM under 140 folds to half time at ratio 1; 140 under 70 folds to double time', () => {
		assert.deepEqual(m.linkFollowRatio(140, 70, 8), { ratio: 1, normalization: 0.5 });
		assert.deepEqual(m.linkFollowRatio(70, 140, 8), { ratio: 1, normalization: 2 });
	});
	test('control: an in-range raw ratio is used raw, never folded', () => {
		assert.deepEqual(m.linkFollowRatio(128, 120, 8), { ratio: 128 / 120, normalization: 1 });
		assert.deepEqual(m.linkFollowRatio(120, 120, 8), { ratio: 1, normalization: 1 });
	});
	test('a tempo no fold can reach is null, so the caller refuses with the reason', () => {
		assert.equal(m.linkFollowRatio(150, 120, 8), null);
		assert.equal(m.linkFollowRatio(100, 120, 8), null);
	});
	test('it is the same rule as Beat Sync, not a copy that can drift', () => {
		for (const [session, grid, range] of [
			[140, 70, 8],
			[70, 140, 8],
			[128, 120, 8],
			[150, 120, 8],
			[124, 64, 6],
			[65, 124, 16]
		]) {
			const ours = m.linkFollowRatio(session, grid, range);
			const theirs = bsm.foldTempoRatioIntoRange(session / grid, 1 - range / 100, 1 + range / 100);
			assert.deepEqual(ours, theirs, `${session} vs ${grid} at +-${range}%`);
		}
	});
});

describe('linkTempoNormalization: what a playing deck is to the session', () => {
	test('half time, double time, and the plain case', () => {
		assert.equal(m.linkTempoNormalization(70, 140), 0.5);
		assert.equal(m.linkTempoNormalization(140, 70), 2);
		assert.equal(m.linkTempoNormalization(128, 120), 1);
		assert.equal(m.linkTempoNormalization(120, 120), 1);
	});
});

describe('deckPhaseInSessionBeats: a folded deck measured on the session bar', () => {
	test('normalization 1 is the deck phase itself (control: the unfolded lock is unchanged)', () => {
		for (const phase of [0, 1.25, 3.9]) assert.equal(m.deckPhaseInSessionBeats(phase, 1), phase);
	});
	test('half time: one deck beat is two session beats, wrapped to the bar', () => {
		assert.equal(m.deckPhaseInSessionBeats(1, 0.5), 2);
		assert.equal(m.deckPhaseInSessionBeats(2.5, 0.5), 1);
	});
	test('double time: one deck beat is half a session beat', () => {
		assert.equal(m.deckPhaseInSessionBeats(3, 2), 1.5);
	});
});

describe('foldedPhaseErrorBeats: the lock error of a folded deck, in DECK beats', () => {
	test('normalization 1 is phaseErrorBeats itself (control)', () => {
		for (const [phase, beat] of [
			[0, 8],
			[1.1, 9],
			[3.5, 10.2]
		])
			assert.equal(m.foldedPhaseErrorBeats(phase, beat, 1), m.phaseErrorBeats(phase, beat));
	});
	test('a half-time deck on its beat reads no error; the unfolded measure would read a bar of drift', () => {
		// Session beat 10 is deck beat 5 at half time; deck bar phase 1 is beat 2 of its bar.
		const folded = m.splitBarError(m.foldedPhaseErrorBeats(1, 10, 0.5));
		assert.ok(Math.abs(folded.beatErrorBeats) < 1e-12, `beat error ${folded.beatErrorBeats}`);
		const unfolded = m.splitBarError(m.phaseErrorBeats(1, 10));
		assert.ok(
			Math.abs(unfolded.beatErrorBeats) < 1e-12 && unfolded.barOffsetBeats !== 0,
			'control: the unfolded measure sees a bar offset'
		);
	});
	test('a half-time deck one SESSION beat late is half a deck beat off, so the lock trims it', () => {
		const { beatErrorBeats } = m.splitBarError(m.foldedPhaseErrorBeats(1, 11, 0.5));
		assert.ok(Math.abs(Math.abs(beatErrorBeats) - 0.5) < 1e-12, `beat error ${beatErrorBeats}`);
	});
	test('a double-time deck one DECK beat off its bar still has its kicks on the session grid', () => {
		const { beatErrorBeats } = m.splitBarError(m.foldedPhaseErrorBeats(1, 0, 2));
		assert.ok(Math.abs(beatErrorBeats) < 1e-12, `beat error ${beatErrorBeats}`);
	});
});
