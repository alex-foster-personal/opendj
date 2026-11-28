/**
 * The held card draws alternative actions in the alternative colour (OJ-16968).
 */
import assert from 'node:assert/strict';
import { before, test } from 'node:test';

import { loadSvelteSsrModule } from './load-svelte-ssr.mjs';

let ssr;

before(async () => {
	ssr = await loadSvelteSsrModule(
		[
			"export { default as AgentSidebarView } from '$lib/components/assistant/AgentSidebarView.svelte';",
			"export { render } from 'svelte/server';"
		].join('\n')
	);
});

const noop = () => {};

function heldCard(alternatives) {
	const item = {
		kind: 'tool',
		call: { id: 'call-1', name: 'deck_load', arguments: { deck: 1, stable_id: 't' } },
		gate: 'confirm',
		status: 'held',
		reason: 'Deck 1 is audible.',
		result: null,
		error: null,
		alternatives
	};
	return ssr.render(ssr.AgentSidebarView, {
		props: {
			items: [item],
			busy: false,
			done: 'needs_confirmation',
			availability: 'ready',
			ontier: noop,
			onsend: noop,
			onapprove: noop,
			ondecline: noop,
			onstop: noop,
			onnewchat: noop,
			onclose: noop
		}
	}).body;
}

test('a free-deck alternative is a button in the alternative colour', () => {
	/** [if] the held card has no alternatively-coloured button for the free deck [then] fail, [else stop]. */
	const body = heldCard([
		{
			id: 'call-1:alt-deck-3',
			label: 'Load onto deck 3',
			style: 'alternative',
			call: { id: 'call-1:alt-deck-3', name: 'deck_load', arguments: { deck: 3, stable_id: 't' } }
		}
	]);
	assert.ok(body.includes('Load onto deck 3'), body);
	assert.ok(body.includes('data-testid="oj-alternative"'), body);
	assert.ok(body.includes('class="alternative"') || body.includes('class="alternative '), body);
	assert.ok(body.includes('Do it'), body);
});
