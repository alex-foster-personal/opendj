/**
 * Pins the time-based FX catalog (issue #9973, #15554): the ranges mimicked
 * from the public DJM manuals that the unit, the TIME readout and the CLI
 * catalog all enforce (private-path-redacted
 * sections 3 and 4.1).
 *
 * Regression lines:
 *  - if a row is added, dropped, reordered or unfrozen then the catalog no
 *    longer matches what the CLI lists
 *  - if a beats or TIME range moves then the unit and the CLI accept values
 *    the manuals do not
 *  - if repeats or builtOnMain flip then a one-shot delay repeats, or an
 *    effect with no kernel is offered as built
 */
import assert from 'node:assert/strict';
import { before, test } from 'node:test';

import { loadTypeScriptModule } from './load-typescript.mjs';

let catalog;

function row(name) {
	const found = catalog.find((r) => r.name === name);
	assert.ok(found, `no catalog row named ${name}`);
	return found;
}

before(async () => {
	({ TIME_FX_CATALOG: catalog } = await loadTypeScriptModule('src/lib/rb/fx/time-fx-catalog.ts'));
});

test('the catalog is frozen, ordered, sourced, with the level law per row', () => {
	assert.ok(Object.isFrozen(catalog));
	assert.deepEqual(
		catalog.map((r) => r.name),
		['delay', 'echo', 'pingpong', 'spiral', 'helix', 'reverse_delay', 'multitap', 'tape']
	);
	for (const r of catalog) {
		assert.ok(Object.isFrozen(r), `${r.name} row is not frozen`);
		assert.equal(typeof r.source, 'string');
		assert.ok(r.source.trim().length > 0, `${r.name} has no source`);
		const law = { spiral: 'depth', helix: 'hold' }[r.name] ?? 'balance';
		assert.equal(r.levelLaw, law, `${r.name} levelLaw`);
	}
});

test('beat and TIME ranges match the manuals', () => {
	for (const name of ['delay', 'echo', 'pingpong', 'helix']) {
		const r = row(name);
		assert.deepEqual(
			[r.beatsMin, r.beatsMax, r.timeMsMin, r.timeMsMax],
			[1 / 16, 16, 1, 4000],
			`${name} ranges`
		);
	}
	for (const name of ['spiral', 'multitap']) {
		const r = row(name);
		assert.deepEqual([r.timeMsMin, r.timeMsMax], [10, 4000], `${name} TIME range`);
	}
	assert.deepEqual([row('reverse_delay').beatsMin, row('reverse_delay').timeMsMin], [1 / 8, 2.7]);
});

test('only delay and reverse delay repeat once, and every row is built', () => {
	for (const r of catalog) {
		const repeats = r.name === 'delay' || r.name === 'reverse_delay' ? 'one' : 'many';
		assert.equal(r.repeats, repeats, `${r.name} repeats`);
	}
	assert.deepEqual(
		catalog.filter((r) => r.builtOnMain).map((r) => r.name),
		['delay', 'echo', 'pingpong', 'spiral', 'helix', 'reverse_delay', 'multitap', 'tape']
	);
});
