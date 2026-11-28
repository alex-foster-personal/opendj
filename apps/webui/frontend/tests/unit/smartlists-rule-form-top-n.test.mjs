// [if] a top_n rule with a genre child goes through astToForm then formToAst [then] the result deep-equals the input, [else stop]
// [if] a top-N form node has n 0, n 2.5 or sort_field bpm [then] validateForm returns an error whose path ends in .n or .sort_field, [else stop]
// [if] a rating top-N with no child is saved [then] formToAst emits the whole-library shape with no children key, [else stop]
import assert from 'node:assert/strict';
import { before, beforeEach, test } from 'node:test';

import { loadTypeScriptModule } from './load-typescript.mjs';

let ruleForm;

before(async () => {
	ruleForm = await loadTypeScriptModule('src/lib/smartlists/rule-form.ts');
});

beforeEach(() => {
	ruleForm._resetIdCounterForTests();
});

test('a top-N rule with a child round-trips through the form unchanged', () => {
	const rule = {
		op: 'top_n',
		n: 25,
		sort_field: 'added_date',
		children: [{ field: 'genre', op: '=', value: 'techno' }]
	};
	const form = ruleForm.astToForm(structuredClone(rule));
	assert.equal(form.kind, 'top_n');
	assert.deepEqual(ruleForm.formToAst(form), rule);
	assert.deepEqual(ruleForm.validateForm(form), []);
});

test('a bad n or sort_field is reported at its own path', () => {
	const cases = [
		[{ n: 0 }, '.n'],
		[{ n: 2.5 }, '.n'],
		[{ sort_field: 'bpm' }, '.sort_field']
	];
	for (const [patch, suffix] of cases) {
		const form = { ...ruleForm.astToForm({ op: 'top_n', n: 10, sort_field: 'rating' }), ...patch };
		const errors = ruleForm.validateForm(form);
		assert.ok(
			errors.some((error) => error.path.endsWith(suffix)),
			`${JSON.stringify(patch)} gave ${JSON.stringify(errors)}`
		);
		assert.throws(() => ruleForm.formToAst(form), new RegExp(`\\${suffix}:`));
	}
});

test('a rating top-N with no child saves as the whole-library shape', () => {
	const form = ruleForm.astToForm({ op: 'top_n', n: 50, sort_field: 'rating' });
	assert.equal(form.child, null);
	const ast = ruleForm.formToAst(form);
	assert.deepEqual(ast, { op: 'top_n', n: 50, sort_field: 'rating' });
	assert.equal('children' in ast, false, 'no child rule, not an empty predicate');
});
