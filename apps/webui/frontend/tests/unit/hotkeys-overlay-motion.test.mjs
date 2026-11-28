// [if] HotkeysOverlayView renders in grid and in list view [then] its emitted CSS has no transition or animation outside a prefers-reduced-motion: no-preference block, [else stop]
// [if] the compiled component module is inspected [then] it uses no transition:, in:, out: or animate: directive helpers, [else stop]
//
// A guard for the A11Y rule "no nonessential motion under prefers-reduced-motion":
// the overlay has no motion today, so a later animated open or view switch must
// come with a reduced-motion override or this fails. It renders the real
// component (load-svelte-ssr.mjs), so it is not a source-regex test.
import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import { before, test } from 'node:test';
import { fileURLToPath } from 'node:url';

import { compile } from 'svelte/compiler';

import { loadSvelteSsrModule } from './load-svelte-ssr.mjs';

const COMPONENT = fileURLToPath(
	new URL('../../src/lib/components/rb/hotkeys/HotkeysOverlayView.svelte', import.meta.url)
);

const ENTRY = [
	"export { default as HotkeysOverlayView } from '$lib/components/rb/hotkeys/HotkeysOverlayView.svelte';",
	"export { HOTKEY_REGISTRY, HOTKEYS_OVERLAY_TRIGGER } from '$lib/components/rb/hotkeys/hotkeys-registry';",
	"export { render } from 'svelte/server';"
].join('\n');

let mod;

before(async () => {
	mod = await loadSvelteSsrModule(ENTRY, { css: 'injected' });
});

function renderCss(view) {
	const { head, body } = mod.render(mod.HotkeysOverlayView, {
		props: {
			open: true,
			view,
			query: '',
			entries: mod.HOTKEY_REGISTRY,
			trigger: mod.HOTKEYS_OVERLAY_TRIGGER,
			onHide() {},
			onSetView() {},
			onSetQuery() {}
		}
	});
	assert.ok(body.length > 0, `${view} view rendered nothing`);
	const styles = [...head.matchAll(/<style[^>]*>([\s\S]*?)<\/style>/g)].map((match) => match[1]);
	assert.ok(
		styles.length > 0,
		`${view} view emitted no CSS, so the check below would prove nothing`
	);
	return styles.join('\n');
}

/** CSS with every `@media (prefers-reduced-motion: no-preference) { ... }` block removed. */
function outsideMotionAllowance(css) {
	let out = '';
	let i = 0;
	const opener = /@media\s*\(\s*prefers-reduced-motion\s*:\s*no-preference\s*\)\s*\{/g;
	for (let match = opener.exec(css); match !== null; match = opener.exec(css)) {
		out += css.slice(i, match.index);
		let depth = 1;
		let j = opener.lastIndex;
		while (j < css.length && depth > 0) {
			if (css[j] === '{') depth += 1;
			else if (css[j] === '}') depth -= 1;
			j += 1;
		}
		i = j;
		opener.lastIndex = j;
	}
	return out + css.slice(i);
}

const MOTION_DECLARATION = /(?:^|[;{\s])(?:transition|animation)(?:-[a-z-]+)?\s*:/;

for (const view of ['grid', 'list']) {
	test(`${view} view CSS declares no transition or animation outside a motion allowance`, () => {
		const css = outsideMotionAllowance(renderCss(view));
		assert.doesNotMatch(css, MOTION_DECLARATION);
	});
}

test('the compiled component uses no transition, in, out or animate directive', async () => {
	const source = await readFile(COMPONENT, 'utf8');
	const { js } = compile(source, { generate: 'client', filename: COMPONENT });
	assert.doesNotMatch(js.code, /\$\.(?:transition|animation)\(/);
});

test('the motion check does see a transition when one is declared', () => {
	assert.match('.panel{transition:opacity 120ms}', MOTION_DECLARATION);
	const allowed = '@media (prefers-reduced-motion: no-preference){.panel{animation:fade 1s}}';
	assert.doesNotMatch(outsideMotionAllowance(allowed), MOTION_DECLARATION);
});
