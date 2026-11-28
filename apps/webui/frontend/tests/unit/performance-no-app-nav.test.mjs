// requirement: PERF-UI-07 (supersedes PERF-UI-02 and PERF-UI-04)
// [if] /performance is showing [then] no fixed bottom-left link strip is
// mounted, and every page it used to link is still reachable: Library through
// the top bar's mode picker, the rest through the app-shell sidebar.
//
// Regression lines:
// - if the root layout mounts a nav beside the performance route then the
//   removed link strip is back
// - if the mode picker loses its Library card, or stops marking the library
//   mode exit, then /performance has no way out without a typed URL
// - if the app-shell sidebar drops a link the strip used to carry then that
//   page is reachable only by typing its address

import assert from 'node:assert/strict';
import { existsSync, readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { test } from 'node:test';

function sourcePath(relative) {
	return fileURLToPath(new URL(`../../src/${relative}`, import.meta.url));
}

function source(relative) {
	return readFileSync(sourcePath(relative), 'utf8');
}

const LAYOUT = source('routes/+layout.svelte');
const TOP_BAR = source('lib/components/rb/TopBar.svelte');
const APP_MODE = source('lib/rb/app-mode.ts');
const SIDEBAR_NAV = source('lib/shell/sidebar-nav.ts');
// The bar is a container plus a props-only view; the pair is the component.
const LIBRARY_TOP_BAR =
	source('lib/components/library/LibraryTopBar.svelte') +
	source('lib/components/library/LibraryTopBarView.svelte');

/** Every page the removed strip linked to, by route. */
const FORMER_STRIP_ROUTES = ['/', '/reconcile', '/dedup', '/smartlists', '/admin'];

test('the link strip component is gone and the root layout mounts nothing in its place', () => {
	assert.equal(existsSync(sourcePath('lib/components/PerformanceAppNav.svelte')), false);
	assert.doesNotMatch(LAYOUT, /PerformanceAppNav/);
	assert.doesNotMatch(LAYOUT, /performance-app-nav/);
	// Positive half: the full-bleed branch this test reads really is the one
	// the performance route renders through, so "no nav in it" is a statement
	// about the right block and not about a string that moved.
	const start = LAYOUT.indexOf('{#if isFullBleedRoute}');
	const end = LAYOUT.indexOf('<div class="admin-shell');
	assert.ok(start !== -1 && end > start, 'full-bleed branch must precede the app shell');
	const fullBleedBranch = LAYOUT.slice(start, end);
	assert.match(fullBleedBranch, /\{@render children\(\)\}/);
	assert.doesNotMatch(fullBleedBranch, /<nav\b/);
	assert.doesNotMatch(fullBleedBranch, /<a\b/);
});

test('Library stays reachable from /performance through the mode picker', () => {
	assert.match(APP_MODE, /id:\s*'library',\s*\n\s*label:\s*'Library',\s*\n\s*href:\s*'\/'/);
	assert.match(TOP_BAR, /\{#each APP_MODES as mode \(mode\.id\)\}/);
	assert.match(TOP_BAR, /href=\{mode\.href\}/);
	// The strip's Library link marked the library-mode exit before navigating;
	// the mode picker is now the only door, so it has to keep doing that.
	// It now does so through the switch it shares with the start menu (app-mode-select.ts).
	assert.match(TOP_BAR, /applyAppModeSelection\(modeId\);/);
	assert.match(
		readFileSync(new URL('../../src/lib/rb/app-mode-select.ts', import.meta.url), 'utf8'),
		/if \(modeId === 'library'\) markLibraryModeExit\(\);/
	);
});

test('the app-shell sidebar still links every page the strip used to carry, and the ledger', () => {
	// The sidebar renders SIDEBAR_NAV_LINKS (lib/shell/sidebar-nav.ts); Admin and
	// the ledger are developer pages shown while "Show developer pages" is on.
	assert.match(LAYOUT, /<LibraryTopBar \/>/);
	assert.match(LAYOUT, /const navLinks = \$derived\(sidebarNavLinks\(uiPrefs\.show_dev_ui\)\)/);
	const start = SIDEBAR_NAV.indexOf('export const SIDEBAR_NAV_LINKS');
	assert.ok(start !== -1, 'SIDEBAR_NAV_LINKS must exist');
	const list = SIDEBAR_NAV.slice(start, SIDEBAR_NAV.indexOf('];', start));
	for (const route of FORMER_STRIP_ROUTES) {
		assert.ok(list.includes(`href: '${route}'`), `sidebar must link ${route}`);
	}
	assert.ok(list.includes("href: '/progress-tree'"), 'sidebar must link the ledger');
	// Negative control: the same probe reports a route the sidebar never had.
	assert.equal(list.includes("href: '/no-such-route'"), false);
});

test('the full-bleed Crate Desk at / carries the sidebar links in its top bar (LIBWS-01)', () => {
	// / is full-bleed (no app-shell sidebar), so the strip's destinations stay
	// reachable from Library mode only through this menu.
	// The links are the layout's own list (same developer-page rule), handed
	// over as shell-nav context rather than recomputed from prefs here.
	assert.match(LAYOUT, /setContext<ShellNav>\(SHELL_NAV_CONTEXT, \{\s*get links\(\) \{\s*return navLinks;/);
	assert.match(LIBRARY_TOP_BAR, /const shellNav = getContext<ShellNav>\(SHELL_NAV_CONTEXT\)/);
	assert.match(LIBRARY_TOP_BAR, /const pageLinks = \$derived\(shellNav\.links\)/);
	assert.doesNotMatch(LIBRARY_TOP_BAR, /prefs\.svelte/);
	assert.match(LIBRARY_TOP_BAR, /\{#each pageLinks as link \(link\.href\)\}/);
	assert.match(LIBRARY_TOP_BAR, /href=\{link\.href\}/);
	// Negative control: the probe does not match a list the bar never renders.
	assert.doesNotMatch(LIBRARY_TOP_BAR, /\{#each navLinks as link/);
});

test('each former strip destination still has a route file', () => {
	for (const route of FORMER_STRIP_ROUTES) {
		const file = `routes${route === '/' ? '' : route}/+page.svelte`;
		assert.equal(existsSync(sourcePath(file)), true, `${file} must exist`);
	}
	assert.equal(existsSync(sourcePath('routes/progress-tree/+page.svelte')), true);
});
