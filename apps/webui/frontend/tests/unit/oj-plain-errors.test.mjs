/**
 * OJ's failures read as one plain sentence and offer Try again (src/lib/assistant/agent-labels.ts,
 * src/lib/assistant/agent-session.ts). Requirement OJ-15196.
 *
 * - if an upstream failure shows its raw message (JSON, a URL, ConnectTimeout('')) then broken
 * - if an unknown code shows the raw message instead of a plain sentence then broken
 * - if Try again is offered for a setup refusal (no key) then broken
 * - if Try again keeps the error card or drops the user's turn then broken
 */
import assert from 'node:assert/strict';
import { before, test } from 'node:test';

import { loadTypeScriptModule } from './load-typescript.mjs';

let labels;
let session;

before(async () => {
	labels = await loadTypeScriptModule('src/lib/assistant/agent-labels.ts');
	session = await loadTypeScriptModule('src/lib/assistant/agent-session.ts');
});

const RAW =
	"could not reach the byok upstream at https://openrouter.ai/api/v1/chat/completions in 6 connects: ConnectTimeout('')";

test('OJ-15196: every engine failure code reads as a plain sentence, never the raw message', () => {
	for (const code of [
		'assistant_upstream_unreachable',
		'assistant_upstream_busy',
		'assistant_upstream_no_credit',
		'assistant_upstream_key_refused',
		'assistant_upstream_error',
		'assistant_client_error',
		'assistant_contract_drift',
		'some_code_added_later'
	]) {
		const text = labels.errorText(code, RAW);
		assert.ok(
			!text.includes('ConnectTimeout') && !text.includes('http') && !text.includes('{'),
			`${code}: ${text}`
		);
		assert.ok(!text.includes('_'), `${code} leaks a code: ${text}`);
		assert.match(text, /^[A-Z].*\.$/, `${code} is not one sentence: ${text}`);
	}
	assert.match(labels.errorText('assistant_upstream_unreachable', RAW), /internet connection/);
});

test('OJ-15196: a missing key keeps the setup notice and offers no Try again', () => {
	assert.equal(labels.errorText('assistant_key_missing', 'x'), labels.AVAILABILITY_NOTICE.keyless);
	assert.equal(labels.canRetryError('assistant_key_missing'), false);
	assert.equal(labels.canRetryError('assistant_bad_history'), false);
	assert.equal(labels.canRetryError('assistant_upstream_unreachable'), true);
	assert.equal(labels.canRetryError('some_code_added_later'), true);
});

test('OJ-15196: Try again drops the error card and resends the same history', () => {
	let s = session.startTurn(session.EMPTY_SESSION, 'hello');
	s = session.foldEvents(s, [
		{ type: 'tier', tier: 'fast', model: 'm', reason: 'r' },
		{ type: 'error', code: 'assistant_upstream_unreachable', message: RAW }
	]);
	assert.equal(s.busy, false);
	const again = session.retryTurn(s);
	assert.equal(again.busy, true);
	assert.deepEqual(
		again.items.map((i) => i.kind),
		['user', 'tier']
	);
	assert.deepEqual(again.history, [{ role: 'user', content: 'hello' }]);
	assert.deepEqual(session.requestFor(again).messages, [{ role: 'user', content: 'hello' }]);
});
