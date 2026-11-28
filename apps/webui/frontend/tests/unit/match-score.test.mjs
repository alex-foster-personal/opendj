// requirement: HARMONIC-15937
// [if] the TS scorer runs every fixture case [then] each result equals the Python score times 100 within 0.5, [else stop].
// [if] a case has no key, no BPM and no rating on either side [then] matchScore returns null, never 50, [else stop].
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { before, test } from 'node:test';

import { loadTypeScriptModule } from './load-typescript.mjs';

const FIXTURE = JSON.parse(
	readFileSync(new URL('../fixtures/match-score.json', import.meta.url), 'utf8')
);

let M;
before(async () => {
	M = await loadTypeScriptModule('src/lib/rb/match-score.ts');
});

test('every fixture case matches the Python scorer within 0.5', () => {
	assert.ok(FIXTURE.cases.length >= 100, 'the fixture covers a real grid');
	let scored = 0;
	for (const { reference, row, terms, score } of FIXTURE.cases) {
		const got = M.matchScore(reference, row);
		const label = JSON.stringify({ reference, row });
		if (Object.keys(terms).length === 0) {
			assert.equal(got, null, label);
			continue;
		}
		scored += 1;
		assert.ok(
			got !== null && Math.abs(got - score * 100) <= 0.5,
			`${label}: ${got} vs ${score * 100}`
		);
	}
	assert.ok(scored > 100, 'most cases have at least one measured term');
});

test('a pair with no key, BPM or rating is null, never 50', () => {
	const none = { key: null, bpm: null, rating: null };
	assert.equal(M.matchScore(none, none), null);
	assert.equal(
		M.matchScore({ key: 'not a key', bpm: 0, rating: 0 }, { key: '8A', bpm: 128, rating: 3 }),
		null
	);
});
