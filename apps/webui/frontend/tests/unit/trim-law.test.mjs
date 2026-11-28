// requirement: MIXUX-16943
// Issue #10108: the TRIM range law, +6 dB (today's knob * 2) or +9 dB (rekordbox / DJM, linear in dB above centre).
// [if] the +6 dB range differs from knob * 2 at 0, 0.25, 0.5, 0.75 or 1 by any amount [then] this test fails
// [if] the +9 dB range is not 0, 1 and 10^(9/20) at 0, 0.5 and 1, or not linear in dB above centre [then] this test fails
// [if] auto gain stops multiplying under the knob in either range [then] this test fails
// [if] trimGainFromKnob drifts from apps/audio-engine/tests/fixtures/trim-law.json by more than its tolerance [then] this test fails
// Read the locked fixture without rewriting it. The Rust mirror
// `trim_law_matches_the_shared_fixture` in apps/audio-engine/src/mixer.rs reads the same file.
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { before, test } from 'node:test';
import { fileURLToPath } from 'node:url';

import { loadTypeScriptModule } from './load-typescript.mjs';

const FIXTURE = fileURLToPath(
	new URL('../../../../audio-engine/tests/fixtures/trim-law.json', import.meta.url)
);
const TOLERANCE = 1e-12;
const COLUMNS = ['knob', 'gain6', 'gain9'];
const KNOBS = Array.from({ length: 21 }, (_, i) => i / 20);

let law;

before(async () => {
	law = await loadTypeScriptModule('src/lib/rb/trim-law.ts');
});

const dbOf = (gain) => 20 * Math.log10(gain);
const near = (a, b, tol = 1e-12) => Math.abs(a - b) <= tol;

function lawRow(knob) {
	return [knob, law.trimGainFromKnob(knob, 6), law.trimGainFromKnob(knob, 9)];
}

test('the +6 dB range is exactly knob * 2 (regression table)', () => {
	for (const knob of [0, 0.25, 0.5, 0.75, 1]) {
		assert.equal(law.trimGainFromKnob(knob, 6), knob * 2, `knob ${knob}`);
	}
	assert.equal(law.DEFAULT_TRIM_RANGE_DB, 6);
});

test('the +9 dB range: silence, unity at centre, +9 dB at the top, linear in dB above centre', () => {
	assert.equal(law.trimGainFromKnob(0, 9), 0);
	assert.equal(law.trimGainFromKnob(0.5, 9), 1);
	assert.ok(near(law.trimGainFromKnob(1, 9), 10 ** (9 / 20)));
	assert.ok(near(law.trimGainFromKnob(0.75, 9), 10 ** (4.5 / 20)));
	for (const knob of [0.6, 0.75, 0.9]) {
		assert.ok(near(dbOf(law.trimGainFromKnob(knob, 9)), (knob - 0.5) * 18, 1e-9), `knob ${knob}`);
	}
	// Below centre the two ranges are the same law, so the -6 dB load default holds in both.
	for (const knob of [0.1, 0.25, 0.4]) {
		assert.equal(law.trimGainFromKnob(knob, 9), law.trimGainFromKnob(knob, 6));
	}
});

test('auto gain multiplies under the knob in both ranges (-6 dB auto gain)', () => {
	const ag = 10 ** (-6 / 20);
	assert.equal(law.trimStageLinear(0.75, ag, 6), 0.75 * 2 * ag);
	assert.ok(near(law.trimStageLinear(1, ag, 9), 10 ** (3 / 20)));
	assert.ok(near(law.trimStageLinear(0.5, ag, 9), ag));
});

test('the inverse round-trips in both ranges and clamps to the knob travel', () => {
	for (const range of [6, 9]) {
		for (const knob of [0, 0.1, 0.25, 0.5, 0.6, 0.75, 0.9, 1]) {
			assert.ok(
				near(law.trimKnobFromGain(law.trimGainFromKnob(knob, range), range), knob),
				`${range} ${knob}`
			);
		}
		assert.equal(law.trimKnobFromGain(100, range), 1);
		assert.equal(law.trimKnobFromGain(0, range), 0);
	}
});

test('the hover label reads the trim in dB with one decimal and an explicit sign', () => {
	assert.equal(law.trimDbLabel(0.5, 6), 'TRIM 0.0 dB');
	assert.equal(law.trimDbLabel(1, 6), 'TRIM +6.0 dB');
	assert.equal(law.trimDbLabel(1, 9), 'TRIM +9.0 dB');
	assert.equal(law.trimDbLabel(0.5 + 3 / 18, 9), 'TRIM +3.0 dB');
	assert.equal(law.trimDbLabel(0.25, 9), 'TRIM -6.0 dB');
	assert.equal(law.trimDbLabel(0, 9), 'TRIM -∞ dB');
});

test('a range other than 6 or 9 is refused naming the set', () => {
	assert.throws(() => law.assertTrimRangeDb(7), /trim_range_db must be one of 6\|9 dB; got 7/);
	assert.throws(() => law.assertTrimRangeDb('9'), RangeError);
	law.assertTrimRangeDb(9);
});

test('[if] any fixture gain differs from trimGainFromKnob by more than the tolerance [then] fail, [else stop].', () => {
	const doc = JSON.parse(readFileSync(FIXTURE, 'utf8'));
	assert.deepEqual(doc.columns, COLUMNS);
	assert.equal(doc.tolerance, TOLERANCE);
	assert.deepEqual(
		doc.rows.map((r) => r[0]),
		KNOBS
	);
	for (const row of doc.rows) {
		const want = lawRow(row[0]);
		for (let c = 1; c < COLUMNS.length; c++) {
			assert.ok(
				Math.abs(row[c] - want[c]) <= TOLERANCE,
				`knob ${row[0]} ${COLUMNS[c]}: fixture ${row[c]}, law ${want[c]}`
			);
		}
	}
});
