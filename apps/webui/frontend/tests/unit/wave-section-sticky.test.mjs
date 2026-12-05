/**
 * Sticky section title and next-drop countdown (#15369, parent #11437).
 *
 * Regression lines:
 *  - if the sticky title does not name the section under the playhead then
 *    the DJ loses where they are once the section start scrolls away
 *  - if the countdown is not "DROP in 8 bars" with the drop 8 grid bars ahead
 *    then the cue to mix in is wrong
 *  - if a pref switched off still paints its text then the toggle is a lie
 *  - if a drop more than 16 bars away counts down then the box clutters the row
 */
import assert from 'node:assert/strict';
import { before, test } from 'node:test';

import { loadTypeScriptModule } from './load-typescript.mjs';

let mod;
let row;

const SECTIONS = {
	edge: '#00aaff',
	rise: '#ffaa00',
	drop: '#ff0055',
	calm: '#8877cc',
	body: '#6688aa',
	neutral: '#808080',
	text: '#eeeeee'
};

function span(start_s, end_s, label, family) {
	return { start_s, end_s, label, family, ambient: false, labelWidthPx: -1 };
}

// 128 BPM: one bar = 4 * 60/128 s = 1.875 s. The Drop starts at bar 16 (30 s).
const BAR_S = 1.875;
const SPANS = [
	span(0, 15, 'Intro', 'edge'),
	span(15, 30, 'Build', 'rise'),
	span(30, 60, 'Drop', 'drop')
];

/** Beat times in ms from 0 to `untilMs` at `bpm`. */
function grid(bpm, untilMs) {
	const beats = [];
	for (let t = 0; t <= untilMs; t += 60_000 / bpm) beats.push(t);
	return beats;
}

function recording() {
	const texts = [];
	const ctx = new Proxy(
		{
			fillStyle: '',
			font: '',
			globalAlpha: 1,
			measureText: (t) => ({ width: t.length * 6 }),
			fillText(text, x, y) {
				texts.push({ text, x, y, fillStyle: ctx.fillStyle, font: ctx.font });
			}
		},
		{ get: (t, k) => (k in t ? t[k] : () => {}), set: (t, k, v) => ((t[k] = v), true) }
	);
	return { ctx, texts };
}

before(async () => {
	mod = await loadTypeScriptModule('src/lib/components/rb/wave/section-sticky.ts');
	globalThis.Path2D ??= class {
		rect() {}
		moveTo() {}
		lineTo() {}
	};
	globalThis.document ??= {
		createElement() {
			return { width: 0, height: 0, getContext: () => recording().ctx };
		}
	};
	row = await loadTypeScriptModule('tests/unit/fixtures/wave-section-sticky-entry.ts');
	await row.loadSectionsApi();
});

test('mid-section the sticky label is that section; in a gap or before any span it is null', () => {
	assert.equal(mod.stickySectionLabel(SPANS, 40_000), 'Drop');
	assert.equal(mod.stickySectionLabel(SPANS, 5_000), 'Intro');
	assert.equal(mod.stickySectionLabel([span(10, 20, 'Drop', 'drop')], 25_000), null);
	assert.equal(mod.stickySectionLabel([], 5_000), null);
});

test('sticky title paints the uppercased chip at the contract position per style', () => {
	const m1 = recording();
	mod.drawStickySectionTitle(m1.ctx, SPANS, 40_000, SECTIONS, 'm1_tint', 100);
	assert.deepEqual(
		m1.texts.map(({ text, x, y }) => ({ text, x, y })),
		[{ text: 'DROP', x: 8, y: 16.5 }]
	);
	const m4 = recording();
	mod.drawStickySectionTitle(m4.ctx, SPANS, 40_000, SECTIONS, 'm4_base', 100);
	assert.deepEqual(
		m4.texts.map(({ text, x, y }) => ({ text, x, y })),
		[{ text: 'DROP', x: 8, y: 100 - 25 + 12.5 }]
	);
	const m3 = recording();
	mod.drawStickySectionTitle(m3.ctx, SPANS, 40_000, SECTIONS, 'm3_lines', 100);
	assert.deepEqual(m3.texts, [], 'M3 draws no sticky title');
});

test('the drop 8 grid bars ahead at 128 BPM reads "DROP in 8 bars"; 1 bar reads singular', () => {
	const beats = grid(128, 60_000);
	const eight = mod.nextDropCountdown(SPANS, (30 - 8 * BAR_S) * 1000, beats);
	assert.equal(eight.text, 'DROP in 8 bars');
	assert.equal(eight.bars, 8);
	assert.equal(eight.family, 'drop');
	assert.equal(mod.nextDropCountdown(SPANS, (30 - BAR_S) * 1000, beats).text, 'DROP in 1 bar');
});

test('a non-drop span between the playhead and the drop is skipped', () => {
	// Playhead in the Intro: the Build comes first, the countdown still names the Drop.
	const cd = mod.nextDropCountdown(SPANS, (30 - 12 * BAR_S) * 1000, grid(128, 60_000));
	assert.equal(cd.text, 'DROP in 12 bars');
});

test('no drop ahead, a drop over 16 bars away, or an empty grid gives no countdown', () => {
	const beats = grid(128, 120_000);
	assert.equal(mod.nextDropCountdown(SPANS, 40_000, beats), null, 'already in the last drop');
	assert.equal(mod.nextDropCountdown([span(0, 60, 'Intro', 'edge')], 0, beats), null);
	const far = [span(0, 40, 'Intro', 'edge'), span(40, 60, 'Drop', 'drop')];
	assert.equal(mod.nextDropCountdown(far, (40 - 17 * BAR_S) * 1000, beats), null, '17 bars away');
	assert.equal(mod.nextDropCountdown(SPANS, 15_000, []), null);
});

test('countdown paints the label and bar count beside the playhead; null paints nothing', () => {
	const rec = recording();
	const cd = mod.nextDropCountdown(SPANS, (30 - 8 * BAR_S) * 1000, grid(128, 60_000));
	mod.drawNextDropCountdown(rec.ctx, cd, 300, 100, SECTIONS);
	assert.deepEqual(
		rec.texts.map(({ text, x, y, fillStyle }) => ({ text, x, y, fillStyle })),
		[
			{ text: 'DROP', x: 314, y: 87, fillStyle: SECTIONS.drop },
			{ text: 'in 8 bars', x: 372, y: 87, fillStyle: SECTIONS.text }
		]
	);
	const none = recording();
	mod.drawNextDropCountdown(none.ctx, null, 300, 100, SECTIONS);
	assert.deepEqual(none.texts, []);
});

test('beatTimesMs converts seconds to ms and reuses the array for the same grid', () => {
	const beats = [
		{ n: 1, bpm: 120, t: 0 },
		{ n: 2, bpm: 120, t: 0.5 }
	];
	const ms = mod.beatTimesMs(beats);
	assert.deepEqual([...ms], [0, 500]);
	assert.equal(mod.beatTimesMs(beats), ms);
});

// --- drawWaveRow: the two frame flags gate the paint

const PALETTE = {
	bg: '#101010',
	low: '#e8a13a',
	mid: '#4f8fff',
	high: '#f0f0f0',
	tick: '#ccc',
	cueHotCue: '#35c04f',
	cueLoop: '#e8a13a',
	cueMemory: '#ff3b30',
	cueOutline: '#c8cdd2',
	phrase: '#888',
	sections: SECTIONS
};
const detail = {
	length: 64,
	low: Array(64).fill(0.5),
	mid: Array(64).fill(0.5),
	high: Array(64).fill(0.5)
};
const GRID_BEATS = grid(128, 120_000).map((ms, i) => ({ n: (i % 4) + 1, bpm: 128, t: ms / 1000 }));
const ANLZ = {
	stable_id: 'a'.repeat(40),
	points: 64,
	waveform: { kind: 'tri', preview: detail, detail },
	beatgrid: { beat_count: GRID_BEATS.length, beats: GRID_BEATS },
	cues: [],
	vocals: { status: 'not_analyzed' },
	phrases: [
		{ start_s: 0, end_s: 30, kind: 0, mood: 0, label: 'intro', source: 'own' },
		{ start_s: 30, end_s: 90, kind: 0, mood: 0, label: 'drop', source: 'own' }
	]
};

function paintRow(flags) {
	const rec = recording();
	row.drawWaveRow(rec.ctx, {
		windowS: 24,
		playheadFrac: 0.5,
		widthCss: 400,
		heightCss: 100,
		positionMs: (30 - 8 * BAR_S) * 1000,
		durationMs: 120_000,
		anlz: ANLZ,
		palette: PALETTE,
		pitch: 1,
		loop: null,
		showSections: true,
		...flags
	});
	return rec.texts.map((t) => t.text);
}

test('drawWaveRow paints neither sticky title nor countdown when both prefs are off', () => {
	const texts = paintRow({ sectionsStickyTitle: false, sectionsNextCountdown: false });
	assert.ok(texts.length > 0, 'CONTROL: section labels still paint');
	assert.ok(!texts.includes('INTRO'), 'no sticky title');
	assert.ok(!texts.includes('in 8 bars'), 'no countdown');
	assert.deepEqual(paintRow({}), texts, 'absent flags default to off');
});

test('drawWaveRow paints the sticky title and the countdown when their prefs are on', () => {
	assert.ok(paintRow({ sectionsStickyTitle: true }).includes('INTRO'));
	const withCountdown = paintRow({ sectionsNextCountdown: true });
	assert.ok(withCountdown.includes('DROP') && withCountdown.includes('in 8 bars'));
	assert.ok(!withCountdown.includes('INTRO'), 'countdown alone does not pin a title');
});
