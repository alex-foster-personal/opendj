// requirement: LINK-108
// [if] the MASTER track's phrase starts on Link beat 37 (1 beat past a Link bar) [then] the lane's 1 is on beat 37 and 2, 3, 4 on 41, 45, 49
// [if] the lane is anchored on the Link count instead (the old rule) [then] it numbers different beats (control)
// [if] two laptops' raw Link counts differ by 1, 2, 3 or 5 bars [then] both lanes draw identical numbers, bar lines and phrase lines
// [if] no MASTER deck plays on a grid on either laptop [then] the lane falls back to the leading laptop's Link count and says so (source 'link')
// requirement: JOGWHEEL-06
// [if] the MASTER deck is one beat off the Link bar [then] the anchor keeps that beat (never rounded to the Link bar)
// [if] the track has phrase analysis [then] the phrase starts on the analysed phrase, not 16 beats from the first downbeat
// requirement: LINK-113
// [if] a laptop is ON AIR [then] its MASTER grid is the shared one; with no MASTER there, the other laptop's; with neither, the ON AIR Link count
// [if] neither laptop is ON AIR [then] the lower device id leads, so both still pick the same grid
// requirement: PLAY-29
// [if] the lane's bars sit one beat past the Link bar [then] a Link bar start lands the deck's downbeat on the lane's red line, not on the Link bar
import assert from 'node:assert/strict';
import { before, describe, test } from 'node:test';

import { loadTypeScriptModule } from './load-typescript.mjs';

let mg;
let ll;
let lv;
let pl;
let sm;
before(async () => {
	mg = await loadTypeScriptModule('src/lib/rb/link/link-master-grid.ts');
	ll = await loadTypeScriptModule('src/lib/rb/link/link-lane.ts');
	lv = await loadTypeScriptModule('src/lib/rb/link/link-view.ts');
	pl = await loadTypeScriptModule('src/lib/rb/link/link-phrase-lines.ts');
	sm = await loadTypeScriptModule('src/lib/rb/link/link-session-math.ts');
});

const Q = 4;
const W = 1200;
const WINDOW_S = 24;
const BPM = 128;

/** What the lane paints at `beatNow` with `anchor`: per line its x, whether it is a bar line,
 * its bar number in the phrase (0 = an unnumbered beat tick) and whether it is a phrase start. */
function laneFrame(beatNow, anchor) {
	const xs = new Float32Array(lv.SYNC_LANE_MAX_LINES);
	const down = new Uint8Array(lv.SYNC_LANE_MAX_LINES);
	const n = lv.fillSyncLaneGrid(xs, down, beatNow, BPM, Q, W, WINDOW_S, anchor);
	const first = ll.syncLaneFirstBeat(beatNow, BPM, WINDOW_S);
	const out = [];
	for (let i = 0; i < n; i += 1) {
		out.push({
			x: Math.round(xs[i] * 1000) / 1000,
			bar: down[i] === 1,
			number: ll.laneBarInPhrase(first + i, anchor, Q),
			phrase: down[i] === 1 && ll.isPhraseStart(first + i, Q, anchor)
		});
	}
	return out;
}

function phraseLines(beatNow, anchor) {
	const xs = new Float32Array(pl.LINK_PHRASE_MAX_LINES);
	const n = pl.fillLinkPhraseLines(xs, beatNow, anchor, BPM, Q, W, WINDOW_S);
	return Array.from(xs.slice(0, n), (x) => Math.round(x * 1000) / 1000);
}

describe('the lane counts the MASTER grid, not the Link count (LINK-108, the maintainer Mon 12 Oct 2026 22:53)', () => {
	test('bar 1 is the MASTER phrase start, 1 beat past the Link bar; numbers sit on MASTER downbeats', () => {
		// MASTER phrase start heard at Link beat 37: anchor 37 mod 16 = 5, which is NOT a multiple of 4.
		const anchor = 5;
		assert.deepEqual(
			[37, 41, 45, 49, 53].map((b) => ll.laneBarInPhrase(b, anchor, Q)),
			[1, 2, 3, 4, 1]
		);
		assert.deepEqual(
			[36, 38, 39, 40].map((b) => ll.laneBarInPhrase(b, anchor, Q)),
			[0, 0, 0, 0],
			'beat ticks are unnumbered'
		);
		const frame = laneFrame(39.4, anchor);
		const bars = frame.filter((l) => l.bar);
		assert.ok(bars.length >= 3, 'precondition: bars in view');
		for (const line of frame)
			assert.equal(
				line.bar,
				line.number > 0,
				`a number exactly on each red bar line: ${JSON.stringify(line)}`
			);
		assert.ok(
			frame.some((l) => l.phrase && l.number === 1),
			'the phrase start carries the 1 and the stronger mark'
		);
		for (const line of frame) assert.equal(line.phrase, line.number === 1);
	});

	test('CONTROL: the old Link-anchored numbering puts the bars on different beats', () => {
		assert.equal(ll.laneBarInPhrase(37, 0, Q), 0, 'Link-anchored: beat 37 is not a bar');
		assert.equal(
			ll.laneBarInPhrase(36, 0, Q),
			2,
			'Link-anchored: the bar a beat early, numbered 2'
		);
		const master = laneFrame(39.4, 5)
			.filter((l) => l.bar)
			.map((l) => l.x);
		const link = laneFrame(39.4, 0)
			.filter((l) => l.bar)
			.map((l) => l.x);
		assert.notDeepEqual(master, link);
	});

	test('the MASTER anchor keeps a one-beat offset from the Link bar (whole-beat rounding)', () => {
		const at = (sessionBeat, deckPhraseBeats, perDeckBeat = 1) =>
			mg.masterPhraseAnchorBeat({
				sessionBeat,
				deckPhraseBeats,
				sessionBeatsPerDeckBeat: perDeckBeat,
				quantum: Q
			});
		assert.equal(at(42, 5), 5, 'phrase start on session beat 37: anchor 37 mod 16');
		assert.equal(at(42.04, 5), 5, 'a lock error of 0.04 beats does not move it');
		assert.equal(at(41, 5), 4, 'on the Link bar it is the Link bar');
		assert.equal(at(44, 6, 2), 0, 'half time: 6 deck beats are 12 session beats');
		// Control: the old rule rounded to the session bar, which hid exactly this beat.
		assert.equal((Math.round(37 / Q) * Q) % 16, 4);
	});

	test('the phrase start comes from the track phrase analysis when it has one', () => {
		const beats = Array.from({ length: 200 }, (_, i) => ({ n: (i % 4) + 1, bpm: 120, t: i * 0.5 }));
		// A phrase starting on deck beat 8 (a downbeat, but not 16 from the first downbeat).
		const phrases = [{ start_s: 4, end_s: 40, kind: 1, mood: 1 }];
		assert.equal(mg.deckPhrasePosition(beats, beats[10].t, 16, phrases), 2);
		assert.equal(
			mg.deckPhrasePosition(beats, beats[10].t, 16, []),
			10,
			'control: no analysis, 16 from the first downbeat'
		);
		assert.equal(
			mg.deckPhrasePosition(beats, beats[3].t, 16, phrases),
			3,
			'before the first analysed phrase: the first downbeat'
		);
		const ambient = [{ start_s: 4, end_s: 40, kind: 1, mood: 1, ambient: true }];
		assert.equal(
			mg.deckPhrasePosition(beats, beats[10].t, 16, ambient),
			10,
			'an ambient section is no phrase'
		);
		assert.equal(mg.deckPhrasePosition(beats, -1, 16, phrases), null, 'off the grid');
	});
});

describe('two laptops show the same lane (LINK-113)', () => {
	/** One laptop: its raw Link count now and its own claim. */
	function laptop(beatNow, ownAnchor, source) {
		return { beatNow, own: { anchorBeat: ownAnchor, source } };
	}
	/** What `from` publishes and `to` reads, sampled `lagBeats` late on `to`'s clock. */
	function seenBy(to, from, lagBeats) {
		const claim = mg.laneGridClaim(from.beatNow, from.own, Q);
		return {
			anchorBeat: mg.laneAnchorFromPeer(
				to.beatNow + lagBeats,
				claim.beat_in_phrase,
				claim.bar_phase_beats,
				Q
			),
			source: claim.source
		};
	}
	/** LINKLANE-01: the engines name the leader; each laptop gets the verdict from its own side. */
	function resolved(me, other, lagBeats, meLeads) {
		return mg.resolveLaneGrid(me.own, seenBy(me, other, lagBeats), meLeads ? 'self' : 'peer');
	}

	const cases = [
		{
			name: 'the leader plays a MASTER 1 beat off its Link bar',
			a: [5, 'master'],
			b: [0, 'link'],
			source: 'master'
		},
		{
			name: 'both play MASTERs, the other one 3 beats off',
			a: [6, 'master'],
			b: [3, 'master'],
			source: 'master'
		},
		{
			name: 'only the other laptop plays a MASTER',
			a: [0, 'link'],
			b: [7, 'master'],
			source: 'master'
		},
		{
			name: 'no MASTER anywhere: the Link count fallback',
			a: [0, 'link'],
			b: [0, 'link'],
			source: 'link'
		}
	];
	for (const c of cases) {
		for (const bars of [1, 2, 3, 5]) {
			test(`${c.name}; raw counts ${bars} bar(s) apart: identical numbers and lines`, () => {
				const beatA = 1037.3;
				const beatB = beatA + Q * bars; // the same instant on the other laptop (Link: same phase in the bar)
				// Each laptop's own anchor is in ITS count: B's MASTER sits at the same music on its count.
				const a = laptop(beatA, c.a[0], c.a[1]);
				const b = laptop(beatB, c.b[0], c.b[1]);
				const gridA = resolved(a, b, 0.64, true);
				const gridB = resolved(b, a, -0.9, false);
				assert.equal(gridA.source, c.source);
				assert.equal(gridB.source, c.source);
				const laneA = laneFrame(beatA, gridA.anchorBeat);
				const laneB = laneFrame(beatB, gridB.anchorBeat);
				assert.ok(
					laneA.some((l) => l.number === 1),
					'precondition: a bar 1 in view'
				);
				assert.deepEqual(laneB, laneA, 'lane numbers, bar and phrase lines');
				assert.deepEqual(
					phraseLines(beatB, gridB.anchorBeat),
					phraseLines(beatA, gridA.anchorBeat),
					'waveform phrase lines'
				);
				// Control: each laptop on its own raw count disagrees on the bar numbers (the #6466 defect).
				assert.notDeepEqual(
					laneFrame(beatB, 0).map((l) => l.number),
					laneFrame(beatA, 0).map((l) => l.number),
					'control'
				);
			});
		}
	}

	test('the published bar phase makes the mapping tolerate up to 2 beats of sampling error', () => {
		const claim = mg.laneGridClaim(1000, { anchorBeat: 5, source: 'master' }, Q);
		assert.equal(
			mg.laneAnchorFromPeer(1004 + 1.9, claim.beat_in_phrase, claim.bar_phase_beats, Q),
			9
		);
		assert.equal(
			mg.laneAnchorFromPeer(1004 - 1.9, claim.beat_in_phrase, claim.bar_phase_beats, Q),
			9
		);
		assert.notEqual(
			mg.laneAnchorFromPeer(1004 + 2.1, claim.beat_in_phrase, claim.bar_phase_beats, Q),
			9,
			'the bound is real'
		);
	});
});

// requirement: LINKLANE-01
describe('which laptop leads (LINK-113, LINKLANE-01: the engine names the leader)', () => {
	const side = (anchorBeat, source) => ({ anchorBeat, source });
	test("the leader's MASTER wins; else the other MASTER; else the leader's Link count", () => {
		assert.deepEqual(mg.resolveLaneGrid(side(1, 'master'), side(2, 'master'), 'self'), {
			anchorBeat: 1,
			source: 'master',
			from: 'self'
		});
		assert.deepEqual(mg.resolveLaneGrid(side(1, 'master'), side(2, 'master'), 'peer'), {
			anchorBeat: 2,
			source: 'master',
			from: 'peer'
		});
		assert.deepEqual(mg.resolveLaneGrid(side(0, 'link'), side(3, 'master'), 'self'), {
			anchorBeat: 3,
			source: 'master',
			from: 'peer'
		});
		assert.deepEqual(mg.resolveLaneGrid(side(0, 'link'), side(8, 'link'), 'peer'), {
			anchorBeat: 8,
			source: 'link',
			from: 'peer'
		});
	});
	test('no engine verdict (an older engine) or no peer: this laptop leads', () => {
		assert.deepEqual(mg.resolveLaneGrid(side(1, 'master'), side(2, 'master'), null), {
			anchorBeat: 1,
			source: 'master',
			from: 'self'
		});
		assert.deepEqual(mg.resolveLaneGrid(side(0, 'link'), null, 'peer'), {
			anchorBeat: 0,
			source: 'link',
			from: 'self'
		});
		assert.deepEqual(mg.resolveLaneGrid(side(6, 'master'), null, null), {
			anchorBeat: 6,
			source: 'master',
			from: 'self'
		});
	});
});

describe('a Link bar start lands on the lane bar (PLAY-29 with LINK-108)', () => {
	const beats = Array.from({ length: 64 }, (_, i) => ({ n: (i % 4) + 1, bpm: 120, t: i * 0.5 }));
	const timeline = { startUs: 0, bpm: 120 };
	const plan = (barPhaseBeats) =>
		sm.planQuantizedStart({
			beats,
			cursorSec: 0,
			tempoRatio: 1,
			timeline,
			nowLinkUs: 10.1e6,
			leadUs: 0,
			barPhaseBeats
		});
	test('lane bars 1 beat past the Link bar: the downbeat lands on a lane red line', () => {
		const p = plan(1);
		assert.equal((((p.atBeat - 1) % Q) + Q) % Q, 0, `atBeat ${p.atBeat}`);
		assert.ok(p.atBeat >= 20.2, 'never before now');
		assert.ok(ll.laneBarInPhrase(p.atBeat, 5, Q) > 0, 'a numbered lane bar');
	});
	test('CONTROL: bar phase 0 is the Link bar (unchanged fallback)', () => {
		assert.equal(plan(0).atBeat % Q, 0);
		assert.notEqual(plan(0).atBeat, plan(1).atBeat);
	});
});
