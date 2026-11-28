/**
 * Playheads snap to the device pixel grid so a playing deck rewrites their
 * style only when they move (two decks playing dropped frames, Fri 9 Oct 2026).
 *
 * The helper is exercised directly, then each of the three playheads that
 * moved every frame is rendered and its visible position checked, so an edit that
 * goes back to the raw fraction fails here rather than on the Air.
 */
import assert from 'node:assert/strict';
import { before, test } from 'node:test';
import { loadTypeScriptModule } from './load-typescript.mjs';
import { loadSvelteSsrModule } from './load-svelte-ssr.mjs';
import { renderMeasuredStrip } from './pixel-snap-render-harness.mjs';

let snapFractionToPixels;
let mod;
const POSITION_MS = 37_037;
const DURATION_MS = 300_000;
const FRACTION = POSITION_MS / DURATION_MS;
const pausedDeck = () => mod.storyDeckState({ position_ms: POSITION_MS, duration_ms: DURATION_MS });

before(async () => {
	({ snapFractionToPixels } = await loadTypeScriptModule('src/lib/ui/pixel-snap.ts'));
	mod = await loadSvelteSsrModule(`
		export { default as PreviewStrip } from '$lib/components/rb/browser/PreviewStrip.svelte';
		export { default as StripWaveform } from '$lib/components/rb/deck/StripWaveform.svelte';
		export { default as JogDial } from '$lib/components/rb/deck/JogDial.svelte';
		export { storyDeckState } from '$lib/components/rb/deck/deck-story-fixtures';
		export { uiPrefs } from '$lib/rb/prefs.svelte';
		export { render } from 'svelte/server';
	`);
});

test('a playing deck holds one value until the marker crosses a device pixel', () => {
	// 330 device px (165 px strip at 2x) over a 300 s track: one pixel per ~0.9 s.
	const px = 330;
	const durationMs = 300_000;
	const frameMs = 1000 / 60;
	const values = [];
	for (let t = 60_000; t < 61_000; t += frameMs) values.push(snapFractionToPixels(t / durationMs, px));
	const distinct = new Set(values);
	assert.ok(values.length >= 59, `expected about 60 frames, got ${values.length}`);
	assert.ok(distinct.size <= 2, `a second of play changed the value ${distinct.size} times`);
	// Control: the raw fraction changes on every frame, so equality is the snap's doing.
	const raw = new Set();
	for (let t = 60_000; t < 61_000; t += frameMs) raw.add(t / durationMs);
	assert.equal(raw.size, values.length);
});

test('the snapped value lands on the pixel grid and within half a pixel', () => {
	for (const [fraction, px] of [[0.123456, 330], [0.5, 200], [0.999, 371.5], [0.0004, 1000]]) {
		const snapped = snapFractionToPixels(fraction, px);
		const onGrid = snapped * px;
		assert.ok(Math.abs(onGrid - Math.round(onGrid)) < 1e-9, `${snapped} is off the grid of ${px}`);
		assert.ok(Math.abs(snapped - fraction) * px <= 0.5 + 1e-9, `${fraction} moved more than half a pixel`);
	}
});

test('the marker still moves: it is not frozen at its first position', () => {
	const px = 330;
	assert.notEqual(snapFractionToPixels(0.1, px), snapFractionToPixels(0.2, px));
	assert.equal(snapFractionToPixels(0, px), 0);
	assert.equal(snapFractionToPixels(1, px), 1);
});

test('out-of-range fractions clamp to the ends', () => {
	assert.equal(snapFractionToPixels(-0.3, 330), 0);
	assert.equal(snapFractionToPixels(1.7, 330), 1);
});

test('a NaN or infinite fraction throws instead of passing through or freezing at an end', () => {
	for (const fraction of [Number.NaN, Number.POSITIVE_INFINITY, Number.NEGATIVE_INFINITY]) {
		assert.throws(() => snapFractionToPixels(fraction, 330), RangeError, `fraction ${fraction}`);
		assert.throws(() => snapFractionToPixels(fraction, null), RangeError, `fraction ${fraction}, unmeasured size`);
	}
});

test('an unmeasured size (null or 0) draws unsnapped rather than at zero', () => {
	for (const px of [null, 0]) {
		assert.equal(snapFractionToPixels(0.4321, px), 0.4321, `size ${px}`);
	}
	assert.equal(snapFractionToPixels(1.5, 0), 1);
});

test('a broken size (NaN, infinite, negative) throws instead of silently unsnapping', () => {
	for (const px of [-5, Number.NaN, Number.POSITIVE_INFINITY, Number.NEGATIVE_INFINITY]) {
		assert.throws(() => snapFractionToPixels(0.4321, px), RangeError, `size ${px}`);
	}
});

// Inspect rendered attributes, never component source or private bindings.
function renderedTag(html, className) {
	const tag = [...html.matchAll(/<[^>]+class="([^"]+)"[^>]*>/g)]
		.find((match) => match[1].split(/\s+/).includes(className))?.[0];
	assert.ok(tag, `missing rendered .${className}`);
	return tag;
}

function styleValue(html, className, property, unit) {
	const tag = renderedTag(html, className);
	const value = tag.match(new RegExp(`${property}:([\\d.e+-]+)${unit}`));
	assert.ok(value, `missing ${property} in ${tag}`);
	return Number(value[1]);
}

function assertClose(actual, expected, tolerance = 1e-9) {
	assert.ok(Math.abs(actual - expected) < tolerance, `${actual} does not equal snapped ${expected}`);
}

test('PreviewStrip renders its playhead on the SSR device pixel grid', () => {
	// Synthesized strip input, not an analysis or audio fixture.
	const { body } = mod.render(mod.PreviewStrip, { props: {
		strip: { cols: 120, bands: new Uint8Array(360), max: 1 },
		vocals: null, duration_ms: DURATION_MS, revealed: true, nowRatio: FRACTION
	} });
	const expected = snapFractionToPixels(FRACTION, 165) * 165;
	assert.notEqual(expected, FRACTION * 165, 'fixture must exercise snapping');
	const actual = styleValue(body, 'now', 'left', 'px');
	assertClose(actual, expected);
	assertClose(actual, Math.round(actual));
});

test('JogDial renders its track progress tick at the snapped rotation', () => {
	const previous = mod.uiPrefs.jog_radial_waveform;
	mod.uiPrefs.jog_radial_waveform = false;
	try {
		const { body } = mod.render(mod.JogDial, { props: {
			deck: pausedDeck(), pitchRange: 6, pending: false,
			onQuantize: async () => {}, onQuantizeGrid: async () => {},
			onMasterTempo: async () => {}, onAutoCue: () => {}, onSlip: async () => {}
		} });
		const circumference = 2 * Math.PI * 46;
		const expected = snapFractionToPixels(FRACTION, circumference * 1.04) * 360;
		assert.notEqual(expected, FRACTION * 360, 'fixture must exercise snapping');
		const tick = renderedTag(body, 'position-tick');
		const rotation = tick.match(/transform="rotate\(([-\d.e+]+) 50 50\)"/);
		assert.ok(rotation, `missing rotation in ${tick}`);
		assertClose(Number(rotation[1]), expected);
		assertClose((Number(rotation[1]) / 360) * circumference * 1.04,
			Math.round((expected / 360) * circumference * 1.04));
	} finally {
		mod.uiPrefs.jog_radial_waveform = previous;
	}
});

test('StripWaveform SSR renders the unmeasured position and played area', () => {
	const { body } = mod.render(mod.StripWaveform, { props: {
		deck: pausedDeck(), pending: false, onSeek: async () => {}, onPlay: async () => {}
	} });
	// clientWidth is zero on the server. The measured browser test below
	// supplies the nonzero travel needed to detect a removed snap call.
	const expected = snapFractionToPixels(FRACTION, 0) * 100;
	assertClose(styleValue(body, 'pos', 'left', '%'), expected);
	assertClose(styleValue(body, 'played', 'width', '%'), expected);
});

test('StripWaveform measured render snaps its playhead and played area at DPR 2', async () => {
	const actual = await renderMeasuredStrip(pausedDeck());
	assert.equal(actual.width, 165);
	assert.equal(actual.dpr, 2);
	const expected = snapFractionToPixels(FRACTION, actual.width * actual.dpr) * 100;
	assert.notEqual(expected, FRACTION * 100, 'fixture must exercise snapping');
	// CSSOM serializes percentages to fewer digits than JavaScript numbers.
	assertClose(actual.left, expected, 1e-4);
	assertClose(actual.played, expected, 1e-4);
	const deviceOffset = (actual.left / 100) * actual.width * actual.dpr;
	assertClose(deviceOffset, Math.round(deviceOffset), 1e-3);
});
