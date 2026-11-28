import assert from 'node:assert/strict';
import { test } from 'node:test';

import { loadTypeScriptModule } from './load-typescript.mjs';

// MIXUX-15653 (owner, Mon 16 Nov 2026): "Trims should default to centered
// resting position and show ghost at center if auto-loudness has changed them.
// whether midi plugged in or not, but user can ignore it without returning to
// zero, it's just to show that it's auto adjust."

const view = await loadTypeScriptModule('src/lib/rb/trim-auto-gain-view.ts');
const trimLaw = await loadTypeScriptModule('src/lib/rb/trim-law.ts');
const db = (d) => 10 ** (d / 20);

// MIXUX-17100 (owner, Sat 28 Nov 2026): "trims default to the middle position".
// The knob is drawn at the user's own trim; auto gain shows only as the ghost.

test('if a track loads with no stored trim but the trim knob is not at mid travel and 0 dB then trim default is broken', () => {
	for (const range of [6, 9]) {
		assert.equal(trimLaw.trimGainFromKnob(0.5, range), 1);
		assert.equal(trimLaw.trimDbLabel(0.5, range).includes('TRIM 0.0 dB'), true);
	}
});

test('if auto gain is non-zero but no ghost marks where it puts the gain then the ghost is broken', () => {
	const ghost = view.trimAutoGainGhost(0.5, db(-6), 6);
	assert.ok(Math.abs(ghost - 0.5 * db(-6)) < 1e-9);
	assert.ok(view.trimAutoGainGhost(0.5, db(2), 9) > 0.5);
});

test('if the trim sits at centre with no auto adjustment but a ghost still shows then the ghost is broken', () => {
	assert.equal(view.trimAutoGainGhost(0.5, 1, 6), null);
	assert.equal(view.trimAutoGainGhost(0.5, db(0.01), 9), null);
	assert.equal(view.trimKnobPosition(0.5, 1, 6), 0.5);
});

test('if a non-positive auto gain factor is accepted silently then a broken gain hides', () => {
	assert.throws(() => view.trimAutoGainGhost(0.5, 0, 6), RangeError);
	assert.throws(() => view.trimKnobPosition(0.5, Number.NaN, 6), RangeError);
});

test('if the trim hover does not name the auto adjustment and both calibration numbers then the moved readout is lost', () => {
	const text = view.trimHoverDetail({
		trimDb: 'TRIM +3.0 dB',
		autoGainTitle:
			'Auto gain -3.2 dB to -9 LUFS (measured -5.8 LUFS). Click to set your own value.',
		redDbfs: -4,
		ceilingDbfs: null
	});
	assert.match(text, /^TRIM \+3\.0 dB\. Auto gain -3\.2 dB/);
	assert.match(text, /red anchor -4\.0 dBFS/);
	assert.match(text, /ceiling not captured/);
	assert.doesNotMatch(text, /Click to set/);
});

// Issue #10108: the knob position maths follow the TRIM range.
test('if the +6 dB range puts the auto gain ghost anywhere but trim times auto gain then the old law regressed', () => {
	const ag = db(-6);
	for (const t of [0, 0.1, 0.25, 0.5, 0.7, 0.9]) {
		assert.equal(view.trimKnobPosition(t, ag, 6), Math.min(1, t * ag));
	}
});

test('if the +9 dB range does not draw the ghost where its own law puts the gain then the ghost lies', () => {
	const law = (k) => (k <= 0.5 ? k * 2 : 10 ** (((k - 0.5) * 18) / 20));
	const ag = db(3);
	// Trim at centre plus 3 dB auto gain is +3 dB: a sixth of the way from centre to +9 dB.
	assert.ok(Math.abs(view.trimKnobPosition(0.5, ag, 9) - (0.5 + 3 / 18)) < 1e-12);
	for (const t of [0.1, 0.3, 0.5, 0.6, 0.7]) {
		const shown = view.trimKnobPosition(t, ag, 9);
		assert.ok(Math.abs(law(shown) - law(t) * ag) < 1e-9, `t=${t}`);
	}
});
