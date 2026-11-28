/**
 * Feedback pin affordances hide while any root-layout overlay is open, so
 * `anyRootOverlayOpen` must check every overlay the root layout mounts
 * (#15553, from PR #3892 review r4090301109).
 *
 * Reads `src/routes/+layout.svelte` as text on purpose: the question is which
 * overlays the layout mounts, which no render of a closed layout shows.
 *
 * Regression lines:
 *  - if the layout mounts an overlay ROOT_OVERLAY_NAMES does not list then
 *    pins stay live over it
 *  - if anyRootOverlayOpen drops the STAGE or quit-confirm check then pins
 *    stay live over the lyric view or the quit confirm
 *  - if the collector stops seeing a new *Overlay then this guard is blind
 */
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { before, test } from 'node:test';

import { loadTypeScriptModule } from './load-typescript.mjs';

const SRC = fileURLToPath(new URL('../../src', import.meta.url));
const LAYOUT = `${SRC}/routes/+layout.svelte`;
const DETECTOR = `${SRC}/lib/rb/feedback-pin-root-overlays.ts`;

let mod;

before(async () => {
	mod = await loadTypeScriptModule('src/lib/rb/feedback-pin-root-overlays.ts');
});

/** Every `*Overlay` component a layout source imports or mounts as a tag
 * (the lazy ones are mounted from a loaded module, not imported by name). */
function layoutOverlays(source) {
	const names = new Set();
	for (const m of source.matchAll(/^\s*import\s+([A-Z]\w*Overlay)\s+from\s+'[^']+\.svelte'/gm)) {
		names.add(m[1]);
	}
	for (const m of source.matchAll(/<([A-Z]\w*Overlay)\b/g)) names.add(m[1]);
	return [...names].sort();
}

function uncovered(source, covered) {
	return layoutOverlays(source).filter((name) => !covered.includes(name));
}

test('every overlay the root layout mounts is in ROOT_OVERLAY_NAMES', () => {
	const source = readFileSync(LAYOUT, 'utf8');
	assert.ok(
		layoutOverlays(source).includes('QuitConfirmOverlay'),
		'the collector found no overlays'
	);
	assert.deepEqual(
		uncovered(source, mod.ROOT_OVERLAY_NAMES),
		[],
		'root overlays missing from ROOT_OVERLAY_NAMES'
	);
});

test('anyRootOverlayOpen checks the STAGE and quit-confirm overlays', () => {
	const source = readFileSync(DETECTOR, 'utf8');
	const start = source.indexOf('export function anyRootOverlayOpen');
	assert.ok(start >= 0, 'anyRootOverlayOpen not found');
	const body = source.slice(start, source.indexOf('\n}', start));
	assert.match(body, /\bisStageOverlayOpen\(\)/);
	assert.match(body, /\bisQuitConfirmOpen\(\)/);
});

test('negative control: a layout with an extra FooOverlay import reports it uncovered', () => {
	const fake = `${readFileSync(LAYOUT, 'utf8')}\n<script>\n\timport FooOverlay from '$lib/components/FooOverlay.svelte';\n</script>\n`;
	assert.deepEqual(uncovered(fake, mod.ROOT_OVERLAY_NAMES), ['FooOverlay']);
});
