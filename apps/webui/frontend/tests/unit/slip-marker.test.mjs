// requirement: DECKUX-16910
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { before, test } from 'node:test';

import { loadTypeScriptModule } from './load-typescript.mjs';

// The hidden SLIP playhead (rekordbox / CDJ SLIP display, mimicked). Regression lines:
// - if any slip helper returns a value while slip_active is false then broken
// - if a hidden head clamped at the track end lands off-canvas on the strip or main row then broken
// - if the jog text is not `SLIP -1.2 s` style (hidden minus audible, signed, one decimal) then broken
// - if the slip marker is not the playhead column at reduced opacity then broken
// - if drawWaveRow paints no slip column when slipMs is set, or one when it is null, then broken
// - if the strip marker moves by anything but transform, or outlives slip_active, then broken
// - if the jog readout shows the slip text while slip is off then broken
// The canvas paint recorder of #10404 is not in tests/unit yet: this file inlines a minimal one.

const PLAYHEAD_NOW = '#e23a32';

let slip;
let render;

before(async () => {
	slip = await loadTypeScriptModule('src/lib/components/rb/wave/slip-marker.ts');
	render = await loadTypeScriptModule('src/lib/components/rb/wave/render.ts');
});

const active = (slip_position_ms, duration_ms = 60_000) => ({
	slip_active: true,
	slip_position_ms,
	duration_ms
});

/** Minimal canvas recorder: every fillRect with the fillStyle and globalAlpha it was painted at. */
function recordingCtx() {
	const rects = [];
	const base = {
		fillStyle: '',
		globalAlpha: 1,
		fillRect(x, y, w, h) {
			rects.push({ x, y, w, h, color: this.fillStyle, alpha: this.globalAlpha });
		}
	};
	const ctx = new Proxy(base, {
		get: (t, k) => (k in t ? t[k] : () => {}),
		set: (t, k, v) => ((t[k] = v), true)
	});
	return { ctx, rects };
}

test('every slip helper is null while slip is not active, even with a stale hidden head', () => {
	const off = { slip_active: false, slip_position_ms: 12_000, duration_ms: 60_000 };
	assert.equal(slip.slipHiddenMs(off), null);
	assert.equal(slip.slipStripX(off, 200), null);
	assert.equal(slip.slipWindowX(off, 10, 50, 400), null);
	assert.equal(slip.slipOffsetMs(off, 10_000), null);
	assert.equal(slip.slipOffsetText(null), null);
	assert.equal(slip.slipHiddenMs({ ...off, slip_active: true, slip_position_ms: null }), null);
});

test('strip x follows the hidden head and clamps the track end to the last column', () => {
	assert.equal(slip.slipStripX(active(30_000), 200), 100);
	assert.equal(slip.slipStripX(active(60_000), 200), 199);
	assert.equal(slip.slipStripX(active(95_000), 200), 199);
	assert.equal(slip.slipStripX(active(-50), 200), 0);
	assert.equal(slip.slipStripX(active(30_000, null), 200), null);
});

test('main-row x projects through the window and never lands off-canvas', () => {
	// window 10 s .. 18 s at 50 px/s on a 400 px row
	assert.equal(slip.slipWindowX(active(12_000), 10, 50, 400), 100);
	assert.equal(slip.slipWindowX(active(40_000), 10, 50, 400), null);
	assert.equal(slip.slipWindowX(active(2_000), 10, 50, 400), null);
	// track ends at 18 s exactly on the right edge; a hidden head past it clamps there
	const x = slip.slipWindowX(active(25_000, 18_000), 10, 50, 400);
	assert.equal(x, 399);
});

test('jog text is hidden minus audible, signed, one decimal', () => {
	assert.equal(slip.slipOffsetMs(active(8_800), 10_000), -1200);
	assert.equal(slip.slipOffsetText(-1234), 'SLIP -1.2 s');
	assert.equal(slip.slipOffsetText(1250), 'SLIP +1.3 s');
	assert.equal(slip.slipOffsetText(0), 'SLIP +0.0 s');
	assert.equal(slip.slipOffsetText(-20), 'SLIP +0.0 s');
	assert.equal(slip.slipOffsetText(65_000), 'SLIP +65.0 s');
});

test('the slip marker is the playhead glow + core column at reduced opacity', () => {
	const { ctx, rects } = recordingCtx();
	slip.drawSlipMarker(ctx, 50, 80, PLAYHEAD_NOW);
	const a = slip.SLIP_MARKER_ALPHA;
	assert.ok(a > 0 && a < 1);
	assert.deepEqual(rects, [
		{ x: 49, y: 0, w: 3, h: 80, color: PLAYHEAD_NOW, alpha: 0.45 * a },
		{ x: 50, y: 0, w: 1, h: 80, color: PLAYHEAD_NOW, alpha: a }
	]);
	assert.equal(ctx.globalAlpha, 1);
});

/** Core (1 px) playhead-coloured columns drawWaveRow paints for this slipMs. */
function paintedCores(slipMs) {
	const { ctx, rects } = recordingCtx();
	render.drawWaveRow(ctx, {
		windowS: 8,
		playheadFrac: 0.5,
		widthCss: 400,
		heightCss: 80,
		positionMs: 12_000,
		durationMs: 60_000,
		anlz: null,
		palette: { bg: '#000000', tick: '#444444', phrase: '#888888' },
		pitch: 1,
		loop: null,
		slipMs
	});
	return rects.filter((r) => r.color === PLAYHEAD_NOW && r.w === 1);
}

test('drawWaveRow paints the dimmed slip column only while slipMs is set', () => {
	const a = slip.SLIP_MARKER_ALPHA;
	// window 8..16 s at 50 px/s: the audible head is at 200, the hidden head 13 s at 250
	assert.deepEqual(
		paintedCores(13_000).map((r) => [r.x, r.alpha]),
		[
			[200, 1],
			[250, a]
		]
	);
	assert.deepEqual(
		paintedCores(null).map((r) => [r.x, r.alpha]),
		[[200, 1]]
	);
});

const source = (path) => readFileSync(new URL(`../../${path}`, import.meta.url), 'utf8');

test('the strip marker draws from slipStripX by transform only and unmounts with slip', () => {
	const strip = source('src/lib/components/rb/deck/StripWaveform.svelte');
	assert.match(strip, /slipStripX\(deck,/);
	assert.match(
		strip,
		/\{#if slipPx !== null\}\s*<span\s+class="pos slip"\s+data-testid=\{`slip-marker-strip-deck-\$\{deck\.deck_id\}`\}\s+style=\{`transform:translateX\(\$\{slipPx\}px\);opacity:\$\{SLIP_MARKER_ALPHA\}`\}/
	);
	assert.doesNotMatch(strip, /\.pos\.slip\s*\{[^}]*transition/);
});

test('the main row feeds slipMs into the frame and the repaint-skip inputs', () => {
	const row = source('src/lib/components/rb/wave/WaveRow.svelte');
	assert.match(row, /const slipMs = slipHiddenMs\(deck\);/);
	assert.match(row, /hideVocals,\s*slipMs\s*\);/);
	assert.equal(row.match(/^\t+slipMs,$/gm)?.length, 2);
});

test('the jog readout shows the slip offset text only while it is non-null', () => {
	const jog = source('src/lib/components/rb/deck/JogDial.svelte');
	assert.match(jog, /slipOffsetText\(slipOffsetMs\(deck, jogPositionMs\)\)/);
	assert.match(
		jog,
		/\{#if slipText !== null\}\s*<text[^>]*data-testid=\{`jog-slip-offset-deck-\$\{deck\.deck_id\}`\}/
	);
});
