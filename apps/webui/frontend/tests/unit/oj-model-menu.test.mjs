/**
 * OJ-16287: the panel's Model menu names the model in words and talks to the model route.
 *
 * [if] the button shows a raw id for a listed model, or the menu reads or writes another route
 * [then] fail, [else stop].
 */
import assert from 'node:assert/strict';
import { test } from 'node:test';

import { loadTypeScriptModule } from './load-typescript.mjs';

const CHOICES = [
	{ id: 'deepseek/deepseek-v4.1-flash-1017', label: 'DeepSeek V4.1 Flash', note: 'cheapest' },
	{ id: 'google/gemini-3.7-flash', label: 'Gemini 3.7 Flash', note: 'the earlier default' }
];

test('the button names the chosen model in words, and an unlisted override by its id', async () => {
	const api = await loadTypeScriptModule('src/lib/assistant/oj-model-label.ts');
	assert.equal(
		api.modelButtonLabel({ model: CHOICES[1].id, choices: CHOICES }),
		'Gemini 3.7 Flash'
	);
	assert.equal(api.modelButtonLabel({ model: 'x/custom', choices: CHOICES }), 'x/custom');
	assert.equal(api.modelButtonLabel(null), 'Model');
});

test('reading and choosing go to /api/v1/assistant/model', async () => {
	const seen = [];
	globalThis.fetch = async (input, init) => {
		const request = input instanceof Request ? input : new Request(input, init);
		seen.push([
			request.method,
			new URL(request.url).pathname,
			request.method === 'PUT' ? await request.json() : null
		]);
		return new Response(JSON.stringify({ model: CHOICES[0].id, choices: CHOICES }), {
			status: 200,
			headers: { 'content-type': 'application/json' }
		});
	};
	const api = await loadTypeScriptModule('src/lib/assistant/assistant-api.ts', {
		viteApiBase: 'http://oj.test'
	});
	await api.getModelChoice();
	await api.putModelChoice(CHOICES[1].id);
	assert.deepEqual(seen, [
		['GET', '/api/v1/assistant/model', null],
		['PUT', '/api/v1/assistant/model', { model: CHOICES[1].id }]
	]);
});
