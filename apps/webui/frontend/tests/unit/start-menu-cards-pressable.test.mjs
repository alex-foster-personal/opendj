// requirement: A11Y-17259
// [if] a start menu card renders as an ARIA option (AXPress selects it and opens nothing) [then] broken
// [if] a card's accessible name is not exactly its mode label [then] broken
//
// Rendered with svelte's own SSR renderer (load-svelte-ssr.mjs) with the menu showing. Found on
// the 1.0.0-alpha.3 fourth build: as role="option" each card reached macOS accessibility as
// AXStaticText named by its whole text; AXPress answered 0 and the menu stayed up.
import assert from 'node:assert/strict';
import { fileURLToPath } from 'node:url';
import { before, test } from 'node:test';

import { loadSvelteSsrModule } from './load-svelte-ssr.mjs';

const FAKE_NAVIGATION = fileURLToPath(new URL('./fake-app-navigation.mjs', import.meta.url));
const FAKE_STORES = fileURLToPath(new URL('./fake-app-stores.mjs', import.meta.url));

const ENTRY = [
	"export { default as StartMenu } from '$lib/launch/StartMenu.svelte';",
	"export { startMenu } from '$lib/launch/start-menu-state.svelte';",
	"export { START_MENU_ORDER } from '$lib/launch/start-menu';",
	"export { appModeForId } from '$lib/rb/app-mode';",
	"export { render } from 'svelte/server';"
].join('\n');

let mod;
let html;

before(async () => {
	globalThis.requestAnimationFrame = () => 0;
	globalThis.cancelAnimationFrame = () => {};
	mod = await loadSvelteSsrModule(ENTRY, {
		alias: { '$app/navigation': FAKE_NAVIGATION, '$app/stores': FAKE_STORES }
	});
	mod.startMenu.shown = true;
	mod.startMenu.highlighted = 'performance';
	html = mod.render(mod.StartMenu, { props: {} }).body;
});

function cards() {
	return [...html.matchAll(/<button\b[^>]*data-testid="start-menu-choice"[^>]*>/g)].map(
		(m) => m[0]
	);
}

test('the start menu cards are buttons, not listbox options', () => {
	assert.equal(cards().length, 4, `expected four cards:\n${html.slice(0, 2000)}`);
	assert.doesNotMatch(html, /role="option"/);
	assert.doesNotMatch(html, /role="listbox"/);
	assert.doesNotMatch(html, /aria-selected/);
	for (const card of cards()) assert.match(card, /type="button"/);
});

test('each card is named by its mode label and described by its line; the highlighted one is current', () => {
	for (const id of mod.START_MENU_ORDER) {
		const card = cards().find((c) => c.includes(`data-mode="${id}"`));
		assert.ok(card, `no card for ${id}`);
		const mode = mod.appModeForId(id);
		assert.match(card, new RegExp(`aria-label="${mode.label}"`));
		assert.match(card, new RegExp(`aria-describedby="start-menu-${id}-gain"`));
		assert.match(html, new RegExp(`id="start-menu-${id}-gain"[^>]*>`));
		if (id === 'performance') assert.match(card, /aria-current="true"/);
		else assert.doesNotMatch(card, /aria-current/);
	}
});
