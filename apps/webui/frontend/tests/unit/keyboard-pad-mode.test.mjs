/**
 * requirement: DECKUX-15649c
 *
 * Keyboard pad mode (issue #9759): [if] a pad press does not send key_shift to its -3 to +4 offset before hot_cue_trigger for the chosen cue, an empty or unpicked cue leaves the pads live, or the chosen cue is not settable and readable over the performance bus [then] fail, [else stop].
 */
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { before, test } from 'node:test';

import { loadTypeScriptModule } from './load-typescript.mjs';

const read = (path) => readFileSync(new URL(`../../src/lib/${path}`, import.meta.url), 'utf8');
const deckSvelte = read('components/rb/Deck.svelte');
const padsSvelte = read('components/rb/deck/KeyboardPads.svelte');

let m;

before(async () => {
	m = await loadTypeScriptModule('tests/unit/fixtures/keyboard-pad-ipc-entry.ts');
});

const cue = (slot) => ({
	slot,
	in_ms: 1000,
	out_ms: null,
	is_loop: false,
	beat_loop_size: null,
	color_table_index: null,
	comment: null
});

test('A-H play the chosen cue at -3, -2, -1, 0, +1, +2, +3, +4 semitones', () => {
	assert.deepEqual(
		m.KEYBOARD_PADS.map((pad) => [pad.slot, pad.semitones]),
		[
			['A', -3],
			['B', -2],
			['C', -1],
			['D', 0],
			['E', 1],
			['F', 2],
			['G', 3],
			['H', 4]
		]
	);
	assert.deepEqual(
		m.KEYBOARD_PADS.map((pad) => m.keyboardPadLabel(pad.semitones)),
		['-3', '-2', '-1', '0', '+1', '+2', '+3', '+4']
	);
});

test('a press sends key_shift to the offset first, then hot_cue_trigger for the chosen slot', async () => {
	assert.deepEqual(m.keyboardPadCommands(2, 'C', -2), [
		{ type: 'key_shift', deck: 2, semitones: -2 },
		{ type: 'hot_cue_trigger', deck: 2, slot: 'C' }
	]);
	const sent = [];
	const ok = await m.playKeyboardPad(
		async (command) => {
			sent.push(command.type);
			return { ok: true };
		},
		1,
		'A',
		4
	);
	assert.equal(ok, true);
	assert.deepEqual(sent, ['key_shift', 'hot_cue_trigger']);
	const refused = [];
	const failed = await m.playKeyboardPad(
		async (command) => {
			refused.push(command.type);
			return { ok: false };
		},
		1,
		'A',
		1
	);
	assert.equal(failed, false);
	assert.deepEqual(refused, ['key_shift'], 'the trigger never fires after a refused shift');
	assert.throws(() => m.keyboardPadCommands(1, 'A', 5), /-3 to \+4/);
});

test('no chosen cue or an empty chosen slot disables the pads with a reason', () => {
	assert.equal(m.keyboardPadBlockedReason([cue('A')], null), 'pick a hot cue to play');
	assert.equal(m.keyboardPadBlockedReason([cue('A')], 'B'), 'hot cue B is empty');
	assert.equal(m.keyboardPadBlockedReason([cue('A'), cue('B')], 'B'), null);
});

test('agent parity: pad_keyboard_cue sets the chosen cue, the mirror reads it back, pad commands parse', async () => {
	globalThis.window = {};
	const uninstall = m.installPerformanceBrowserIpc();
	try {
		const handle = globalThis.window.musicDjToolsPerformance;
		assert.equal(handle.query().decks[3].pad_mode.keyboard_cue, null);
		assert.equal(m.performanceCommandQueueScopes(m.keyboardCueCommand(3, 'E')), null);
		const after = await handle.dispatch(m.keyboardCueCommand(3, 'E'));
		assert.equal(after.decks[3].pad_mode.keyboard_cue, 'E');
		assert.equal(after.decks[2].pad_mode.keyboard_cue, null);
		assert.equal(m.keyboardCueFor(3), 'E');
		await assert.rejects(() => handle.dispatch({ type: 'pad_keyboard_cue', deck: 3, slot: 'Z' }));
		await assert.rejects(() =>
			handle.dispatch({ type: 'pad_keyboard_cue', deck: 3, slot: 'A', extra: 1 })
		);
		for (const pad of m.KEYBOARD_PADS) {
			for (const command of m.keyboardPadCommands(4, 'H', pad.semitones)) {
				assert.deepEqual(m.parsePerformanceCommandForTest(command), command);
			}
		}
		const keyboard = after.decks[1].pad_mode.modes.find((mode) => mode.id === 'keyboard');
		assert.equal(keyboard.enabled, true);
	} finally {
		uninstall();
		delete globalThis.window;
	}
});

test('the catalog marks keyboard built and Deck.svelte shows KeyboardPads only in Keyboard mode', () => {
	const entry = m.PAD_MODE_CATALOG.find((candidate) => candidate.id === 'keyboard');
	assert.equal(entry.built, true);
	assert.equal(m.padModeMenuLabel(entry), 'Keyboard');
	assert.match(
		deckSvelte,
		/padModeFor\(deckId\) === 'keyboard'\}\s*<KeyboardPads \{deck\} \{pending\} onPress=\{runPerformanceCommandFromUi\} \/>/
	);
	assert.match(padsSvelte, /playKeyboardPad\(/);
	assert.match(padsSvelte, /keyboardCueCommand\(deck\.deck_id, pick\)/);
});
