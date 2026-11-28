// requirement: GENRE-17000
/**
 * #15788: the Settings > Genres provider keys panel model turns the
 * GET /api/v1/genres/keys body into rows that never carry a key value, keeps
 * environment keys read-only, and refuses a blank Save before any request.
 */
import assert from 'node:assert/strict';
import { before, test } from 'node:test';

import { loadTypeScriptModule } from './load-typescript.mjs';

const SECRET = 'sk-secret-XYZ';

let model;

before(async () => {
	model = await loadTypeScriptModule('src/lib/settings/genre-keys.ts');
});

function stubFetch(status = 200, body = {}) {
	const calls = [];
	const fetchImpl = async (url, init) => {
		calls.push({ url, ...init });
		return new Response(JSON.stringify(body), {
			status,
			headers: { 'content-type': 'application/json' }
		});
	};
	return { calls, fetchImpl };
}

test('[if] OPENROUTER is from keychain and SERPER missing [then] rows read plainly with no key value', () => {
	const rows = model.genreKeyRows({
		keys: [
			{ name: 'OPENROUTER_API_KEY', configured: true, source: 'keychain', value: SECRET },
			{ name: 'SERPER_API_KEY', configured: false, source: 'missing', value: SECRET }
		]
	});
	assert.equal(rows[0].text, 'OpenRouter: Set in this app');
	assert.equal(rows[0].canClear, true);
	assert.equal(rows[0].canSave, true);
	assert.equal(rows[1].text, 'Serper: Not set');
	assert.equal(rows[1].canClear, false);
	assert.equal(rows[1].canSave, true);
	assert.ok(!JSON.stringify(rows).includes(SECRET));
});

test('[if] a key source is env [then] it says so and Save and Clear are disabled', () => {
	const [row] = model.genreKeyRows({
		keys: [{ name: 'OPENROUTER_API_KEY', configured: true, source: 'env' }]
	});
	assert.equal(row.status, "Set by the engine's environment");
	assert.equal(row.canSave, false);
	assert.equal(row.canClear, false);
});

test('[if] Save gets a blank value [then] it refuses without fetch; with abc it sends one PUT', async () => {
	const blank = stubFetch();
	assert.equal(
		await model.saveRequest('OPENROUTER_API_KEY', '   ', blank.fetchImpl),
		'Enter a key first'
	);
	assert.equal(blank.calls.length, 0);

	const typed = stubFetch();
	assert.equal(
		await model.saveRequest('OPENROUTER_API_KEY', 'abc', typed.fetchImpl),
		'OpenRouter key saved.'
	);
	assert.equal(typed.calls.length, 1);
	assert.equal(typed.calls[0].method, 'PUT');
	assert.equal(typed.calls[0].url, '/api/v1/genres/keys/OPENROUTER_API_KEY');
	assert.deepEqual(JSON.parse(typed.calls[0].body), { value: 'abc' });
});

test('[if] Clear is called [then] it sends one DELETE and an env 409 reads as the env sentence', async () => {
	const ok = stubFetch();
	assert.equal(await model.clearRequest('SERPER_API_KEY', ok.fetchImpl), 'Serper key cleared.');
	assert.equal(ok.calls.length, 1);
	assert.equal(ok.calls[0].method, 'DELETE');
	assert.equal(ok.calls[0].url, '/api/v1/genres/keys/SERPER_API_KEY');

	const env = stubFetch(409, { detail: { code: 'key_from_env', message: 'set in env' } });
	assert.equal(
		await model.clearRequest('OPENROUTER_API_KEY', env.fetchImpl),
		"This key is set by the engine's environment; change it there."
	);
});

test('[if] the list body has an unknown name or source [then] it throws', () => {
	assert.throws(
		() => model.genreKeyRows({ keys: [{ name: 'NOPE', configured: false, source: 'missing' }] }),
		/NOPE/
	);
	assert.throws(
		() =>
			model.genreKeyRows({ keys: [{ name: 'SERPER_API_KEY', configured: false, source: 'disk' }] }),
		/disk/
	);
});
