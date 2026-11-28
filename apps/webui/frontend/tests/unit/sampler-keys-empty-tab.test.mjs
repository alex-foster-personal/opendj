// requirement: EDGESAMP-14942
/**
 * Issue #14906: an empty edge tab must not swallow a hot cue digit.
 *
 * Drives the REAL /performance keydown listener (installPerformanceHotkeys) in an Electron
 * shell with the sampler on, against the real sampler store and deck state. Only the UI
 * command boundary is a recorder (the remount test's stub), so each sampler key shows as
 * the bus command it sends. Deck 1 is loaded and holds hot cue B, so digit 2 is its hot cue key.
 *
 * Regression lines:
 * - if an awake edge's tab 2 is empty then the sampler leaves digit 2 and deck 1 hot cue B fires
 * - if tab 2 holds a sample then the tab fires and no hot cue command is sent
 * - if PageUp is pressed with an edge awake then that edge pages as before
 * - if no edge is awake then the sampler claims no digit and no PageUp
 */
import assert from 'node:assert/strict';
import { fileURLToPath } from 'node:url';
import { after, before, beforeEach, test } from 'node:test';

import { loadTypeScriptModule } from './load-typescript.mjs';

const STUB_IPC = fileURLToPath(
	new URL('./fixtures/performance-hotkeys-remount-stub-ipc.ts', import.meta.url)
);

class FakeElement {}

function fakeWindow() {
	const listeners = [];
	return {
		listeners,
		addEventListener(type, fn) {
			listeners.push({ type, fn });
		},
		removeEventListener(type, fn) {
			const i = listeners.findIndex((l) => l.type === type && l.fn === fn);
			if (i >= 0) listeners.splice(i, 1);
		},
		dispatch(type, event) {
			for (const l of listeners.filter((entry) => entry.type === type)) l.fn(event);
		}
	};
}

function keydown(key) {
	return {
		type: 'keydown',
		key,
		code: /^[0-9]$/.test(key) ? `Digit${key}` : key,
		target: null,
		metaKey: false,
		ctrlKey: false,
		altKey: false,
		shiftKey: false,
		repeat: false,
		timeStamp: 1,
		defaultPrevented: false,
		preventDefault() {
			this.defaultPrevented = true;
		},
		stopPropagation() {}
	};
}

const slot = (i) => ({
	slot_id: `s${i}`,
	stable_id: `t${i}`,
	source: 'loop_hot_cue',
	name: `Loop ${i}`
});

let mod;
let win;
const saved = {};

before(async () => {
	for (const name of ['window', 'Element', 'opendjShell']) saved[name] = globalThis[name];
	mod = await loadTypeScriptModule('tests/unit/fixtures/sampler-keys-empty-tab-entry.ts', {
		alias: { '$lib/rb/performance-ipc.svelte': STUB_IPC }
	});
	win = fakeWindow();
	globalThis.window = win;
	globalThis.Element = FakeElement;
	globalThis.opendjShell = { kind: 'electron' };
	mod.setSamplerEnabledPref(true);
	const deck = mod.getDeckState(1);
	deck.stable_id = 'deck-track';
	deck.hot_cues = [{ slot: 'B', position_ms: 1000 }];
});

after(() => {
	for (const [name, value] of Object.entries(saved)) {
		if (value === undefined) delete globalThis[name];
		else globalThis[name] = value;
	}
});

beforeEach(() => {
	mod.sent.length = 0;
	const items = Array.from({ length: 20 }, () => null);
	mod.sampler.sets = [
		{ id: 'set-1', name: 'One', description: '', items },
		{ id: 'set-2', name: 'Two', description: '', items: [...items] }
	];
	mod.sampler.edges.L.set = 0;
	mod.sampler.edges.L.awake = false;
	mod.sampler.edges.R.awake = false;
	mod.sampler.lastEdge = 'L';
});

/** Press `key` once through the installed listener; returns the event and the commands it sent. */
async function press(key) {
	const uninstall = mod.installPerformanceHotkeys();
	const ev = keydown(key);
	win.dispatch('keydown', ev);
	await new Promise((r) => setTimeout(r, 0));
	uninstall();
	return { ev, commands: mod.sent.slice() };
}

test('digit 2 on an empty awake tab is left to deck hot cue 2', async () => {
	/** [if] an edge is awake and digit 2 maps to an empty tab [then] the sampler leaves the key and hot cue B fires, [else stop]. */
	mod.sampler.edges.L.awake = true;
	const { commands } = await press('2');
	assert.deepEqual(commands, [{ type: 'hot_cue_trigger', deck: 1, slot: 'B' }]);
});

test('digit 2 on a filled awake tab fires the tab, not the hot cue', async () => {
	/** [if] an edge is awake and digit 2 maps to a filled tab [then] the tab fires and no hot cue command is sent, [else stop]. */
	mod.sampler.sets[0].items[1] = slot(2);
	mod.sampler.edges.L.awake = true;
	const { ev, commands } = await press('2');
	assert.equal(ev.defaultPrevented, true);
	assert.deepEqual(commands, [{ type: 'sampler_trigger', slot_id: 's2' }]);
});

test('PageUp still pages the awake edge, filled or empty', async () => {
	/** [if] PageUp is pressed with an edge awake [then] that edge's set pages back as today, [else stop]. */
	mod.sampler.edges.L.awake = true;
	const { ev, commands } = await press('PageUp');
	assert.equal(ev.defaultPrevented, true);
	assert.deepEqual(commands, [{ type: 'sampler_set_page', edge: 'L', delta: -1 }]);
});

test('with no edge awake the sampler claims no key', async () => {
	/** [if] no edge is awake [then] a digit on a filled tab goes to the hot cue and PageUp is not taken, [else stop]. */
	mod.sampler.sets[0].items[1] = slot(2);
	const digit = await press('2');
	assert.deepEqual(digit.commands, [{ type: 'hot_cue_trigger', deck: 1, slot: 'B' }]);
	mod.sent.length = 0;
	const page = await press('PageUp');
	assert.equal(page.ev.defaultPrevented, false);
	assert.deepEqual(page.commands, []);
});
