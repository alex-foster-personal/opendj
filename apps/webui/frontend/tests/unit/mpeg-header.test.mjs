import assert from 'node:assert/strict';
import { before, test } from 'node:test';

import { loadTypeScriptModule } from './load-typescript.mjs';

let header;

before(async () => {
	header = await loadTypeScriptModule('src/lib/player/decode/mpeg-header.ts');
});

/** Build a minimal MPEG-1 Layer III frame header at `rate`. */
function mpeg1Frame(rate, { length = 64 } = {}) {
	const rates = [44100, 48000, 32000];
	const idx = rates.indexOf(rate);
	assert.ok(idx >= 0, `unsupported MPEG-1 rate ${rate}`);
	const out = new Uint8Array(length);
	out[0] = 0xff;
	out[1] = 0xfb;
	out[2] = (idx << 2) & 0x0c;
	return out.buffer;
}

function mpeg2Frame(rate, { length = 64 } = {}) {
	const rates = [22050, 24000, 16000];
	const idx = rates.indexOf(rate);
	assert.ok(idx >= 0, `unsupported MPEG-2 rate ${rate}`);
	const out = new Uint8Array(length);
	out[0] = 0xff;
	out[1] = 0xf3;
	out[2] = (idx << 2) & 0x0c;
	return out.buffer;
}

function mpeg25Frame(rate, { length = 64 } = {}) {
	const rates = [11025, 12000, 8000];
	const idx = rates.indexOf(rate);
	assert.ok(idx >= 0, `unsupported MPEG-2.5 rate ${rate}`);
	const out = new Uint8Array(length);
	out[0] = 0xff;
	out[1] = 0xe3;
	out[2] = (idx << 2) & 0x0c;
	return out.buffer;
}

function id3Prefixed(frame) {
	const tag = new Uint8Array(10 + frame.byteLength);
	tag.set([0x49, 0x44, 0x33, 0x03, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00], 0);
	tag.set(new Uint8Array(frame), 10);
	return tag.buffer;
}

//-----------------------------------------------------------------------------

test('the container is sniffed from frame sync, not assumed', () => {
	assert.equal(header.isMpegContainer(mpeg1Frame(44100)), true);
	assert.equal(header.isMpegContainer(new Uint8Array([0x66, 0x4c, 0x61, 0x43]).buffer), false);
	assert.equal(header.isMpegContainer(new Uint8Array([0xff]).buffer), false);
	assert.equal(header.isMpegContainer(new ArrayBuffer(0)), false);
});

test('ID3-prefixed frames are still MPEG', () => {
	assert.equal(header.isMpegContainer(id3Prefixed(mpeg1Frame(44100))), true);
});

test('the sample rate comes from the MPEG header at every rate that ships', () => {
	for (const rate of [44100, 48000, 32000]) {
		assert.equal(header.mpegStreamSampleRate(mpeg1Frame(rate)), rate, `MPEG-1 ${rate}`);
	}
	for (const rate of [22050, 24000, 16000]) {
		assert.equal(header.mpegStreamSampleRate(mpeg2Frame(rate)), rate, `MPEG-2 ${rate}`);
	}
	for (const rate of [11025, 12000, 8000]) {
		assert.equal(header.mpegStreamSampleRate(mpeg25Frame(rate)), rate, `MPEG-2.5 ${rate}`);
	}
});

test('bytes that do not say report null, never a guessed number', () => {
	assert.equal(header.mpegStreamSampleRate(new Uint8Array([0x4f, 0x67, 0x67, 0x53]).buffer), null);
	assert.equal(header.mpegStreamSampleRate(mpeg1Frame(44100, { length: 3 })), null, 'truncated');
	const reserved = mpeg1Frame(44100);
	const view = new Uint8Array(reserved);
	view[2] = (view[2] & ~0x0c) | 0x0c;
	assert.equal(header.mpegStreamSampleRate(reserved), null, 'reserved rate index');
});

//----------------------------------------------------------------- ID3v2 edges

/** An ID3v2.4 tag: 10-byte header with a synchsafe `size`, `size` body bytes
 * (never a sync pair), the 10-byte "3DI" footer when `withFooter`, then `rest`.
 * `footerFlag` sets header flag bit 0x10 independently of `withFooter`. */
function id3Tag({
	size = 20,
	footerFlag = false,
	withFooter = footerFlag,
	rest = new Uint8Array(0)
} = {}) {
	const header = [0x49, 0x44, 0x33, 0x04, 0x00, footerFlag ? 0x10 : 0x00];
	header.push((size >> 21) & 0x7f, (size >> 14) & 0x7f, (size >> 7) & 0x7f, size & 0x7f);
	const body = new Uint8Array(size).fill(0x20);
	const footer = withFooter ? [0x33, 0x44, 0x49, 0x04, 0x00, 0x10, ...header.slice(6)] : [];
	const out = new Uint8Array(header.length + size + footer.length + rest.length);
	out.set(header, 0);
	out.set(body, header.length);
	out.set(footer, header.length + size);
	out.set(rest, header.length + size + footer.length);
	return out;
}

test('an ID3v2 footer is skipped before the first frame, and only when flagged', () => {
	const frame = new Uint8Array(mpeg1Frame(48000));
	const flagged = id3Tag({ footerFlag: true, rest: frame }).buffer;
	assert.equal(header.isMpegContainer(flagged), true);
	assert.equal(header.mpegStreamSampleRate(flagged), 48000);
	// Same bytes, flag cleared: the footer itself sits where a frame must start.
	const unflagged = id3Tag({ footerFlag: false, withFooter: true, rest: frame }).buffer;
	assert.equal(header.isMpegContainer(unflagged), false);
	assert.equal(header.mpegStreamSampleRate(unflagged), null);
});

test('a tag that ends at the buffer end reads as no frame, without throwing', () => {
	const exact = id3Tag({ size: 20 }).buffer;
	assert.equal(exact.byteLength, 30);
	assert.equal(header.isMpegContainer(exact), false);
	assert.equal(header.mpegStreamSampleRate(exact), null);
});

test('a declared footer that runs past the buffer end reads as no frame, without throwing', () => {
	const full = id3Tag({ footerFlag: true });
	const truncated = full.slice(0, full.length - 4).buffer;
	assert.equal(header.isMpegContainer(truncated), false);
	assert.equal(header.mpegStreamSampleRate(truncated), null);
});

test('a sync pair later than right after the tag is not looked for', () => {
	const rest = new Uint8Array(64).fill(0x00);
	rest.set([0xff, 0xfb, 0x90, 0x00], 16);
	const tagThenGarbage = id3Tag({ rest }).buffer;
	assert.equal(header.isMpegContainer(tagThenGarbage), false);
	assert.equal(header.mpegStreamSampleRate(tagThenGarbage), null);
});
