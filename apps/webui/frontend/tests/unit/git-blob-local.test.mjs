import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import { test } from 'node:test';
import { fileURLToPath } from 'node:url';

import { readLocalBlob } from './git-blob-local.mjs';

const REPO_ROOT = fileURLToPath(new URL('../../../../../', import.meta.url));

test('[if] the revision does not exist [then] readLocalBlob returns null within 2 s, [else stop].', () => {
	const started = performance.now();
	const text = readLocalBlob(
		'refs/heads/does-not-exist-15807',
		'ops/quality/baseline.json',
		REPO_ROOT
	);
	const elapsed = performance.now() - started;
	assert.equal(text, null);
	assert.ok(elapsed < 2000, `took ${Math.round(elapsed)} ms`);
});

test('[if] the path does not exist at HEAD [then] readLocalBlob returns null, [else stop].', () => {
	assert.equal(readLocalBlob('HEAD', 'no/such/file-15807.json', REPO_ROOT), null);
});

test('[if] the blob is local [then] readLocalBlob returns its text, [else stop].', () => {
	const expected = execFileSync('git', ['show', 'HEAD:ops/quality/baseline.json'], {
		cwd: REPO_ROOT,
		encoding: 'utf8'
	});
	assert.equal(readLocalBlob('HEAD', 'ops/quality/baseline.json', REPO_ROOT), expected);
});
