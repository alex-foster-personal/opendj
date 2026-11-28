// Sandbox replay (src/sandbox/replay.ts) and recorder (scripts/record-sandbox-fixtures.mjs)
// honor the whole recorded exchange: the request's query, the response's content type,
// and only representations the replay can reproduce. Each guard has a control in the
// opposite direction, so an over-correction (rejecting the recorded query itself, or
// refusing HEAD) is caught as surely as the original defect.
import assert from 'node:assert/strict';
import { spawnSync } from 'node:child_process';
import { createHash } from 'node:crypto';
import { existsSync, mkdirSync, mkdtempSync, readFileSync, readdirSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { test } from 'node:test';
import { getResponse } from 'msw';

import { checkRecordedSet, queryMismatch, replayRecording, takeReplayDrift } from '../../src/sandbox/replay.ts';
import { sha256Hex } from '../../src/sandbox/sha256.ts';
import { checkProvenance, recordedBody, writeRecordedSet } from '../../scripts/record-sandbox-fixtures.mjs';

const RECORDED = new URL('../../src/sandbox/recorded/', import.meta.url);
const ORIGIN = 'http://sandbox.test';

function load(name) {
	return JSON.parse(readFileSync(new URL(`${name}.json`, RECORDED), 'utf8'));
}

async function serve(rec, url, method = rec.request.method) {
	const response = await getResponse([replayRecording(rec)], new Request(url, { method }), {
		baseUrl: ORIGIN
	});
	assert.ok(response, `no handler answered ${method} ${url}`);
	return response;
}

const WORDS = load('lyrics-words-vocal-track');
const HEAD = load('audio-head-vocal-track');

test('fixture under test really records a query (control for the query tests)', () => {
	assert.deepEqual(WORDS.request.query, { include: 'lines' });
});

test('replay answers the recorded query with the recorded body, status and content type', async () => {
	const response = await serve(WORDS, `${ORIGIN}${WORDS.request.path}?include=lines`);
	assert.equal(response.status, WORDS.response.status);
	assert.equal(response.headers.get('content-type'), WORDS.response.content_type);
	assert.deepEqual(await response.json(), WORDS.response.body);
});

test('replay fails loudly when the request drops the recorded query', async () => {
	const response = await serve(WORDS, `${ORIGIN}${WORDS.request.path}`);
	assert.equal(response.status, 500);
	const { detail } = await response.json();
	assert.equal(detail.code, 'sandbox_replay_mismatch');
	assert.match(detail.message, /expected \{"include":"lines"\}, got \{\}/);
	assert.match(detail.message, /lyrics-words-vocal-track/);
});

test('replay fails on a changed value or an extra parameter', async () => {
	for (const search of [
		'?include=words',
		'?include=lines&limit=5',
		'?include=lines&include=lines'
	]) {
		const response = await serve(WORDS, `${ORIGIN}${WORDS.request.path}${search}`);
		assert.equal(response.status, 500, search);
	}
});

test('query drift is queued for the story to fail on, and an exact match queues nothing', async () => {
	takeReplayDrift();
	await serve(WORDS, `${ORIGIN}${WORDS.request.path}?include=lines`);
	assert.deepEqual(takeReplayDrift(), []);
	await serve(WORDS, `${ORIGIN}${WORDS.request.path}`);
	const drifted = takeReplayDrift();
	assert.equal(drifted.length, 1);
	assert.match(drifted[0], /lyrics-words-vocal-track.*expected \{"include":"lines"\}, got \{\}/);
	assert.deepEqual(takeReplayDrift(), [], 'taking the list clears it');
});

test('a recording with no query rejects a request that adds one', async () => {
	assert.deepEqual(HEAD.request.query, {});
	const response = await serve(HEAD, `${ORIGIN}${HEAD.request.path}?include=lines`);
	assert.equal(response.status, 500);
});

test('queryMismatch is order-insensitive and null only on an exact match', () => {
	assert.equal(queryMismatch({ a: '1', b: '2' }, new URLSearchParams('b=2&a=1')), null);
	assert.notEqual(queryMismatch({ a: '1', b: '2' }, new URLSearchParams('a=1')), null);
	assert.notEqual(queryMismatch({}, new URLSearchParams('a=1')), null);
	assert.equal(queryMismatch({}, new URLSearchParams('')), null);
});

test('a bodiless HEAD replay keeps its recorded content type', async () => {
	assert.equal(HEAD.response.body, null);
	assert.equal(HEAD.response.content_type, 'audio/wav');
	const response = await serve(HEAD, `${ORIGIN}${HEAD.request.path}`);
	assert.equal(response.status, 200);
	assert.equal(response.headers.get('content-type'), 'audio/wav');
	assert.equal(await response.text(), '');
});

test('every committed recording replays with its own content type', async () => {
	const names = readdirSync(RECORDED).filter((f) => f.endsWith('.json'));
	assert.ok(names.length > 0, 'no recorded fixtures found');
	for (const file of names) {
		const rec = load(file.replace(/\.json$/, ''));
		const search = new URLSearchParams(rec.request.query).toString();
		const response = await serve(rec, `${ORIGIN}${rec.request.path}${search ? `?${search}` : ''}`);
		assert.equal(response.status, rec.response.status, file);
		assert.equal(response.headers.get('content-type'), rec.response.content_type, file);
	}
});

test('recorder refuses a non-JSON body for a request that has one', () => {
	assert.throws(
		() =>
			recordedBody({
				name: 'x',
				method: 'GET',
				contentType: 'audio/wav',
				text: 'RIFF'
			}),
		/content-type "audio\/wav", not application\/json/
	);
	assert.throws(
		() => recordedBody({ name: 'x', method: 'GET', contentType: null, text: '' }),
		/content-type null/
	);
});

test('recorder keeps HEAD (bodiless) and JSON bodies', () => {
	assert.equal(
		recordedBody({
			name: 'x',
			method: 'HEAD',
			contentType: 'audio/wav',
			text: ''
		}),
		null
	);
	assert.deepEqual(
		recordedBody({
			name: 'x',
			method: 'GET',
			contentType: 'application/json; charset=utf-8',
			text: '{"a":1}'
		}),
		{ a: 1 }
	);
});

// The committed captures came from the lyrics-words builder, so a manifest
// naming their tracks and first line accepts them; each mutation below is a
// daemon serving some other library, and must be refused.
const CAPTURED = readdirSync(RECORDED)
	.filter((file) => file.endsWith('.json'))
	.map((file) => JSON.parse(readFileSync(new URL(file, RECORDED), 'utf8')));
// The builder manifest the recorder verified them against, committed byte for
// byte beside them.
const MANIFEST_URL = new URL('../../src/sandbox/recorded-manifest.json', import.meta.url);
const MANIFEST = JSON.parse(readFileSync(MANIFEST_URL, 'utf8'));
const sha256Of = (url) => createHash('sha256').update(readFileSync(url)).digest('hex');

test('every capture names the committed manifest and the current builder by hash', () => {
	const manifestSha = sha256Of(MANIFEST_URL);
	const builderSha = sha256Of(new URL('../e2e/support/lyrics_words_fixture.py', import.meta.url));
	assert.equal(CAPTURED.length, 5);
	for (const rec of CAPTURED) {
		assert.equal(rec.provenance?.manifest_sha256, manifestSha, `${rec.name} was recorded against another manifest`);
		// A builder edit since the capture fails here: re-record the set.
		assert.equal(rec.provenance?.library_sha256, builderSha, `${rec.name} predates the current lyrics_words_fixture.py; re-record`);
	}
	assert.equal(WORDS.response.body.lines[0].text, MANIFEST.words_first_line);
});

test('recorder accepts captures from the library its manifest names', () => {
	assert.equal(CAPTURED.length, 5);
	checkProvenance({ manifest: MANIFEST, captured: CAPTURED });
});

test('recorder refuses captures that do not match the manifest', () => {
	assert.throws(() => checkProvenance({ manifest: {}, captured: CAPTURED }), /manifest has no words_stable_id/);
	assert.throws(
		() => checkProvenance({ manifest: { ...MANIFEST, wordless_stable_id: '0'.repeat(40) }, captured: CAPTURED }),
		/targets no track the manifest names/
	);
	assert.throws(
		() => checkProvenance({ manifest: { ...MANIFEST, words_first_line: 'some other song' }, captured: CAPTURED }),
		/is not the manifest's "some other song"/
	);
	// Every route for the wordless track answering 404 is a daemon that does
	// not hold it.
	const notServed = CAPTURED.map((out) =>
		out.request.path.includes(MANIFEST.wordless_stable_id) ? { ...out, response: { ...out.response, status: 404 } } : out
	);
	assert.throws(
		() => checkProvenance({ manifest: MANIFEST, captured: notServed }),
		/answered 404, not 2xx; the daemon is not serving this library/
	);
	// The audio probe answering 200 must not vouch for lyrics routes that
	// failed: each captured route is held to 2xx on its own.
	const lyricsDown = CAPTURED.map((out) =>
		out.request.path.includes(`${MANIFEST.wordless_stable_id}/lyrics`) ? { ...out, response: { ...out.response, status: 404 } } : out
	);
	assert.ok(lyricsDown.some((out) => out.request.path.includes(MANIFEST.wordless_stable_id) && out.response.status === 200), 'control: the audio probe still answers 200');
	assert.throws(() => checkProvenance({ manifest: MANIFEST, captured: lyricsDown }), /lyrics-(words|lines)-wordless-track: GET .* answered 404, not 2xx/);
	const otherCache = { ...MANIFEST, line_cache_first_line: 'a different cached line' };
	assert.throws(() => checkProvenance({ manifest: otherCache, captured: CAPTURED }), /lyrics-lines-wordless-track: first cached line .* is not the manifest's "a different cached line"/);
	const wordful = CAPTURED.map((out) =>
		out.name === 'lyrics-words-wordless-track' ? { ...out, response: { ...out.response, body: { ...out.response.body, words: [{ text: 'hi' }] } } } : out
	);
	assert.throws(() => checkProvenance({ manifest: MANIFEST, captured: wordful }), /the wordless track answered .* for words/);
	const withBody = (name, edit) =>
		CAPTURED.map((out) => (out.name === name ? { ...out, response: { ...out.response, body: edit(structuredClone(out.response.body)) } } : out));
	// The words payload is checked whole: dropped words, a dropped line, a
	// verdict counting other data, or a non-vocal verdict each fail.
	for (const [edit, why] of [
		[(b) => ({ ...b, words: b.words.slice(1) }), /words is 39, the manifest's is 40/],
		[(b) => ({ ...b, lines: b.lines.slice(0, -1) }), /lines is 6, the manifest's is 7/],
		[(b) => ({ ...b, verdict: { ...b.verdict, n_words: 41 } }), /verdict\.n_words is 41/],
		[(b) => ({ ...b, verdict: { ...b.verdict, verdict: 'instrumental' } }), /verdict "instrumental" is not "vocal"/]
	]) {
		assert.throws(() => checkProvenance({ manifest: MANIFEST, captured: withBody('lyrics-words-vocal-track', edit) }), why);
	}
	// The line cache is checked whole too: a changed later line or source fails.
	assert.throws(
		() => checkProvenance({ manifest: MANIFEST, captured: withBody('lyrics-lines-wordless-track', (b) => ({ ...b, lines: b.lines.slice(0, 2) })) }),
		/cached lines .* are not the manifest's/
	);
	assert.throws(
		() => checkProvenance({ manifest: MANIFEST, captured: withBody('lyrics-lines-wordless-track', (b) => ({ ...b, source: 'musixmatch' })) }),
		/source "musixmatch" is not the manifest's "e2e-fixture:line-cache"/
	);
	const noLines = CAPTURED.map((out) =>
		out.name === 'lyrics-words-vocal-track' ? { ...out, response: { ...out.response, body: { ...out.response.body, lines: undefined } } } : out
	);
	assert.throws(() => checkProvenance({ manifest: MANIFEST, captured: noLines }), /answered without lines/);
});

// Every committed capture is pinned by its bytes, so a hand edit or a file
// added without the recorder fails here; the loader refuses an unpinned file.
const PINS = JSON.parse(readFileSync(new URL('../../src/sandbox/recorded-checksums.json', import.meta.url), 'utf8'));
const RAW = Object.fromEntries(
	readdirSync(RECORDED)
		.filter((file) => file.endsWith('.json'))
		.map((file) => [`./recorded/${file}`, readFileSync(new URL(file, RECORDED), 'utf8')])
);

const BUILDER = 'tests/e2e/support/lyrics_words_fixture.py';
const EXPECTED = {
	manifest_sha256: sha256Of(MANIFEST_URL),
	builders: { [BUILDER]: sha256Of(new URL(`../../${BUILDER}`, import.meta.url)) },
	listed: JSON.parse(readFileSync(new URL('../../src/sandbox/recordings.json', import.meta.url), 'utf8')).recordings.map((r) => r.name)
};

test('every recorded fixture matches its pinned sha256', () => {
	const names = readdirSync(RECORDED).filter((file) => file.endsWith('.json'));
	assert.deepEqual(Object.keys(PINS.files).sort(), names.sort());
	for (const name of names) {
		const sha = createHash('sha256').update(readFileSync(new URL(name, RECORDED))).digest('hex');
		assert.equal(sha, PINS.files[name].sha256, `${name} changed without the recorder re-pinning it`);
	}
	assert.equal(Object.keys(checkRecordedSet(RAW, PINS, EXPECTED)).length, names.length);
});

test('the loader\'s sha256 agrees with node:crypto on every fixture and on edge lengths', () => {
	for (const text of [...Object.values(RAW), '', 'abc', 'a'.repeat(55), 'a'.repeat(56), 'a'.repeat(64), 'é ♫ 𝄞'.repeat(40)]) {
		assert.equal(sha256Hex(text), createHash('sha256').update(text, 'utf8').digest('hex'), JSON.stringify(text.slice(0, 20)));
	}
});

test('loader refuses an unpinned, missing, edited or unproven capture', () => {
	const extra = { ...RAW, './recorded/hand-typed.json': JSON.stringify({ ...WORDS, name: 'hand-typed' }) };
	assert.throws(() => checkRecordedSet(extra, PINS, EXPECTED), /unpinned \["hand-typed.json"\]/);
	const fewer = { ...RAW };
	delete fewer['./recorded/audio-head-vocal-track.json'];
	assert.throws(() => checkRecordedSet(fewer, PINS, EXPECTED), /missing \["audio-head-vocal-track.json"\]/);
	// A hand edit, even one that keeps the JSON valid and its provenance, fails
	// on its bytes in the loader itself, not only in this node suite.
	const key = './recorded/lyrics-words-vocal-track.json';
	const edited = { ...RAW, [key]: RAW[key].replace(MANIFEST.words_first_line, 'we started at the quietest hour') };
	assert.notEqual(edited[key], RAW[key], 'control: the edit changed the file');
	assert.throws(() => checkRecordedSet(edited, PINS, EXPECTED), /lyrics-words-vocal-track.json has sha256 [0-9a-f]{64}, not its pinned/);
	// Re-pinned bytes with no provenance still fail: pins alone do not vouch.
	const repinned = (text) => ({ files: { ...PINS.files, 'lyrics-words-vocal-track.json': { sha256: createHash('sha256').update(text).digest('hex') } } });
	const { provenance: _dropped, ...bare } = WORDS;
	const bareText = JSON.stringify(bare);
	assert.throws(() => checkRecordedSet({ ...RAW, [key]: bareText }, repinned(bareText), EXPECTED), /lyrics-words-vocal-track.json carries no manifest and builder hashes/);
	const halfText = JSON.stringify({ ...WORDS, provenance: { manifest_sha256: 'a' } });
	assert.throws(() => checkRecordedSet({ ...RAW, [key]: halfText }, repinned(halfText), EXPECTED), /carries no manifest and builder hashes/);
	// Pinned, stamped bytes recorded against another manifest or an older
	// builder fail in the loader too, not only in this node suite.
	assert.throws(
		() => checkRecordedSet(RAW, PINS, { ...EXPECTED, manifest_sha256: '0'.repeat(64) }),
		/was recorded against manifest [0-9a-f]{64}, not the committed one/
	);
	assert.throws(
		() => checkRecordedSet(RAW, PINS, { ...EXPECTED, builders: { [BUILDER]: '0'.repeat(64) } }),
		/predates tests\/e2e\/support\/lyrics_words_fixture\.py as checked out/
	);
	assert.throws(() => checkRecordedSet(RAW, PINS, { ...EXPECTED, builders: {} }), /names builder .* which the loader does not know/);
	// Control: the committed set, every file pinned and stamped, passes.
	assert.doesNotThrow(() => checkRecordedSet(RAW, PINS, EXPECTED));
});

test('recorder resolves {key} path tokens from the manifest', async () => {
	const { resolvePath } = await import('../../scripts/record-sandbox-fixtures.mjs');
	assert.equal(resolvePath('/api/v1/tracks/{words_stable_id}/lyrics', MANIFEST), `/api/v1/tracks/${MANIFEST.words_stable_id}/lyrics`);
	assert.equal(resolvePath('/api/v1/health', MANIFEST), '/api/v1/health');
	assert.throws(() => resolvePath('/api/v1/tracks/{nope}/audio', MANIFEST), /manifest has no nope/);
	const { recordings } = JSON.parse(readFileSync(new URL('../../src/sandbox/recordings.json', import.meta.url), 'utf8'));
	// Every committed capture sits at its recordings.json path once resolved
	// against the ids it was captured at.
	for (const rec of recordings) {
		assert.equal(resolvePath(rec.path, MANIFEST), load(rec.name).request.path, rec.name);
	}
});

const RECORDER = new URL('../../scripts/record-sandbox-fixtures.mjs', import.meta.url);
const COMMITTED_MANIFEST = new URL('../../src/sandbox/recorded-manifest.json', import.meta.url);

function record(args) {
	// Port 9 on loopback refuses, so a run that passes every pre-flight check
	// fails at its first fetch instead of recording anything.
	return spawnSync(process.execPath, [RECORDER.pathname, '--base', 'http://127.0.0.1:9', ...args], {
		encoding: 'utf8'
	});
}

test('--only refuses to leave kept captures recorded against another manifest', () => {
	const dir = mkdtempSync(join(tmpdir(), 'sandbox-manifest-'));
	const other = join(dir, 'manifest.json');
	writeFileSync(other, `${JSON.stringify({ ...MANIFEST, rebuilt: true }, null, '\t')}\n`);
	const run = record(['--manifest', other, '--only', 'lyrics-words-vocal-track']);
	assert.equal(run.status, 2, run.stderr);
	assert.match(run.stderr, /--only would leave .* recorded against another manifest or builder/);
});

test('the recorder refuses a manifest that an older builder (or none) wrote', () => {
	const dir = mkdtempSync(join(tmpdir(), 'sandbox-manifest-'));
	for (const builder_sha256 of ['0'.repeat(64), undefined]) {
		const path = join(dir, `manifest-${builder_sha256 ?? 'none'}.json`);
		writeFileSync(path, `${JSON.stringify({ ...MANIFEST, builder_sha256 }, null, '\t')}\n`);
		const run = record(['--manifest', path]);
		assert.equal(run.status, 2, run.stderr);
		assert.match(run.stderr, /manifest builder_sha256 .* is not tests\/e2e\/support\/lyrics_words_fixture\.py as checked out/);
	}
	assert.equal(MANIFEST.builder_sha256, EXPECTED.builders[BUILDER], 'control: the committed manifest names this builder');
});

test('--only against the committed manifest passes that check (control)', () => {
	const run = record(['--manifest', COMMITTED_MANIFEST.pathname, '--only', 'lyrics-words-vocal-track']);
	assert.doesNotMatch(run.stderr, /--only would leave/);
	assert.notEqual(run.status, 0, 'nothing listens on port 9, so the fetch must fail');
	assert.notEqual(run.status, 2, run.stderr);
});

const PARITY = new URL('../../scripts/story-parity.mjs', import.meta.url);

function parity(args) {
	return spawnSync(process.execPath, [PARITY.pathname, ...args], { encoding: 'utf8' });
}

test('story-parity refuses the old --max-diff name and an out-of-range ratio', () => {
	const old = parity(['--max-diff', '0']);
	assert.equal(old.status, 2);
	assert.match(old.stderr, /--max-diff was renamed --max-diff-ratio/);
	for (const bad of ['2', '-0.1', 'abc']) {
		const run = parity(['--max-diff-ratio', bad]);
		assert.equal(run.status, 2, bad);
		assert.match(run.stderr, /--max-diff-ratio must be a number from 0 to 1/, bad);
	}
});

test('story-parity accepts a ratio from 0 to 1 and goes on to look for the builds (control)', () => {
	// 0 is the default every caller relies on, so it is the bound that matters most.
	for (const ok of [[], ['--max-diff-ratio', '0'], ['--max-diff-ratio', '0.25'], ['--max-diff-ratio', '1']]) {
		const run = parity([...ok, '--svelte', 'no-such-build-dir']);
		assert.equal(run.status, 2, ok.join(' '));
		assert.match(run.stderr, /no-such-build-dir\/index\.json not found/, ok.join(' '));
	}
});

function recorderRoot() {
	const root = `${mkdtempSync(join(tmpdir(), 'sandbox-write-'))}/`;
	mkdirSync(`${root}recorded`);
	writeFileSync(`${root}recorded/kept.json`, 'kept\n');
	writeFileSync(`${root}recorded-checksums.json`, '{"files":{}}\n');
	writeFileSync(`${root}manifest.json`, '{"m":1}\n');
	return root;
}

test('the recorder writes a set only under recorded/, staged before anything is replaced', () => {
	// Control: a plain stem lands, with its pin and the manifest copy.
	const ok = recorderRoot();
	writeRecordedSet({ root: ok, captured: [{ name: 'kept' }], manifestPath: `${ok}manifest.json`, listed: ['kept'] });
	const pinned = JSON.parse(readFileSync(`${ok}recorded-checksums.json`, 'utf8')).files['kept.json'].sha256;
	assert.equal(pinned, createHash('sha256').update(readFileSync(`${ok}recorded/kept.json`)).digest('hex'));
	assert.equal(readFileSync(`${ok}recorded-manifest.json`, 'utf8'), '{"m":1}\n');
	assert.deepEqual(readdirSync(`${ok}recorded`), ['kept.json']);

	// A name that walks out of recorded/ is refused before any write.
	for (const name of ['../../package', 'a/b', 'Upper', '', undefined]) {
		const root = recorderRoot();
		assert.throws(
			() => writeRecordedSet({ root, captured: [{ name: 'kept' }, { name }], manifestPath: `${root}manifest.json`, listed: ['kept'] }),
			/is not a plain lowercase stem/
		);
		assert.equal(readFileSync(`${root}recorded/kept.json`, 'utf8'), 'kept\n');
		assert.equal(existsSync(`${root}recorded-manifest.json`), false);
	}

	// A failure while staging the LAST output (a directory squats on its
	// staging path) replaces nothing, the earlier captures included.
	const root = recorderRoot();
	mkdirSync(`${root}recorded-manifest.json.staged-${process.pid}`);
	assert.throws(() => writeRecordedSet({ root, captured: [{ name: 'kept' }], manifestPath: `${root}manifest.json`, listed: ['kept'] }), /EISDIR/);
	assert.equal(existsSync(`${root}recorded/kept.json.staged-${process.pid}`), false, 'staged files are cleaned up');
	assert.equal(readFileSync(`${root}recorded/kept.json`, 'utf8'), 'kept\n');
	assert.equal(readFileSync(`${root}recorded-checksums.json`, 'utf8'), '{"files":{}}\n');
	assert.deepEqual(readdirSync(`${root}recorded`), ['kept.json']);
});

test('a recording recordings.json no longer lists is refused by the loader and pruned by the recorder', () => {
	const victim = EXPECTED.listed[0];
	assert.throws(
		() => checkRecordedSet(RAW, PINS, { ...EXPECTED, listed: EXPECTED.listed.slice(1) }),
		new RegExp(`not listed \\["${victim}\\.json"\\]`)
	);
	assert.throws(
		() => checkRecordedSet(RAW, PINS, { ...EXPECTED, listed: [...EXPECTED.listed, 'renamed-track'] }),
		/not recorded \["renamed-track\.json"\]/
	);

	const root = recorderRoot();
	writeFileSync(`${root}recorded/old-name.json`, 'old\n');
	writeFileSync(`${root}recorded-checksums.json`, '{"files":{"old-name.json":{"sha256":"x"},"kept.json":{"sha256":"y"}}}\n');
	writeRecordedSet({ root, captured: [{ name: 'kept' }], manifestPath: `${root}manifest.json`, listed: ['kept'] });
	assert.deepEqual(readdirSync(`${root}recorded`), ['kept.json']);
	assert.deepEqual(Object.keys(JSON.parse(readFileSync(`${root}recorded-checksums.json`, 'utf8')).files), ['kept.json']);
});
