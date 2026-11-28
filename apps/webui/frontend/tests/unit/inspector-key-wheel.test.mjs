// requirement: HARMONIC-15933
// [if] libraryKeyWheelSegments runs with no size or with 120 [then] the default is today's 260 px output and 120 scales every path, [else stop].
// [if] the wheel gets trackKey 8A [then] 8A is current and exactly compatibleLibraryKeys('8A') is lit, on the model the component renders, [else stop].
// [if] a segment is activated, or trackKey is null [then] onpick gets that key, or nothing is lit and nothing is focusable, [else stop].
import assert from 'node:assert/strict';
import { before, test } from 'node:test';

import { loadSvelteSsrModule } from './load-svelte-ssr.mjs';
import { loadTypeScriptModule } from './load-typescript.mjs';

const ENTRY = [
	"export { default as InspectorKeyWheel } from '$lib/components/library/InspectorKeyWheel.svelte';",
	"export { render } from 'svelte/server';"
].join('\n');

let wheel;
let ssr;

before(async () => {
	wheel = await loadTypeScriptModule('src/lib/rb/library-key-filter.ts');
	ssr = await loadSvelteSsrModule(ENTRY);
});

/** Every number in an SVG path. */
const numbers = (path) => path.match(/-?\d+(?:\.\d+)?/g).map(Number);

test('the default size is unchanged and 120 scales every path into its box', () => {
	const byDefault = wheel.libraryKeyWheelSegments();
	assert.deepEqual(byDefault, wheel.libraryKeyWheelSegments(wheel.LIBRARY_KEY_WHEEL_SIZE));
	assert.equal(byDefault.length, 24);
	// One segment pinned to the pre-change output: 1B in the 260 px box.
	assert.equal(byDefault[0].code, '1B');
	assert.equal(
		byDefault[0].path,
		'M160.12 22.13 A112 112 0 0 1 208.36 49.98 L188.77 69.98 A84 84 0 0 0 152.59 49.09 Z'
	);

	const small = wheel.libraryKeyWheelSegments(120);
	for (const [i, segment] of small.entries()) {
		const big = numbers(byDefault[i].path);
		const scaled = numbers(segment.path);
		assert.equal(scaled.length, big.length);
		for (const [j, value] of scaled.entries()) {
			assert.ok(value >= 0 && value <= 120, `${segment.code} ${value}`);
			if ([4, 5, 6, 13, 14, 15].includes(j)) continue; // rotation and arc flags stay 0 / 1
			assert.ok(
				Math.abs(value - (big[j] * 120) / 260) <= 0.02,
				`${segment.code}[${j}] ${value} vs ${big[j]}`
			);
		}
	}
});

test('trackKey 8A is current and exactly its compatible keys are lit', () => {
	const model = wheel.inspectorKeyWheelModel('8A', 120);
	const byState = (state) =>
		model.segments
			.filter((s) => s.state === state)
			.map((s) => s.code)
			.sort();
	assert.deepEqual(byState('current'), ['8A']);
	assert.deepEqual(
		[...byState('current'), ...byState('lit')].sort(),
		[...wheel.compatibleLibraryKeys('8A')].sort()
	);
	const html = ssr.render(ssr.InspectorKeyWheel, { props: { trackKey: '8A', size: 120 } }).body;
	assert.match(html, /data-camelot-key="8A" data-state="current"/);
	for (const code of byState('lit'))
		assert.match(html, new RegExp(`data-camelot-key="${code}" data-state="lit"`));
	assert.equal((html.match(/data-state="dim"/g) ?? []).length, byState('dim').length);
});

test('activating a segment picks its key; with no key nothing is lit or focusable', () => {
	const picked = [];
	const model = wheel.inspectorKeyWheelModel('8A', 120, (key) => picked.push(key));
	model.segments.find((s) => s.code === '9A').activate();
	assert.deepEqual(picked, ['9A']);
	const html = ssr.render(ssr.InspectorKeyWheel, { props: { trackKey: '8A', size: 120 } }).body;
	assert.equal((html.match(/role="button"/g) ?? []).length, 24);
	assert.equal((html.match(/tabindex="0"/g) ?? []).length, 24);

	const none = wheel.inspectorKeyWheelModel(null, 120, (key) => picked.push(key));
	assert.equal(none.title, 'No key');
	assert.ok(none.segments.every((s) => s.state === 'dim' && s.activate === undefined));
	const inert = ssr.render(ssr.InspectorKeyWheel, { props: { trackKey: null, size: 120 } }).body;
	assert.match(inert, /<title>No key<\/title>/);
	assert.doesNotMatch(inert, /role="button"|tabindex=/);
});
