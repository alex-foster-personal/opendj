// requirement: CMDK-15826
/**
 * Parse palette command arguments from typed text (issue #15826).
 *
 * [if] the args are [{kind:'beats'},{kind:'deck'}] and the text is 8 d2 [then] values is { beats: 8, deck: 2 } and missing is empty, [else stop].
 * [if] the text is 8 [then] missing names deck and nothing is invented for it, [else stop].
 * [if] the text is 7 d2 [then] error names beats as not a power of two and values holds no beats, [else stop].
 */
import assert from 'node:assert/strict';
import { before, test } from 'node:test';

import { loadTypeScriptModule } from './load-typescript.mjs';

let parseArguments;

before(async () => {
	const argumentsMod = await loadTypeScriptModule('src/lib/palette/arguments.ts');
	parseArguments = argumentsMod.parseArguments;
});

const BEATS_THEN_DECK = [{ kind: 'beats' }, { kind: 'deck' }];

test('8 d2 fills beats and deck in order and reports nothing missing', () => {
	const result = parseArguments(BEATS_THEN_DECK, '8 d2');
	assert.deepEqual(result.values, { beats: 8, deck: 2 });
	assert.deepEqual(result.missing, []);
	assert.equal(result.error, null);
});

test('a lone 8 names deck as missing and does not invent it', () => {
	const result = parseArguments(BEATS_THEN_DECK, '8');
	assert.deepEqual(result.values, { beats: 8 });
	assert.deepEqual(result.missing, ['deck']);
	assert.equal(result.error, null);
	assert.equal('deck' in result.values, false);
});

test('7 d2 errors that beats is not a power of two and holds no beats', () => {
	const result = parseArguments(BEATS_THEN_DECK, '7 d2');
	assert.match(result.error, /beats/i);
	assert.match(result.error, /power of two/i);
	assert.equal('beats' in result.values, false);
});

test('d1-d4 and bare 1-4 parse as a deck', () => {
	assert.deepEqual(parseArguments([{ kind: 'deck' }], 'd3').values, { deck: 3 });
	assert.deepEqual(parseArguments([{ kind: 'deck' }], '4').values, { deck: 4 });
});

test('a cue slot is 1 through 8', () => {
	assert.deepEqual(parseArguments([{ kind: 'cue_slot' }], '8').values, { cue_slot: 8 });
	assert.match(parseArguments([{ kind: 'cue_slot' }], '9').error, /cue_slot/);
});

test('beats accept fractions from 1/32 to 32', () => {
	assert.deepEqual(parseArguments([{ kind: 'beats' }], '1/4').values, { beats: 0.25 });
	assert.deepEqual(parseArguments([{ kind: 'beats' }], '32').values, { beats: 32 });
});

test('a value is accepted within min/max or from options', () => {
	assert.deepEqual(
		parseArguments([{ kind: 'value', name: 'gain', min: 0, max: 1 }], '0.5').values,
		{ gain: 0.5 }
	);
	assert.match(
		parseArguments([{ kind: 'value', name: 'gain', min: 0, max: 1 }], '2').error,
		/gain/
	);
	assert.deepEqual(
		parseArguments([{ kind: 'value', name: 'curve', options: ['linear', 'sharp'] }], 'sharp')
			.values,
		{ curve: 'sharp' }
	);
});
