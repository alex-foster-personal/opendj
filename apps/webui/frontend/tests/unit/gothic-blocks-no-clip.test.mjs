// requirement: PGWAVE-7692b
import assert from 'node:assert/strict';
import { createHash } from 'node:crypto';
import { readFileSync } from 'node:fs';
import { before, test } from 'node:test';

import { loadTypeScriptModule } from './load-typescript.mjs';

// DECKUX-38 (the maintainer, Tue 6 Oct 2026, bug B5): Gothic 'blocks' rows painted
// "more than max value for some distance". Each block is a bucket MAX of
// several detail points; dividing it by the per-point p99 put most of a loud
// section past 1.0, and the clamp painted it as a solid full-height run.
// Regression lines:
// - if a painted Gothic block is taller than the row's half height then broken
// - if real rekordbox audio paints a run of more than MAX_CLIPPED_RUN full-height blocks then broken
// - if a rekordbox default or no-grid variant expands contrast (blend, kick, contrast, onset) then broken
// - if a payload carrying local_waveform (self-decoded) ever paints the true-peak curve then broken
// - if a self-decoded row stops painting exactly the pre-B5 curve (CORE option (b), v1) then broken
// - if a quiet track does not reach full height at its own peak, or paints a different shape, then broken

// From data: on 38 rekordbox tracks of the v1 preview library (none with
// saturated source data) the true-peak painter's longest run of blocks
// >= 0.99 was 2 per whole track; the p99 painter's was 2 to 8 (median 3).
// On the fixture window the p99 painter pins 7 in a row, this one 1.
const MAX_CLIPPED_RUN = 3;
const ROW_W = 1200; // deck-row CSS width; WAVE_WINDOW_S (24 s) spans it
const ROW_H = 410; // tall, so a height ratio resolves to ~0.5%
const HALF_H = (ROW_H - 10) / 2 - 1; // _drawBands: below the 10 px marker band

let render;
let fixture;
let golden;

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
	await render.__test_loadBlockSnap();
	const raw = readFileSync(new URL('./fixtures/gothic-blocks-clip-window.json', import.meta.url));
	const manifest = JSON.parse(
		readFileSync(
			new URL('./fixtures/gothic-blocks-clip-window.manifest.json', import.meta.url),
			'utf8'
		)
	);
	const want = manifest.files['gothic-blocks-clip-window.json'].sha256;
	assert.equal(
		createHash('sha256').update(raw).digest('hex'),
		want,
		'fixture differs from its manifest'
	);
	fixture = JSON.parse(raw.toString('utf8'));
	const goldenRaw = readFileSync(
		new URL('./fixtures/gothic-blocks-pre-b5-golden.json', import.meta.url)
	);
	const goldenWant = manifest.files['gothic-blocks-pre-b5-golden.json'].sha256;
	assert.equal(
		createHash('sha256').update(goldenRaw).digest('hex'),
		goldenWant,
		'golden differs from its manifest'
	);
	golden = JSON.parse(goldenRaw.toString('utf8'));
});

function detailOf(scale = 1) {
	const s = (xs) => xs.map((v) => v * scale);
	const d = fixture.detail;
	return { low: s(d.low), mid: s(d.mid), high: s(d.high), length: d.low.length };
}

const SELF_DECODED = { status: 'decoded', reason: null, preview_b64: null, preview_max: null };

/** A real /anlz-shaped payload around the fixture window. `extra` carries the
 * origin flag (`local_waveform`) and anything else under test. */
function anlzOf(detail, beats, extra = {}) {
	return {
		stable_id: 'a'.repeat(40),
		points: detail.length,
		waveform: { kind: 'mono', preview: detail, detail },
		beatgrid: { beat_count: beats.length, beats },
		cues: [],
		phrases: [],
		vocals: { status: 'not_analyzed' },
		beatgrid_source: 'rekordbox',
		beatgrid_own_unavailable_reason: null,
		...extra
	};
}

/** Block heights over the half height, painted by the production drawWaveRow
 * (it picks the curve), on a single-colour payload so a bar's height IS the
 * block height. `snap` false paints the fixed BLOCK_PITCH_PX grid, the
 * geometry the pre-B5 golden was captured on, and returns one entry per grid
 * block; true (the production default) returns the painted bars left to
 * right, whatever their pitch. */
function rowHeights(anlz, { snap = true } = {}) {
	const mono = '#cfcfcf';
	const palette = {
		bg: '#000000',
		low: '#111111',
		mid: '#222222',
		high: '#333333',
		mono,
		tick: '#444444',
		cueHotCue: '#35c04f',
		cueLoop: '#e8a13a',
		cueMemory: '#ff3b30',
		cueOutline: '#c8cdd2',
		phrase: '#888888'
	};
	const rects = [];
	const base = {
		fillStyle: '',
		fillRect(x, y, w, h) {
			if (this.fillStyle === mono) rects.push({ x, y, w, h });
		},
		fill(path) {
			if (this.fillStyle === mono) rects.push(...path.rects);
		}
	};
	const ctx = new Proxy(base, {
		get: (t, k) => (k in t ? t[k] : () => {}),
		set: (t, k, v) => ((t[k] = v), true)
	});
	render.drawWaveRow(ctx, {
		windowS: 24,
		playheadFrac: 0.5,
		widthCss: ROW_W,
		heightCss: ROW_H,
		positionMs: 12_000,
		durationMs: 24_000,
		anlz,
		palette,
		pitch: 1,
		loop: null,
		waveformDesign: 'blocks',
		blocksSnap: snap
	});
	if (snap) return rects.sort((a, b) => a.x - b.x).map((r) => r.h / 2 / HALF_H);
	const out = new Array(Math.ceil(ROW_W / render.BLOCK_PITCH_PX)).fill(0);
	for (const r of rects) out[r.x / render.BLOCK_PITCH_PX] = r.h / 2 / HALF_H;
	return out;
}

/** The pre-B5 curve on the fixture window, from the golden captured at main
 * ef76df4099 (never from the code under test), rounded the way the painter
 * rounds. Only the unscaled fixture has a golden. */
function legacyHeights(beats) {
	const hs = beats.length > 0 ? golden.grid : golden.noGrid;
	return hs.map((v) => Math.round(v * HALF_H) / HALF_H);
}

function longestClippedRun(heights) {
	let longest = 0;
	let run = 0;
	for (const v of heights) {
		run = v >= 0.99 ? run + 1 : 0;
		longest = Math.max(longest, run);
	}
	return longest;
}

test('the fixture is real dynamic audio that a p99 divisor pushes past full scale (control)', () => {
	const det = detailOf();
	const bpb = (render.beatPeriodS(fixture.beats) * (ROW_W / 24)) / render.BLOCK_PITCH_PX;
	const p99 = render.blockHeights(det, ROW_W, render.bandNormsFor({ detail: det }), 'max', bpb);
	assert.ok(Math.max(...p99) > 1, 'a p99 divisor puts blocks above full scale');
	const clamped = Array.from(p99, (v) => Math.min(1, v));
	assert.ok(longestClippedRun(clamped) > MAX_CLIPPED_RUN, `p99 run ${longestClippedRun(clamped)}`);
});

test('the origin flag picks the curve: no local_waveform is rekordbox, present is self-decoded', () => {
	assert.equal(render.blocksCurveFor({}), 'true-peak');
	assert.equal(render.blocksCurveFor({ local_waveform: undefined }), 'true-peak');
	assert.equal(render.blocksCurveFor({ local_waveform: SELF_DECODED }), 'legacy-p99');
});

test('rekordbox Gothic row: no block above full scale, no long full-height run (grid and no grid)', () => {
	const det = detailOf();
	for (const beats of [fixture.beats, []]) {
		const heights = rowHeights(anlzOf(det, beats));
		const top = Math.max(...heights);
		assert.ok(
			top <= 1 + 1 / HALF_H,
			`a block is ${top.toFixed(3)} of full scale (${beats.length} beats)`
		);
		assert.ok(top >= 0.99, 'the window peak still reaches full height');
		const run = longestClippedRun(heights);
		assert.ok(
			run <= MAX_CLIPPED_RUN,
			`${run} consecutive full-height blocks (${beats.length} beats)`
		);
	}
});

test('self-decoded Gothic row keeps the pre-B5 curve exactly (grid and no grid)', () => {
	const det = detailOf();
	for (const beats of [fixture.beats, []]) {
		const painted = rowHeights(anlzOf(det, beats, { local_waveform: SELF_DECODED }), {
			snap: false
		});
		assert.deepEqual(painted, legacyHeights(beats), `${beats.length} beats`);
	}
	// It is visibly the old curve on this window, plateaus included, with the
	// production change-snapped edges too.
	assert.ok(
		longestClippedRun(rowHeights(anlzOf(det, fixture.beats, { local_waveform: SELF_DECODED }))) >
			MAX_CLIPPED_RUN
	);
});

test('a self-decoded track NEVER takes the true-peak path, whatever else the payload says', () => {
	const det = detailOf();
	const truePeak = rowHeights(anlzOf(det, fixture.beats), { snap: false });
	const flags = [
		{ local_waveform: SELF_DECODED },
		{ local_waveform: { ...SELF_DECODED, status: 'not_decoded', reason: 'no ffmpeg' } },
		{
			local_waveform: SELF_DECODED,
			beatgrid_source: 'own',
			beatgrid_source_basis: 'unmapped-default'
		},
		{
			local_waveform: SELF_DECODED,
			beatgrid_source: 'rekordbox',
			beatgrid_source_basis: 'selection'
		}
	];
	for (const extra of flags) {
		const anlz = anlzOf(det, fixture.beats, extra);
		assert.equal(render.blocksCurveFor(anlz), 'legacy-p99', JSON.stringify(extra));
		const painted = rowHeights(anlz, { snap: false });
		assert.notDeepEqual(painted, truePeak, `took the true-peak path: ${JSON.stringify(extra)}`);
		assert.notDeepEqual(
			rowHeights(anlz),
			rowHeights(anlzOf(det, fixture.beats)),
			`snapped: ${JSON.stringify(extra)}`
		);
		assert.deepEqual(painted, legacyHeights(fixture.beats), JSON.stringify(extra));
	}
});

test('blockHeights never exceeds 1.0 for any variant on true-peak divisors', () => {
	const det = detailOf();
	const peaks = render.bandPeaksFor({ detail: det });
	const bpb = (render.beatPeriodS(fixture.beats) * (ROW_W / 24)) / render.BLOCK_PITCH_PX;
	for (const v of ['max', 'blend', 'kick', 'contrast', 'onset']) {
		const top = Math.max(...render.blockHeights(det, ROW_W, peaks, v, bpb));
		assert.ok(top <= 1, `${v} paints ${top}`);
	}
});

test('rekordbox curve adds no contrast expansion; the legacy curve is the pre-B5 one', () => {
	assert.equal(render.BLOCKS_CFG.VARIANT_DEFAULT, 'max');
	assert.equal(render.BLOCKS_CFG.NO_GRID_VARIANT, 'max');
	assert.equal(render.BLOCKS_CFG.LEGACY_VARIANT_DEFAULT, 'blend');
	assert.equal(render.BLOCKS_CFG.LEGACY_NO_GRID_VARIANT, 'kick');
});

test('a quiet rekordbox track paints the same readable shape, full height at its own peak (control)', () => {
	const loud = rowHeights(anlzOf(detailOf(), fixture.beats));
	const quiet = rowHeights(anlzOf(detailOf(0.125), fixture.beats));
	assert.deepEqual(quiet, loud, 'peak normalization makes the shape gain-independent');
	assert.ok(Math.max(...quiet) >= 0.99, 'quiet track reaches full height at its own peak');
	const lit = quiet.filter((v) => v > 0).sort((a, b) => a - b);
	const median = lit[Math.floor(lit.length / 2)];
	assert.ok(median >= 0.4, `quiet track median block ${median.toFixed(2)} is a thin ribbon`);
	assert.equal(rowHeights(anlzOf(detailOf(0), fixture.beats)).length, 0, 'silence paints no bar');
});

test('[if] ANLZ fixtures or manifests name commercial tracks [then stop], [else stop].', () => {
	const banned = /\b(Strobe|deadmau5|Georgia|Carmel)\b/i;
	const names = [
		'blocks-variance-anlz-window.json',
		'blocks-variance-anlz-window.manifest.json',
		'gothic-blocks-clip-window.json',
		'gothic-blocks-clip-window.manifest.json'
	];
	for (const name of names) {
		const text = readFileSync(new URL(`./fixtures/${name}`, import.meta.url), 'utf8');
		assert.ok(!banned.test(text), `${name} must not name a commercial track`);
	}
});

test('[if] the pre-B5 golden is captured from the code under test [then stop], [else stop].', () => {
	// Issue #13446: the oracle comes from a detached pre-B5 checkout, never
	// from this tree's render.ts, so a legacy-curve regression cannot become
	// the accepted golden on regeneration.
	const src = readFileSync(
		new URL('./fixtures/capture-gothic-golden.mjs', import.meta.url),
		'utf8'
	);
	assert.match(src, /PRE_B5_COMMIT = 'ef76df4099'/);
	assert.match(src, /'worktree', 'add', '-q', '--detach', tree, PRE_B5_COMMIT/);
	assert.doesNotMatch(src, /from '\.\.\/load-typescript\.mjs'/, 'imports the current tree loader');
});
