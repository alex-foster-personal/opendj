// [if] waveSeekValueText(83412, 296000) runs [then] it reads 1:23 of 4:56, [else stop]
// [if] the position is negative, NaN or past the duration [then] it is clamped into 0..duration first, never -0:01 or NaN, [else stop]
// [if] the duration is null (nothing loaded) [then] it reads no track loaded, [else stop]
import assert from 'node:assert/strict';
import { before, test } from 'node:test';

import { loadTypeScriptModule } from './load-typescript.mjs';

let aria;

before(async () => {
	aria = await loadTypeScriptModule('src/lib/components/rb/wave/wave-seek-aria.ts');
});

test('a position and a duration read as m:ss of m:ss', () => {
	assert.equal(aria.waveSeekValueText(83412, 296000), '1:23 of 4:56');
});

test('an out-of-range position is clamped before it is formatted', () => {
	assert.equal(aria.waveSeekValueText(-1000, 296000), '0:00 of 4:56');
	assert.equal(aria.waveSeekValueText(Number.NaN, 296000), '0:00 of 4:56');
	assert.equal(aria.waveSeekValueText(400000, 296000), '4:56 of 4:56');
	for (const text of [
		aria.waveSeekValueText(-1, 296000),
		aria.waveSeekValueText(Number.NaN, 296000)
	]) {
		assert.doesNotMatch(text, /-|NaN/);
	}
});

test('no duration reads as no track loaded', () => {
	assert.equal(aria.waveSeekValueText(0, null), 'no track loaded');
});
