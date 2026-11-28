// requirement: EDGESAMP-15177
/**
 * A sampler clip that fails says so in one plain sentence naming the track, never the raw body.
 *
 * Regression lines:
 * - if a clip 404s with AUDIO_NOT_FOUND then the toast says its audio file is not on this machine
 * - if a clip 404s with a resolver code (AUDIO_FILE_MISSING, AUDIO_NOT_ON_THIS_MACHINE) then the same
 * - if a clip 404s with TRACK_NOT_FOUND then the toast says the track is not in the library
 * - if a clip 500s or the network fails then the toast still says it failed, in plain words
 */
import assert from 'node:assert/strict';
import { before, test } from 'node:test';

import { loadTypeScriptModule } from './load-typescript.mjs';

let api;
before(async () => {
	api = await loadTypeScriptModule('src/lib/player/sampler/api-sampler.ts', {
		viteApiBase: 'https://daemon.example.test'
	});
});

const body = (code, message) => JSON.stringify({ detail: { code, message } });

/** The text must carry no JSON, no internal code and no file path. */
function assertPlain(text) {
	assert.doesNotMatch(text, /[{}]|[A-Z]+_[A-Z_]+|\/Users\/|\.flac|\.mp3/);
}

for (const code of ['AUDIO_NOT_FOUND', 'AUDIO_FILE_MISSING', 'AUDIO_NOT_ON_THIS_MACHINE']) {
	test(`404 ${code} names the track and says the file is not on this machine`, () => {
		const err = new api.SamplerApiError(
			404,
			body(code, 'track abc audio file /Users/x/a.mp3 is missing'),
			'clip'
		);
		const text = api.samplerFailureText('play', 'Strobe', err);
		assert.equal(text, 'Could not play "Strobe": its audio file is not on this machine.');
		assertPlain(text);
	});
}

test('404 TRACK_NOT_FOUND names the track id when untitled and says it is not in the library', () => {
	const err = new api.SamplerApiError(
		404,
		body('TRACK_NOT_FOUND', 'unknown stable_id abc'),
		'clip'
	);
	const text = api.samplerFailureText('preview', 'abc123', err);
	assert.equal(
		text,
		'Could not preview "abc123": the track is not in the library on this machine.'
	);
	assertPlain(text);
});

test('a 500 or a network failure still fails visibly in plain words', () => {
	const e500 = new api.SamplerApiError(500, 'Internal Server Error', 'clip');
	assert.equal(
		api.samplerFailureText('play', 'Strobe', e500),
		'Could not play "Strobe": the engine answered with an error (HTTP 500).'
	);
	assert.equal(
		api.samplerFailureText('play', 'Strobe', new TypeError('Failed to fetch')),
		'Could not play "Strobe": Failed to fetch'
	);
});
