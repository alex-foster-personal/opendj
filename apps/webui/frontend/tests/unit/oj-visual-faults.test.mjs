/**
 * OJ panel faults seen on screen (VISUAL-CHECK.md, Mon 16 Nov 2026), requirement OJ-15435.
 *
 * - F1: if any card prints a raw track or playlist id, or a resolved deck load does not name the track, then broken
 * - F2: if the card sentence cannot shrink (flex: none, no ellipsis) or a typed card adds the raw argument summary, then broken
 * - F3: if the Approvals button keeps its tooltip while the popover is open, then broken
 * - F4: if the working fill is a flat tint block with a hard edge, then broken
 * - F5: if a refused model address blames the internet, then broken
 * - F6: if the speed chip shows the raw model id as text, then broken
 */
import assert from 'node:assert/strict';
import { before, test } from 'node:test';

import { readFrontendSource } from './engine-source.mjs';
import { loadSvelteSsrModule } from './load-svelte-ssr.mjs';
import { loadTypeScriptModule } from './load-typescript.mjs';

let labels;
let typed;
let typed2;
let ssr;

const ID = '3dc139adf5b14ce776937e19861216d7c1b48583';
const PL = 'a91f00c2e5d1b7a4c3e2f1d0c9b8a7f6e5d4c3b2';

before(async () => {
	labels = await loadTypeScriptModule('src/lib/assistant/agent-labels.ts');
	typed = await loadTypeScriptModule('src/lib/assistant/agent-labels-typed.ts');
	typed2 = await loadTypeScriptModule('src/lib/assistant/agent-labels-typed-2.ts');
	ssr = await loadSvelteSsrModule(
		[
			"export { default as Log } from '$lib/components/assistant/AgentSidebarConversationLog.svelte';",
			"export { render } from 'svelte/server';"
		].join('\n')
	);
});

const ALL_ID_ARGS = { stable_id: ID, survivor: ID, stable_ids: [ID], playlist_id: PL, deck: 2 };

test('OJ-15435 F1: no typed card ever prints a track or playlist id', () => {
	for (const name of [
		...Object.keys(typed.TYPED_TOOL_LABEL),
		...Object.keys(typed2.TYPED_TOOL_LABEL_2)
	]) {
		for (const names of [{}, { [ID]: 'Acceptance Drift by Open DJ', [PL]: 'Warm up' }]) {
			const text = labels.toolLabel(name, ALL_ID_ARGS, names);
			assert.ok(
				!text.includes(ID.slice(0, 10)) && !text.includes(PL.slice(0, 10)),
				`${name}: ${text}`
			);
		}
	}
});

test('OJ-15435 F1: a deck load names the track and its artist, or says a track', () => {
	assert.equal(
		labels.toolLabel(
			'deck_load',
			{ deck: 2, stable_id: ID },
			{ [ID]: 'Acceptance Drift by Open DJ' }
		),
		'Load Acceptance Drift by Open DJ on deck 2'
	);
	assert.equal(labels.toolLabel('deck_load', { deck: 2, stable_id: ID }), 'Load a track on deck 2');
	assert.equal(
		labels.toolLabel('playlist_rename', { playlist_id: PL, name: 'Peak' }, { [PL]: 'Warm up' }),
		'Rename playlist "Warm up" to "Peak"'
	);
});

function card(overrides = {}) {
	return {
		kind: 'tool',
		call: { id: 'c1', name: 'deck_load', arguments: { deck: 2, stable_id: ID } },
		gate: 'confirm',
		status: 'ok',
		reason: null,
		result: {},
		error: null,
		preapproved: true,
		names: { [ID]: 'Acceptance Drift by Open DJ' },
		...overrides
	};
}

function renderLog(items) {
	return ssr.render(ssr.Log, {
		props: {
			items,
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
}

test('OJ-15435 F1/F2: the rendered card names the track, keeps the Pre-approved tag, and shows no raw id', () => {
	const body = renderLog([card()]);
	assert.match(body, /class="tool-name[^"]*"[^>]*>Load Acceptance Drift by Open DJ on deck 2</);
	assert.match(body, /Pre-approved/);
	assert.ok(!body.includes(ID), 'the id stays in the arguments under the toggle, not in the row');
});

test('OJ-15435 F2: the card sentence shrinks with an ellipsis so the state tag stays inside the panel', async () => {
	const source = await readFrontendSource(
		'src/lib/components/assistant/AgentSidebarConversationLog.svelte'
	);
	const rule = source.match(/\n\t\.tool-name \{([^}]*)\}/)[1];
	assert.doesNotMatch(rule, /flex:\s*none/);
	assert.match(rule, /min-width:\s*0/);
	assert.match(rule, /text-overflow:\s*ellipsis/);
	assert.match(
		rule,
		/-webkit-line-clamp:\s*2/,
		'two lines keep the deck number visible after a long title'
	);
	assert.match(source.match(/\n\t\.tool-state \{([^}]*)\}/)[1], /flex:\s*none/);
});

test('OJ-15435 F3: the Approvals button has no tooltip while its popover is open', async () => {
	const source = await readFrontendSource('src/lib/components/assistant/OjApprovalsMenu.svelte');
	assert.match(source, /title=\{open \? undefined : /);
});

test('OJ-15435 F4: the working fill is a soft gradient with a surface line, not a flat tint block', async () => {
	const source = await readFrontendSource('src/lib/components/assistant/OjAgentHeader.svelte');
	const rule = source.match(/\.oj-agent-juice \{([^}]*)\}/)[1];
	assert.match(rule, /linear-gradient\(/);
});

test('OJ-15435 F5: a refused model address does not blame the internet; a timeout does', () => {
	assert.doesNotMatch(labels.errorText('assistant_upstream_refused', ''), /internet/);
	assert.match(labels.errorText('assistant_upstream_refused', ''), /refused/);
	assert.match(labels.errorText('assistant_upstream_unreachable', ''), /internet/);
});

test('OJ-15435 F6: the speed chip reads as words, the model id only in its tooltip', () => {
	const body = renderLog([
		{ kind: 'user', text: 'hello' },
		{
			kind: 'tier',
			tier: 'fast',
			model: 'google/gemini-3.7-flash',
			reason: 'default: short request'
		}
	]);
	const chip = body.match(/<span class="tier[^"]*"[^>]*>([\s\S]*?)<\/span>/);
	assert.ok(chip, body);
	assert.match(chip[1], /Quick/);
	assert.doesNotMatch(chip[1], /gemini/);
	assert.match(chip[0], /title="[^"]*gemini-3\.7-flash/);
});

test('OJ-15644 F10: no speed chip says "answer", since a turn may end in a held action', () => {
	for (const text of [...Object.values(labels.TIER_CHIP), ...Object.values(labels.TIER_TITLE)])
		assert.doesNotMatch(text, /answer/i, text);
});
