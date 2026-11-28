// requirement: PERFLAYOUT-16133
// Stem mini waveforms stay inside the waveform area: the page reserves one row per stem the
// wave row draws, the row reads the page's reservation, and nothing in the stack paints past it.
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { before, test } from 'node:test';
import { fileURLToPath } from 'node:url';

import { loadTypeScriptModule } from './load-typescript.mjs';

const read = (rel) =>
	readFileSync(fileURLToPath(new URL(`../../src/${rel}`, import.meta.url)), 'utf8');
const PAGE = read('routes/performance/+page.svelte');
const WAVE_ROW = read('lib/components/rb/wave/WaveRow.svelte');
const STACK = read('lib/components/rb/WaveformStack.svelte');

/** Body of the first CSS rule whose selector is exactly `selector`. */
const rule = (src, selector) => {
	const at = src.indexOf(`${selector} {`);
	assert.ok(at >= 0, `rule ${selector} not found`);
	return src.slice(at, src.indexOf('}', at));
};

let ui;
before(async () => {
	ui = await loadTypeScriptModule('src/lib/components/rb/wave/stem-waveform-ui.ts');
});

test('[if] the page reserves stem rows [then] it reserves one per stem the wave row draws, not a fixed 3', () => {
	assert.match(
		PAGE,
		/--rb-stem-rows: \$\{STEM_WAVE_ROW_MAX\}/,
		'page passes STEM_WAVE_ROW_MAX inline'
	);
	const stems = rule(PAGE, '.perf-root.show-stem-waveforms');
	assert.match(
		stems,
		/--rb-stemwave-stack-extra: calc\(var\(--rb-stem-rows\) \* var\(--rb-stemwave-h\)\)/
	);
	assert.doesNotMatch(PAGE, /calc\(3 \* var\(--rb-stemwave-h\)\)/);
	assert.equal(ui.STEM_WAVE_ROW_MAX, 5);
});

test('[if] a wave row shows stems [then] its height grows by the page reservation, never a second constant', () => {
	assert.match(
		WAVE_ROW,
		/--rb-waverow-stem-extra: \$\{stemRowsShown \? 'var\(--rb-stemwave-stack-extra, 0px\)' : '0px'\}/
	);
	assert.doesNotMatch(WAVE_ROW, /STEM_WAVE_ROW_MAX \* STEM_WAVE_ROW_PX/);
});

test('[if] the window is short [then] each stem row shrinks to fit (0 to 12 px) before decks are clipped in MORE and LESS', () => {
	const more = rule(PAGE, '.perf-root.show-stem-waveforms');
	assert.match(
		more,
		/--rb-stemwave-h: clamp\(\s*0px,[\s\S]*497px[\s\S]*4 \* var\(--rb-waverow-h\) - 103px\) \/ \(4 \* var\(--rb-stem-rows\)[\s\S]*12px\s*\)/
	);
	const less = rule(PAGE, '.perf-root.deck-layout-less.show-stem-waveforms');
	assert.match(
		less,
		/--rb-stemwave-h: clamp\(\s*0px,[\s\S]*249px[\s\S]*2 \* var\(--rb-waverow-h\) - 103px\) \/ \(2 \* var\(--rb-stem-rows\)[\s\S]*12px\s*\)/
	);
});

test('[if] content is taller than its track [then] the stack clips it and the page never scrolls its top bar away', () => {
	assert.match(rule(STACK, '.rb-wavestack'), /overflow: clip;/);
	const root = PAGE.slice(PAGE.indexOf('.perf-root {\n\t\tposition: fixed;'));
	assert.match(root.slice(0, root.indexOf('\n\t}')), /overflow: clip;/);
});
