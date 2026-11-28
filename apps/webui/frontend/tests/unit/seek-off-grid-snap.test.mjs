import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { before, test } from 'node:test';
import { fileURLToPath } from 'node:url';

import { loadTypeScriptModule } from './load-typescript.mjs';

/**
 * SEEK-GRID-01 (#5601): a grid snap whose position lies more than one beat
 * outside the deck's beat grid leaves the position where it is.
 *
 * Seen in the PLAY-19 soak: "We-R-Superstars (Radio Edit)" decodes to
 * 180.51 s but its grid (built for a 36 s length) ends near 36 s. Every
 * `seek` to 156.51 s landed on the grid's last beat, about 36 s, and stayed
 * there across retries for 19 minutes. The guard lives in
 * `quantizeToNearestGridBeat`, so each production caller is driven here:
 * seek (`quantizedSeekDecisionMs`, both engines), CUE set while paused
 * (`quantizedPositionMs`, Rust `rustCuePoint`), loop in and loop out
 * (`resolvedLoopState`), hot cue save and the waveform scrub.
 *
 * Regression lines:
 * - if a seek past a short grid lands on its last beat then broken
 * - if a CUE set past a short grid is stored on its last beat then broken
 * - if a loop in or loop out past a short grid is moved onto its last beat then broken
 * - if a position inside the grid, or within one beat of an end, stops snapping then broken
 */

let loops;
let math;
let rust;
let scrub;

before(async () => {
	loops = await loadTypeScriptModule('src/lib/player/transport/loops.ts');
	math = await loadTypeScriptModule('src/lib/rb/beat-sync-math.ts');
	rust = await loadTypeScriptModule('src/lib/audio-engine/rust-sync.ts');
	scrub = await loadTypeScriptModule('src/lib/components/rb/wave/wave-scrub.ts');
});

/** 125 BPM (0.48 s beats) from `first` for `count` beats, bars of four. */
function grid(first, count) {
	return Array.from({ length: count }, (_, i) => ({
		t: Math.round((first + i * 0.48) * 1000) / 1000,
		n: (i % 4) + 1,
		bpm: 125
	}));
}

// The soak track's shape: first beat 0.027 s, last beat 35.547 s, audio to 180.51 s.
const SHORT_GRID = grid(0.027, 75);
const LAST_BEAT_MS = SHORT_GRID.at(-1).t * 1000;
const DURATION_MS = 180_510;
const deckView = (extra = {}) => ({
	anlz: {
		beatgrid: {
			source: 'rekordbox',
			status: 'ok',
			beats: SHORT_GRID,
			beat_count: SHORT_GRID.length
		}
	},
	quantize_enabled: true,
	quantize_grid_beats: 1,
	loop: null,
	...extra
});

test('[control] without the guard the nearest-beat snap clamps 156.51 s to the last beat', () => {
	// Proves the fixture reaches the clamp: this is the reported ~36 s landing.
	assert.equal(math.quantizeToNearestBeat(SHORT_GRID, 156.51) * 1000, LAST_BEAT_MS);
	assert.ok(LAST_BEAT_MS > 35_000 && LAST_BEAT_MS < 37_000);
});

test('[if] a seek lands far past the end of a short grid [then] it is not snapped onto the last beat', () => {
	for (const gridBeats of [1, 4, 8]) {
		const { targetMs } = loops.quantizedSeekDecisionMs(SHORT_GRID, 156_510, gridBeats, false, null);
		assert.equal(targetMs, 156_510, `grid ${gridBeats}: landed at ${targetMs}, not 156510`);
	}
	assert.equal(rust.rustSeekTarget(deckView(), 156_510).targetMs, 156_510, 'Rust mode seek');
});

test('[if] CUE is set while paused past the end of a short grid [then] the cue stays where the playhead is', () => {
	for (const gridBeats of [1, 4, 8]) {
		assert.equal(
			loops.quantizedPositionMs(SHORT_GRID, 150_000, true, gridBeats),
			150_000,
			`grid ${gridBeats}`
		);
	}
	assert.equal(rust.rustCuePoint(deckView(), 150_000), 150_000, 'Rust mode CUE');
});

test('[if] loop in lies past the end of a short grid [then] it is not moved onto the last beat', () => {
	const loop = loops.resolvedLoopState(
		{ in_ms: 150_000, out_ms: 152_000 },
		null,
		DURATION_MS,
		SHORT_GRID,
		1
	);
	assert.equal(loop.in_ms, 150_000);
});

test('[if] loop out lies past the end of a short grid [then] it is not moved onto the last beat', () => {
	const loop = loops.resolvedLoopState(
		{ in_ms: 20_100, out_ms: 60_000 },
		null,
		DURATION_MS,
		SHORT_GRID,
		1
	);
	assert.equal(loop.out_ms, 60_000);
	assert.equal(loop.in_ms, SHORT_GRID[42].t * 1000, 'loop in inside the grid still snaps');
});

test('[if] a hot cue is saved past the end of a short grid [then] its position is kept', () => {
	assert.equal(math.quantizeToNearestGridBeat(SHORT_GRID, 150, 1), 150);
	const src = readFileSync(
		fileURLToPath(new URL('../../src/lib/rb/deck-hot-cue-actions.ts', import.meta.url)),
		'utf8'
	);
	assert.match(
		src,
		/quantizeToNearestGridBeat\(beats, ms \/ 1000, 1\)/,
		'hot cue save must use the guarded snap'
	);
});

test('[if] a BeatSyncMax hot cue or load-blend start is snapped to a bar past a short grid [then] its position is kept', () => {
	// performance-ipc hot_cue_save (BeatSyncMax) and load-blend-quantize both snap through this.
	assert.equal(math.quantizeToNearestDownbeat(SHORT_GRID, 150), 150);
	assert.equal(
		math.quantizeToNearestDownbeat(SHORT_GRID, 20.1),
		SHORT_GRID[40].t,
		'inside the grid it still snaps to the bar'
	);
});

test('[if] the waveform is clicked past the end of a short grid [then] the scrub target is not snapped', () => {
	assert.equal(scrub.snapWaveTargetMs(150_000, SHORT_GRID, 'downbeat'), 150_000);
	assert.equal(scrub.snapWaveTargetMs(150_000, SHORT_GRID, 'beat'), 150_000);
});

test('[if] a position lies inside the grid [then] every caller still snaps', () => {
	const beat42 = SHORT_GRID[42].t * 1000; // 20.187 s, nearer to 20.1 s than 19.707 s
	assert.equal(loops.quantizedSeekDecisionMs(SHORT_GRID, 20_100, 1, false, null).targetMs, beat42);
	assert.equal(loops.quantizedPositionMs(SHORT_GRID, 20_100, true, 1), beat42);
	assert.equal(scrub.snapWaveTargetMs(20_100, SHORT_GRID, 'beat'), beat42);
});

test('[if] a position is within one beat after the last beat [then] it snaps to the last beat', () => {
	assert.equal(
		loops.quantizedSeekDecisionMs(SHORT_GRID, LAST_BEAT_MS + 300, 1, false, null).targetMs,
		LAST_BEAT_MS
	);
	const ms = LAST_BEAT_MS + 600;
	assert.equal(loops.quantizedSeekDecisionMs(SHORT_GRID, ms, 1, false, null).targetMs, ms);
});

test('[if] a seek lands well before a late-starting grid [then] it is not snapped forward', () => {
	const late = grid(30, 100);
	assert.equal(loops.quantizedSeekDecisionMs(late, 5_000, 1, false, null).targetMs, 5_000);
	assert.equal(loops.quantizedSeekDecisionMs(late, 29_700, 1, false, null).targetMs, 30_000);
});

test('[if] the deck is playing [then] the off-grid seek target survives the phase-keeping landing', () => {
	const { targetMs } = loops.quantizedSeekDecisionMs(SHORT_GRID, 156_510, 1, false, null);
	assert.equal(
		math.phaseKeepingLandingSec(SHORT_GRID, 12.3, null, targetMs / 1000, 180.51),
		156.51
	);
});

test('[if] a seek past a short grid leaves an engaged loop [then] the loop is exited', () => {
	const loop = { in_ms: 10_107, out_ms: 12_027, engaged: true };
	assert.deepEqual(loops.quantizedSeekDecisionMs(SHORT_GRID, 156_510, 1, false, loop), {
		targetMs: 156_510,
		exitLoop: true
	});
});

test('[if] the grid has one beat [then] the span check keeps the old snap', () => {
	assert.equal(math.positionWithinGridSpan([{ t: 1, n: 1, bpm: 120 }], 99), true);
});
