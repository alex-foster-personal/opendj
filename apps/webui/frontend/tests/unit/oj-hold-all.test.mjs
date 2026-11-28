/**
 * OJ-16232: an agent's oj_send can ask OJ to hold every action for an answer, whatever is ticked.
 *
 * - if oj_send refuses hold_all, or accepts a non-boolean one, then broken
 * - if a request with holdAll does not carry hold_all: true then broken
 * - if a request without holdAll gains a hold_all key then broken
 */
import assert from 'node:assert/strict';
import { before, test } from 'node:test';

import { loadTypeScriptModule } from './load-typescript.mjs';

globalThis.location ??= { search: '' };

let guards;
let session;

before(async () => {
	guards = await loadTypeScriptModule('src/lib/rb/performance-ipc-guards.ts');
	session = await loadTypeScriptModule('src/lib/assistant/agent-session.ts');
});

test('OJ-16232: oj_send takes an optional boolean hold_all', () => {
	assert.deepEqual(guards._parseCommand({ type: 'oj_send', text: 'hi', hold_all: true }), {
		type: 'oj_send',
		text: 'hi',
		hold_all: true
	});
	assert.deepEqual(guards._parseCommand({ type: 'oj_send', text: 'hi' }), {
		type: 'oj_send',
		text: 'hi'
	});
	assert.throws(() => guards._parseCommand({ type: 'oj_send', text: 'hi', hold_all: 'yes' }));
});

test('OJ-16232: the request carries hold_all only when asked', () => {
	const turn = session.startTurn(session.EMPTY_SESSION, 'play deck 1');
	assert.equal(session.requestFor(turn, [], { holdAll: true }).hold_all, true);
	assert.equal('hold_all' in session.requestFor(turn, []), false);
	assert.equal('hold_all' in session.requestFor(turn, [], { holdAll: false }), false);
});
