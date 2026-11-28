/**
 * OJ-16270: a long reply carries the engine's summary; the snapshot carries both.
 *
 * [if] a summary event is dropped, lands on the wrong item, or the snapshot loses the full
 * reply or the summary [then] fail, [else stop].
 */
import assert from 'node:assert/strict';
import { before, test } from 'node:test';

import { loadTypeScriptModule } from './load-typescript.mjs';

let session;
let convo;
let contract;

before(async () => {
	session = await loadTypeScriptModule('src/lib/assistant/agent-session.ts');
	convo = await loadTypeScriptModule('src/lib/assistant/oj-conversation.ts');
	contract = await loadTypeScriptModule('src/lib/assistant/agent-contract.ts');
});

const LONG = 'Here is the plan for your set. '.repeat(40);

test('summary is a known event type', () => {
	assert.ok(contract.AGENT_EVENT_TYPES.includes('summary'));
});

test('a summary event lands on the reply before it, and the snapshot keeps both', () => {
	let s = session.EMPTY_SESSION;
	s = session.foldEvents(s, [
		{ type: 'text', delta: LONG },
		{ type: 'summary', text: 'A 60 minute plan, opening on the vocal.' },
		{ type: 'done', reason: 'stop' }
	]);
	const last = s.items.at(-1);
	assert.equal(last.kind, 'text');
	assert.equal(last.text, LONG);
	assert.equal(last.summary, 'A 60 minute plan, opening on the vocal.');
	const snap = convo.ojConversationSnapshot(s, 'ready');
	assert.equal(snap.items.at(-1).summary, 'A 60 minute plan, opening on the vocal.');
	assert.ok(snap.items.at(-1).text.startsWith('Here is the plan'));
});

test('a short reply has no summary field', () => {
	let s = session.EMPTY_SESSION;
	s = session.foldEvents(s, [
		{ type: 'text', delta: 'Deck 1 is playing.' },
		{ type: 'done', reason: 'stop' }
	]);
	assert.equal(s.items.at(-1).summary, undefined);
	assert.equal(convo.ojConversationSnapshot(s, 'ready').items.at(-1).summary, undefined);
});
