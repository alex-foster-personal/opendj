// requirement: B2BBOOTH-100
// requirement: B2BBOOTH-101
// [if] the log loaded deck 2 and played it [then] the fold holds the track, playing, anchored at the play op
// [if] a position sample is newer than the deck's last positioned op [then] the sample places the deck; an older one does not
// [if] a deck was loaded and nothing positioned it since [then] no anchor: it stays at the load position, paused, whatever samples say
// [if] the extrapolated position passes the loop's out point [then] it wraps inside the loop
// [if] the anchor is a play scheduled in the future [then] the position is the anchor's, never before it
// [if] the deck is already loaded within the seek band [then] no load and no seek; outside it, one seek
import assert from 'node:assert/strict';
import { before, describe, test } from 'node:test';

import { loadTypeScriptModule } from './load-typescript.mjs';

let r;
before(async () => {
	r = await loadTypeScriptModule('src/lib/rb/link/booth/booth-rebuild.ts');
});

const TRACK = {
	sha256: 'b'.repeat(64),
	bytes: 10,
	title: 't',
	artist: 'a',
	bpm: 120,
	key: '8A',
	duration_s: 300,
	owner_track_id: 'o2'
};
const TRACK2 = { ...TRACK, sha256: 'c'.repeat(64), owner_track_id: 'o3' };
const ops = (...list) => list.map((op, i) => ({ seq: i + 1, op }));
const S = 48_000; // frames per second on the wire

describe('B2BBOOTH-100 the fold: what the committed log leaves on each deck', () => {
	test('load then play: track, playing, anchored at the play op; other decks empty', () => {
		const folds = r.foldBoothDecks(
			ops(
				{ op: 'load', deck: 2, track: TRACK },
				{ op: 'play', deck: 2, at_link_us: 1_000_000, pos_frames: 4800 }
			)
		);
		assert.deepEqual(folds[2], {
			track: TRACK,
			playing: true,
			loop: null,
			anchor: { pos_frames: 4800, at_link_us: 1_000_000 }
		});
		for (const deck of [1, 3, 4]) assert.equal(folds[deck].track, null);
		assert.deepEqual(r.decksToRebuild(folds), [2]);
	});

	test('pause and cue stop it; seek and hot cue move it without changing play state', () => {
		let folds = r.foldBoothDecks(
			ops(
				{ op: 'load', deck: 1, track: TRACK },
				{ op: 'play', deck: 1, at_link_us: 1, pos_frames: 0 },
				{ op: 'seek', deck: 1, at_link_us: 9, pos_frames: 900 }
			)
		);
		assert.equal(folds[1].playing, true);
		assert.deepEqual(folds[1].anchor, { pos_frames: 900, at_link_us: 9 });
		folds = r.foldBoothDecks(
			ops(
				{ op: 'load', deck: 1, track: TRACK },
				{ op: 'play', deck: 1, at_link_us: 1, pos_frames: 0 },
				{ op: 'pause', deck: 1, at_link_us: 5, pos_frames: 500 }
			)
		);
		assert.equal(folds[1].playing, false);
		folds = r.foldBoothDecks(
			ops(
				{ op: 'load', deck: 1, track: TRACK },
				{ op: 'play', deck: 1, at_link_us: 1, pos_frames: 0 },
				{ op: 'cue', deck: 1, at_link_us: 5, pos_frames: 500 }
			)
		);
		assert.equal(folds[1].playing, false);
	});

	test('a new load resets the deck; loop and loop_off; end empties every deck', () => {
		let folds = r.foldBoothDecks(
			ops(
				{ op: 'load', deck: 3, track: TRACK },
				{ op: 'loop', deck: 3, at_link_us: 2, pos_frames: 100, loop: { in: 100, out: 200 } },
				{ op: 'play', deck: 3, at_link_us: 3, pos_frames: 100 }
			)
		);
		assert.deepEqual(folds[3].loop, { in: 100, out: 200 });
		folds = r.foldBoothDecks(
			ops(
				{ op: 'load', deck: 3, track: TRACK },
				{ op: 'loop', deck: 3, at_link_us: 2, pos_frames: 100, loop: { in: 100, out: 200 } },
				{ op: 'loop_off', deck: 3 }
			)
		);
		assert.equal(folds[3].loop, null);
		folds = r.foldBoothDecks(
			ops(
				{ op: 'load', deck: 3, track: TRACK },
				{ op: 'play', deck: 3, at_link_us: 3, pos_frames: 1 },
				{ op: 'load', deck: 3, track: TRACK2 }
			)
		);
		assert.deepEqual(folds[3], { track: TRACK2, playing: false, loop: null, anchor: null });
		folds = r.foldBoothDecks(ops({ op: 'load', deck: 3, track: TRACK }, { op: 'end' }));
		assert.deepEqual(r.decksToRebuild(folds), []);
	});

	test('lease, settings and onair ops leave the decks alone', () => {
		const folds = r.foldBoothDecks(
			ops(
				{ op: 'grab', unit: 'deck:1', phase: 'granted' },
				{ op: 'onair', side: 'joiner' },
				{ op: 'setting', side: 'inviter', two_outputs: true }
			)
		);
		assert.deepEqual(r.decksToRebuild(folds), []);
	});
});

describe('B2BBOOTH-100 the anchor: sample or op, whichever is newer', () => {
	const fold = {
		track: TRACK,
		playing: true,
		loop: null,
		anchor: { pos_frames: 0, at_link_us: 1_000_000 }
	};

	test('a newer sample places the deck at its rate (a sample at rate 0 means paused)', () => {
		assert.deepEqual(
			r.rebuildAnchor(
				fold,
				{ deck: 1, pos_frames: 96_000, at_link_us: 3_000_000, rate: 1.02 },
				null
			),
			{
				pos_frames: 96_000,
				at_link_us: 3_000_000,
				rate: 1.02,
				playing: true,
				source: 'sample'
			}
		);
		assert.equal(
			r.rebuildAnchor(fold, { deck: 1, pos_frames: 96_000, at_link_us: 3_000_000, rate: 0 }, null)
				.playing,
			false
		);
	});

	test('an older sample, or one whose clock is unknown, loses to the op (op rate is the deck tempo, else 1)', () => {
		const older = { deck: 1, pos_frames: 5, at_link_us: 999_999, rate: 1 };
		assert.deepEqual(r.rebuildAnchor(fold, older, 1.05), {
			pos_frames: 0,
			at_link_us: 1_000_000,
			rate: 1.05,
			playing: true,
			source: 'op'
		});
		assert.equal(
			r.rebuildAnchor(fold, { ...older, at_link_us: 9e9, clock: 'unknown' }, null).source,
			'op'
		);
		assert.equal(r.rebuildAnchor(fold, undefined, null).rate, 1);
		assert.equal(
			r.rebuildAnchor({ ...fold, playing: false }, undefined, 1.05).rate,
			0,
			'a paused op anchor does not move'
		);
	});

	test('no positioned op since the load: no anchor, even with a fresh sample (it may be the old track)', () => {
		assert.equal(
			r.rebuildAnchor(
				{ ...fold, anchor: null },
				{ deck: 1, pos_frames: 96_000, at_link_us: 9e9, rate: 1 },
				null
			),
			null
		);
	});

	test('deckTempo reads the newest tempo control of that deck only', () => {
		const controls = [
			{ side: 'joiner', unit: 'deck:2', ctl: 'tempo', value: 1.04, cseq: 3, at_link_us: 1 },
			{ side: 'joiner', unit: 'strip:1', ctl: 'fader', value: 0.5, cseq: 1, at_link_us: 1 }
		];
		assert.equal(r.deckTempo(controls, 2), 1.04);
		assert.equal(r.deckTempo(controls, 1), null);
	});
});

describe('B2BBOOTH-101 the target position', () => {
	const playing = {
		pos_frames: 48_000,
		at_link_us: 10_000_000,
		rate: 1,
		playing: true,
		source: 'sample'
	};

	test('extrapolated at the anchor rate; a paused anchor stays put', () => {
		assert.equal(r.rebuildTargetFrames(playing, null, 12_000_000), 48_000 + 2 * S);
		assert.equal(r.rebuildTargetFrames({ ...playing, rate: 0.5 }, null, 12_000_000), 48_000 + S);
		assert.equal(
			r.rebuildTargetFrames({ ...playing, playing: false, rate: 0 }, null, 99_000_000),
			48_000
		);
	});

	test('a scheduled start in the future: the anchor position, never before it', () => {
		assert.equal(r.rebuildTargetFrames(playing, null, 9_000_000), 48_000);
	});

	test('inside a loop it wraps; a deck already past the loop is not pulled back', () => {
		const loop = { in: 48_000, out: 96_000 };
		assert.equal(
			r.rebuildTargetFrames(playing, loop, 11_500_000),
			48_000 + 0.5 * S,
			'1.5 s from loop in, a 1 s loop: 0.5 s in'
		);
		assert.equal(
			r.rebuildTargetFrames({ ...playing, pos_frames: 100_000 }, loop, 11_000_000),
			100_000 + S
		);
	});
});

describe('B2BBOOTH-100 the commands, both ways', () => {
	const fold = {
		track: TRACK,
		playing: true,
		loop: null,
		anchor: { pos_frames: 0, at_link_us: 0 }
	};
	const anchor = {
		pos_frames: 48_000,
		at_link_us: 10_000_000,
		rate: 1,
		playing: true,
		source: 'sample'
	};

	test('a fresh page: load, seek to the extrapolated position, play', () => {
		assert.deepEqual(r.planDeckLoad(2, 'sid-x', null), [
			{ type: 'load', deck: 2, stable_id: 'sid-x' }
		]);
		assert.deepEqual(
			r.planDeckPosition(
				2,
				fold,
				anchor,
				{ wasLoaded: false, positionMs: 0, playing: false },
				11_000_000
			),
			[
				{ type: 'seek', deck: 2, position_ms: 2000 },
				{ type: 'play', deck: 2, playing: true }
			]
		);
	});

	test('a fresh page with a loop sets the loop first', () => {
		const looped = { ...fold, loop: { in: 48_000, out: 96_000 } };
		const commands = r.planDeckPosition(
			2,
			looped,
			anchor,
			{ wasLoaded: false, positionMs: 0, playing: false },
			10_000_000
		);
		assert.deepEqual(commands[0], { type: 'loop', deck: 2, loop: { in_ms: 1000, out_ms: 2000 } });
	});

	test('already loaded and within the band: nothing at all (a reinstall never restarts a deck)', () => {
		assert.deepEqual(r.planDeckLoad(2, 'sid-x', 'sid-x'), []);
		assert.deepEqual(
			r.planDeckPosition(
				2,
				fold,
				anchor,
				{ wasLoaded: true, positionMs: 2000 + 40, playing: true },
				11_000_000
			),
			[]
		);
	});

	test('already loaded but off by more than the band (either side): one seek, play kept', () => {
		for (const off of [40.5, -40.5]) {
			assert.deepEqual(
				r.planDeckPosition(
					2,
					fold,
					anchor,
					{ wasLoaded: true, positionMs: 2000 + off, playing: true },
					11_000_000
				),
				[{ type: 'seek', deck: 2, position_ms: 2000 }]
			);
		}
	});

	test('paused in the log but playing here: pause; no anchor and not loaded: stays at load, paused', () => {
		const paused = { ...anchor, playing: false, rate: 0 };
		assert.deepEqual(
			r.planDeckPosition(
				2,
				fold,
				paused,
				{ wasLoaded: true, positionMs: 1000, playing: true },
				11_000_000
			),
			[{ type: 'play', deck: 2, playing: false }]
		);
		assert.deepEqual(
			r.planDeckPosition(
				2,
				{ ...fold, anchor: null },
				null,
				{ wasLoaded: false, positionMs: 0, playing: false },
				11_000_000
			),
			[]
		);
	});
});
