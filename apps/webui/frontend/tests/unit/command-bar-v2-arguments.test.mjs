// requirement: CMDK-16957
/**
 * Inline argument step in the Cmd K v2 bar (issue #15827).
 *
 * [if] a command with a deck argument is picked and d2 is typed [then] paletteRunFromArguments
 * builds the play run for deck 2, [else stop].
 * [if] the required argument is missing [then] argumentFieldState is not canRun and names the
 * missing argument, [else stop].
 * Escape/Enter of the bar itself are asserted against CommandBarV2.svelte in command-bar-v2.test.mjs.
 */
import assert from 'node:assert/strict';
import { before, test } from 'node:test';

import { loadTypeScriptModule } from './load-typescript.mjs';

let argumentStep;
let actions;

before(async () => {
	argumentStep = await loadTypeScriptModule('src/lib/palette/argument-step.ts');
	actions = await loadTypeScriptModule('src/lib/rb/cmdk-actions.ts');
});

const DECKS = [1, 2, 3, 4].map((id) => ({
	id,
	loaded: id <= 2,
	playing: id === 2,
	is_master: id === 1,
	beat_sync_enabled: false,
	load_generation: id,
	title: id === 2 ? 'Night Ferry' : id === 1 ? 'Copper Lantern' : null
}));

const CTX = { target: 1, decks: DECKS };

test('picking a command with a deck argument and typing d2 runs it for deck 2', () => {
	const rows = actions.paletteCommandRows(CTX, 'play');
	const play = rows.find((row) => row.paletteId === 'deck.play');
	assert.ok(play, 'Play/pause is offered when the target deck is loaded');
	const step = argumentStep.enterArgumentStep(play, 'play');
	assert.ok(step);
	assert.equal(step.previousQuery, 'play');
	const field = argumentStep.argumentFieldState(step, 'd2');
	assert.equal(field.canRun, true);
	assert.deepEqual(field.values, { deck: 2 });
	assert.equal(field.fieldMessage, null);
	const run = argumentStep.paletteRunFromArguments(step.paletteId, field.values, CTX);
	assert.equal(typeof run, 'object');
	assert.equal(run.via, 'ipc');
	assert.equal(run.command.type, 'play');
	assert.equal(run.command.deck, 2);
	assert.equal(run.command.playing, false);
});

test('Enter is inert and the field names a missing required argument', () => {
	const rows = actions.paletteCommandRows(CTX, 'play');
	const play = rows.find((row) => row.paletteId === 'deck.play');
	const step = argumentStep.enterArgumentStep(play, 'play');
	const field = argumentStep.argumentFieldState(step, '');
	assert.equal(field.canRun, false);
	assert.deepEqual(field.missing, ['deck']);
	assert.match(field.fieldMessage, /missing deck/);
	assert.equal('deck' in field.values, false);
});

test('an argument-free command does not enter the argument step', () => {
	assert.equal(
		argumentStep.enterArgumentStep(
			{ label: 'Open settings', args: [], paletteId: 'settings' },
			'play'
		),
		null
	);
});
