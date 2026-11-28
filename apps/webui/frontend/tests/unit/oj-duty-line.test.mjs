/**
 * OJ duties (OJ-16261b): the panel's watching line, through the pure duties-api.ts helpers and an
 * SSR render of OjDutyLine.
 */
import assert from 'node:assert/strict';
import { before, test } from 'node:test';

import { loadSvelteSsrModule } from './load-svelte-ssr.mjs';
import { loadTypeScriptModule } from './load-typescript.mjs';

let api;
let ssr;

before(async () => {
	api = await loadTypeScriptModule('src/lib/assistant/duty-format.ts');
	ssr = await loadSvelteSsrModule(
		[
			"export { default as OjDutyLine } from '$lib/components/assistant/OjDutyLine.svelte';",
			"export { default as OjPlanList } from '$lib/components/assistant/OjPlanList.svelte';",
			"export { render } from 'svelte/server';"
		].join('\n')
	);
});

const DUTY = {
	id: 'duty-1',
	kind: 'run_set',
	title: '"Warm up"',
	state: 'live',
	line: 'Watching "Warm up", track 2 of 6. Started track 2 on deck 2 as the last one ended.',
	last_check_at: '2026-11-18T18:00:00Z',
	watch_only: false,
	actions: 1
};

test('if the heartbeat age is wrong then the line lies about how fresh the watch is', () => {
	assert.equal(
		api.checkedAgo('2026-11-18T18:00:00Z', Date.parse('2026-11-18T18:00:03Z')),
		'checked 3 s ago'
	);
	assert.equal(api.checkedAgo(null, 0), 'not checked yet');
});

test('if a live duty draws no line with a stop button then he cannot see or end what OJ watches', () => {
	const { body } = ssr.render(ssr.OjDutyLine, {
		props: { duties: [DUTY], now: Date.parse('2026-11-18T18:00:02Z'), oncancel: () => {} }
	});
	assert.match(body, /data-testid="oj-duty-line"/);
	assert.match(body, /track 2 of 6/);
	assert.match(body, /checked 2 s ago/);
	assert.match(body, /Stop watching/);
});

test('if no duty is live then the panel draws nothing extra', () => {
	const { body } = ssr.render(ssr.OjDutyLine, {
		props: { duties: [], now: 0, oncancel: () => {} }
	});
	assert.doesNotMatch(body, /oj-duty-line/);
});

test('if the plan is not drawn as a checklist with its count then he cannot follow what OJ means to do', () => {
	const plan = {
		title: 'Vocal swaps',
		steps: [
			{ id: 1, text: 'Swap vocals on track 1', state: 'done', note: null },
			{ id: 2, text: 'Swap vocals on track 2', state: 'in_progress', note: null },
			{ id: 3, text: 'Swap vocals on track 3', state: 'pending', note: null }
		]
	};
	const { body } = ssr.render(ssr.OjPlanList, { props: { plan } });
	assert.match(body, /data-testid="oj-plan"/);
	assert.match(body, /Plan: Vocal swaps \(1 of 3 done\)/);
	assert.match(body, /doing now/);
	assert.doesNotMatch(ssr.render(ssr.OjPlanList, { props: { plan: null } }).body, /oj-plan/);
});
