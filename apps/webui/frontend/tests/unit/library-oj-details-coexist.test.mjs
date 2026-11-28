/**
 * LIBWS: in Library mode OJ's panel and the track details stay open together; the desk
 * gives up the dock's width, and stacks the details under the list when too narrow.
 */
// requirement: LIBWS-16155
import assert from 'node:assert/strict';
import { before, test } from 'node:test';

import { loadSvelteSsrModule } from './load-svelte-ssr.mjs';

const ENTRY = [
	"export { default as CrateDeskView } from '$lib/components/library/CrateDeskView.svelte';",
	"export { libraryDeskArrangement, LIBRARY_LIST_MIN_PX, LIBRARY_INSPECTOR_PX } from '$lib/library/library-desk-layout';",
	"export { createRawSnippet } from 'svelte';",
	"export { render } from 'svelte/server';"
].join('\n');

let ssr;
before(async () => {
	ssr = await loadSvelteSsrModule(ENTRY);
});

const snip = (html) => ssr.createRawSnippet(() => ({ render: () => html }));

function renderDesk(ojOpen) {
	return ssr.render(ssr.CrateDeskView, {
		props: {
			ojOpen,
			topbar: snip('<header>top</header>'),
			preview: snip('<div>preview</div>'),
			browser: snip('<section data-testid="browser">list</section>'),
			inspector: snip('<aside data-testid="details">details</aside>')
		}
	}).body;
}

test('if OJ is open while the details are open then both regions still render and the desk marks OJ docked', () => {
	const html = renderDesk(true);
	assert.match(html, /data-testid="details"/);
	assert.match(html, /data-oj="docked"/);
});

test('if OJ is closed then the details render and the desk marks OJ closed', () => {
	const html = renderDesk(false);
	assert.match(html, /data-testid="details"/);
	assert.match(html, /data-oj="closed"/);
});

test('if the desk is wide enough for the list minimum plus details then it picks two columns, else stacked', () => {
	const tree = 336;
	const edge = tree + ssr.LIBRARY_LIST_MIN_PX + ssr.LIBRARY_INSPECTOR_PX;
	assert.equal(ssr.LIBRARY_LIST_MIN_PX, 560);
	assert.equal(ssr.libraryDeskArrangement(edge, tree), 'columns');
	assert.equal(ssr.libraryDeskArrangement(2560 - 360, tree), 'columns');
	assert.equal(ssr.libraryDeskArrangement(edge - 1, tree), 'stacked');
	assert.equal(ssr.libraryDeskArrangement(1280 - 360, tree), 'stacked');
	assert.equal(ssr.libraryDeskArrangement(1280 - 360, 0), 'columns');
});
