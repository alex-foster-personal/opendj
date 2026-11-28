/**
 * The farm-jobs panel's two-step re-enqueue (issue #15547): a first click
 * arms one row, only a second click re-enqueues, and a refusal is kept in
 * the engine's own words.
 *
 * Regression lines:
 *  - if cancel still re-enqueues then the second click is not a gate
 *  - if a 409 is replaced by a generic message then the operator cannot see
 *    why the engine refused
 *  - if a queued or running row can be armed then the panel offers an action
 *    the engine always refuses
 */
import assert from 'node:assert/strict';
import { before, test } from 'node:test';

import { loadTypeScriptModule } from './load-typescript.mjs';

let mod;
let errors;

function job(status, id = 'job-1') {
	return { id, status };
}

function spyReenqueue(impl = async () => undefined) {
	const calls = [];
	const fn = async (id) => {
		calls.push(id);
		return impl(id);
	};
	return { calls, fn };
}

before(async () => {
	mod = await loadTypeScriptModule('src/routes/admin/farm-reenqueue-confirm.ts');
	errors = await loadTypeScriptModule('src/lib/api/errors.ts');
});

test('ask then cancel on a failed job never re-enqueues and clears the armed row', async () => {
	const confirm = mod.farmReenqueueConfirm();
	const reenqueue = spyReenqueue();
	assert.equal(confirm.ask(job('failed')), null);
	assert.equal(confirm.state.confirmingId, 'job-1');
	confirm.cancel();
	assert.equal(confirm.state.confirmingId, null);
	assert.equal(await confirm.confirm(job('failed'), reenqueue.fn), false);
	assert.deepEqual(reenqueue.calls, []);
});

test('a 409 on confirm keeps the engine refusal verbatim and clears the armed row', async () => {
	const seen = [];
	const confirm = mod.farmReenqueueConfirm((state) => seen.push(state));
	const refusal = await errors.apiErrorFrom(
		new Response('{"detail":"already queued"}', {
			status: 409,
			headers: { 'content-type': 'application/json' }
		})
	);
	const reenqueue = spyReenqueue(async () => {
		throw refusal;
	});
	confirm.ask(job('failed'));
	assert.equal(await confirm.confirm(job('failed'), reenqueue.fn), false);
	assert.deepEqual(reenqueue.calls, ['job-1']);
	assert.deepEqual(confirm.state, { confirmingId: null, error: 'already queued' });
	assert.deepEqual(seen.at(-1), { confirmingId: null, error: 'already queued' });
});

test('ask on a queued or running job returns the refusal and never arms', () => {
	for (const status of ['queued', 'running']) {
		const confirm = mod.farmReenqueueConfirm();
		assert.equal(confirm.ask(job(status)), `job is ${status}; only a finished job re-enqueues`);
		assert.equal(confirm.state.confirmingId, null);
	}
});
