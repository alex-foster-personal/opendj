// requirement: KEYB-15856
// [if] the crossfader is at 0.5 [then] X sends 0.55 and Z 0.45, Shift+X 1 and Shift+Z 0, and at 1.0 X sends nothing, [else stop].
// [if] deck 3 is the recent deck with its cue off [then] H sends channel_cue deck 3 enabled, Cmd+Shift+M flips master mute, and M alone stays comment.pin, [else stop].
// [if] the keys are pressed inside text entry [then] nothing is sent, and the Open DJ keymap has no chord conflicts, [else stop].
import assert from 'node:assert/strict';
import { after, before, beforeEach, test } from 'node:test';
import { fileURLToPath } from 'node:url';

import { loadSvelteSsrModule } from './load-svelte-ssr.mjs';

// The real performance-ipc, except runPerformanceCommandFromUi records each command into `sent`.
const STUB_IPC = fileURLToPath(
	new URL('./fixtures/performance-hotkeys-command-palette-stub-ipc.ts', import.meta.url)
);

const ENTRY = [
	"export { handleKeymapKeydown, refreshKeyboardPrefFromServer } from '$lib/keyboard/keymap-runtime.svelte';",
	"export { keymapConflicts, resolveKeymapKeydown } from '$lib/keyboard/keymap';",
	"export { OPENDJ_KEYMAP } from '$lib/keyboard/presets/opendj';",
	"export { sent, uiPrefs } from '$lib/rb/performance-ipc.svelte';",
	"export { mixerState } from '$lib/rb/audio-engine.svelte';",
	"export { noteRecentDeck, _resetRecentDeckForTests } from '$lib/rb/recent-deck';",
	"export { isMasterMuted, setMasterMuted } from '$lib/player/master-mute.svelte';",
	"export { assistantChordUsesMeta } from '$lib/components/rb/hotkeys/hotkeys-registry';"
].join('\n');

let mod;

before(async () => {
	mod = await loadSvelteSsrModule(ENTRY, { alias: { '$lib/rb/performance-ipc.svelte': STUB_IPC } });
});

beforeEach(() => {
	mod.sent.length = 0;
	mod.uiPrefs.keyboard = { preset: 'opendj', overrides: {} };
	mod.refreshKeyboardPrefFromServer();
	mod.mixerState.crossfader = 0.5;
	for (const d of [1, 2, 3, 4]) mod.mixerState.channels[d].cue_enabled = false;
	mod._resetRecentDeckForTests();
});

after(() => {
	mod._resetRecentDeckForTests();
});

/** The key this platform spells as Cmd: Meta on a Mac, Ctrl elsewhere (CI runs on Linux). */
function cmdKey() {
	return mod.assistantChordUsesMeta(globalThis.navigator?.platform ?? '')
		? { metaKey: true }
		: { ctrlKey: true };
}

function keydown(
	letter,
	{ shiftKey = false, metaKey = false, ctrlKey = false, target = null } = {}
) {
	return {
		code: `Key${letter}`,
		key: shiftKey ? letter : letter.toLowerCase(),
		target,
		metaKey,
		ctrlKey,
		altKey: false,
		shiftKey,
		repeat: false,
		timeStamp: 0,
		preventDefault() {}
	};
}

/** Press one key through the real keymap runtime (legacy handlers unused) and return what it sent. */
function press(letter, options) {
	mod.sent.length = 0;
	mod.handleKeymapKeydown(keydown(letter, options), {});
	return [...mod.sent];
}

test('Z and X step the crossfader by 0.05, Shift snaps it, and X at 1.0 sends nothing', () => {
	assert.deepEqual(press('X'), [{ type: 'crossfader', value: 0.55 }]);
	assert.deepEqual(press('Z'), [{ type: 'crossfader', value: 0.45 }]);
	assert.deepEqual(press('X', { shiftKey: true }), [{ type: 'crossfader', value: 1 }]);
	assert.deepEqual(press('Z', { shiftKey: true }), [{ type: 'crossfader', value: 0 }]);
	mod.mixerState.crossfader = 1;
	assert.deepEqual(press('X'), []);
});

test('H cues the recent deck, Cmd+Shift+M flips master mute, M alone stays comment.pin', () => {
	mod.noteRecentDeck(3);
	assert.deepEqual(press('H'), [{ type: 'channel_cue', deck: 3, enabled: true }]);
	mod.mixerState.channels[3].cue_enabled = true;
	assert.deepEqual(press('H'), [{ type: 'channel_cue', deck: 3, enabled: false }]);

	const muted = mod.isMasterMuted();
	assert.deepEqual(press('M', { shiftKey: true, ...cmdKey() }), [
		{ type: 'master_mute', muted: !muted }
	]);

	assert.equal(
		mod.resolveKeymapKeydown(mod.OPENDJ_KEYMAP, keydown('M'), { activeScopes: ['global', 'deck'] }),
		'comment.pin'
	);
	assert.deepEqual(press('M'), [], 'plain M stays with the legacy comment-pin router');
});

test('inside text entry nothing is sent, and the Open DJ keymap has no chord conflicts', () => {
	mod.noteRecentDeck(3);
	const input = { tagName: 'INPUT', type: 'text' };
	for (const [letter, options] of [
		['X', {}],
		['Z', { shiftKey: true }],
		['H', {}],
		['M', { shiftKey: true, ...cmdKey() }]
	]) {
		assert.deepEqual(press(letter, { ...options, target: input }), [], letter);
	}
	assert.deepEqual(mod.keymapConflicts(mod.OPENDJ_KEYMAP), []);
});
