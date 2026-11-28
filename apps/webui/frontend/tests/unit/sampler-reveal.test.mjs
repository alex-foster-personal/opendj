// requirement: EDGESAMP-14942b
/**
 * Issue #14912: hold Left Option to reveal the edge sampler.
 *
 * The reveal key listener, the technically-working hotkeys and the large library hotkey
 * are the real modules, installed on one fake window the way /performance installs them.
 * The window's listener table is a fake, and the UI command boundary records commands and
 * applies the tech-mode Option reveal through its real setter (fixtures/sampler-reveal-stub-ipc.ts). The edge motion rules for the reveal are in
 * edge-wave.test.mjs.
 *
 * Regression lines:
 * - if Option is held and Digit3 is pressed on a filled awake tab then tab 3 fires (macOS sends a symbol as key)
 * - if tech mode is off and Left Option is held then the tech reveal stays false and Right Option still toggles the large library
 * - if tech mode is on then one Left Option hold reveals both the sampler and the tech-mode group
 * - if the window loses focus or the key comes up then the reveal is released
 */
import assert from 'node:assert/strict';
import { fileURLToPath } from 'node:url';
import { after, before, beforeEach, test } from 'node:test';

import { loadTypeScriptModule } from './load-typescript.mjs';

const STUB_IPC = fileURLToPath(new URL('./fixtures/sampler-reveal-stub-ipc.ts', import.meta.url));

/** A window whose dispatch runs capture listeners first, then the rest, in add order. */
function fakeTarget() {
	const listeners = [];
	const capture = (o) => (typeof o === 'boolean' ? o : o?.capture === true);
	return {
		listeners,
		addEventListener(type, fn, o) {
			listeners.push({ type, fn, capture: capture(o) });
		},
		removeEventListener(type, fn, o) {
			const i = listeners.findIndex(
				(l) => l.type === type && l.fn === fn && l.capture === capture(o)
			);
			if (i >= 0) listeners.splice(i, 1);
		},
		dispatch(type, event) {
			const mine = listeners.filter((l) => l.type === type);
			for (const l of [...mine.filter((l) => l.capture), ...mine.filter((l) => !l.capture)])
				l.fn(event);
		}
	};
}

function keyEvent(type, code, over = {}) {
	return {
		type,
		code,
		key: code.startsWith('Alt') ? 'Alt' : code,
		target: null,
		altKey: code.startsWith('Alt') ? type === 'keydown' : false,
		metaKey: false,
		ctrlKey: false,
		shiftKey: false,
		repeat: false,
		defaultPrevented: false,
		preventDefault() {
			this.defaultPrevented = true;
		},
		stopPropagation() {},
		...over
	};
}

let mod;
let win;
let largeLibrary;
let teardown = [];
const saved = {};

before(async () => {
	for (const name of ['window', 'document']) saved[name] = globalThis[name];
	mod = await loadTypeScriptModule('tests/unit/fixtures/sampler-reveal-entry.ts', {
		alias: { '$lib/rb/performance-ipc.svelte': STUB_IPC }
	});
	win = fakeTarget();
	globalThis.window = win;
	globalThis.document = fakeTarget();
});

after(() => {
	for (const [name, value] of Object.entries(saved)) {
		if (value === undefined) delete globalThis[name];
		else globalThis[name] = value;
	}
});

beforeEach(() => {
	for (const stop of teardown) stop();
	mod.resetTechnicallyWorkingStateForTests();
	largeLibrary = 0;
	teardown = [
		mod.installSamplerRevealKey(win),
		mod.installTechnicallyWorkingHotkeys(),
		mod.installLargeLibraryHotkey(() => {
			largeLibrary += 1;
		})
	];
});

/** Let the routed tech-mode command settle. */
const settle = () => new Promise((r) => setTimeout(r, 0));

test('Option held: Digit3 fires tab 3 on a filled awake tab', () => {
	/** [if] Option is held and Digit3 is pressed with an edge awake on a filled tab [then] tab 3 fires, [else stop]. */
	const ctx = { inTextField: false, awakeEdge: 'L' };
	const optDigit3 = {
		key: '#',
		code: 'Digit3',
		altKey: true,
		metaKey: false,
		ctrlKey: false,
		defaultPrevented: false
	};
	const slotAt = (edge, index) => (edge === 'L' && index === 2 ? 's3' : null);
	const holds = new Map();
	assert.deepEqual(mod.samplerKeyDown(optDigit3, { ...ctx, revealHeld: true }, slotAt, holds), {
		claimed: true,
		command: { type: 'sampler_trigger', slot_id: 's3' }
	});
	assert.deepEqual(mod.samplerKeyUp('Digit3', holds), { type: 'sampler_release', slot_id: 's3' });
	assert.equal(
		mod.samplerKeyAction(optDigit3, ctx),
		null,
		'an Option chord without the reveal held'
	);
	const empty = mod.samplerKeyDown(optDigit3, { ...ctx, revealHeld: true }, () => null, new Map());
	assert.equal(empty.claimed, false, 'an empty tab never claims the digit');
});

test('tech mode off: Left Option reveals only the sampler; Shift+Right Option keeps the large library', async () => {
	/** [if] tech mode is off and Left Option is held [then] the tech reveal stays false and Shift+Right Option toggles the library, [else stop]. */
	win.dispatch('keydown', keyEvent('keydown', 'AltLeft'));
	await settle();
	assert.equal(mod.sampler.revealHeld, true);
	assert.equal(mod.isOptRevealActive(), false);
	win.dispatch('keydown', keyEvent('keydown', 'AltRight', { shiftKey: true }));
	assert.equal(largeLibrary, 1);
	win.dispatch('keyup', keyEvent('keyup', 'AltLeft'));
	assert.equal(mod.sampler.revealHeld, false);
	win.dispatch('keydown', keyEvent('keydown', 'AltRight', { shiftKey: true }));
	assert.equal(mod.sampler.revealHeld, false, 'Right Option is never the reveal key');
	assert.equal(largeLibrary, 2);
	win.dispatch('keydown', keyEvent('keydown', 'AltRight'));
	assert.equal(largeLibrary, 2, 'a lone Right Option is the Set notes tap, not the library');
});

test('tech mode on: one Left Option hold reveals the sampler and the tech-mode group', async () => {
	/** [if] tech mode is on and Left Option is held [then] the sampler reveal and the tech-mode reveal are both on, [else stop]. */
	mod.setTechModeActive(true);
	win.dispatch('keydown', keyEvent('keydown', 'AltLeft'));
	await settle();
	assert.equal(mod.sampler.revealHeld, true);
	assert.equal(mod.isOptRevealActive(), true);
	win.dispatch('keyup', keyEvent('keyup', 'AltLeft'));
	await settle();
	assert.equal(mod.sampler.revealHeld, false);
	assert.equal(mod.isOptRevealActive(), false);
});

test('a lost focus or a key seen with Option up releases the reveal', () => {
	/** [if] the window blurs, or a key arrives with Option up, while the reveal is held [then] it is released, [else stop]. */
	win.dispatch('keydown', keyEvent('keydown', 'AltLeft'));
	win.dispatch('blur', {});
	assert.equal(mod.sampler.revealHeld, false);
	assert.equal(mod.nextRevealHeld(true, 'keydown', { code: 'KeyA', altKey: false }), false);
	assert.equal(mod.nextRevealHeld(true, 'keydown', { code: 'Digit3', altKey: true }), true);
	assert.equal(mod.revealOpen('hover', false), true);
	assert.equal(mod.revealOpen('hold_option', false), false);
	assert.equal(mod.isSamplerReveal('hold_option') && !mod.isSamplerReveal('always'), true);
});
