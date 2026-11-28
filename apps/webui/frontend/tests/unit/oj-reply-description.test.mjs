/**
 * Reply-button descriptions sit beside the OJ panel and are posted on press (OJ-16974).
 */
import assert from 'node:assert/strict';
import { before, test } from 'node:test';

import { loadTypeScriptModule } from './load-typescript.mjs';

let desc;
let buttons;
let session;
let conversation;

before(async () => {
	desc = await loadTypeScriptModule('src/lib/assistant/oj-reply-description.ts');
	buttons = await loadTypeScriptModule('src/lib/assistant/oj-buttons.ts');
	session = await loadTypeScriptModule('src/lib/assistant/agent-session.ts');
	conversation = await loadTypeScriptModule('src/lib/assistant/oj-conversation.ts');
});

test('the hover card sits beside the panel, not over it', () => {
	/** [if] the card is placed over the panel [then] fail, [else stop]. */
	const panel = { left: 800, right: 1100, top: 40, bottom: 800 };
	const button = { left: 820, right: 920, top: 400, bottom: 428 };
	const card = { width: 240, height: 64 };
	const viewport = { width: 1400, height: 900 };
	const pos = desc.descriptionBesidePanel(panel, button, card, viewport);
	assert.equal(pos.left, 800 - desc.DESCRIPTION_GAP_PX - 240);
	assert.ok(pos.left + 240 <= panel.left, 'must not overlap the panel');
	assert.equal(pos.top, 400);
});

test('when the left side does not fit, the card goes to the right of the panel', () => {
	/** [if] a tight left margin still covers the panel [then] fail, [else stop]. */
	const panel = { left: 20, right: 320, top: 40, bottom: 800 };
	const button = { left: 40, right: 140, top: 100, bottom: 128 };
	const pos = desc.descriptionBesidePanel(
		panel,
		button,
		{ width: 240, height: 40 },
		{ width: 800, height: 600 }
	);
	assert.ok(pos.left >= panel.right, `expected right of panel, got left=${pos.left}`);
});

test('a press line uses the label and the description', () => {
	/** [if] the posted line drops the description [then] fail, [else stop]. */
	assert.equal(
		desc.choiceLine('Show it', 'Open the playlist we just made.'),
		'Show it — Open the playlist we just made.'
	);
	assert.equal(desc.choiceLine('Undo'), 'Undo');
});

test('own buttons and the snapshot carry the description', () => {
	/** [if] a described button is dropped from the snapshot [then] fail, [else stop]. */
	const items = [
		{ kind: 'user', text: 'add a button' },
		{
			kind: 'tool',
			call: { id: 'c1', name: 'reply_buttons', arguments: { buttons: [] } },
			gate: 'read',
			status: 'ok',
			reason: null,
			result: {
				buttons: [
					{
						label: 'Show it',
						place: { place: 'playlist', playlist_id: 'pl-1' },
						description: 'Open the playlist we just made.'
					}
				]
			},
			error: null,
			preapproved: true,
			names: {}
		},
		{ kind: 'text', text: 'Here.' }
	];
	const rows = buttons.ojReplyButtons(items, false, { freeDeck: 2, kept: {} });
	const [row] = [...rows.values()];
	assert.equal(row[0].description, 'Open the playlist we just made.');
	const snap = conversation.ojConversationSnapshot(
		{ items, history: [], busy: false, done: 'stop' },
		'ready',
		false,
		{ rows, states: {} }
	);
	assert.equal(snap.buttons[0].description, 'Open the playlist we just made.');
});

test('recordChoice posts the line into the chat without opening a turn', () => {
	/** [if] a press does not show the chosen line before any later answer [then] fail, [else stop]. */
	const started = session.startTurn(session.EMPTY_SESSION, 'hello');
	const after = session.recordChoice(started, 'Show it — Open the playlist we just made.');
	assert.equal(after.busy, true);
	assert.deepEqual(after.items.at(-1), {
		kind: 'user',
		text: 'Show it — Open the playlist we just made.'
	});
	assert.deepEqual(after.history.at(-1), {
		role: 'user',
		content: 'Show it — Open the playlist we just made.'
	});
});

test('Check answer stays in its original snapshot row without recording a new choice', async () => {
	// Synthesized producer output; the real reducer, press and snapshot remain the subjects.
	const items = [
		{ kind: 'user', text: 'watch it' },
		{
			kind: 'tool',
			call: { id: 'watch', name: 'set_run', arguments: {} },
			gate: 'confirm',
			status: 'ok',
			result: { duty: { id: 'duty-one' } },
			error: null,
			reason: null,
			preapproved: false,
			names: {}
		},
		{ kind: 'text', text: 'Watching.' }
	];
	const rows = buttons.ojReplyButtons(items, false, { freeDeck: null, kept: {} });
	const [button] = rows.get(2);
	const answer = await buttons.pressOjButton(button, buttons.OJ_BUTTON_IDLE, {
		jump: async () => {
			throw new Error('Check must never jump');
		},
		post: async () => ({
			status: 200,
			body: {
				ok: true,
				result: {
					id: 'duty-one',
					state: 'live',
					line: 'Watching this set. Track 2 is playing.'
				}
			}
		})
	});
	const snapshot = conversation.ojConversationSnapshot(
		{ items, busy: false, history: [], done: 'stop' },
		'ready',
		false,
		{ rows, states: { [button.id]: answer } }
	);
	assert.equal(snapshot.items.length, 3);
	assert.equal(snapshot.buttons[0].message, answer.message);
	assert.equal(snapshot.buttons[0].status, 'idle');
	assert.equal(snapshot.buttons[0].description, undefined);
	assert.deepEqual([...rows.keys()], [2]);
});
