// Unit tests for scripts/worktree-node-modules.mjs (issue #15353).

import { test } from 'node:test';
import assert from 'node:assert/strict';
import {
	existsSync,
	lstatSync,
	mkdtempSync,
	mkdirSync,
	realpathSync,
	symlinkSync,
	unlinkSync,
	writeFileSync
} from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import {
	classifyFrontendNodeModules,
	ensureWorktreeNodeModules,
	frontendNodeModulesPath,
	resolveFrontendRoot,
	unlinkNodeModulesLink
} from '../../scripts/worktree-node-modules.mjs';

function layoutRepo(root, name) {
	const frontend = join(root, name, 'apps', 'webui', 'frontend');
	mkdirSync(frontend, { recursive: true });
	writeFileSync(join(frontend, 'package.json'), '{}\n');
	return { repoRoot: join(root, name), frontendRoot: frontend };
}

function modulesAt(frontendRoot) {
	return join(frontendRoot, 'node_modules');
}

test('if two worktrees start with different frontend roots then paths differ else broken', () => {
	const base = mkdtempSync(join(tmpdir(), 'wt-nm-roots-'));
	const a = layoutRepo(base, 'A');
	const b = layoutRepo(base, 'B');
	assert.notEqual(
		resolveFrontendRoot(join(a.frontendRoot, 'scripts')),
		resolveFrontendRoot(join(b.frontendRoot, 'scripts'))
	);
	assert.notEqual(a.repoRoot, b.repoRoot);
});

test('if a worktree has no installed dependencies then classify missing else broken', () => {
	const base = mkdtempSync(join(tmpdir(), 'wt-nm-miss-'));
	const { repoRoot, frontendRoot } = layoutRepo(base, 'repo');
	const verdict = classifyFrontendNodeModules({ frontendRoot, repoRoot });
	assert.equal(verdict.status, 'missing');
	const code = ensureWorktreeNodeModules({ frontendRoot, repoRoot, log: () => {} });
	assert.equal(code, 1);
});

test('if a worktree resolves a stale shared node_modules link then ensure fails else broken', () => {
	const base = mkdtempSync(join(tmpdir(), 'wt-nm-share-'));
	const a = layoutRepo(base, 'A');
	const b = layoutRepo(base, 'B');
	const source = modulesAt(a.frontendRoot);
	mkdirSync(source, { recursive: true });
	const marker = join(source, 'marker');
	writeFileSync(marker, 'keep\n');
	const linked = modulesAt(b.frontendRoot);
	symlinkSync(source, linked, process.platform === 'win32' ? 'junction' : 'dir');

	const verdict = classifyFrontendNodeModules({
		frontendRoot: b.frontendRoot,
		repoRoot: b.repoRoot
	});
	assert.equal(verdict.status, 'stale_link');

	const code = ensureWorktreeNodeModules({
		frontendRoot: b.frontendRoot,
		repoRoot: b.repoRoot,
		log: () => {}
	});
	assert.equal(code, 1);
	assert.ok(!existsSync(linked));
	assert.throws(() => lstatSync(linked), { code: 'ENOENT' });
	assert.ok(existsSync(marker));
});

test('if node_modules is a real directory then ok and ensure passes else broken', () => {
	const base = mkdtempSync(join(tmpdir(), 'wt-nm-ok-'));
	const { repoRoot, frontendRoot } = layoutRepo(base, 'repo');
	const modules = modulesAt(frontendRoot);
	mkdirSync(modules, { recursive: true });
	const verdict = classifyFrontendNodeModules({ frontendRoot, repoRoot });
	assert.equal(verdict.status, 'ok');
	const code = ensureWorktreeNodeModules({ frontendRoot, repoRoot, log: () => {} });
	assert.equal(code, 0);
});

test('if a dangling top-level node_modules symlink then stale and unlink else broken', (t) => {
	const base = mkdtempSync(join(tmpdir(), 'wt-nm-dang-'));
	const { repoRoot, frontendRoot } = layoutRepo(base, 'repo');
	const linked = modulesAt(frontendRoot);
	try {
		symlinkSync(join(base, 'gone-target'), linked, 'dir');
	} catch (error) {
		if (process.platform === 'win32' && (error.code === 'EPERM' || error.code === 'EACCES')) {
			t.skip(
				'Windows denied directory symlink creation; Developer Mode or elevation is required. ' +
					'The shared-link test retains unprivileged junction coverage.'
			);
			return;
		}
		throw error;
	}
	assert.equal(classifyFrontendNodeModules({ frontendRoot, repoRoot }).status, 'stale_link');
	unlinkNodeModulesLink(linked);
	assert.ok(!existsSync(linked));
	assert.throws(() => lstatSync(linked), { code: 'ENOENT' });
});

test('if classify uses only frontendNodeModulesPath then two trees stay isolated else broken', () => {
	const base = mkdtempSync(join(tmpdir(), 'wt-nm-path-'));
	const a = layoutRepo(base, 'A');
	const b = layoutRepo(base, 'B');
	assert.notEqual(frontendNodeModulesPath(a.frontendRoot), frontendNodeModulesPath(b.frontendRoot));
	assert.equal(lstatSync(a.frontendRoot).isDirectory(), true);
	assert.notEqual(realpathSync(a.repoRoot), realpathSync(b.repoRoot));
});
