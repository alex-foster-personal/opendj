import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { before, test } from 'node:test';

import { loadTypeScriptModule } from './load-typescript.mjs';

// 'blocks' waveform design (mono-dev skin preview).
// Regression lines:
// - if blocks bars stop being BLOCK_BAR_PX wide on a BLOCK_PITCH_PX pitch then broken
// - if a full deck row stops painting blocks MIRRORED about the centerline then broken
// - if a split half or a small strip stops painting blocks one-sided from the bottom baseline then broken
// - if blocks stops stacking low/mid/high in the palette's band colors then broken
// - if a silent preview point paints a bar then broken
// - if the default blocks variant is anything but plain max (no contrast expansion, DECKUX-38) then broken

let strip;
let render;
let fixture;

before(async () => {
	globalThis.Path2D = class {
		constructor() {
			this.rects = [];
		}
		rect(x, y, w, h) {
			this.rects.push({ x, y, w, h });
		}
	};
	render = await loadTypeScriptModule('src/lib/components/rb/wave/render.ts');
	strip = await loadTypeScriptModule('src/lib/components/rb/deck/strip-waveform-render.ts');
	// Synthetic 24 s deck-row window; provenance in blocks-variance-anlz-window.manifest.json.
	fixture = JSON.parse(
		readFileSync(new URL('./fixtures/blocks-variance-anlz-window.json', import.meta.url), 'utf8')
	);
});

function recordingCtx() {
	const fills = [];
	return {
		fills,
		fillStyle: '',
		fillRect(x, y, w, h) {
			fills.push({ x, y, w, h, color: this.fillStyle });
		},
		fill(path) {
			for (const r of path.rects) fills.push({ ...r, color: this.fillStyle });
		}
	};
}

test('blocks strip paints one-sided mono bars from the bottom with a 1px gap', () => {
	const n = 30;
	const loud = Array.from({ length: n }, (_, i) => (i < 15 ? 0.5 : 0));
	const bands = { length: n, low: loud, mid: loud.map(() => 0), high: loud.map(() => 0) };
	const ctx = recordingCtx();
	const colors = { low: '#111111', mid: '#222222', high: '#333333', mono: '#cfcfcf' };
	strip.drawStripPreviewBands(ctx, bands, 'tri', 30, 20, 'blocks', colors);
	assert.equal(render.BLOCK_BAR_PX, 2);
	assert.equal(render.BLOCK_PITCH_PX, 3);
	assert.ok(ctx.fills.length >= 4, 'loud half paints bars');
	for (const f of ctx.fills) {
		assert.equal(f.w, 2);
		assert.equal(f.x % 3, 0);
		assert.equal(f.y + f.h, 20, 'bar anchored to the bottom baseline');
		assert.equal(f.h, 10, 'v=0.5 fills half the strip, not a mirrored half each side');
		assert.equal(f.color, '#111111', 'only the low band carries data here');
		assert.ok(f.x < 15, 'silent half paints nothing');
	}
	assert.equal(render.resolveStripWaveformKind('tri', 'blocks'), 'tri', 'blocks stack tri bands');
});

test('blocks deck row paints MIRRORED bars about the centerline on real ANLZ (the standard row)', () => {
	const det = { ...fixture.detail, length: fixture.detail.low.length };
	const ctx = recordingCtx();
	const palette = { low: '#111111', mid: '#222222', high: '#333333', mono: '#cfcfcf' };
	const h = 60;
	// Below the 10px cue-marker band: centerline 35, at most 24px each way.
	const centerY = 10 + (h - 10) / 2;
	// Whole fixture window painted across 1200px, the deck-row zoom; the
	// default spec (no blocks argument) is the full-row painter.
	assert.equal(typeof render.__test_drawBands, 'function');
	render.__test_drawBands(
		ctx,
		{ detail: det, kind: 'tri' },
		1200 / 24,
		24,
		1200,
		h,
		palette,
		'blocks'
	);
	assert.ok(ctx.fills.length > 100, 'real data paints bars');
	for (const f of ctx.fills) {
		assert.equal(
			f.y + f.h / 2,
			centerY,
			`bar not centered on the centerline: ${JSON.stringify(f)}`
		);
		assert.ok(
			f.y >= 10 && f.y + f.h <= h,
			`bar leaves the row below the marker band: ${JSON.stringify(f)}`
		);
	}
	assert.ok(
		ctx.fills.some((f) => f.y + f.h > centerY + 4),
		'bars reach below the centerline'
	);
});

test('blocks split half paints ONE-SIDED bars from the bottom baseline', () => {
	const det = { ...fixture.detail, length: fixture.detail.low.length };
	const ctx = recordingCtx();
	const palette = { low: '#111111', mid: '#222222', high: '#333333', mono: '#cfcfcf' };
	const h = 28;
	const spec = {
		curve: 'true-peak',
		variant: render.BLOCKS_CFG.VARIANT_DEFAULT,
		beatPeriodS: null,
		mirrored: false
	};
	render.__test_drawBands(
		ctx,
		{ detail: det, kind: 'tri' },
		1200 / 24,
		24,
		1200,
		h,
		palette,
		'blocks',
		spec
	);
	assert.ok(ctx.fills.length > 100, 'real data paints bars');
	for (const f of ctx.fills) assert.equal(f.y + f.h, h, 'every bar ends on the bottom baseline');
	const short = ctx.fills.filter((f) => f.h < h / 4);
	assert.ok(short.length > 0, 'stacked bands yield short blocks');
	for (const f of short) assert.ok(f.y > h / 2, 'short bar sits in the lower half');
	// The split painter is what asks for one-sided halves.
	const src = readFileSync(
		new URL('../../src/lib/components/rb/wave/split-row.ts', import.meta.url),
		'utf8'
	);
	assert.match(src, /drawWaveRow\(ctx, \{ \.\.\.frame, blocksMirrored: false[ ,]/);
});

test('default blocks variant is plain max (B5); the mockup variants stay comparable on real ANLZ', () => {
	const det = { ...fixture.detail, length: fixture.detail.low.length };
	const peaks = render.bandPeaksFor({ detail: det });
	const widthPx = 1200;
	const blocksPerBeat =
		(render.beatPeriodS(fixture.beats) * (widthPx / 24)) / render.BLOCK_PITCH_PX;
	const score = (variant) =>
		render.adjacentBlockVariance(render.blockHeights(det, widthPx, peaks, variant, blocksPerBeat));
	assert.equal(
		render.BLOCKS_CFG.VARIANT_DEFAULT,
		'max',
		'no contrast expansion by default (DECKUX-38)'
	);
	const current = score('max');
	assert.ok(current > 0, `max variance measured (${current})`);
	// /mockups/blocks-variance still compares the contrast variants against max.
	for (const v of ['contrast', 'onset', 'blend']) assert.ok(score(v) > current, `${v} beats max`);
});

test('blocks deck row stacks low/mid/high in palette order, low tallest', () => {
	const det = { ...fixture.detail, length: fixture.detail.low.length };
	const ctx = recordingCtx();
	const palette = { low: '#6a6a6a', mid: '#b0b0b0', high: '#f4f4f4', mono: '#cfcfcf' };
	render.__test_drawBands(
		ctx,
		{ detail: det, kind: 'tri' },
		1200 / 24,
		24,
		1200,
		60,
		palette,
		'blocks'
	);
	const byColor = (c) => ctx.fills.filter((f) => f.color === c);
	assert.ok(
		byColor('#6a6a6a').length > 100 &&
			byColor('#b0b0b0').length > 100 &&
			byColor('#f4f4f4').length > 0
	);
	assert.equal(byColor('#cfcfcf').length, 0, 'tri payload never paints the single mono color');
	const tallest = (c) => Math.max(...byColor(c).map((f) => f.h));
	assert.ok(tallest('#6a6a6a') >= tallest('#b0b0b0') && tallest('#b0b0b0') >= tallest('#f4f4f4'));
});

test('drawWaveRow: a full row defaults to mirrored blocks, blocksMirrored false is one-sided', () => {
	const det = { ...fixture.detail, length: fixture.detail.low.length };
	const palette = {
		bg: '#000000',
		low: '#111111',
		mid: '#222222',
		high: '#333333',
		mono: '#cfcfcf',
		tick: '#444444',
		cueHotCue: '#35c04f',
		cueLoop: '#e8a13a',
		cueMemory: '#ff3b30',
		cueOutline: '#c8cdd2',
		phrase: '#888888'
	};
	const anlz = {
		stable_id: 'a'.repeat(40),
		points: det.length,
		waveform: { kind: 'tri', preview: det, detail: det },
		beatgrid: { beat_count: 0, beats: [] },
		cues: [],
		phrases: [],
		vocals: { status: 'not_analyzed' }
	};
	const h = 60;
	// Any canvas call the row makes besides the bands is a no-op here.
	const rowCtx = () => {
		const base = recordingCtx();
		return new Proxy(base, {
			get: (t, k) => (k in t ? t[k] : () => {}),
			set: (t, k, v) => ((t[k] = v), true)
		});
	};
	const paint = (extra) => {
		const ctx = rowCtx();
		const durationMs = 24_000;
		render.drawWaveRow(ctx, {
			windowS: 24,
			playheadFrac: 0.5,
			widthCss: 1200,
			heightCss: h,
			positionMs: durationMs / 2,
			durationMs,
			anlz,
			palette,
			pitch: 1,
			loop: null,
			waveformDesign: 'blocks',
			...extra
		});
		return ctx.fills.filter((f) => f.color === palette.low && f.w === render.BLOCK_BAR_PX);
	};
	const mirrored = paint({});
	assert.ok(mirrored.length > 100, 'default row paints bars');
	for (const f of mirrored)
		assert.equal(f.y + f.h / 2, 10 + (h - 10) / 2, 'default row bar centered');
	const oneSided = paint({ blocksMirrored: false });
	assert.ok(oneSided.length > 100, 'one-sided row paints bars');
	for (const f of oneSided) assert.equal(f.y + f.h, h, 'one-sided bar on the bottom baseline');
});

test('[if] blocks-variance still uses the commercial Strobe window point range [then stop], [else stop].', () => {
	const bad =
		fixture.point_range[0] === 14_419 &&
		fixture.point_range[1] === 18_023 &&
		fixture.detail_length === 32_292;
	assert.ok(!bad, 'blocks-variance must not keep the commercial capture geometry');
});

test('[if] Settings preview sample is not tied to the synthetic variance window [then stop], [else stop].', () => {
	const src = readFileSync(
		new URL('../../src/lib/settings/waveform-preview-sample.ts', import.meta.url),
		'utf8'
	);
	assert.match(src, /blocks-variance-anlz-window\.json/);
	assert.match(src, /write-deck-window-derived\.mjs/);
});
