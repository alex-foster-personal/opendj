/**
 * OJ conversation restore (OJ-16264): the panel rebuilds its session from what the engine kept.
 *
 * - if a restored session differs from the live one then broken (a reload changes the chat)
 * - if a resumed turn or a retry restores as new words then broken
 */
import assert from 'node:assert/strict';
import { before, test } from 'node:test';
import { fileURLToPath } from 'node:url';

import { loadTypeScriptModule } from './load-typescript.mjs';
import { loadSvelteSsrModule } from './load-svelte-ssr.mjs';

let restore;
let session;

before(async () => {
	restore = await loadTypeScriptModule('src/lib/assistant/conversation-restore.ts');
	session = await loadTypeScriptModule('src/lib/assistant/agent-session.ts');
});

const call = { id: 'c1', name: 'deck_load', arguments: { deck: 2, stable_id: 'a' } };
const EVENTS = [
	{ type: 'tier', tier: 'fast', model: 'm', reason: 'r' },
	{ type: 'text', delta: 'Loading.' },
	{ type: 'tool_call', call, gate: 'confirm' },
	{ type: 'confirm', call, reason: 'Runs only after your approval' },
	{ type: 'done', reason: 'needs_confirmation' }
];
const AFTER = [
	{ type: 'tool_result', call_id: 'c1', ok: true, result: {}, error: null },
	{ type: 'done', reason: 'stop' }
];

test('OJ-16264: a restored chat equals the live one, held card and resume included', () => {
	let live = session.foldEvents(session.startTurn(session.EMPTY_SESSION, 'load a track'), EVENTS);
	live = session.endTurn(session.foldEvents(session.resumeTurn(session.endTurn(live)), AFTER));
	const restored = restore.restoreSession([
		{ kind: 'user', text: 'load a track' },
		...EVENTS.map((event) => ({ kind: 'event', event })),
		{ kind: 'resume' },
		...AFTER.map((event) => ({ kind: 'event', event }))
	]);
	assert.deepEqual(restored.items, live.items);
	assert.equal(restored.busy, false);
	assert.equal(restored.items.filter((i) => i.kind === 'user').length, 1);
});

test('OJ-16264: a record with a bad event is refused, not shown half-built', () => {
	assert.throws(() =>
		restore.restoreSession([{ kind: 'event', event: { type: 'tool_call', call: 1 } }])
	);
});

// The restore coordinator is the sidebar's real asynchronous adoption path. Its network
// dependency is deferred here; records still replay through the production reducer.
let historyModule;
let logSsr;
before(async () => {
	historyModule = await loadTypeScriptModule('src/lib/assistant/conversation-history.ts');
	logSsr = await loadSvelteSsrModule(
		[
			"export { default as Log } from '$lib/components/assistant/AgentSidebarConversationLog.svelte';",
			"export { render } from 'svelte/server';"
		].join('\n'),
		{
			alias: {
				'$lib/assistant/markdown': fileURLToPath(
					new URL('./fixtures/history-markdown.mjs', import.meta.url)
				)
			}
		}
	);
});

const RECORDS = [
	{ kind: 'user', text: 'where am I?' },
	{ kind: 'event', event: { type: 'text', delta: "You're in Library mode." } },
	{ kind: 'event', event: { type: 'done', reason: 'stop' } }
];

function sidebarHistory() {
	let resolve;
	let reject;
	let signal;
	const pending = new Promise((yes, no) => {
		resolve = yes;
		reject = no;
	});
	const state = { session: session.EMPTY_SESSION, restoredItemCount: 0, errors: [], reads: 0 };
	const history = historyModule.createConversationHistory({
		current: () => state.session,
		adopt: (restored, count) => {
			state.session = restored;
			state.restoredItemCount = count;
		},
		onerror: (error) => state.errors.push(error),
		read: (abortSignal) => {
			signal = abortSignal;
			state.reads += 1;
			return pending;
		}
	});
	return {
		state,
		history,
		resolve: (records) => resolve(records),
		reject: (error) => reject(error),
		signal: () => signal
	};
}

function renderLog(items, restoredItemCount = 0, replies = undefined) {
	return logSsr.render(logSsr.Log, {
		props: {
			items,
			replies,
			restoredItemCount,
			busy: false,
			done: 'stop',
			availability: 'ready',
			open: {},
			canAnswerHeld: true,
			thinking: false,
			onsend: () => {},
			onapprove: () => {},
			ondecline: () => {},
			ontoggle: () => {}
		}
	}).body;
}

test('OJ-16264: restored words render inside Earlier and fresh words after Now', async () => {
	const panel = sidebarHistory();
	const restore = panel.history.restore();
	panel.resolve(RECORDS);
	await restore;
	assert.equal(panel.state.restoredItemCount, panel.state.session.items.length);
	const old = renderLog(panel.state.session.items, panel.state.restoredItemCount);
	assert.match(old, /aria-label="Earlier"[\s\S]*Earlier[\s\S]*Library mode\.[\s\S]*<\/section>/);
	assert.doesNotMatch(old, /oj-history-now/);
	panel.state.session = session.startTurn(panel.state.session, 'A fresh question');
	const appended = renderLog(panel.state.session.items, panel.state.restoredItemCount);
	assert.match(
		appended,
		/Library mode\.[\s\S]*<\/section>[\s\S]*oj-history-now[\s\S]*Now[\s\S]*A fresh question/
	);
	await panel.history.restore();
	assert.equal(panel.state.reads, 1, 'reopening keeps the original boundary');
	assert.equal(panel.state.restoredItemCount, 2);
});

test('OJ-16264: empty replay and fresh conversations have no historical region', async () => {
	const panel = sidebarHistory();
	const restore = panel.history.restore();
	panel.resolve([{ kind: 'resume' }]);
	await restore;
	assert.equal(panel.state.restoredItemCount, 0);
	assert.doesNotMatch(renderLog(panel.state.session.items), /aria-label="Earlier"|oj-history-now/);
	assert.doesNotMatch(
		renderLog(session.startTurn(session.EMPTY_SESSION, 'hello').items),
		/aria-label="Earlier"|oj-history-now/
	);
});

for (const action of ['New chat', 'live send', 'disposal']) {
	test(`OJ-16264: ${action} cancels an outstanding restore, even if its network finishes late`, async () => {
		const panel = sidebarHistory();
		const restore = panel.history.restore();
		panel.history.cancel();
		panel.state.restoredItemCount = 0;
		panel.state.session =
			action === 'live send'
				? session.startTurn(panel.state.session, 'new live words')
				: session.EMPTY_SESSION;
		assert.equal(panel.signal().aborted, true);
		panel.resolve(RECORDS);
		await restore;
		assert.equal(panel.state.restoredItemCount, 0);
		assert.equal(
			panel.state.session.items.some((item) => item.text?.includes('Library mode')),
			false
		);
		assert.deepEqual(panel.state.errors, []);
		assert.doesNotMatch(renderLog(panel.state.session.items), /aria-label="Earlier"/);
	});
}

test('OJ-16264: a cancelled network failure is quiet but a real restore failure is reported', async () => {
	for (const cancel of [false, true]) {
		const panel = sidebarHistory();
		const restore = panel.history.restore();
		if (cancel) panel.history.cancel();
		panel.reject(new Error('network failed'));
		await restore;
		assert.equal(panel.state.errors.length, cancel ? 0 : 1);
	}
});

test('OJ-16264: a held historical card can resume without becoming current', () => {
	const restored = restore.restoreSession([
		{ kind: 'user', text: 'load a track' },
		...EVENTS.map((event) => ({ kind: 'event', event }))
	]);
	const count = restored.items.length;
	const resumed = session.endTurn(session.foldEvents(session.resumeTurn(restored), AFTER));
	const html = renderLog(resumed.items, count);
	assert.match(html, /aria-label="Earlier"[\s\S]*data-call-id="c1"[\s\S]*<\/section>/);
	assert.doesNotMatch(html, /oj-history-now/);
});

test('OJ-16264: a retry continuing old text puts its new words outside Earlier', () => {
	const restored = restore.restoreSession([
		...RECORDS.slice(0, -1),
		{ kind: 'event', event: { type: 'error', code: 'offline', message: 'interrupted' } }
	]);
	const retried = session.retryTurn(restored);
	const count = Math.min(restored.items.length, retried.items.length);
	const live = historyModule.foldHistoricalEvents(retried, count, [
		{ type: 'text', delta: 'Now you are in Gig mode.' },
		{ type: 'text', delta: ' Ready.' }
	]);
	assert.equal(live.items.length, count + 1);
	assert.equal(live.items.at(-1).text, 'Now you are in Gig mode. Ready.');
	const html = renderLog(live.items, count);
	assert.match(
		html,
		/Library mode\.[\s\S]*<\/section>[\s\S]*oj-history-now[\s\S]*Now you are in Gig mode/
	);
});

test('OJ-17088: restoring a producer result reconstructs the same Check identity and target', async () => {
	const buttons = await loadTypeScriptModule('src/lib/assistant/oj-buttons.ts');
	// Synthesized records shaped like the actual set_run result; no model-start evidence claimed.
	const call = { id: 'restored-work', name: 'set_run', arguments: { playlist_id: 'warmup' } };
	const events = [
		{ type: 'tool_call', call, gate: 'confirm' },
		{
			type: 'tool_result',
			call_id: call.id,
			ok: true,
			result: {
				running: true,
				duty: { id: 'restored-duty', line: 'Running warmup.', watch_only: false }
			},
			error: null
		},
		{ type: 'text', delta: 'Started warmup.' },
		{ type: 'done', reason: 'stop' }
	];
	const live = session.endTurn(
		session.foldEvents(session.startTurn(session.EMPTY_SESSION, 'Run warmup'), events)
	);
	const restored = restore.restoreSession([
		{ kind: 'user', text: 'Run warmup' },
		...events.map((event) => ({ kind: 'event', event }))
	]);
	const context = { freeDeck: null, kept: {} };
	const before = buttons.ojReplyButtons(live.items, false, context);
	const after = buttons.ojReplyButtons(restored.items, false, context);
	assert.deepEqual(after, before);
	const [button] = [...after.values()].flat();
	assert.equal(button.label, 'Check');
	assert.deepEqual(button.action.arguments, { duty_id: 'restored-duty' });
	const terminal = buttons.ojReplyButtons(restored.items, false, {
		...context,
		work: { 'duty:restored-duty': { live: false } }
	});
	assert.equal(terminal.size, 0);
});

test('OJ-17088: a terminal answer remains under its reply after Check is removed', async () => {
	const buttons = await loadTypeScriptModule('src/lib/assistant/oj-buttons.ts');
	const conversation = await loadTypeScriptModule('src/lib/assistant/oj-conversation.ts');
	const items = [
		{ kind: 'user', text: 'watch' },
		{
			kind: 'tool',
			call: { id: 'finished', name: 'set_run', arguments: {} },
			gate: 'confirm',
			status: 'ok',
			reason: null,
			error: null,
			preapproved: false,
			names: {},
			result: { duty: { id: 'ended-one' } }
		},
		{ kind: 'text', text: 'Watching.' }
	];
	const allRows = buttons.ojReplyButtons(items, false, { freeDeck: null, kept: {} });
	const [button] = allRows.get(2);
	const after = await buttons.pressOjButton(button, buttons.OJ_BUTTON_IDLE, {
		jump: async () => {
			throw new Error('must not jump');
		},
		post: async () => ({
			status: 200,
			body: { ok: true, result: { id: 'ended-one', state: 'ended', ended_reason: 'set finished' } }
		})
	});
	const rows = buttons.ojReplyButtons(items, false, {
		freeDeck: null,
		kept: {},
		work: { 'duty:ended-one': { live: false } }
	});
	const states = { [button.id]: after };
	const answers = buttons.ojWorkAnswers(allRows, states);
	const replies = { rows, states, answers, onpress: () => {} };
	const html = renderLog(items, 0, replies);
	assert.doesNotMatch(html, /data-button-id=/);
	assert.match(html, /oj-check-answer[\s\S]*Duty ended-one: ended. set finished/);
	const snapshot = conversation.ojConversationSnapshot(
		{ items, busy: false, history: [], done: 'stop' },
		'ready',
		false,
		replies
	);
	assert.deepEqual(snapshot.buttons, []);
	assert.equal(snapshot.items.at(-1).text, after.message);
	assert.equal(items.at(-1).text, 'Watching.', 'a status read never mutates conversation history');
});

test('OJ-17088: a promoted fifth Check renders its scoped answer and retains it after completion', async () => {
	// Synthesized producer records; the real button folds, press, renderer and snapshot are tested.
	const buttons = await loadTypeScriptModule('src/lib/assistant/oj-buttons.ts');
	const conversation = await loadTypeScriptModule('src/lib/assistant/oj-conversation.ts');
	const items = [
		{ kind: 'user', text: 'separate these tracks' },
		...Array.from({ length: 5 }, (_, index) => ({
			kind: 'tool',
			call: { id: `start-${index}`, name: 'stems_generate', arguments: {} },
			gate: 'confirm',
			status: 'ok',
			reason: null,
			error: null,
			preapproved: false,
			names: {},
			result: { job_id: `job-${index}` }
		})),
		{ kind: 'text', text: 'Started five jobs.' }
	];
	const context = { freeDeck: null, kept: {} };
	const initial = buttons.ojReplyButtons(items, false, context);
	assert.equal(initial.get(6).length, 4);
	assert.equal(
		initial.get(6).some((button) => button.work.id === 'job-4'),
		false
	);
	const work = { 'stems_job:job-0': { live: false } };
	const rows = buttons.ojReplyButtons(items, false, { ...context, work });
	assert.equal(rows.get(6).length, 4, 'promotion preserves the visible button limit');
	const promoted = rows.get(6).find((button) => button.work.id === 'job-4');
	assert.ok(promoted);
	const allBindings = buttons.ojReplyButtonBindings(items, false, context);
	assert.equal(allBindings.get(6).length, 5, 'answer bindings include every producer');
	assert.equal(buttons.ojReplyButtonBindings(items, true, context).size, 0);
	const after = await buttons.pressOjButton(promoted, buttons.OJ_BUTTON_IDLE, {
		jump: async () => {
			throw new Error('Check must not jump');
		},
		post: async (body) => {
			assert.equal(body.tool, 'stems_job');
			assert.deepEqual(body.arguments, { job_id: 'job-4' });
			return { status: 200, body: { ok: true, result: { job_id: 'job-4', state: 'running' } } };
		}
	});
	const states = buttons.ojWorkButtonStates(allBindings, { [promoted.id]: after }, work);
	const answers = buttons.ojWorkAnswers(allBindings, states);
	const replies = { rows, states, answers, onpress: () => {} };
	assert.deepEqual(answers.get(6), [{ id: promoted.id, message: after.message, failed: false }]);
	assert.match(renderLog(items, 0, replies), /oj-check-answer[\s\S]*Stems job job-4: running/);
	const snapshot = conversation.ojConversationSnapshot(
		{ items, busy: false, history: [], done: 'stop' },
		'ready',
		false,
		replies
	);
	assert.equal(snapshot.buttons.find((button) => button.id === promoted.id).message, after.message);

	work['stems_job:job-4'] = { live: false, message: 'Stems job job-4: done (exit 0).' };
	const terminalStates = buttons.ojWorkButtonStates(allBindings, states, work);
	const terminalReplies = {
		rows: buttons.ojReplyButtons(items, false, { ...context, work }),
		states: terminalStates,
		answers: buttons.ojWorkAnswers(allBindings, terminalStates),
		onpress: () => {}
	};
	assert.equal(
		terminalReplies.rows.get(6).some((button) => button.id === promoted.id),
		false
	);
	assert.match(renderLog(items, 0, terminalReplies), /oj-check-answer[\s\S]*Stems job job-4: done/);
	const terminalSnapshot = conversation.ojConversationSnapshot(
		{ items, busy: false, history: [], done: 'stop' },
		'ready',
		false,
		terminalReplies
	);
	assert.equal(terminalSnapshot.items.at(-1).text, work['stems_job:job-4'].message);
});
