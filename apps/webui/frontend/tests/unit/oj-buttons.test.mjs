/**
 * OJ3: the buttons under each OJ reply. OJ's own (reply_buttons), a jump it held back while a deck
 * played, and the defaults: Show it after a new playlist or set, Undo after an edit, Load on deck N
 * after a search.
 *
 * [if] a reply gets a button it does not need, more than four, or a button that runs a different
 * call than its label says [then] one click does the wrong thing, [else stop].
 */
import assert from 'node:assert/strict';
import { before, test } from 'node:test';

import { readFrontendSource } from './engine-source.mjs';
import { loadTypeScriptModule } from './load-typescript.mjs';

let buttons;
before(async () => {
	buttons = await loadTypeScriptModule('src/lib/assistant/oj-buttons.ts');
});

const user = (text) => ({ kind: 'user', text });
const text = (t) => ({ kind: 'text', text: t });
let n = 0;
function tool(name, args, result, status = 'ok') {
	n += 1;
	return {
		kind: 'tool',
		call: { id: `c${n}`, name, arguments: args },
		gate: 'confirm',
		status,
		reason: null,
		result,
		error: null,
		preapproved: true,
		names: {}
	};
}
const idle = { freeDeck: 2, kept: {} };
const labels = (rows) => [...rows.values()].map((row) => row.map((b) => b.label));

test('a new playlist gets one Show it that jumps to it', () => {
	const items = [
		user('make a playlist'),
		tool('playlist_create', { name: 'Warm Up' }, { playlist_id: 'pl-1', name: 'Warm Up' }),
		text('Done.')
	];
	const rows = buttons.ojReplyButtons(items, false, idle);
	assert.deepEqual([...rows.keys()], [2]);
	assert.deepEqual(rows.get(2), [
		{
			id: `${items[1].call.id}:show`,
			label: 'Show it',
			action: { kind: 'jump', target: { place: 'playlist', playlist_id: 'pl-1' } }
		}
	]);
});

test('a new set inside a playlist: Show it opens the set, not only its playlist', () => {
	const items = [
		user('make a set'),
		tool('playlist_create', { name: 'Fri' }, { playlist_id: 'pl-1' }),
		tool('set_create', { playlist_id: 'pl-1', name: 'Peak' }, { set: { set_id: 3, name: 'Peak' } }),
		text('Saved.')
	];
	const [row] = buttons.ojReplyButtons(items, false, idle).values();
	assert.deepEqual(
		row.map((b) => [b.label, b.action.target]),
		[['Show it', { place: 'set', playlist_id: 'pl-1', set_id: 3 }]]
	);
});

test('no Show it when OJ already took him there in the same reply', () => {
	const items = [
		user('make a playlist and show me'),
		tool('playlist_create', { name: 'A' }, { playlist_id: 'pl-1' }),
		tool(
			'view_open',
			{ place: 'playlist', playlist_id: 'pl-1' },
			{ place: { place: 'playlist', playlist_id: 'pl-1' }, jumped: true }
		),
		text('Here it is.')
	];
	assert.deepEqual(labels(buttons.ojReplyButtons(items, false, idle)), []);
});

test('a jump OJ held back while a deck played becomes a Show it button', () => {
	const place = { place: 'mode', mode: 'library' };
	const items = [
		user('go to library'),
		tool('view_open', place, { place, jumped: false, reason: 'x' }),
		text('A deck is playing.')
	];
	const [row] = buttons.ojReplyButtons(items, false, idle).values();
	assert.deepEqual(
		row.map((b) => [b.label, b.action]),
		[['Show it', { kind: 'jump', target: place }]]
	);
});

test('after a search, Load on deck N for the top loadable result on a free deck, and none without one', () => {
	const result = {
		items: [
			{ stable_id: 'far', loadable: false },
			{ stable_id: 'oj-001', loadable: true }
		]
	};
	const items = [
		user('find night'),
		tool('library_search', { query: 'night' }, result, 'ok'),
		text('Two hits.')
	];
	const [row] = buttons.ojReplyButtons(items, false, idle).values();
	assert.deepEqual(
		row.map((b) => [b.label, b.action]),
		[
			[
				'Load on deck 2',
				{ kind: 'tool', tool: 'deck_load', arguments: { deck: 2, stable_id: 'oj-001' } }
			]
		]
	);
	assert.deepEqual(labels(buttons.ojReplyButtons(items, false, { freeDeck: null, kept: {} })), []);
});

test('a pressed Load keeps the deck it loaded; an unpressed one follows the free deck', () => {
	const items = [
		user('find night'),
		tool(
			'library_search',
			{ query: 'night' },
			{ items: [{ stable_id: 'oj-001', loadable: true }] }
		),
		text('One hit.')
	];
	const [[pressed]] = buttons.ojReplyButtons(items, false, { freeDeck: 1, kept: {} }).values();
	assert.equal(pressed.label, 'Load on deck 1');
	// Deck 1 is now full, so the lowest free deck is 2: the spent button must still say deck 1.
	const kept = { [pressed.id]: pressed };
	const after = (freeDeck) =>
		[...buttons.ojReplyButtons(items, false, { freeDeck, kept }).values()].flat();
	assert.deepEqual(after(2), [pressed]);
	assert.deepEqual(after(null), [pressed]);
	assert.deepEqual(labels(buttons.ojReplyButtons(items, false, { freeDeck: 3, kept: {} })), [
		['Load on deck 3']
	]);
});

test('after an edit, one Undo that steps back that kind of edit', () => {
	const items = [
		user('add these and tag them'),
		tool('playlist_add_tracks', { playlist_id: 'pl-1', stable_ids: ['a'] }, {}),
		text('Added.')
	];
	const [row] = buttons.ojReplyButtons(items, false, idle).values();
	assert.deepEqual(
		row.map((b) => [b.label, b.action]),
		[['Undo', { kind: 'tool', tool: 'playlist_undo', arguments: {} }]]
	);
	const tags = [
		user('tag it'),
		tool('tag_assign', { tag: 'x', stable_ids: ['a'] }, {}),
		text('Tagged.')
	];
	const [tagRow] = buttons.ojReplyButtons(tags, false, idle).values();
	assert.deepEqual(
		tagRow.map((b) => b.action.tool),
		['undo_last']
	);
});

test("OJ's own buttons come first, duplicates by label drop, and a reply never shows more than four", () => {
	const own = {
		buttons: [
			{ label: 'Show it', place: { place: 'playlist', playlist_id: 'pl-9' } },
			{ label: 'Open Library', place: { place: 'mode', mode: 'library' } },
			{ label: 'Play deck 1', tool: 'command', arguments: { verb: 'play 1' } },
			{ label: 'Go to deck 2', place: { place: 'deck', deck: 2 } }
		]
	};
	const items = [
		user('do it all'),
		tool('playlist_create', { name: 'A' }, { playlist_id: 'pl-1' }),
		tool('playlist_add_tracks', { playlist_id: 'pl-1' }, {}),
		tool('reply_buttons', own, own, 'ok'),
		text('Done.')
	];
	const [row] = buttons.ojReplyButtons(items, false, idle).values();
	assert.deepEqual(
		row.map((b) => b.label),
		['Show it', 'Open Library', 'Play deck 1', 'Go to deck 2']
	);
	assert.deepEqual(row[0].action.target, { place: 'playlist', playlist_id: 'pl-9' });
});

test('a reply still being written, or a failed call, gets no buttons', () => {
	const items = [user('make one'), tool('playlist_create', { name: 'A' }, { playlist_id: 'pl-1' })];
	assert.deepEqual(labels(buttons.ojReplyButtons(items, true, idle)), []);
	const failed = [
		user('make one'),
		tool('playlist_create', { name: 'A' }, null, 'failed'),
		text('No.')
	];
	assert.deepEqual(labels(buttons.ojReplyButtons(failed, false, idle)), []);
});

test('each reply keeps its own row, keyed by its last item', () => {
	const items = [
		user('one'),
		tool('playlist_create', { name: 'A' }, { playlist_id: 'pl-1' }),
		text('A.'),
		user('two'),
		tool('playlist_create', { name: 'B' }, { playlist_id: 'pl-2' }),
		text('B.')
	];
	const rows = buttons.ojReplyButtons(items, false, idle);
	assert.deepEqual([...rows.keys()], [2, 5]);
	assert.deepEqual(rows.get(5)[0].action.target.playlist_id, 'pl-2');
});

test('every button id is unique across the conversation', () => {
	const items = [
		user('one'),
		tool('playlist_create', { name: 'A' }, { playlist_id: 'pl-1' }),
		tool('playlist_add_tracks', { playlist_id: 'pl-1' }, {}),
		text('A.')
	];
	const ids = [...buttons.ojReplyButtons(items, false, idle).values()].flat().map((b) => b.id);
	assert.equal(new Set(ids).size, ids.length);
});

//----- pressing

const jumpButton = {
	id: 'c1:show',
	label: 'Show it',
	action: { kind: 'jump', target: { place: 'playlist', playlist_id: 'pl-1' } }
};
const toolButton = {
	id: 'c2:undo',
	label: 'Undo',
	action: { kind: 'tool', tool: 'playlist_undo', arguments: {} }
};
const idleState = { status: 'idle', message: null };

function pressDeps({ jump = async () => ({ ok: true }), answers = [] } = {}) {
	const posts = [];
	return {
		posts,
		deps: {
			jump,
			post: async (body) => {
				posts.push(body);
				return answers.shift();
			}
		}
	};
}

test('a jump button moves and shows done; a gone target says so and moves nothing', async () => {
	const ok = pressDeps();
	assert.deepEqual(await buttons.pressOjButton(jumpButton, idleState, ok.deps), {
		status: 'done',
		message: null
	});
	assert.deepEqual(ok.posts, []);
	const gone = pressDeps({
		jump: async () => ({ ok: false, reason: 'gone', message: 'That playlist is gone.' })
	});
	assert.deepEqual(await buttons.pressOjButton(jumpButton, idleState, gone.deps), {
		status: 'gone',
		message: 'That playlist is gone.'
	});
});

test('a tool button posts exactly its call once and shows done or the failure in place', async () => {
	const ok = pressDeps({ answers: [{ status: 200, body: { ok: true, result: {}, error: null } }] });
	assert.deepEqual(await buttons.pressOjButton(toolButton, idleState, ok.deps), {
		status: 'done',
		message: null
	});
	assert.deepEqual(ok.posts, [{ tool: 'playlist_undo', arguments: {}, confirm_delete: false }]);
	const failed = pressDeps({
		answers: [
			{
				status: 200,
				body: {
					ok: false,
					result: null,
					error: { code: 'engine_error', message: 'POST /api/v1/undo -> 409: changed' }
				}
			}
		]
	});
	assert.deepEqual(await buttons.pressOjButton(toolButton, idleState, failed.deps), {
		status: 'failed',
		message: 'POST /api/v1/undo -> 409: changed'
	});
	const gone = pressDeps({
		answers: [
			{
				status: 200,
				body: {
					ok: false,
					error: { code: 'engine_error', message: 'GET /api/v1/playlists/x -> 404: not found' }
				}
			}
		]
	});
	assert.equal((await buttons.pressOjButton(toolButton, idleState, gone.deps)).status, 'gone');
});

test('deleting tracks needs a second press: the first asks, the second sends the yes', async () => {
	const refusal = {
		status: 409,
		body: {
			detail: {
				code: 'assistant_press_needs_yes',
				message: 'This deletes tracks. Press again to confirm.'
			}
		}
	};
	const run = pressDeps({ answers: [refusal, { status: 200, body: { ok: true } }] });
	const first = await buttons.pressOjButton(toolButton, idleState, run.deps);
	assert.deepEqual(first, {
		status: 'confirm',
		message: 'This deletes tracks. Press again to confirm.'
	});
	assert.deepEqual(await buttons.pressOjButton(toolButton, first, run.deps), {
		status: 'done',
		message: null
	});
	assert.deepEqual(
		run.posts.map((p) => p.confirm_delete),
		[false, true]
	);
});

test('the sidebar never reads the page query for its buttons (the query includes the snapshot that lists them)', async () => {
	// A free-deck check through queryPerformanceState looped query -> snapshot -> buttons -> query on the rig.
	const source = await readFrontendSource('src/lib/components/assistant/AgentSidebar.svelte');
	assert.doesNotMatch(source, /queryPerformanceState/);
});

test('a reply that made a playlist offers Show it alone, not Undo or Load for its own fill', () => {
	const items = [
		user('make a playlist with both tracks'),
		tool('library_search', { query: '' }, { items: [{ stable_id: 'oj-001', loadable: true }] }),
		tool('playlist_create', { name: 'A' }, { playlist_id: 'pl-1' }),
		tool('playlist_add_tracks', { playlist_id: 'pl-1' }, {}),
		text('Made it.')
	];
	assert.deepEqual(labels(buttons.ojReplyButtons(items, false, idle)), [['Show it']]);
});

test("OJ's own button and a default for the same place are one button, OJ's label kept", () => {
	const own = {
		buttons: [{ label: 'Show playlist', place: { place: 'playlist', playlist_id: 'pl-1' } }]
	};
	const items = [
		user('make a playlist'),
		tool('playlist_create', { name: 'A' }, { playlist_id: 'pl-1' }),
		tool('reply_buttons', own, own),
		text('Made it.')
	];
	assert.deepEqual(labels(buttons.ojReplyButtons(items, false, idle)), [['Show playlist']]);
});

// OJ-17088: synthesized producer payloads exercise the real binding and press fold.
const startDuty = (id) => tool('set_run', {}, { duty: { id, line: 'Watching warmup.' } });
const startJob = (id) => tool('stems_generate', {}, { job_id: id });
const checks = (items, work = {}, kept = {}) =>
	[...buttons.ojReplyButtons(items, false, { ...idle, work, kept }).values()].flat();

test('Check binds each explicit producer target before optional buttons, at its original reply', () => {
	const own = { buttons: ['A', 'B', 'C', 'D'].map((label) => ({ label, tool: label })) };
	const a = startDuty('warmup');
	const b = startJob('separation');
	const items = [
		user('start'),
		a,
		b,
		tool('reply_buttons', {}, own),
		text('Started.'),
		user('thanks'),
		text('Welcome.')
	];
	const rows = buttons.ojReplyButtons(items, false, idle);
	assert.deepEqual([...rows.keys()], [4]);
	const row = rows.get(4);
	assert.equal(row.length, 4);
	assert.deepEqual(
		row.slice(0, 2).map((b) => b.label),
		['Check', 'Check']
	);
	assert.deepEqual(row[0].work, { kind: 'duty', id: 'warmup' });
	assert.deepEqual(row[0].action, {
		kind: 'tool',
		tool: 'duty_list',
		arguments: { duty_id: 'warmup' }
	});
	assert.deepEqual(row[1].action, {
		kind: 'tool',
		tool: 'stems_job',
		arguments: { job_id: 'separation' }
	});
	assert.notEqual(row[0].id, row[1].id);
});

test('terminal targets disappear even if pressed, and unrelated live targets remain', () => {
	const items = [user('go'), startDuty('a'), startJob('b'), text('Started.')];
	const initial = checks(items);
	const kept = Object.fromEntries(initial.map((b) => [b.id, b]));
	assert.deepEqual(
		checks(items, { 'duty:a': { live: false } }, kept).map((b) => b.work.id),
		['b']
	);
	assert.equal(
		checks(items, { 'duty:a': { live: false }, 'stems_job:b': { live: false } }, kept).length,
		0
	);
	assert.equal(
		checks([user('go'), { ...startDuty('a'), status: 'failed' }, text('Failed.')]).length,
		0
	);
	assert.equal(checks([user('go'), startJob('  '), text('No.')]).length, 0);
});

test('Check reads exactly one target repeatedly and returns a concise inline answer', async () => {
	const [button] = checks([user('go'), startDuty('a'), text('Started.')]);
	const result = {
		id: 'a',
		state: 'live',
		line: 'Watching\n  warmup. Next track armed.',
		unrelated: 'not shown'
	};
	const run = pressDeps({
		answers: Array.from({ length: 2 }, () => ({ status: 200, body: { ok: true, result } }))
	});
	const first = await buttons.pressOjButton(button, idleState, run.deps);
	assert.deepEqual(first, { status: 'idle', message: 'Watching warmup. Next track armed.' });
	assert.equal(buttons.ojButtonStateWords(first), null);
	assert.deepEqual(await buttons.pressOjButton(button, first, run.deps), first);
	assert.deepEqual(
		run.posts,
		Array.from({ length: 2 }, () => ({
			tool: 'duty_list',
			arguments: { duty_id: 'a' },
			confirm_delete: false
		}))
	);
	assert.equal(buttons.canPressOjButton(button, { status: 'running', message: null }), false);
	assert.equal(buttons.canPressOjButton(button, first), true);
	assert.equal(buttons.canPressOjButton(toolButton, { status: 'done', message: null }), false);
});

test('Check validates its scoped payload and explicitly describes terminal or missing targets', async () => {
	const [duty] = checks([user('go'), startDuty('a'), text('Started.')]);
	const [job] = checks([user('go'), startJob('b'), text('Started.')]);
	for (const result of [
		{},
		{ id: 'other', state: 'live', line: 'Wrong' },
		{ id: 'a', state: 'mystery' }
	]) {
		const run = pressDeps({ answers: [{ status: 200, body: { ok: true, result } }] });
		assert.equal((await buttons.pressOjButton(duty, idleState, run.deps)).status, 'failed');
	}
	const ended = pressDeps({
		answers: [
			{
				status: 200,
				body: {
					ok: true,
					result: {
						id: 'a',
						state: 'cancelled',
						line: 'Watching stale',
						ended_reason: 'you stopped it'
					}
				}
			}
		]
	});
	const answer = await buttons.pressOjButton(duty, idleState, ended.deps);
	assert.equal(answer.status, 'gone');
	assert.match(answer.message, /cancelled.*you stopped it/);
	assert.doesNotMatch(answer.message, /Watching/);
	for (const state of ['running', 'done', 'failed']) {
		const run = pressDeps({
			answers: [
				{
					status: 200,
					body: {
						ok: true,
						result: {
							job_id: 'b',
							state,
							returncode: state === 'running' ? null : 0,
							log_tail: 'secret log',
							command: 'private command'
						}
					}
				}
			]
		});
		const answer = await buttons.pressOjButton(job, idleState, run.deps);
		assert.equal(answer.status, state === 'running' ? 'idle' : 'gone');
		assert.match(answer.message, new RegExp(state));
		assert.doesNotMatch(answer.message, /secret|private/);
	}
	const missing = pressDeps({
		answers: [{ status: 200, body: { ok: false, error: { message: 'GET target -> 404' } } }]
	});
	assert.deepEqual(await buttons.pressOjButton(job, idleState, missing.deps), {
		status: 'gone',
		message: 'That work is no longer available.'
	});
});

test('work references validate explicit producer contracts and deduplicate each namespace', async () => {
	const work = await loadTypeScriptModule('src/lib/assistant/oj-work.ts');
	assert.deepEqual(
		work.ojWorkReferences([
			startDuty('same'),
			startDuty('same'),
			startJob('same'),
			{ ...startJob('failed'), status: 'failed' },
			startJob(' '),
			tool('engine_tool', {}, { job_id: 'unrelated' }),
			text('I promise to retry')
		]),
		[
			{ kind: 'duty', id: 'same' },
			{ kind: 'stems_job', id: 'same' }
		]
	);
	const long = work.readOjWorkResult(
		{ kind: 'duty', id: 'same' },
		{
			id: 'same',
			state: 'live',
			line: 'Watching\n warmup. '.repeat(100)
		}
	);
	assert.ok(long.message.length <= 240);
	assert.equal(long.message.includes('\n'), false);
});

test('an authoritative terminal read wins over a late live press answer without reviving Check', () => {
	const items = [user('go'), startJob('one'), text('Started.')];
	const rows = buttons.ojReplyButtons(items, false, idle);
	const [button] = [...rows.values()].flat();
	const states = { [button.id]: { status: 'idle', message: 'Stems job one: running.' } };
	const work = { 'stems_job:one': { live: false, message: 'Stems job one: done (exit 0).' } };
	const resolved = buttons.ojWorkButtonStates(rows, states, work);
	assert.equal(resolved[button.id].status, 'gone');
	assert.equal(
		buttons.ojWorkAnswers(rows, resolved).get(2)[0].message,
		work['stems_job:one'].message
	);
	assert.equal(checks(items, work).length, 0);
	const unavailable = buttons.ojWorkButtonStates(rows, states, {
		'stems_job:one': { live: false }
	});
	assert.equal(unavailable[button.id].message, 'That work is no longer active.');
});

test('an explicit copy of the same status action cannot reappear after the bound Check ends', () => {
	const own = { buttons: [{ label: 'Check', tool: 'duty_list', arguments: { duty_id: 'one' } }] };
	const items = [user('go'), startDuty('one'), tool('reply_buttons', {}, own), text('Started.')];
	assert.deepEqual(
		checks(items).map((button) => button.label),
		['Check']
	);
	assert.equal(checks(items, { 'duty:one': { live: false } }).length, 0);
});
