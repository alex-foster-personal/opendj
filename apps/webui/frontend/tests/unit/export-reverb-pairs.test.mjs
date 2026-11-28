// requirement: FXVERB-16895
// TEST DOUBLE only; calibration uses the shipped SPACE convolver and FDN via #9774.
import assert from 'node:assert/strict';
import { spawnSync } from 'node:child_process';
import { existsSync, mkdtempSync, readFileSync, readdirSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { after, before, test } from 'node:test';

const SCRIPT_URL = new URL('../../../../../scripts/fx/export-reverb-pairs.mjs', import.meta.url);
const {
	exportReverbPairs,
	validateManifestSchema,
	canonicalPairs,
	ManifestSchemaError,
	UnavailableError,
	VetoError,
	resolveRealRenderer,
	PAIR_COUNT,
	RT60_LADDER_SEC,
	WET_LADDER_DB,
	ENGINE_RT60_SEC,
	DEFAULT_SEED,
	REAL_PATH_DEPENDENCIES,
	LUFS_MATCH_MAX_DB,
	LISTENING_MAX_SEC
} = await import(SCRIPT_URL.href);

const SR = 8000;
const CLIP_SEC = 2;
const FIXTURE = ['piano'];
const OPTION_KEYS = new Set(['engine', 'spaceSeconds', 'wetDb']);
const COMB_MS = { convolver: [29.7, 37.1, 41.1, 43.7], fdn: [31.3, 35.9, 39.7, 45.1] };

/** A feedback comb bank whose 60 dB decay is options.spaceSeconds, wet scaled by options.wetDb. */
const testDouble = (poke = null) => ({
	id: 'test-double:reverb',
	realPath: false,
	supportedOptions: () => OPTION_KEYS,
	async render({ input, sampleRate, options, output }) {
		const wetLin = 10 ** (options.wetDb / 20);
		const out = input.map((ch, c) => {
			const wet = new Float64Array(ch.length);
			for (const ms of COMB_MS[options.engine]) {
				const d = Math.round(((ms + 1.3 * c) / 1000) * sampleRate);
				const g = 10 ** ((-3 * d) / (options.spaceSeconds * sampleRate));
				const k = Math.sqrt(1 - g * g) / 2;
				const line = new Float64Array(ch.length);
				for (let i = 0; i < ch.length; i++) {
					line[i] = k * ch[i] + (i >= d ? g * line[i - d] : 0);
					wet[i] += line[i] * wetLin;
				}
			}
			return output === 'wet' ? wet : Float64Array.from(ch, (x, i) => 0.5 * (x + wet[i]));
		});
		if (poke !== null) out[0][0] = poke;
		return out;
	}
});

const dirs = [];
const freshDir = () => {
	const d = mkdtempSync(join(tmpdir(), 'reverb-pairs-'));
	dirs.push(d);
	return d;
};
after(() => dirs.forEach((d) => rmSync(d, { recursive: true, force: true })));

const OPTS = {
	sampleRate: SR,
	clipSec: CLIP_SEC,
	fixtures: FIXTURE,
	renderer: testDouble(),
	allowTestDouble: true
};
const ONE_FIXTURE_PAIRS = canonicalPairs(FIXTURE).length;
let outDir;
let manifest;
before(async () => {
	outDir = freshDir();
	manifest = await exportReverbPairs({ outDir, ...OPTS });
});
const runCli = (args) =>
	spawnSync(process.execPath, [fileURLToPath(SCRIPT_URL), ...args], { encoding: 'utf8' });

test('[if] one fixture misses 3 rt60, 3 wet or 2 engine pairs on the issue ladders [then] the maintainer rates the wrong set, [else stop].', () => {
	const counts = { rt60: 0, wet: 0, engine: 0 };
	for (const p of manifest.pairs) counts[p.meta.axis]++;
	assert.deepEqual(counts, { rt60: 3, wet: 3, engine: 2 });
	assert.equal(ONE_FIXTURE_PAIRS, 8);
	assert.equal(PAIR_COUNT, 24);
	assert.deepEqual([...RT60_LADDER_SEC], [1.2, 2.6, 4, 6]);
	assert.deepEqual([...WET_LADDER_DB], [-12, -9, -6, -3]);
	assert.equal(ENGINE_RT60_SEC, 2.6);
	for (const p of manifest.pairs.filter((x) => x.meta.axis === 'engine')) {
		assert.deepEqual(
			new Set([p.meta.options.a.engine, p.meta.options.b.engine]),
			new Set(['convolver', 'fdn'])
		);
		assert.equal(p.meta.options.a.spaceSeconds, 2.6);
	}
	assert.deepEqual(manifest.fixtures, [{ name: 'piano', source: 'synthesized', peak_dbfs: -1 }]);
	assert.equal(readdirSync(join(outDir, 'clips')).length, 2 * ONE_FIXTURE_PAIRS);
	for (const p of manifest.pairs)
		assert.ok(!`${p.id}${p.a}${p.b}${p.question}`.includes(p.meta.a_variant));
});

test('[if] the manifest shape breaks or a clip lacks measured RT60 and LUFS within 0.5 LU [then] the page cannot load it, [else stop].', () => {
	validateManifestSchema(manifest, ONE_FIXTURE_PAIRS);
	for (const p of manifest.pairs) {
		const m = p.meta;
		for (const s of [m.rt60_a_s, m.rt60_b_s]) assert.ok(Number.isFinite(s) && s > 0, p.id);
		for (const l of [m.lufs_a, m.lufs_b]) assert.ok(Number.isFinite(l), p.id);
		assert.ok(m.lufs_delta_db <= LUFS_MATCH_MAX_DB, p.id);
		for (const rel of [p.a, p.b]) {
			const wav = readFileSync(join(outDir, rel));
			assert.equal(wav.readUInt32LE(40) / 4, SR * CLIP_SEC);
			assert.equal(wav.readUInt16LE(22), 2);
		}
	}
	const rt60 = new Map();
	const wet = new Map();
	for (const { meta: m } of manifest.pairs) {
		rt60.set(m.a_variant, m.rt60_a_s).set(m.b_variant, m.rt60_b_s);
		wet.set(m.a_variant, m.wet_re_dry_db.a).set(m.b_variant, m.wet_re_dry_db.b);
	}
	assert.ok(rt60.get('1.2s') < rt60.get('6s'), `${rt60.get('1.2s')} vs ${rt60.get('6s')}`);
	assert.ok(wet.get('-12dB') < wet.get('-3dB'));
	assert.ok(manifest.listening_seconds <= LISTENING_MAX_SEC);
	assert.throws(
		() =>
			validateManifestSchema({ ...manifest, pairs: manifest.pairs.slice(1) }, ONE_FIXTURE_PAIRS),
		(err) => err instanceof ManifestSchemaError && err.name === 'ManifestSchemaError'
	);
});

test('[if] side order is not seeded or blind_key sits in the manifest [then] ratings leak or cannot map, [else stop].', async () => {
	const key = JSON.parse(readFileSync(join(outDir, 'blind_key.json'), 'utf8'));
	assert.equal(key.seed, DEFAULT_SEED);
	assert.equal(manifest.seed, DEFAULT_SEED);
	assert.deepEqual(manifest.hidden_fields, ['meta']);
	assert.ok(!('blind_key' in manifest));
	for (const p of manifest.pairs)
		assert.deepEqual(
			key.pairs.find((k) => k.id === p.id),
			{ id: p.id, a_variant: p.meta.a_variant, b_variant: p.meta.b_variant, a: p.a, b: p.b }
		);
	const again = await exportReverbPairs({ outDir: freshDir(), ...OPTS });
	assert.deepEqual(again, manifest);
	const other = await exportReverbPairs({ outDir: freshDir(), ...OPTS, seed: 0xdeadbeef });
	assert.ok(
		other.pairs.some(
			(p, i) =>
				p.meta.key !== manifest.pairs[i].meta.key ||
				p.meta.a_variant !== manifest.pairs[i].meta.a_variant
		)
	);
});

test('[if] a clipped, NaN or subnormal render is written [then] a broken clip reaches the page, [else stop].', async () => {
	for (const [poke, veto] of [
		[1.5, 'peak'],
		[NaN, 'finite'],
		[1e-40, 'subnormal']
	]) {
		const dir = freshDir();
		await assert.rejects(
			() => exportReverbPairs({ outDir: dir, ...OPTS, renderer: testDouble(poke) }),
			(err) => err instanceof VetoError && err.veto === veto
		);
		assert.equal(existsSync(join(dir, 'pairs.json')), false);
	}
});

test('[if] no real render path passes unnamed [then] a test-double round ships, [else stop].', () => {
	assert.throws(
		() => resolveRealRenderer(freshDir()),
		(err) => err instanceof UnavailableError && err.missing.length === REAL_PATH_DEPENDENCIES.length
	);
	const probe = join(tmpdir(), `reverb-cli-${process.pid}-${Date.now()}`);
	const unavail = runCli(['--out', probe]);
	assert.equal(unavail.status, 2);
	// The #9776 page schema is present with every other dependency; the harness adapter is not.
	assert.match(unavail.stderr, /^\[UNAVAILABLE\].*no harness adapter/);
	assert.match(unavail.stdout, /listening time 192 s for 24 pairs/);
	assert.equal(existsSync(probe), false);
	assert.equal(runCli([]).status, 1);
});
