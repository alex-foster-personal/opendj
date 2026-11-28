/**
 * Top bar JOBS hover text is plain DJ words (src/lib/rb/jobs-tooltip.ts), F7.
 */
import assert from 'node:assert/strict';
import { before, test } from 'node:test';

import { loadTypeScriptModule } from './load-typescript.mjs';

let jobsTooltipText;
before(async () => {
	({ jobsTooltipText } = await loadTypeScriptModule('src/lib/rb/jobs-tooltip.ts'));
});

test('[if] no job is active [then] the text says no background work, [else stop].', () => {
	const text = jobsTooltipText([{ kind: 'stems.separate', status: 'succeeded' }]);
	assert.equal(text, 'No background work running. Click to see recent work.');
});

test('[if] jobs are running [then] the text counts them and names the work in plain words, [else stop].', () => {
	const text = jobsTooltipText([
		{ kind: 'stems.separate', status: 'running' },
		{ kind: 'stems.separate', status: 'queued' },
		{ kind: 'anlz.cache_rebuild', status: 'running' },
		{ kind: 'cloud.hydrate', status: 'failed' }
	]);
	assert.equal(
		text,
		'Background work: 3 in progress (separate stems, rebuild analysis cache). Click for details.'
	);
});

test('[if] any state is shown [then] no internal topic name or daemon word leaks, [else stop].', () => {
	for (const jobs of [[], [{ kind: 'stems.separate', status: 'running' }]]) {
		assert.doesNotMatch(jobsTooltipText(jobs), /daemon|jobs\.updated|topic|engine/i);
	}
});
