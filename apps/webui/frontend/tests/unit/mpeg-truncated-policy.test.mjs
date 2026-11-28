import assert from 'node:assert/strict';
import { before, beforeEach, test } from 'node:test';

import { loadTypeScriptModule } from './load-typescript.mjs';

/**
 * #15624: MPEG bytes whose header is cut short, or that name the reserved
 * sample-rate index, read as an unknown rate and never reach a worker decode
 * or settle an MPEG lane.
 *
 * The fake context, decoder, fallback and `withMpegRung` setup are copied
 * from flac-stem-decode.test.mjs (that file is past 1600 lines).
 */

let header;
let decode;

before(async () => {
	header = await loadTypeScriptModule('src/lib/player/decode/mpeg-header.ts');
	decode = await loadTypeScriptModule('tests/live/stem-decode-harness-entry.ts');
});

beforeEach(() => {
	decode.stemDecodeSession.resetPool();
	decode.stemDecodeSession.resetLane();
});

const PARTS = ['vocals', 'drums', 'bass', 'other'];

/** Sync plus three bytes: the four-byte frame header is cut short. */
const truncated = () => new Uint8Array([0xff, 0xfb, 0x90]).buffer;

/** A full MPEG-1 Layer III header whose rate index is the reserved `11`. */
function reservedRate() {
	const out = new Uint8Array(64);
	out.set([0xff, 0xfb, 0x0c, 0x00], 0);
	return out.buffer;
}

function withMpegRung(testFn) {
	return async (t) => {
		decode.stemDecodeSession.setMpegRungShipped(true);
		try {
			await testFn(t);
		} finally {
			decode.stemDecodeSession.setMpegRungShipped(false);
		}
	};
}

/** An AudioContext stand-in: only the two members the module actually uses. */
function fakeContext(sampleRate = 44100) {
	return {
		sampleRate,
		createBuffer(channels, frames, rate) {
			return { numberOfChannels: channels, length: frames, sampleRate: rate, copyToChannel() {} };
		}
	};
}

/** A decoder factory that counts what it made. */
function fakeDecoderFactory() {
	const state = { made: 0 };
	const factory = () => {
		state.made += 1;
		return {
			ready: Promise.resolve(),
			async decodeFile() {
				return {
					channelData: [new Float32Array(128), new Float32Array(128)],
					samplesDecoded: 128,
					sampleRate: 44100
				};
			},
			async reset() {},
			free() {}
		};
	};
	return { factory, state };
}

function countingFallback() {
	const calls = [];
	return {
		calls,
		fn: async (bytes) => {
			calls.push(bytes.byteLength);
			return { fallback: true, numberOfChannels: 2, length: 99, sampleRate: 44100 };
		}
	};
}

test('a header cut short and a reserved rate index both read as an unknown rate', () => {
	assert.equal(header.mpegStreamSampleRate(truncated()), null);
	assert.equal(header.mpegStreamSampleRate(reservedRate()), null);
	// Control: the same header at rate index 0 does disclose its rate.
	const index0 = new Uint8Array(reservedRate());
	index0[2] = 0x00;
	assert.equal(header.mpegStreamSampleRate(index0.buffer), 44100);
});

for (const [name, bytes] of [
	['truncated', truncated],
	['reserved-rate', reservedRate]
]) {
	test(
		`a four-part ${name} MPEG bundle decodes on the main thread and settles no MPEG lane`,
		withMpegRung(async () => {
			const { factory, state } = fakeDecoderFactory();
			const fallback = countingFallback();
			const bundle = Object.fromEntries(PARTS.map((part) => [part, bytes()]));
			const result = await decode.decodeStemParts(fakeContext(), bundle, PARTS, {
				makeDecoder: factory,
				decodeFallback: fallback.fn
			});
			assert.equal(state.made, 0, 'no worker decode may start');
			assert.equal(fallback.calls.length, PARTS.length);
			assert.ok(
				result.reports.every((r) => !r.viaWorker && r.refusal !== null),
				JSON.stringify(result.reports)
			);
			assert.equal(decode.stemDecodeSession.lane(PARTS.length, 'mpeg'), null);
		})
	);
}
