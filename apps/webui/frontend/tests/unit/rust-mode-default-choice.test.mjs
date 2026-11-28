/**
 * #14905 (the maintainer, Fri 13 Nov 2026: "tracks with stems don't show their options"):
 * inside Electron the decks start on Web Audio while the Rust engine still
 * refuses a command in RUST_PARITY_REQUIRED, and on Rust again once that set is
 * empty. An explicit or saved choice still wins and survives a relaunch, and
 * agents read the effective engine and why from getState().engine_choice.
 * Each test loads a fresh module instance: initRustMode commits once per page.
 */
import assert from 'node:assert/strict';
import { afterEach, before, test } from 'node:test';

import { loadSvelteSsrModule } from './load-svelte-ssr.mjs';
import { loadTypeScriptModule } from './load-typescript.mjs';

const ENTRY = 'tests/unit/fixtures/rust-mode-default-choice-entry.ts';
const ELECTRON = { kind: 'electron', version: 1 };
const KEYS = ['window', 'opendjShell', 'OPENDJ_AUDIO_ENGINE_CHOICE'];
const prior = Object.fromEntries(KEYS.map((k) => [k, globalThis[k]]));
let ssr;

before(async () => {
	ssr = await loadSvelteSsrModule(
		[
			"export { default as StemRow } from '$lib/components/rb/deck/StemRow.svelte';",
			"export { storyDeckState } from '$lib/components/rb/deck/deck-story-fixtures';",
			"export { render } from 'svelte/server';"
		].join('\n')
	);
});

afterEach(() => {
	for (const k of KEYS) {
		if (prior[k] === undefined) delete globalThis[k];
		else globalThis[k] = prior[k];
	}
});

/** A page in the Electron shell: a new origin's empty storage, plus the shell's saved choice. */
function electronPage({ search = '', shellChoice = null, saved = [] } = {}) {
	const store = new Map();
	globalThis.window = {
		location: { search },
		localStorage: {
			getItem: (k) => store.get(k) ?? null,
			setItem: (k, v) => store.set(k, String(v))
		}
	};
	globalThis.opendjShell = { ...ELECTRON, setAudioEngineChoice: async (c) => void saved.push(c) };
	if (shellChoice === null) delete globalThis.OPENDJ_AUDIO_ENGINE_CHOICE;
	else globalThis.OPENDJ_AUDIO_ENGINE_CHOICE = shellChoice;
	return store;
}

test('[if] Electron has no ?engine= and no saved choice while Rust lacks a parity command [then] the default is Web Audio [else stop].', async () => {
	const m = await loadTypeScriptModule(ENTRY);
	assert.ok(m.RUST_PARITY_REQUIRED.size > 0, 'the Rust engine still refuses stems and the cue bus');
	assert.equal(m.defaultEngineChoice({ opendjShell: ELECTRON }), 'webaudio');
	electronPage();
	m.initRustMode();
	assert.equal(m.rustMode.enabled, false);
	assert.equal(m.rustMode.source, 'default');
});

test('[if] RUST_PARITY_REQUIRED is empty [then] the Electron default is Rust again, and a browser tab stays Web Audio [else stop].', async () => {
	const m = await loadTypeScriptModule(ENTRY);
	assert.ok(m.RUST_PARITY_REQUIRED instanceof Set, 'the parity set is named and exported');
	for (const type of m.RUST_PARITY_REQUIRED) {
		assert.ok(
			m.WEB_AUDIO_ONLY.has(type) || m.FORWARDED.has(type),
			`${type} is a command this mode knows`
		);
	}
	assert.equal(m.defaultEngineChoice({ opendjShell: ELECTRON }, new Set()), 'rust');
	assert.equal(m.defaultEngineChoice({}, new Set()), 'webaudio');
	assert.equal(m.defaultEngineChoice({ __TAURI_INTERNALS__: {} }, new Set()), 'webaudio');
});

test('[if] ?engine=rust is used once [then] the shell keeps it and a relaunch on a new origin starts Rust as remembered [else stop].', async () => {
	const saved = [];
	const first = await loadTypeScriptModule(ENTRY);
	electronPage({ search: '?engine=rust', saved });
	first.initRustMode();
	assert.equal(first.rustMode.enabled, true);
	assert.equal(first.rustMode.source, 'url');
	assert.deepEqual(saved, ['rust'], 'the choice is written to the shell, not only this origin');
	// Relaunch: a new origin with empty storage; only the shell's saved choice is left.
	const relaunch = await loadTypeScriptModule(ENTRY);
	const store = electronPage({ shellChoice: saved.at(-1) });
	relaunch.initRustMode();
	assert.equal(store.size, 0);
	assert.equal(relaunch.rustMode.enabled, true);
	assert.equal(relaunch.rustMode.source, 'remembered');
});

test('[if] a stem track loads on the default Electron engine [then] stem_load stays the page s and ready stems show controls [else stop].', async () => {
	const m = await loadTypeScriptModule(ENTRY);
	electronPage();
	assert.equal(m.rustCommandUnsupported('stem_load'), false);
	assert.equal(m.rustCommandUnsupported('stem_mute'), false);
	const handled = await m.executeInRustEngine({ type: 'stem_load', deck: 1 });
	assert.equal(handled, false, 'the page engine runs stem_load, so the deck stems can reach ready');
	const ready = ssr.storyDeckState();
	ready.stems = { ...ready.stems, status: 'ready', available_controls: ['vocal', 'instrumental'] };
	const props = { deck: ready, pending: false, onMute: async () => {}, onSolo: async () => {} };
	const body = ssr.render(ssr.StemRow, { props }).body;
	assert.match(body, /data-stems-status="ready"/);
	assert.match(
		body,
		/data-testid="stem-vocal-deck-1" data-unavailable="false"/,
		'a live VOCAL chip'
	);
});

test('[if] an agent reads engine_choice over IPC [then] it gets the effective engine and why: default, url or remembered [else stop].', async () => {
	const m = await loadTypeScriptModule(ENTRY);
	electronPage();
	assert.deepEqual(m.queryPerformanceState().engine_choice, {
		effective: 'webaudio',
		source: 'default',
		default: 'webaudio',
		parity_required: [...m.RUST_PARITY_REQUIRED]
	});
	const remembered = await loadTypeScriptModule(ENTRY);
	electronPage({ shellChoice: 'rust' });
	assert.equal(remembered.queryPerformanceState().engine_choice.effective, 'rust');
	assert.equal(remembered.queryPerformanceState().engine_choice.source, 'remembered');
	assert.equal(m.readEngineChoiceSource('?engine=webaudio', 'rust'), 'url');
});
