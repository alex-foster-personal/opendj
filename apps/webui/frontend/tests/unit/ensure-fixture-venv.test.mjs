/**
 * The unit gate provisions the fixture-server venv serially before node --test
 * (fresh public clone, Sat 5 Dec 2026: parallel cold `uv run` raced on .venv).
 */
import assert from 'node:assert/strict';
import { test } from 'node:test';

import { SYNC_ARGS, ensureFixtureVenv } from '../../scripts/ensure-fixture-venv.mjs';

/** Fake seams: `readiness` answers each ready() call in turn; every run is recorded. */
function fakes({ readiness, status = 0 }) {
	const calls = [];
	const answers = [...readiness];
	return {
		calls,
		opts: {
			repoRoot: '/repo',
			ready: () => answers.shift(),
			run: (cmd, args) => {
				calls.push([cmd, ...args]);
				return status;
			},
			uv: () => '/bin/uv',
			log: () => {}
		}
	};
}

test('[if] the venv already imports uvicorn [then] nothing is synced', () => {
	const { calls, opts } = fakes({ readiness: [true] });
	assert.equal(ensureFixtureVenv(opts), 0);
	assert.deepEqual(calls, []);
});

test('[if] the venv is missing or incomplete [then] one inexact locked sync runs before the tests', () => {
	const { calls, opts } = fakes({ readiness: [false, true] });
	assert.equal(ensureFixtureVenv(opts), 0);
	assert.deepEqual(calls, [['/bin/uv', ...SYNC_ARGS]]);
	assert.ok(
		SYNC_ARGS.includes('--inexact'),
		'a sync must not strip extras another command installed'
	);
	assert.ok(SYNC_ARGS.includes('--locked'), 'a sync must never rewrite uv.lock');
});

test('[if] the sync fails [then] its exit code fails the gate', () => {
	const { opts } = fakes({ readiness: [false], status: 2 });
	assert.equal(ensureFixtureVenv(opts), 2);
});

test('[if] uvicorn is still missing after a clean sync [then] the gate fails instead of racing on', () => {
	const { opts } = fakes({ readiness: [false, false] });
	assert.equal(ensureFixtureVenv(opts), 1);
});
