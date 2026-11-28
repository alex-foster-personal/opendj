import assert from 'node:assert/strict';
import { before, test } from 'node:test';

import { loadTypeScriptModule } from './load-typescript.mjs';

// #15614: headers the stem sniff does not support read as unknown, never as a guessed rate.

let header;

before(async () => {
	header = await loadTypeScriptModule('src/lib/player/decode/mpeg-header.ts');
});

/** A 64-byte buffer opening with sync, `versionBits`, `layerBits` and rate index 0. */
function frame(versionBits, layerBits) {
	const out = new Uint8Array(64);
	out[0] = 0xff;
	out[1] = 0xe0 | (versionBits << 3) | (layerBits << 1) | 0x01;
	out[2] = 0x00;
	return out.buffer;
}

test('reserved version bits (01) read as unknown', () => {
	assert.equal(header.mpegStreamSampleRate(frame(0b01, 0b01)), null);
});

test('Layer I (11) and Layer II (10) read as unknown with a valid rate index', () => {
	assert.equal(header.mpegStreamSampleRate(frame(0b11, 0b11)), null);
	assert.equal(header.mpegStreamSampleRate(frame(0b11, 0b10)), null);
});

test('control: MPEG-1 Layer III at rate index 0 is 44100', () => {
	assert.equal(header.mpegStreamSampleRate(frame(0b11, 0b01)), 44100);
});

test('ID3 plus fewer than 7 more bytes is not MPEG and has no rate, without throwing', () => {
	for (let extra = 0; extra < 7; extra += 1) {
		const bytes = new Uint8Array(3 + extra);
		bytes.set([0x49, 0x44, 0x33]);
		bytes.fill(0xff, 3);
		assert.equal(header.isMpegContainer(bytes.buffer), false, `ID3 + ${extra} bytes`);
		assert.equal(header.mpegStreamSampleRate(bytes.buffer), null, `ID3 + ${extra} bytes`);
	}
});
