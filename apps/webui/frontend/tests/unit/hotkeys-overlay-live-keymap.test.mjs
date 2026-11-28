// requirement: KEYB-15842
// [if] the user overrides one action's chord [then] the overlay rows show the override, not the preset chord, [else stop].
// [if] the overlay rows are grouped [then] every keymap action lands in exactly one of the seven sections, in order, and an unmapped action fails by name, [else stop].
// [if] no overrides exist [then] the overlay rows equal the active preset's bindings, [else stop].
import assert from 'node:assert/strict';
import { after, before, test } from 'node:test';

import { loadSvelteSsrModule } from './load-svelte-ssr.mjs';

const ENTRY = [
	"export { hotkeysOverlayKeymapRows } from '$lib/components/rb/hotkeys/hotkeys-overlay.svelte';",
	"export { HOTKEYS_OVERLAY_SECTIONS, hotkeysOverlaySection, hotkeysOverlayKeymapSections } from '$lib/components/rb/hotkeys/hotkeys-overlay-sections';",
	"export { KEYMAP_COMMANDS } from '$lib/keyboard/keymap-commands';",
	"export { getKeymapPreset } from '$lib/keyboard/keymap';",
	"export { uiPrefs } from '$lib/rb/prefs.svelte';"
].join('\n');

let mod;
let savedKeyboard;

before(async () => {
	mod = await loadSvelteSsrModule(ENTRY);
	savedKeyboard = mod.uiPrefs.keyboard;
});

after(() => {
	mod.uiPrefs.keyboard = savedKeyboard;
});

/** id -> chords over every row the overlay shows. */
function rowBindings(sections) {
	return Object.fromEntries(sections.flatMap((s) => s.rows.map((r) => [r.id, r.chords])));
}

function nonEmpty(bindings) {
	return Object.fromEntries(Object.entries(bindings).filter(([, chords]) => chords.length > 0));
}

test('an override replaces the preset chord in the overlay rows', () => {
	mod.uiPrefs.keyboard = { preset: 'opendj', overrides: { 'comment.pin': ['Shift+P'] } };
	const rows = rowBindings(mod.hotkeysOverlayKeymapRows(mod.uiPrefs.keyboard));
	assert.deepEqual(rows['comment.pin'], ['Shift+P']);
	assert.notDeepEqual(rows['comment.pin'], mod.getKeymapPreset('opendj').bindings['comment.pin']);
});

test('every keymap action has exactly one of the seven sections, in order; an unmapped one fails by name', () => {
	const sections = mod.hotkeysOverlayKeymapRows(mod.uiPrefs.keyboard);
	assert.deepEqual(
		sections.map((s) => s.section),
		['Transport', 'Cues', 'Loops', 'Library', 'Mixer', 'Layout', 'Overlays']
	);
	for (const command of mod.KEYMAP_COMMANDS) {
		assert.ok(
			mod.HOTKEYS_OVERLAY_SECTIONS.includes(mod.hotkeysOverlaySection(command.id)),
			command.id
		);
	}
	// Every bound action of every preset is listed once, under its own section.
	for (const preset of ['opendj', 'rekordbox', 'serato']) {
		const grouped = mod.hotkeysOverlayKeymapSections(mod.getKeymapPreset(preset));
		const ids = grouped.flatMap((s) => s.rows.map((r) => r.id));
		assert.equal(new Set(ids).size, ids.length, `${preset}: an action is listed twice`);
		for (const s of grouped) {
			for (const r of s.rows) assert.equal(mod.hotkeysOverlaySection(r.id), s.section, r.id);
		}
	}
	assert.throws(() => mod.hotkeysOverlaySection('mystery.action'), /mystery\.action/);
	assert.throws(
		() =>
			mod.hotkeysOverlayKeymapSections(
				{ id: 't', label: 't', bindings: { 'mystery.action': ['Q'] } },
				[{ id: 'mystery.action', label: 'Mystery', group: 'X', scope: 'global' }]
			),
		/mystery\.action/
	);
});

test('with no overrides the rows equal the active preset bindings', () => {
	for (const preset of ['opendj', 'rekordbox', 'serato']) {
		mod.uiPrefs.keyboard = { preset, overrides: {} };
		assert.deepEqual(
			rowBindings(mod.hotkeysOverlayKeymapRows(mod.uiPrefs.keyboard)),
			nonEmpty(mod.getKeymapPreset(preset).bindings),
			preset
		);
	}
});
