/**
 * OJ approval modes in the panel (OJ-15336): the Approvals button, the Pre-approved card and the
 * keyless wording.
 *
 * - if the button does not show how many groups are ticked then broken
 * - if a pre-approved tool_call is folded as an ordinary card then broken (the owner cannot see it ran unasked)
 * - if the keyless notice says instant commands ask while Playback and levels is ticked (or the reverse) then broken
 * - if a tool_call event with a non-boolean preapproved parses then broken
 */
import assert from 'node:assert/strict';
import { before, test } from 'node:test';

import { loadSvelteSsrModule } from './load-svelte-ssr.mjs';
import { loadTypeScriptModule } from './load-typescript.mjs';

let ssr;
let session;
let labels;
let convo;
let api;

before(async () => {
	ssr = await loadSvelteSsrModule(
		[
			"export { default as OjApprovalsMenu } from '$lib/components/assistant/OjApprovalsMenu.svelte';",
			"export { render } from 'svelte/server';"
		].join('\n')
	);
	session = await loadTypeScriptModule('src/lib/assistant/agent-session.ts');
	labels = await loadTypeScriptModule('src/lib/assistant/agent-labels.ts');
	convo = await loadTypeScriptModule('src/lib/assistant/oj-conversation.ts');
	api = await loadTypeScriptModule('src/lib/assistant/agent-api.ts');
});

const GROUPS = [
	{ id: 'playback', label: 'Playback and levels', preapproved: true },
	{ id: 'decks', label: 'Loading decks', preapproved: true },
	{ id: 'transitions', label: 'Transitions and Auto DJ', preapproved: false },
	{ id: 'library', label: 'Library and playlist edits', preapproved: false },
	{ id: 'view', label: 'View and recorder', preapproved: false }
];

const html = (props) =>
	ssr.render(ssr.OjApprovalsMenu, { props: { onchange: () => {}, ...props } }).body;

test('OJ-15336: the button counts the ticked groups, and reads plain Approvals with none', () => {
	assert.match(html({ groups: GROUPS }), />Approvals 2\/5</);
	assert.match(html({ groups: GROUPS.map((g) => ({ ...g, preapproved: false })) }), />Approvals</);
	assert.match(html({ groups: null }), />Approvals</);
});

test('OJ-15336: a pre-approved call folds as a card marked preapproved, done after its result', () => {
	const call = { id: 'c1', name: 'deck_load', arguments: { deck: 2, stable_id: 'abc' } };
	let s = session.startTurn(session.EMPTY_SESSION, 'load a track on deck 2');
	s = session.foldEvents(s, [
		{ type: 'tool_call', call, gate: 'confirm', preapproved: true },
		{ type: 'tool_result', call_id: 'c1', ok: true, result: {}, error: null }
	]);
	const card = s.items.find((i) => i.kind === 'tool');
	assert.equal(card.preapproved, true);
	assert.equal(card.status, 'ok');
	assert.equal(session.heldCalls(s).length, 0, 'nothing waits for Do it');
	const snap = convo.ojConversationSnapshot(s, 'ready');
	assert.equal(snap.items.find((i) => i.kind === 'tool').preapproved, true);
	const plain = session.foldEvents(session.EMPTY_SESSION, [
		{ type: 'tool_call', call, gate: 'confirm' }
	]);
	assert.equal(plain.items[0].preapproved, false);
});

test('OJ-15336: the keyless notice follows the Playback and levels tick', () => {
	assert.match(labels.availabilityNotice('keyless', false), /OJ asks before running each one/);
	assert.match(labels.availabilityNotice('keyless', true), /They run at once/);
	assert.equal(labels.availabilityNotice('checking', true), labels.AVAILABILITY_NOTICE.checking);
});

test('OJ-15336: a tool_call line carries preapproved only as a boolean', () => {
	const call = { id: 'c1', name: 'x', arguments: {} };
	assert.equal(
		api.parseAgentLine(
			JSON.stringify({ type: 'tool_call', call, gate: 'confirm', preapproved: true })
		).preapproved,
		true
	);
	assert.ok(api.parseAgentLine(JSON.stringify({ type: 'tool_call', call, gate: 'read' })));
	assert.throws(() =>
		api.parseAgentLine(
			JSON.stringify({ type: 'tool_call', call, gate: 'read', preapproved: 'yes' })
		)
	);
});
