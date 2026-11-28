// requirement: DECKUX-16564
// [if] there is no master, no trusted grid, or the master is past its grid [then] the clock is null with that reason
// [if] the master is at beat 5.5 [then] next beat 6, next bar the next n==1 beat, next phrase anchor + 16k
// [if] the master is exactly on a phrase start [then] the next phrase is the following one
// [if] an analysed phrase starts 2 beats after a downbeat [then] the anchor is that phrase start
// [if] the master is 128 BPM at offset 0.2 s and a row shows 10 s at 1000 px [then] beat lines are 46.875 px apart and red lines 16 beats apart
// [if] a follower row runs at pitch 1.02 against the master [then] its lines are the master's beats projected through its own position and pitch
// [if] the click track paints a frame [then] it allocates no per-beat objects and walks only the beats in view
// [if] the beats or phrases set is switched off [then] only the other set paints
import assert from 'node:assert/strict';
import { before, test } from 'node:test';

import { loadTypeScriptModule } from './load-typescript.mjs';

let clock;
let render;
let overlays;

before(async () => {
	clock = await loadTypeScriptModule('src/lib/rb/master-clock.ts');
	render = await loadTypeScriptModule('src/lib/components/rb/wave/wave-playhead-render.ts');
	overlays = await loadTypeScriptModule('src/lib/components/rb/wave/wave-row-deckux-overlays.ts');
});

const BPM = 128;
const BEAT_S = 60 / BPM;
const OFFSET_S = 0.2;
const W = 1000;
const H = 80;

/** `count` beats at 128 BPM from 0.2 s; the first beat is beat `firstN` of its bar. */
function grid(count = 400, firstN = 1) {
	return Array.from({ length: count }, (_, index) => ({
		t: OFFSET_S + index * BEAT_S,
		n: ((index + firstN - 1) % 4) + 1,
		bpm: BPM
	}));
}

const at = (index) => OFFSET_S + index * BEAT_S;

function clockAt(beats, positionSec, phrases = []) {
	const result = clock.masterClockFrom({ hasMaster: true, beats, positionSec, phrases });
	assert.equal(result.ok, true, `clock unavailable: ${result.reason}`);
	return result.clock;
}

function recordingCanvas() {
	const strokes = [];
	let x = null;
	return {
		strokes,
		save() {},
		restore() {},
		beginPath() {},
		moveTo(nx) {
			x = nx;
		},
		lineTo() {},
		stroke() {
			strokes.push({ x, style: this.strokeStyle, width: this.lineWidth });
		},
		strokeStyle: '',
		lineWidth: 0
	};
}

test('no master, no grid and past the grid each say why', () => {
	assert.deepEqual(
		clock.masterClockFrom({ hasMaster: false, beats: grid(), positionSec: 1, phrases: [] }),
		{
			ok: false,
			reason: 'no_master'
		}
	);
	assert.deepEqual(
		clock.masterClockFrom({ hasMaster: true, beats: null, positionSec: 1, phrases: [] }),
		{
			ok: false,
			reason: 'no_beatgrid'
		}
	);
	assert.deepEqual(
		clock.masterClockFrom({ hasMaster: true, beats: grid(8), positionSec: 999, phrases: [] }),
		{
			ok: false,
			reason: 'off_grid'
		}
	);
	for (const reason of ['no_master', 'no_beatgrid', 'off_grid'])
		assert.match(clock.MASTER_CLOCK_UNAVAILABLE_TEXT[reason], /^No click track: /);
});

test('a cued master in its intro counts in to beat 0', () => {
	const c = clockAt(grid(), 0);
	assert.ok(c.beatIndex < 0);
	assert.equal(clock.nextBoundaryIndex(c, 'beat'), 0);
	assert.equal(clock.nextBoundaryIndex(c, 'phrase'), 0);
});

test('at beat 5.5: next beat 6, next bar 8, next phrase 16', () => {
	const c = clockAt(grid(), at(5.5));
	assert.ok(Math.abs(c.beatIndex - 5.5) < 1e-9);
	assert.equal(clock.nextBoundaryIndex(c, 'beat'), 6);
	assert.equal(clock.nextBoundaryIndex(c, 'bar'), 8);
	assert.equal(clock.nextBoundaryIndex(c, 'phrase'), 16);
	assert.ok(Math.abs(clock.beatsUntil(c, 16) - 10.5) < 1e-9);
	assert.ok(Math.abs(clock.masterBeatTimeSec(c, 16) - at(16)) < 1e-9);
});

test('exactly on a phrase start the next phrase is the following one', () => {
	const c = clockAt(grid(), at(32));
	assert.equal(clock.nextBoundaryIndex(c, 'phrase'), 48);
	assert.equal(clock.nextBoundaryIndex(c, 'bar'), 36);
	assert.equal(clock.nextBoundaryIndex(c, 'beat'), 33);
	assert.equal(clock.isPhraseStart(c, 32), true);
	assert.equal(clock.isPhraseStart(c, 36), false);
	assert.equal(clock.isBarStart(c, 36), true);
});

test('a grid starting on beat 3 keeps its own bars; phrases anchor on the first downbeat', () => {
	const c = clockAt(grid(400, 3), at(0.5));
	assert.equal(c.anchorIndex, 2);
	assert.equal(clock.nextBoundaryIndex(c, 'bar'), 2);
	assert.equal(clock.nextBoundaryIndex(c, 'phrase'), 2);
	const later = clockAt(grid(400, 3), at(3));
	assert.equal(clock.nextBoundaryIndex(later, 'phrase'), 18);
});

test('an analysed phrase 2 beats past a downbeat anchors the phrases; ambient ones do not', () => {
	const phrases = [
		{ start_s: at(34), end_s: at(66), kind: 1, mood: 1 },
		{ start_s: at(40), end_s: at(70), kind: 1, mood: 1, ambient: true }
	];
	const c = clockAt(grid(), at(41), phrases);
	assert.equal(c.anchorIndex, 34);
	assert.equal(clock.nextBoundaryIndex(c, 'phrase'), 50);
	assert.equal(clock.isPhraseStart(c, 66), true);
});

test('the grid ending first gives null, never a beat past it', () => {
	const c = clockAt(grid(20), at(17.5));
	assert.equal(clock.nextBoundaryIndex(c, 'beat'), 18);
	assert.equal(clock.nextBoundaryIndex(c, 'phrase'), null);
});

/** The overlay a row paints, built the way WaveRow builds it. */
function rowOverlay(beats, masterPosSec, deckPosSec, deckPitch, phrases = []) {
	const masterAnlz = { beatgrid: { beats }, phrases };
	return overlays.masterGridGhostForDeck({
		masterState: { position_ms: masterPosSec * 1000, pitch: 1 },
		masterAnlz,
		deckPositionMs: deckPosSec * 1000,
		deckPitch,
		hasTrustedBeatGrid: () => true
	});
}

test('master row at 128 BPM, offset 0.2 s, 10 s window: beats 46.875 px apart, red every 16 beats', () => {
	const beats = grid();
	const masterPos = at(40);
	const overlay = rowOverlay(beats, masterPos, masterPos, 1);
	assert.ok(overlay !== null, 'the master row paints the click track too');
	const pxPerS = W / 10;
	const tLeft = masterPos - 5;
	const ctx = recordingCanvas();
	render.drawMasterGridGhost(ctx, overlay, tLeft, pxPerS, W, H, true);
	const xs = ctx.strokes.map((s) => s.x);
	for (let i = 1; i < xs.length; i += 1)
		assert.ok(Math.abs(xs[i] - xs[i - 1] - BEAT_S * pxPerS) < 1e-6);
	const red = ctx.strokes.filter((s) => s.style === render.CLICK_TRACK_PHRASE_STROKE);
	assert.ok(red.length >= 1, 'a phrase start is in view');
	for (const s of red) {
		const beat = Math.round((s.x / pxPerS + tLeft - OFFSET_S) / BEAT_S);
		assert.equal(beat % 16, 0, `red line on beat ${beat}`);
		assert.equal(s.width, 2);
	}
	// beat 32 sits 8 beats left of the centred playhead at beat 40
	assert.ok(red.some((s) => Math.abs(s.x - (W / 2 - 8 * BEAT_S * pxPerS)) < 1e-6));
});

test('a follower at pitch 1.02 shows the master beats through its own position and pitch', () => {
	const beats = grid();
	const overlay = rowOverlay(beats, at(40), 60, 1.02);
	const pxPerS = W / 10;
	const tLeft = 55;
	const ctx = recordingCanvas();
	render.drawMasterGridGhost(ctx, overlay, tLeft, pxPerS, W, H, true);
	assert.ok(ctx.strokes.length > 0);
	for (const s of ctx.strokes) {
		const followerT = s.x / pxPerS + tLeft;
		const masterT = at(40) + (followerT - 60) / 1.02;
		const beat = (masterT - OFFSET_S) / BEAT_S;
		assert.ok(Math.abs(beat - Math.round(beat)) < 1e-6, `line at master beat ${beat}`);
	}
	// zoomed in 2x (5 s window): spacing doubles
	const zoomed = recordingCanvas();
	render.drawMasterGridGhost(zoomed, overlay, 57.5, W / 5, W, H, true);
	const zx = zoomed.strokes.map((s) => s.x);
	assert.ok(Math.abs(zx[1] - zx[0] - BEAT_S * 1.02 * (W / 5)) < 1e-6);
});

test('switching a set off paints only the other set', () => {
	const beats = grid();
	const overlay = rowOverlay(beats, at(40), at(40), 1);
	const phrasesOnly = recordingCanvas();
	render.drawMasterGridGhost(phrasesOnly, overlay, at(40) - 5, W / 10, W, H, true, {
		beats: false,
		phrases: true
	});
	assert.ok(phrasesOnly.strokes.length >= 1);
	assert.ok(phrasesOnly.strokes.every((s) => s.style === render.CLICK_TRACK_PHRASE_STROKE));
	const beatsOnly = recordingCanvas();
	render.drawMasterGridGhost(beatsOnly, overlay, at(40) - 5, W / 10, W, H, true, {
		beats: true,
		phrases: false
	});
	assert.ok(beatsOnly.strokes.length > 10);
	assert.ok(beatsOnly.strokes.every((s) => s.style !== render.CLICK_TRACK_PHRASE_STROKE));
	const none = recordingCanvas();
	render.drawMasterGridGhost(none, overlay, at(40) - 5, W / 10, W, H, true, {
		beats: false,
		phrases: false
	});
	assert.equal(none.strokes.length, 0);
});

test('an untrusted bar phase paints beats but no red phrase lines', () => {
	const beats = grid();
	const overlay = overlays.masterGridGhostForDeck({
		masterState: { position_ms: at(40) * 1000, pitch: 1 },
		masterAnlz: { beatgrid: { beats, bar_phase_untrusted: true }, phrases: [] },
		deckPositionMs: at(40) * 1000,
		deckPitch: 1,
		hasTrustedBeatGrid: () => true
	});
	assert.equal(overlay.phraseAnchorIndex, null);
	const ctx = recordingCanvas();
	render.drawMasterGridGhost(ctx, overlay, at(40) - 5, W / 10, W, H, true);
	assert.ok(
		ctx.strokes.length > 0 && ctx.strokes.every((s) => s.style !== render.CLICK_TRACK_PHRASE_STROKE)
	);
});

test('render cost: a frame allocates nothing per beat and walks only the beats in view', () => {
	const beats = grid(4000);
	let reads = 0;
	const counted = beats.map((beat) => {
		const out = { t: beat.t, bpm: beat.bpm };
		Object.defineProperty(out, 'n', {
			get() {
				reads += 1;
				return beat.n;
			}
		});
		return out;
	});
	const overlay = rowOverlay(counted, at(2000), at(2000), 1);
	reads = 0;
	const ctx = recordingCanvas();
	// warm up, then measure heap growth over many frames
	for (let i = 0; i < 200; i += 1) {
		ctx.strokes.length = 0;
		render.drawMasterGridGhost(ctx, overlay, at(2000) - 5, W / 10, W, H, true);
	}
	const drawn = ctx.strokes.length;
	reads = 0;
	ctx.strokes.length = 0;
	render.drawMasterGridGhost(ctx, overlay, at(2000) - 5, W / 10, W, H, true);
	assert.ok(reads <= drawn + 2, `walked ${reads} beats to draw ${drawn}`);
	// Heap growth per frame: master-clock-render-cost.test.mjs (its own process, real-shaped inputs only).
});

test('the click track paints inside the waveform row, after the background and before the waveform body', async () => {
	globalThis.Path2D ??= class {
		rect() {}
	};
	const row = await loadTypeScriptModule('src/lib/components/rb/wave/render.ts');
	const ops = [];
	const ctx = {
		fillStyle: '',
		strokeStyle: '',
		lineWidth: 1,
		globalAlpha: 1,
		font: '',
		textAlign: '',
		textBaseline: '',
		save() {},
		restore() {},
		setLineDash() {},
		clearRect() {},
		fillRect() {
			ops.push('fill');
		},
		fill() {},
		beginPath() {},
		moveTo() {},
		lineTo() {},
		closePath() {},
		arc() {},
		stroke() {
			ops.push(ctx.strokeStyle === render.CLICK_TRACK_PHRASE_STROKE ? 'phrase' : 'beat');
		},
		strokeRect() {},
		fillText() {},
		measureText: () => ({ width: 10 })
	};
	const beats = grid();
	row.drawWaveRow(ctx, {
		widthCss: W,
		heightCss: H,
		positionMs: at(40) * 1000,
		durationMs: 300_000,
		anlz: null,
		palette: { bg: '#101010', tick: '#cccccc', phrase: '#888888' },
		pitch: 1,
		loop: null,
		windowS: 10,
		playheadFrac: 0.5,
		masterBeatGhost: rowOverlay(beats, at(40), at(40), 1),
		body: () => ops.push('body')
	});
	assert.equal(ops[0], 'fill', 'background first');
	const body = ops.indexOf('body');
	assert.ok(body > 0, 'the waveform body painted');
	const lines = ops.slice(1, body);
	assert.ok(
		lines.includes('phrase') && lines.includes('beat'),
		`before the body: ${lines.join(',')}`
	);
	assert.ok(!ops.slice(body).includes('phrase'), 'no click-track line over the waveform');
});
