// requirement: B2BBOOTH-16134c
// [if] the partner colour is not declared for BOTH schemes in theme.css [then] some skin shows no purple
// [if] the "from <name>" label ink fails 4.5:1 on the partner fill in either scheme [then] it is unreadable
// [if] the partner edge fails 3:1 against the deck panel in either scheme [then] the purple frame does not read
// [if] wave-palette.ts PARTNER_WAVE_BAND_COLORS drifts from the theme.css --rb-partner-wave-* vars [then] the mini waveform and the main waveform disagree
// [if] the partner rule stops re-pointing --rb-wave-* and --rb-stem-* under [data-partner-deck] [then] the waveforms and stem rows stay un-purple
// [if] the partner purple is not a purple (hue outside 250..290) [then] it no longer reads as "not yours"
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { before, test } from 'node:test';
import { fileURLToPath } from 'node:url';

import { contrastRatio, WCAG_AA_BODY_TEXT } from './contrast.mjs';
import { loadTypeScriptModule } from './load-typescript.mjs';

const THEME = readFileSync(
	fileURLToPath(new URL('../../src/lib/rb/theme.css', import.meta.url)),
	'utf8'
);
const LIGHT_SELECTOR = "html:is([data-theme='light'], [data-skin='light']) .perf-root {";

const rgb = (hex) => {
	const n = parseInt(hex.slice(1), 16);
	return { r: (n >> 16) & 255, g: (n >> 8) & 255, b: n & 255 };
};

let palette;
before(async () => {
	palette = await loadTypeScriptModule('src/lib/rb/wave-palette.ts');
});

function block(startMarker) {
	const start = THEME.indexOf(startMarker);
	assert.ok(start >= 0, `theme.css has no block starting ${startMarker}`);
	return THEME.slice(start, THEME.indexOf('}', start));
}

function varIn(source, name) {
	const m = source.match(new RegExp(`${name}:\\s*(#[0-9a-fA-F]{6})`));
	assert.ok(m, `${name} not declared in block`);
	return m[1].toLowerCase();
}

function darkBlock() {
	const at = THEME.indexOf('B2BBOOTH-16134b/c');
	const start = THEME.indexOf('.perf-root {', at);
	return THEME.slice(start, THEME.indexOf('}', start));
}

function panel(scheme) {
	const source =
		scheme === 'dark' ? block('.perf-root {') : block("html[data-theme='light'] .perf-root {");
	return varIn(source, '--rb-panel');
}

function hue(hex) {
	const [r, g, b] = [1, 3, 5].map((i) => parseInt(hex.slice(i, i + 2), 16) / 255);
	const max = Math.max(r, g, b);
	const min = Math.min(r, g, b);
	const d = max - min;
	let h = max === r ? ((g - b) / d) % 6 : max === g ? (b - r) / d + 2 : (r - g) / d + 4;
	h *= 60;
	return h < 0 ? h + 360 : h;
}

const SCHEMES = {
	dark: () => darkBlock(),
	light: () => block(LIGHT_SELECTOR)
};

for (const [scheme, read] of Object.entries(SCHEMES)) {
	test(`${scheme}: partner tokens are declared, readable and purple`, () => {
		const src = read();
		const partner = varIn(src, '--rb-partner');
		const ink = varIn(src, '--rb-partner-ink');
		assert.ok(
			contrastRatio(rgb(ink), rgb(partner)) >= WCAG_AA_BODY_TEXT,
			`${scheme}: label ink ${ink} on ${partner} is below 4.5:1`
		);
		assert.ok(
			contrastRatio(rgb(partner), rgb(panel(scheme))) >= 3,
			`${scheme}: partner edge ${partner} on panel is below 3:1`
		);
		const h = hue(partner);
		assert.ok(h >= 250 && h <= 290, `${scheme}: --rb-partner hue ${h.toFixed(0)} is not purple`);
	});

	test(`${scheme}: the mini waveform mirror matches theme.css`, () => {
		const src = read();
		const mirror = palette.PARTNER_WAVE_BAND_COLORS[scheme];
		for (const band of ['low', 'mid', 'high', 'mono']) {
			assert.equal(mirror[band], varIn(src, `--rb-partner-wave-${band}`), `${scheme} ${band}`);
		}
	});
}

test('the partner subtree re-points every wave and stem var', () => {
	const start = THEME.indexOf(".perf-root [data-partner-deck='true'] {");
	assert.ok(start >= 0, 'no [data-partner-deck] rule');
	const rule = THEME.slice(start, THEME.indexOf('}', start));
	for (const v of [
		'wave-low',
		'wave-mid',
		'wave-high',
		'wave-mono',
		'stem-vocal',
		'stem-instrumental',
		'stem-drums',
		'stem-bass',
		'stem-other'
	]) {
		assert.match(rule, new RegExp(`--rb-${v}: var\\(--rb-partner-${v}\\)`), v);
	}
});
