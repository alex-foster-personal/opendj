/**
 * OJ-15211 (#15164): an agent sends a message into the OJ panel, answers a held action and reads
 * the conversation, through the same panel a person uses.
 *
 * - if oj_send does not reach the mounted panel's send then broken
 * - if oj_send cannot open a closed panel first then broken
 * - if the page query or the UI mirror hides the conversation then broken
 * - if a held action is missing from oj.conversation.held, or its label is not the card's sentence, then broken
 * - if oj_answer or oj_send accepts a malformed command then broken
 * - if oj_answer is accepted while OJ is still answering then broken
 * - if a second oj_answer for an already answered call is accepted then broken
 */
import assert from 'node:assert/strict';
import { before, test } from 'node:test';

import { readFrontendSource } from './engine-source.mjs';
import { loadTypeScriptModule } from './load-typescript.mjs';

globalThis.location ??= { search: '' };

let guards;
let ipc;
let convo;
let session;
let labels;
let perf;

before(async () => {
	guards = await loadTypeScriptModule('src/lib/rb/performance-ipc-guards.ts');
	ipc = await loadTypeScriptModule('src/lib/rb/performance-ipc.svelte.ts');
	convo = await loadTypeScriptModule('src/lib/assistant/oj-conversation.ts');
	session = await loadTypeScriptModule('src/lib/assistant/agent-session.ts');
	labels = await loadTypeScriptModule('src/lib/assistant/agent-labels.ts');
	perf = await loadTypeScriptModule('tests/unit/fixtures/oj-agent-entry.ts', {
		viteApiBase: 'https://oj.example.test'
	});
});

const LOAD = { id: 'c1', name: 'deck_load', arguments: { deck: 2, stable_id: 'abc' } };

function heldSession() {
	let s = session.startTurn(session.EMPTY_SESSION, 'load a track on deck 2');
	return session.foldEvents(s, [
		{ type: 'tier', tier: 'fast', model: 'm', reason: 'r' },
		{ type: 'text', delta: 'Loading one.' },
		{ type: 'tool_call', call: LOAD, gate: 'confirm' },
		{ type: 'confirm', call: LOAD, reason: 'Runs only after your approval' },
		{ type: 'done', reason: 'needs_confirmation' }
	]);
}

test('OJ-15211: the three commands parse strictly and skip the deck queue', () => {
	assert.deepEqual(guards._parseCommand({ type: 'oj_send', text: 'hello' }), {
		type: 'oj_send',
		text: 'hello'
	});
	assert.throws(() => guards._parseCommand({ type: 'oj_send', text: '  ' }));
	assert.throws(() => guards._parseCommand({ type: 'oj_send' }));
	assert.deepEqual(
		guards._parseCommand({ type: 'oj_answer', call_id: 'c1', decision: 'approve' }),
		{
			type: 'oj_answer',
			call_id: 'c1',
			decision: 'approve'
		}
	);
	assert.throws(() => guards._parseCommand({ type: 'oj_answer', call_id: 'c1', decision: 'yes' }));
	assert.throws(() => guards._parseCommand({ type: 'oj_answer', decision: 'approve' }));
	assert.deepEqual(guards._parseCommand({ type: 'oj_new_chat' }), { type: 'oj_new_chat' });
	for (const type of ['oj_send', 'oj_answer', 'oj_new_chat'])
		assert.equal(
			ipc.performanceCommandQueueScopes({ type, text: 'x', call_id: 'c', decision: 'approve' }),
			null
		);
});

test('OJ-15211: the snapshot carries the conversation, the held action and its card sentence', () => {
	const snap = convo.ojConversationSnapshot(heldSession(), 'ready');
	assert.equal(snap.notice, null);
	assert.deepEqual(
		snap.items.map((i) => i.kind),
		['user', 'text', 'tool']
	);
	assert.equal(snap.items[0].text, 'load a track on deck 2');
	assert.deepEqual(snap.held, [
		{ call_id: 'c1', name: 'deck_load', label: labels.toolLabel('deck_load', LOAD.arguments) }
	]);
	assert.doesNotThrow(() => structuredClone(snap));
	const keyless = convo.ojConversationSnapshot(session.EMPTY_SESSION, 'keyless');
	assert.equal(keyless.notice, labels.AVAILABILITY_NOTICE.keyless);
});

test('OJ-15211: an error item reads as the panel sentence, never the raw message', () => {
	const s = session.foldEvents(session.startTurn(session.EMPTY_SESSION, 'hi'), [
		{ type: 'error', code: 'assistant_upstream_unreachable', message: "ConnectTimeout('')" }
	]);
	const item = convo.ojConversationSnapshot(s, 'ready').items.at(-1);
	assert.equal(item.kind, 'error');
	assert.equal(item.text, labels.errorText('assistant_upstream_unreachable', ''));
});

test('OJ-15211: oj_send opens a closed panel, reaches its send, and the query reports the conversation', async () => {
	globalThis.window = {};
	const uninstall = perf.installPerformanceBrowserIpc();
	const sent = [];
	const answered = [];
	let unregister = () => {};
	try {
		assert.equal(perf.ojSidebar.open, false);
		// The panel mounts only after the sidebar opens, as AgentSidebarMount loads it lazily.
		const mount = setTimeout(() => {
			unregister = perf.registerOjPanel({
				send: (text) => sent.push(text),
				answer: (id, decision) => answered.push([id, decision]),
				newChat: () => sent.push('<new>'),
				snapshot: () => convo.ojConversationSnapshot(heldSession(), 'ready')
			});
		}, 120);
		const state = await perf.dispatchPerformanceCommand({
			type: 'oj_send',
			text: 'load a track on deck 2'
		});
		clearTimeout(mount);
		assert.deepEqual(sent, ['load a track on deck 2']);
		assert.equal(state.oj.open, true);
		assert.equal(state.oj.conversation.held[0].call_id, 'c1');
		await perf.dispatchPerformanceCommand({
			type: 'oj_answer',
			call_id: 'c1',
			decision: 'approve'
		});
		assert.deepEqual(answered, [['c1', 'approve']]);
		await perf.dispatchPerformanceCommand({ type: 'oj_new_chat' });
		assert.equal(sent.at(-1), '<new>');
		assert.doesNotThrow(() => structuredClone(perf.queryPerformanceState().oj));
	} finally {
		unregister();
		perf.setOjSidebarOpen(false);
		uninstall();
		delete globalThis.window;
	}
});

test('OJ-15211: the UI mirror publishes the oj block', async () => {
	const source = await readFrontendSource('src/lib/rb/ui-mirror.ts');
	assert.match(source, /\boj: state\.oj,/);
});

test('OJ3: oj_press parses strictly, reaches the panel press, and a refused press fails the order', async () => {
	assert.deepEqual(guards._parseCommand({ type: 'oj_press', id: 'c1:show' }), {
		type: 'oj_press',
		id: 'c1:show'
	});
	assert.throws(() => guards._parseCommand({ type: 'oj_press', id: '' }));
	assert.throws(() => guards._parseCommand({ type: 'oj_press', id: 'c1:show', extra: 1 }));
	globalThis.window = {};
	const uninstall = perf.installPerformanceBrowserIpc();
	const pressed = [];
	const unregister = perf.registerOjPanel({
		send: () => {},
		answer: () => {},
		newChat: () => {},
		press: async (id) => {
			pressed.push(id);
			if (id === 'c9:show') throw new Error('button c9:show is gone');
		},
		snapshot: () => convo.ojConversationSnapshot(heldSession(), 'ready')
	});
	try {
		await perf.dispatchPerformanceCommand({ type: 'oj_press', id: 'c1:show' });
		await assert.rejects(
			perf.dispatchPerformanceCommand({ type: 'oj_press', id: 'c9:show' }),
			/gone/
		);
		assert.deepEqual(pressed, ['c1:show', 'c9:show']);
	} finally {
		unregister();
		perf.setOjSidebarOpen(false);
		uninstall();
		delete globalThis.window;
	}
});

test('OJ-16024: oj_answer is refused while a turn runs and once the call is answered', () => {
	assert.equal(convo.ojAnswerRefusal(heldSession(), {}, 'c1'), null);
	assert.match(convo.ojAnswerRefusal(heldSession(), { c1: 'approve' }, 'c1'), /already answered/);
	assert.match(
		convo.ojAnswerRefusal(session.resumeTurn(heldSession()), {}, 'c1'),
		/still answering/
	);
	assert.match(convo.ojAnswerRefusal(heldSession(), {}, 'nope'), /no held action/);
});
