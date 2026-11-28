// requirement: HARMONIC-15925
// [if] reference 8A meets row 8B or 10A [then] the relation is relative "rel" or energy_boost "+2" with the rule's label, [else stop].
// [if] a semitone shift is given [then] the relation is taken on the shifted row key, as camelotRulesAllow judges that pair, [else stop].
// [if] a key is missing or unparsable, or no rule matches [then] the result is null, or glyph "x" labelled No match, [else stop].
import assert from 'node:assert/strict';
import { before, test } from 'node:test';

import { loadTypeScriptModule } from './load-typescript.mjs';

let K;
let camelot;
let rules;
before(async () => {
	K = await loadTypeScriptModule('src/lib/rb/key-relation.ts');
	camelot = await loadTypeScriptModule('src/lib/player/key/camelot.ts');
	rules = await loadTypeScriptModule('src/lib/player/key/camelot-rules.generated.ts');
});

const label = (id) => rules.CAMELOT_RULES.find((rule) => rule.id === id).label;

test('8B is the relative of 8A and 10A its energy boost', () => {
	assert.deepEqual(K.keyRelation('8A', '8B'), {
		id: 'relative',
		label: label('relative'),
		glyph: 'rel'
	});
	assert.deepEqual(K.keyRelation('8A', '10A'), {
		id: 'energy_boost',
		label: label('energy_boost'),
		glyph: '+2'
	});
	assert.equal(K.keyRelation('8A', '8A').glyph, '=');
	assert.equal(K.keyRelation('8A', '9A').glyph, '+1');
	assert.equal(K.keyRelation('8A', '7A').glyph, '-1');
	assert.equal(K.keyRelation('8A', '6A').glyph, '-2');
});

test('a semitone shift moves the row key before the comparison', () => {
	const shifted = camelot.effectiveCamelotKey('7A', 2);
	const relation = K.keyRelation('8A', '7A', 2);
	assert.notDeepEqual(relation, K.keyRelation('8A', '7A'), 'the shift changed the move');
	assert.deepEqual(relation, K.keyRelation('8A', shifted));
	assert.equal(camelot.camelotRulesAllow('8A', shifted, [relation.id]), true);
});

test('a missing or unparsable key is null, and no matching rule is "x" No match', () => {
	assert.equal(K.keyRelation(null, '8A'), null);
	assert.equal(K.keyRelation('8A', null), null);
	assert.equal(K.keyRelation('8A', 'not a key'), null);
	assert.equal(K.keyRelation('13Z', '8A'), null);
	const none = rules.CAMELOT_RULES.map((r) => r.id);
	const unmatched = [
		'1A',
		'2A',
		'3A',
		'4A',
		'5A',
		'6A',
		'7A',
		'8A',
		'9A',
		'10A',
		'11A',
		'12A',
		'1B',
		'2B',
		'3B',
		'4B',
		'5B',
		'6B',
		'7B',
		'8B',
		'9B',
		'10B',
		'11B',
		'12B'
	].find((key) => !camelot.camelotRulesAllow('8A', key, none));
	assert.ok(unmatched, 'the rule table leaves at least one key unmatched from 8A');
	assert.deepEqual(K.keyRelation('8A', unmatched), { id: null, label: 'No match', glyph: 'x' });
});
