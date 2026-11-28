/**
 * OJ-SKILLS: the buttons a skill tool's result carries (skill_save, skill_delete, skill_restore),
 * in the reply_buttons shape, drawn under the reply after OJ's own.
 *
 * [if] a skill_save result's Undo button is not drawn, runs a different call than it carries, comes
 * before OJ's own reply_buttons, or a failed skill_save draws one [then] broken.
 */
import assert from 'node:assert/strict';
import { before, test } from 'node:test';

import { loadTypeScriptModule } from './load-typescript.mjs';

let buttons;
before(async () => {
	buttons = await loadTypeScriptModule('src/lib/assistant/oj-buttons.ts');
});

let n = 0;
function tool(name, args, result, status = 'ok') {
	n += 1;
	return {
		kind: 'tool',
		call: { id: `s${n}`, name, arguments: args },
		gate: 'read',
		status,
		reason: null,
		result,
		error: null,
		preapproved: true,
		names: {}
	};
}
const idle = { freeDeck: null, kept: {} };
const undo = { label: 'Undo', tool: 'skill_restore', arguments: { name: 'warm-up', version: 2 } };

test('if a skill_save result carries Undo and it is not drawn with that exact call, then broken', () => {
	const items = [
		{ kind: 'user', text: 'save that as a skill' },
		tool('skill_save', { name: 'warm-up' }, { name: 'warm-up', buttons: [undo] }),
		{ kind: 'text', text: 'Saved warm-up.' }
	];
	const [row] = buttons.ojReplyButtons(items, false, idle).values();
	assert.deepEqual(row, [
		{
			id: `${items[1].call.id}:0`,
			label: 'Undo',
			action: { kind: 'tool', tool: 'skill_restore', arguments: { name: 'warm-up', version: 2 } }
		}
	]);
});

test('if skill buttons come before OJ own reply_buttons, or a failed save draws one, then broken', () => {
	const items = [
		{ kind: 'user', text: 'delete it' },
		tool(
			'skill_save',
			{ name: 'x' },
			{ buttons: [{ label: 'Undo', tool: 'skill_delete', arguments: { name: 'x' } }] },
			'error'
		),
		tool(
			'skill_delete',
			{ name: 'warm-up' },
			{
				deleted: 'warm-up',
				buttons: [{ label: 'Bring it back', tool: 'skill_restore', arguments: { name: 'warm-up' } }]
			}
		),
		tool(
			'reply_buttons',
			{},
			{ buttons: [{ label: 'Not now', tool: 'feedback_log', arguments: {} }] }
		),
		{ kind: 'text', text: 'Deleted.' }
	];
	const [row] = buttons.ojReplyButtons(items, false, idle).values();
	assert.deepEqual(
		row.map((b) => b.label),
		['Not now', 'Bring it back']
	);
});

test('if a skill_offer result (Save as skill, Not now) is not drawn like skill_save, then broken', () => {
	const draft = { name: 'warm-up', description: 'Use when warming up.', body: '1. a\n2. b\n3. c' };
	const items = [
		{ kind: 'user', text: 'always start soft' },
		tool('skill_offer', draft, {
			buttons: [
				{ label: 'Save as skill', tool: 'skill_save', arguments: draft },
				{ label: 'Not now', tool: 'memory_add', arguments: { text: 'no skill for warm-up' } }
			]
		}),
		{ kind: 'text', text: 'Want me to keep that as a skill?' }
	];
	const [row] = buttons.ojReplyButtons(items, false, idle).values();
	assert.deepEqual(
		row.map((b) => [b.label, b.action.tool]),
		[
			['Save as skill', 'skill_save'],
			['Not now', 'memory_add']
		]
	);
});
