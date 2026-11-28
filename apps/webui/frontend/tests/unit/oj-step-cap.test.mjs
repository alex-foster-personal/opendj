/**
 * OJ step cap warnings (OJ-16244): the last three tool steps of a reply colour their pill titles
 * green, orange and red, from the steps_left the engine streams.
 *
 * - if a tool_call with steps_left does not parse then broken (the panel drops the whole reply)
 * - if the card loses steps_left then broken (no warning before the cap)
 * - if steps_left 3, 2, 1 do not mark their cards then broken (his green, orange, red titles)
 */
import assert from 'node:assert/strict';
import { before, test } from 'node:test';

import { loadSvelteSsrModule } from './load-svelte-ssr.mjs';
import { loadTypeScriptModule } from './load-typescript.mjs';

let ssr;
let session;
let api;
let contract;

before(async () => {
	ssr = await loadSvelteSsrModule(
		[
			"export { default as Log } from '$lib/components/assistant/AgentSidebarConversationLog.svelte';",
			"export { render } from 'svelte/server';"
		].join('\n')
	);
	session = await loadTypeScriptModule('src/lib/assistant/agent-session.ts');
	api = await loadTypeScriptModule('src/lib/assistant/agent-api.ts');
	contract = await loadTypeScriptModule('src/lib/assistant/agent-contract.ts');
});

const call = (id) => ({ id, name: 'app_state', arguments: {} });

test('OJ-16244: the cap is 30 and steps_left and step_cap parse', () => {
	assert.equal(contract.MAX_TOOL_ROUNDS, 30);
	const line = JSON.stringify({ type: 'tool_call', call: call('a'), gate: 'read', steps_left: 3 });
	assert.equal(api.parseAgentLine(line).steps_left, 3);
	const done = JSON.stringify({ type: 'done', reason: 'turn_cap', step_cap: 30 });
	assert.equal(api.parseAgentLine(done).step_cap, 30);
	assert.throws(() =>
		api.parseAgentLine(
			JSON.stringify({ type: 'tool_call', call: call('b'), gate: 'read', steps_left: 'x' })
		)
	);
});

test('OJ-16244: the last three steps mark their cards 3, 2, 1', () => {
	let s = session.startTurn(session.EMPTY_SESSION, 'own the set');
	s = session.foldEvents(
		s,
		[4, 3, 2, 1].map((left, n) => ({
			type: 'tool_call',
			call: call(`c${n}`),
			gate: 'read',
			steps_left: left
		}))
	);
	const tools = s.items.filter((i) => i.kind === 'tool');
	assert.deepEqual(
		tools.map((t) => t.stepsLeft),
		[4, 3, 2, 1]
	);
	const body = ssr.render(ssr.Log, {
		props: {
			items: tools,
			busy: false,
			done: 'stop',
			availability: 'ready',
			open: {},
			canAnswerHeld: true,
			nextHeld: undefined,
			thinking: false,
			onsend: () => {},
			onapprove: () => {},
			ondecline: () => {},
			ontoggle: () => {}
		}
	}).body;
	for (const left of [3, 2, 1]) assert.match(body, new RegExp(`class="[^"]*left-${left}[^"]*"`));
	assert.doesNotMatch(body, /left-4/);
});
