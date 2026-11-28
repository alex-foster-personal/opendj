// requirement: COLORFX-16164
// TEST DOUBLE only; this covers exporter contracts and measurements, not production audio acceptance.
import assert from 'node:assert/strict';
import { spawnSync } from 'node:child_process';
import {
	existsSync,
	mkdirSync,
	mkdtempSync,
	readdirSync,
	readFileSync,
	rmSync,
	writeFileSync
} from 'node:fs';
import { tmpdir } from 'node:os';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { after, test } from 'node:test';

const SCRIPT_URL = new URL('../../../../../scripts/export-color-fx-pairs.mjs', import.meta.url);
const {
	exportColorFxPairs,
	validateManifestSchema,
	ManifestSchemaError,
	VetoError,
	CANONICAL_PAIRS,
	VARIANTS,
	BASE_OPTIONS,
	REAL_PATH_DEPENDENCIES,
	PAIR_COUNT,
	BPM,
	CLIP_BARS,
	LISTENING_MAX_SEC,
	wetToDryDb,
	spectralCentroid,
	resolveRealRenderer,
	UnavailableError
} = await import(SCRIPT_URL.href);

const SR = 12000;
const dirs = [];
const freshDir = () => {
	const directory = mkdtempSync(join(tmpdir(), 'color-fx-pairs-'));
	dirs.push(directory);
	return directory;
};
after(() => dirs.forEach((directory) => rmSync(directory, { recursive: true, force: true })));

const OPTION_KEYS = new Set(Object.keys(BASE_OPTIONS));
const requests = [];
const renderer = {
	id: 'test-double:color-fx',
	realPath: false,
	supportedOptions: () => OPTION_KEYS,
	async render(request) {
		requests.push(request);
		const out = request.input.map((channel) => new Float64Array(channel.length));
		const wet = request.input.map((channel) => new Float64Array(channel.length));
		const wetKey = request.effect === 'ECHO' ? 'echoWet' : 'spaceWet';
		const wetGain = (request.options[wetKey] ?? 0.8) * 0.2;
		for (let channel = 0; channel < 2; channel++) {
			for (let index = 0; index < request.input[channel].length; index++) {
				wet[channel][index] = request.input[channel][index] * wetGain;
				out[channel][index] = request.input[channel][index] + wet[channel][index];
			}
		}
		return { out, wet };
	}
};

let directory;
let manifest;
test('[if] the test renderer runs round 1 [then] all 16 neutral pairs cover both fixtures and every axis [else stop].', async () => {
	directory = freshDir();
	manifest = await exportColorFxPairs({
		outDir: directory,
		renderer,
		allowTestDouble: true,
		sampleRate: SR
	});
	assert.equal(manifest.family, 'color-fx');
	assert.equal(manifest.pairs.length, PAIR_COUNT);
	assert.equal(manifest.pairs.length, 16);
	assert.deepEqual(
		new Set(manifest.pairs.map((pair) => pair.meta.fixture)),
		new Set(['house-124', 'pad-124'])
	);
	assert.deepEqual(
		new Set(manifest.pairs.map((pair) => pair.meta.axis)),
		new Set(['wet-return', 'send-tone-dark', 'send-tone-bright'])
	);
	assert.equal(new Set(manifest.pairs.map((pair) => pair.meta.key)).size, 16);
	for (const pair of manifest.pairs) {
		assert.equal(pair.question, 'Which Color FX voicing sounds better?');
		assert.match(pair.id, /^p\d{2}$/);
		assert.equal(pair.a, `clips/${pair.id}-a.wav`);
		assert.equal(pair.b, `clips/${pair.id}-b.wav`);
		assert.equal(pair.meta.knob_events.at(-1).value, 0.5);
		assert.equal(pair.meta.knob_events.at(-1).sample, manifest.samples);
		assert.ok(pair.meta.proxies.a.positions.length >= 2);
		assert.equal(pair.meta.proxies.a.positions.length, pair.meta.proxies.b.positions.length);
		assert.ok(
			pair.meta.proxies.a.positions.every((position) => Number.isFinite(position.wet_centroid_hz))
		);
		const canonical = CANONICAL_PAIRS.find(
			(candidate) => pair.meta.key === `${candidate.key}:${pair.meta.fixture}`
		);
		assert.ok(canonical);
		assert.deepEqual(
			new Set([pair.meta.a_variant, pair.meta.b_variant]),
			new Set([canonical.a, canonical.b])
		);
		const changed = Object.keys(BASE_OPTIONS).filter(
			(key) => pair.meta.options.a[key] !== pair.meta.options.b[key]
		);
		assert.deepEqual(changed, [
			pair.meta.axis === 'wet-return'
				? pair.meta.effect === 'ECHO'
					? 'echoWet'
					: 'spaceWet'
				: pair.meta.axis === 'send-tone-dark'
					? 'darkHzFar'
					: 'brightHzFar'
		]);
	}
	assert.equal(readdirSync(join(directory, 'clips')).length, 32);
	assert.equal(manifest.fixtures[0].generator, '_house124');
	assert.equal(manifest.fixtures[1].generator, '_pad124');
	assert.equal(manifest.listening_seconds, manifest.preview_listening_seconds * 2);
	assert.equal(manifest.renderer.real_path, false);
	validateManifestSchema(manifest);
});

test('[if] a request is made [then] the renderer sees 124 BPM, production options and all measurement purposes [else stop].', () => {
	assert.ok(requests.length > 0);
	assert.ok(requests.every((request) => request.bpm === BPM));
	assert.ok(requests.every((request) => request.requestedFrames === request.input[0].length));
	assert.ok(requests.every((request) => request.sendClosingSample > 0));
	assert.ok(
		requests.every(
			(request) =>
				request.input.length === 2 && request.input[0].length >= request.sendClosingSample + 13 * SR
		)
	);
	assert.ok(
		requests.every(
			(request) =>
				request.knobEvents.at(-1).sample === request.sendClosingSample &&
				request.knobEvents.at(-1).value === 0.5
		)
	);
	assert.deepEqual(
		new Set(requests.map((request) => request.purpose)),
		new Set(['click-proxy', 'pink-proxy', 'tail-probe', 'listening-tail'])
	);
	assert.ok(
		requests
			.filter((request) => request.purpose === 'pink-proxy')
			.every((request) =>
				request.input[0].slice(request.sendClosingSample).every((sample) => sample === 0)
			)
	);
	for (const request of requests.filter((item) => item.axis === 'wet-return')) {
		const expected = request.effect === 'ECHO' ? 'echoWet' : 'spaceWet';
		assert.ok([0.6, 0.8, 1].includes(request.options[expected]));
	}
	assert.ok(requests.every((request) => request.options.echoDefaultBeats === 0.75));
});

test('[if] a pair is exported [then] each WAV is stereo 16-bit PCM at the requested rate and blind metadata follows it [else stop].', () => {
	const key = JSON.parse(readFileSync(join(directory, 'blind_key.json'), 'utf8'));
	assert.equal(key.seed, manifest.seed);
	assert.deepEqual(
		key.pairs.map((pair) => [pair.id, pair.a, pair.b]),
		manifest.pairs.map((pair) => [pair.id, pair.a, pair.b])
	);
	for (const pair of manifest.pairs) {
		for (const side of ['a', 'b']) {
			const wav = readFileSync(join(directory, pair[side]));
			assert.equal(wav.subarray(0, 4).toString(), 'RIFF');
			assert.equal(wav.subarray(8, 12).toString(), 'WAVE');
			assert.equal(wav.readUInt16LE(22), 2);
			assert.equal(wav.readUInt32LE(24), SR);
			assert.equal(wav.readUInt16LE(34), 16);
			assert.equal(wav.readUInt32LE(40), manifest.samples * 4);
			assert.equal(wav.length, 44 + manifest.samples * 4);
		}
	}
});

test('[if] the same seed is exported twice [then] manifest and WAV bytes are deterministic and a different seed changes assignment [else stop].', async () => {
	const secondDirectory = freshDir();
	const second = await exportColorFxPairs({
		outDir: secondDirectory,
		renderer,
		allowTestDouble: true,
		sampleRate: SR
	});
	assert.deepEqual(second, manifest);
	assert.deepEqual(
		readFileSync(join(directory, 'clips', 'p01-a.wav')),
		readFileSync(join(secondDirectory, 'clips', 'p01-a.wav'))
	);
	const thirdDirectory = freshDir();
	const third = await exportColorFxPairs({
		outDir: thirdDirectory,
		renderer,
		allowTestDouble: true,
		sampleRate: SR,
		seed: 0xdeadbeef
	});
	assert.notDeepEqual(
		third.pairs.map((pair) => [pair.id, pair.meta.key, pair.meta.a_variant]),
		manifest.pairs.map((pair) => [pair.id, pair.meta.key, pair.meta.a_variant])
	);
});

test('[if] a diagnostic has known wet and dry signals [then] the real proxy functions return finite numerical values [else stop].', () => {
	const dry = [new Float64Array(24000), new Float64Array(24000)];
	const wet = [new Float64Array(24000), new Float64Array(24000)];
	for (let index = 0; index < dry[0].length; index++) {
		dry[0][index] = 0.1;
		dry[1][index] = 0.1;
		wet[0][index] = 0.08;
		wet[1][index] = 0.08;
	}
	assert.ok(Math.abs(wetToDryDb(wet, dry, SR) - 20 * Math.log10(0.8)) < 0.001);
	const tone = [new Float64Array(24000), new Float64Array(24000)];
	for (let index = 0; index < tone[0].length; index++) {
		tone[0][index] = Math.sin((2 * Math.PI * 750 * index) / SR);
		tone[1][index] = tone[0][index];
	}
	assert.ok(Math.abs(spectralCentroid(tone, SR) - 750) < 2);
	assert.throws(
		() => wetToDryDb([new Float64Array(24000), new Float64Array(24000)], dry, SR),
		/wet-to-dry/
	);
	assert.throws(
		() => wetToDryDb(wet, [new Float64Array(24000), new Float64Array(24000)], SR),
		/wet-to-dry/
	);
	assert.throws(
		() => spectralCentroid([new Float64Array(24000), new Float64Array(24000)], SR),
		/spectral-centroid/
	);
});

test('[if] a manifest loses its proxy or pair contract [then] validation names the schema failure [else stop].', () => {
	assert.throws(
		() => validateManifestSchema({ ...manifest, family: 'echo' }),
		(error) => error instanceof ManifestSchemaError
	);
	const broken = structuredClone(manifest);
	delete broken.pairs[0].meta.proxies.a.positions[0].wet_centroid_hz;
	assert.throws(
		() => validateManifestSchema(broken),
		(error) => error instanceof ManifestSchemaError
	);
	const badBudget = structuredClone(manifest);
	badBudget.listening_seconds = -1;
	assert.throws(
		() => validateManifestSchema(badBudget),
		(error) => error instanceof ManifestSchemaError
	);
	const badKey = structuredClone(manifest);
	badKey.pairs[0].meta.a_variant = '1000';
	assert.throws(
		() => validateManifestSchema(badKey),
		(error) => error instanceof ManifestSchemaError
	);
});

test('[if] the renderer emits a NaN [then] export vetoes it without writing artifacts [else stop].', async () => {
	const badDirectory = freshDir();
	const badRenderer = {
		...renderer,
		async render(request) {
			const result = await renderer.render(request);
			if (request.purpose === 'listening-tail') result.out[0][0] = Number.NaN;
			return result;
		}
	};
	await assert.rejects(
		() =>
			exportColorFxPairs({
				outDir: badDirectory,
				renderer: badRenderer,
				allowTestDouble: true,
				sampleRate: SR
			}),
		(error) => error instanceof VetoError && error.veto === 'finite'
	);
	assert.equal(readdirSync(badDirectory).length, 0);
});

test('[if] a renderer emits a late repeat or malformed wet bus [then] the named veto fails before artifacts [else stop].', async () => {
	const lateDirectory = freshDir();
	const lateRenderer = {
		...renderer,
		async render(request) {
			const result = await renderer.render(request);
			if (request.purpose === 'listening-tail')
				result.out[1][request.sendClosingSample + 12 * SR + 1] = 0.001;
			return result;
		}
	};
	await assert.rejects(
		() =>
			exportColorFxPairs({
				outDir: lateDirectory,
				renderer: lateRenderer,
				allowTestDouble: true,
				sampleRate: SR
			}),
		(error) => error instanceof VetoError && error.veto === 'tail-decay' && Boolean(error.fixture)
	);
	assert.equal(readdirSync(lateDirectory).length, 0);
	const malformedDirectory = freshDir();
	const malformedRenderer = {
		...renderer,
		async render(request) {
			const result = await renderer.render(request);
			delete result.wet;
			return result;
		}
	};
	await assert.rejects(
		() =>
			exportColorFxPairs({
				outDir: malformedDirectory,
				renderer: malformedRenderer,
				allowTestDouble: true,
				sampleRate: SR
			}),
		(error) =>
			error instanceof VetoError && error.veto === 'renderer-contract' && Boolean(error.fixture)
	);
	assert.equal(readdirSync(malformedDirectory).length, 0);
});

test('[if] a renderer is not real or a destination is not empty [then] export refuses before rendering and preserves files [else stop].', async () => {
	const unapproved = freshDir();
	await assert.rejects(
		() => exportColorFxPairs({ outDir: unapproved, renderer }),
		/not a real-path renderer/
	);
	assert.equal(readdirSync(unapproved).length, 0);
	const occupied = freshDir();
	writeFileSync(join(occupied, 'sentinel'), 'keep');
	await assert.rejects(
		() => exportColorFxPairs({ outDir: occupied, renderer, allowTestDouble: true }),
		/not empty/
	);
	assert.equal(readFileSync(join(occupied, 'sentinel'), 'utf8'), 'keep');
});

test('[if] the CLI receives an invalid value or all resolver files are present [then] it reports a configuration error or remains unavailable [else stop].', () => {
	const missingValue = spawnSync(process.execPath, [fileURLToPath(SCRIPT_URL), '--out', '--seed'], {
		encoding: 'utf8',
		timeout: 5000
	});
	assert.equal(missingValue.status, 1);
	const unknown = spawnSync(process.execPath, [fileURLToPath(SCRIPT_URL), '--bogus', 'x'], {
		encoding: 'utf8',
		timeout: 5000
	});
	assert.equal(unknown.status, 1);
	const fakeRepo = freshDir();
	for (const dependency of REAL_PATH_DEPENDENCIES) {
		const path = join(fakeRepo, dependency.path);
		mkdirSync(dirname(path), { recursive: true });
		writeFileSync(path, '{}');
	}
	assert.throws(
		() => resolveRealRenderer(fakeRepo),
		(error) => error instanceof UnavailableError && error.missing.length === 0
	);
});

test('[if] the CLI has no real adapter [then] it exits 2, prints UNAVAILABLE and does not create output [else stop].', () => {
	const output = join(tmpdir(), `color-fx-cli-${process.pid}-${Date.now()}`);
	const result = spawnSync(process.execPath, [fileURLToPath(SCRIPT_URL), '--out', output], {
		encoding: 'utf8',
		timeout: 5000
	});
	assert.equal(result.status, 2);
	assert.match(result.stderr, /^\[UNAVAILABLE\]/);
	assert.equal(existsSync(output), false);
	assert.throws(
		() => resolveRealRenderer(freshDir()),
		(error) =>
			error instanceof UnavailableError && error.missing.length === REAL_PATH_DEPENDENCIES.length
	);
});
