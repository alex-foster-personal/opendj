/**
 * BACKSTAGE-6529c, rendered: the real BackstageNav.svelte, server-rendered
 * through svelte/server, shows the Developer divider and its Metrics, System
 * and Tools groups only while "Show developer pages" is on (#15583, parent
 * #12530). backstage-nav.test.mjs pins the nav model; this pins the markup.
 *
 * Regression lines:
 *  - if a developer group or item renders with show_dev_ui off then a normal
 *    user sees developer pages
 *  - if the Developer divider or its groups drop out, or reorder, with it on
 *    then the developer pages lose their place in the nav
 */
import assert from 'node:assert/strict';
import { before, test } from 'node:test';

import { loadSvelteSsrModule } from './load-svelte-ssr.mjs';

const ENTRY = [
	"export { default as BackstageNav } from '$lib/shell/BackstageNav.svelte';",
	"export { backstageNav } from '$lib/shell/backstage-nav';",
	"export { render } from 'svelte/server';"
].join('\n');

const URL_PERFORMANCE = new URL('http://x/performance');
const DIVIDER = /role="separator"[^>]*>Developer</;

let mod;

function html(showDev) {
	return mod.render(mod.BackstageNav, { props: { showDev, url: URL_PERFORMANCE } }).body;
}

before(async () => {
	mod = await loadSvelteSsrModule(ENTRY);
});

test('without dev ui the nav has no Developer divider and no developer item', () => {
	const out = html(false);
	assert.doesNotMatch(out, DIVIDER);
	const developer = mod.backstageNav(true).developer;
	assert.ok(developer.length > 0, 'the model has developer groups to look for');
	for (const group of developer) {
		assert.ok(!out.includes(`data-group="${group.id}"`), `developer group ${group.id} rendered`);
		for (const item of group.items) {
			assert.ok(!out.includes(`data-nav-item="${item.id}"`), `developer item ${item.id} rendered`);
		}
	}
});

test('with dev ui the Developer divider leads the Metrics, System and Tools groups', () => {
	const out = html(true);
	const divider = out.search(DIVIDER);
	assert.ok(divider >= 0, 'no Developer divider');
	const after = [...out.slice(divider).matchAll(/class="group-label[^"]*">([^<]+)</g)].map(
		(m) => m[1]
	);
	assert.deepEqual(after.slice(0, 3), ['Metrics', 'System', 'Tools']);
});
