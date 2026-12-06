// requirement: PERFMODE-17226
// MODES-SAT5 (the maintainer, Sat 5 Dec 2026): "Prep/Gig toggle can go. Practice - Gig -
// Library - Player is the right order. ... I like option A atm."
// [if] the top bar still shows a Prep | Gig toggle [then] broken
// [if] choosing a mode does not set the posture it runs in [then] broken
// [if] a mode picture is not the Floorplan SVG, or Practice is not Gig's plan read as a rehearsal [then] broken
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { before, test } from 'node:test';

import { loadSvelteSsrModule } from './load-svelte-ssr.mjs';
import { loadTypeScriptModule } from './load-typescript.mjs';

const modePrefs = await loadTypeScriptModule('src/lib/rb/app-mode-prefs.ts');
const { APP_MODES } = await loadTypeScriptModule('src/lib/rb/app-mode.ts');
const { TOPBAR_SELECTOR_NAMES } = await loadTypeScriptModule(
	'src/lib/components/rb/topbar-selector-node.ts'
);

let ssr;
before(async () => {
	ssr = await loadSvelteSsrModule(
		[
			"export { default as ModeThumbnail } from '$lib/components/rb/ModeThumbnail.svelte';",
			"export { default as AppPostureChip } from '$lib/components/rb/AppPostureChip.svelte';",
			"export { render } from 'svelte/server';"
		].join('\n')
	);
});

/** The rendered picture with whitespace collapsed. */
const picture = (iconId, size) =>
	ssr.render(ssr.ModeThumbnail, { props: { iconId, size } }).body.replace(/\s+/g, ' ');

test('if choosing a mode does not carry its posture (Practice and Gig: gig; Library and Player: prep), then broken', () => {
	assert.deepEqual(
		Object.fromEntries(APP_MODES.map((m) => [m.id, modePrefs.appModePosture(m.id)])),
		{
			'library-management': 'gig',
			performance: 'gig',
			library: 'prep',
			'music-player': 'prep'
		}
	);
});

test('if setAppMode does not hand the chosen mode to the posture follower after storing it, then broken', () => {
	const state = { app_mode: 'library' };
	const seen = [];
	const { setAppMode } = modePrefs.makeAppModePrefSetters(
		state,
		() => seen.push('persist'),
		(patch) => seen.push(`sync:${patch.app_mode.id}`),
		(next) => seen.push(`posture:${next}:${state.app_mode}`)
	);
	setAppMode('performance');
	assert.deepEqual(seen, ['persist', 'sync:performance', 'posture:performance:performance']);
});

test('if prefs does not wire the mode setter to the posture, or offers the Gig helper outside Gig, then broken', () => {
	const prefs = readFileSync(
		fileURLToPath(new URL('../../src/lib/rb/prefs.svelte.ts', import.meta.url)),
		'utf8'
	);
	assert.match(prefs, /function _followModePosture\(mode: AppModeId\): void \{/);
	assert.match(
		prefs,
		/if \(mode === 'performance'\) setAppPosture\(next\);\s*else _setAppPostureRaw\(next\);/
	);
	assert.match(
		prefs,
		/bindAppModePrefSetters\(\s*uiPrefs,\s*_persist,\s*\(p\) => void _syncDiskPrefs\(p\),\s*_followModePosture\s*\)/
	);
});

test('if the top bar still renders a Prep | Gig posture toggle, then broken', () => {
	const chip = ssr.render(ssr.AppPostureChip, { props: { showRecordControl: false } }).body;
	assert.doesNotMatch(chip, /posture-btn|Resource posture|>\s*Prep\s*<|>\s*Gig\s*</);
	assert.equal(TOPBAR_SELECTOR_NAMES.includes('posture'), false);
	assert.equal(TOPBAR_SELECTOR_NAMES.includes('recorder'), true, 'REC keeps its selector leaf');
});

test('if a mode picture is not an inline SVG floor plan at every size, then broken', () => {
	const boxes = { wide: '0 0 180 36', compact: '0 0 52 36', square: '6 0 40 36' };
	for (const iconId of ['practice', 'gig', 'library', 'trackify']) {
		for (const [size, viewBox] of Object.entries(boxes)) {
			const html = picture(iconId, size);
			assert.match(html, new RegExp(`class="mode-thumbnail ${iconId} ${size}`));
			assert.match(html, new RegExp(`<svg viewBox="${viewBox}"`), `${iconId} ${size}`);
			assert.match(html, /var\(--mt-brand\)/, `${iconId} ${size} has its orange element`);
		}
	}
});

test("if Practice is not Gig's plan (same decks and mixer) marked as a rehearsal, then broken", () => {
	const practice = picture('practice', 'wide');
	const gig = picture('gig', 'wide');
	for (const deck of [
		'cx="18" cy="26.5"',
		'cx="42" cy="26.5"',
		'cx="138" cy="26.5"',
		'cx="162" cy="26.5"'
	]) {
		assert.ok(practice.includes(deck) && gig.includes(deck), `both draw the deck at ${deck}`);
	}
	const mixer = 'x="70.5" y="19.5" width="39" height="14"';
	assert.ok(practice.includes(mixer) && gig.includes(mixer), 'both draw the mixer');
	assert.match(practice, /stroke-dasharray/, 'Practice decks are outline-only');
	assert.doesNotMatch(gig, /stroke-dasharray/);
	assert.match(
		practice,
		/a5 5 0 0 1 10 0[^>]*var\(--mt-brand\)/,
		'Practice carries the orange headphones'
	);
	const playhead = /x1="90" y1="2" x2="90" y2="17.5" style="[^"]*--mt-brand/;
	assert.doesNotMatch(practice, playhead, 'Practice playhead is not orange');
	assert.match(gig, playhead, 'Gig playhead is the orange element');
	assert.match(
		picture('practice', 'compact'),
		/stroke-dasharray/,
		'the small Practice plan is the rehearsal one too'
	);
});
