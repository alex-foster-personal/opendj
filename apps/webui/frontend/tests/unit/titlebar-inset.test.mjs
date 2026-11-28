// requirement: CHROME-16475
/**
 * #16454 - one traffic-light inset, owned by the shell.
 *
 * Regression lines:
 * - if a route's top bar does not carry data-app-topbar then, in the packaged
 *   macOS app, its first control sits under the close/minimize/zoom buttons
 * - if a bar pads for the traffic lights on its own then the bars drift apart
 *   again and the next new bar forgets it
 * - if the root layout stops importing the shell stylesheet then no bar is inset
 */
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { test } from 'node:test';

const read = (rel) => readFileSync(new URL(`../../src/${rel}`, import.meta.url), 'utf8');

/** Every top bar a route renders at the top-left of the window (measured on every route, #16454). */
const TOP_BARS = [
	'lib/components/rb/TopBar.svelte',
	'lib/components/library/LibraryTopBarView.svelte',
	'lib/components/rb/TrackifyTopBar.svelte',
	'routes/second-screen/+page.svelte'
];

test('if a top bar does not opt in to the shell inset then broken', () => {
	for (const file of TOP_BARS) {
		assert.match(
			read(file),
			/<header\b[^>]*\bdata-app-topbar\b/,
			`${file} top bar has no data-app-topbar`
		);
	}
});

test('if a top bar pads for the traffic lights itself then broken', () => {
	for (const file of TOP_BARS) {
		assert.doesNotMatch(
			read(file),
			/data-titlebar='overlay'/,
			`${file} carries its own overlay rule`
		);
	}
});

test('if the root layout does not load the one shell inset then broken', () => {
	assert.match(read('routes/+layout.svelte'), /import '\$lib\/shell\/titlebar-inset\.css';/);
	const css = read('lib/shell/titlebar-inset.css');
	assert.match(
		css,
		/:root\s*\{\s*--titlebar-inset-left:\s*0px;/,
		'no inset outside the packaged shell'
	);
	assert.match(css, /html\[data-titlebar='overlay'\]\s*\{\s*[^}]*--titlebar-inset-left:\s*78px/);
	assert.match(css, /\[data-app-topbar\]\s*\{\s*padding-left:\s*var\(--titlebar-inset-left\)/);
});
