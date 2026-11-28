/**
 * PERFMODE-16136: the four-mode selector is the first control at the top left
 * of every mode's bar, labelled as the mode switch; the Library's second menu
 * says what it is (More pages); the Gig/Practice analysis source control reads SRC.
 */
// requirement: PERFMODE-16136
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { before, test } from 'node:test';

import { loadSvelteSsrModule } from './load-svelte-ssr.mjs';

const ENTRY = [
	"export { default as LibraryView } from '$lib/components/library/LibraryTopBarView.svelte';",
	"export { default as AppModePicker } from '$lib/components/rb/AppModePicker.svelte';",
	"export { default as SourceToggle } from '$lib/components/rb/AnalysisSourceToggle.svelte';",
	"export { APP_MODES, appModeForPath } from '$lib/rb/app-mode';",
	"export { SIDEBAR_NAV_LINKS } from '$lib/shell/sidebar-nav';",
	"export { createRawSnippet } from 'svelte';",
	"export { render } from 'svelte/server';"
].join('\n');

const read = (rel) => readFileSync(fileURLToPath(new URL(rel, import.meta.url)), 'utf8');
const GIG_BAR = read('../../src/lib/components/rb/TopBar.svelte');
const SHELL = read('../../src/routes/+layout.svelte');
const PLAYER_BAR = read('../../src/lib/components/rb/TrackifyTopBar.svelte');

let ssr;
before(async () => {
	ssr = await loadSvelteSsrModule(ENTRY);
});

const text = (html) =>
	html
		.replace(/<!--.*?-->/g, '')
		.replace(/<[^>]+>/g, ' ')
		.replace(/\s+/g, ' ')
		.trim();

function renderLibraryBar() {
	return ssr.render(ssr.LibraryView, {
		props: {
			activeMode: ssr.appModeForPath('/'),
			pageLinks: ssr.SIDEBAR_NAV_LINKS.filter((link) => !link.dev),
			pathname: '/',
			selectedCount: 0,
			libraryCounts: null,
			selectMode: () => {},
			modeForHref: (href) => ssr.APP_MODES.find((mode) => mode.href === href),
			addMusicLabel: 'Add music',
			addMusicTitle: 'Open the library import wizard.',
			addMusicBlocked: null,
			onAddMusic: () => {},
			cloudSyncChip: ssr.createRawSnippet(() => ({ render: () => '<span>sync</span>' }))
		}
	}).body;
}

function firstControl(html) {
	const match = html.match(/<(summary|button|a|input)\b[^>]*>([\s\S]*?)<\/\1>/);
	assert.ok(match, 'bar must render a control');
	return match;
}

function assertModeSelector(html, activeLabel) {
	const [tag, , inner] = firstControl(html);
	assert.match(tag, /^<summary\b/, 'first control is the mode summary');
	assert.match(tag, /aria-label="Choose app mode"/);
	assert.equal(text(inner), `Mode ${activeLabel.toUpperCase()}`);
	for (const mode of ssr.APP_MODES)
		assert.match(html, new RegExp(`<strong\\b[^>]*>${mode.label}</strong>`));
}

test('if the Library bar does not open with a Mode selector listing the four modes then broken', () => {
	assertModeSelector(renderLibraryBar(), 'Library');
});

test('if the Library second menu is not labelled More pages then broken', () => {
	const html = renderLibraryBar();
	const pages = html.match(
		/<details class="pages-menu[^>]*>\s*<summary\b([^>]*)>([\s\S]*?)<\/summary>/
	);
	assert.ok(pages, 'pages menu renders');
	assert.match(pages[1], /aria-label="More pages"/);
	assert.equal(text(pages[2]), 'MORE PAGES');
	assert.doesNotMatch(html, />\s*PAGES\s*</);
});

test('if the shared picker (Player, Practice) does not show Mode plus the active mode then broken', () => {
	for (const path of ['/music-player', '/performance?context=practice']) {
		const url = new URL(`http://127.0.0.1${path}`);
		globalThis.__pageUrl = url;
		assertModeSelector(
			ssr.render(ssr.AppModePicker, { props: {} }).body,
			ssr.appModeForPath(url.pathname, url.search).label
		);
	}
});

test('if the analysis source control does not read SRC then broken', () => {
	const html = ssr.render(ssr.SourceToggle, { props: {} }).body;
	const button = html.match(/<button\b([^>]*class="src-toggle[^>]*)>([\s\S]*?)<\/button>/);
	assert.ok(button, 'src toggle renders');
	assert.equal(text(button[2]), 'SRC');
	assert.match(button[1], /aria-label="Analysis source \(rbx vs own\)"/);
});

test('if the Gig bar puts anything before the mode picker then broken', () => {
	const header = GIG_BAR.slice(GIG_BAR.indexOf('<header'));
	const picker = header.indexOf('<details\n\t\tclass="mode-picker"');
	assert.ok(picker > 0, 'Gig bar has the mode picker');
	assert.ok(picker < header.indexOf('<AnalysisSourceToggle />'), 'mode picker comes before SRC');
	assert.ok(
		picker < header.indexOf("import('./PerfMeters.svelte')"),
		'mode picker comes before the meters'
	);
	assert.match(header, /<span class="mode-caption">Mode<\/span>/);
});

test('if the Practice shell bar or the Player bar lose the shared picker then broken', () => {
	// WEBUI-ADMIN-01: the shell bar is the Library bar, mode picker first.
	assert.match(SHELL, /<LibraryTopBar \/>/);
	assert.match(PLAYER_BAR, /<AppModePicker \/>/);
});
