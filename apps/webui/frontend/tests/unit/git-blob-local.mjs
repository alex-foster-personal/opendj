/** Read a file at a revision from the LOCAL object store only, never fetching.
 *
 * A partial-clone runner workspace may not hold the blob a test wants (for
 * example main's `ops/quality/baseline.json`). A plain `git show` then
 * lazy-fetches it from the promisor remote with credentials off and hangs to
 * ETIMEDOUT though nothing drifted. That is issue #15807.
 *
 * `cat-file -e` probes first; a non-zero exit means the object is not
 * resolvable locally and the caller gets `null`. A timeout or a spawn failure
 * is not "absent", so those still throw. */
import { execFileSync } from 'node:child_process';

// GIT_NO_LAZY_FETCH=1 (git >= 2.44) stops a partial clone from fetching a
// missing object from its promisor remote. GIT_TERMINAL_PROMPT=0 and
// GIT_OPTIONAL_LOCKS=0 keep the call non-interactive and lock-free.
const GIT_ENV = { GIT_NO_LAZY_FETCH: '1', GIT_TERMINAL_PROMPT: '0', GIT_OPTIONAL_LOCKS: '0' };

// Backstop only: older git ignores GIT_NO_LAZY_FETCH, and an IO-starved
// runner can stall git itself.
const BACKSTOP_MS = 30_000;

function runGit(args, cwd) {
	return execFileSync('git', ['-c', 'core.fsmonitor=false', '--no-pager', ...args], {
		encoding: 'utf8',
		cwd,
		env: { ...process.env, ...GIT_ENV },
		stdio: ['ignore', 'pipe', 'pipe'],
		timeout: BACKSTOP_MS
	});
}

/**
 * @param {string} rev  revision, e.g. 'origin/main'
 * @param {string} path repo-relative path
 * @param {string} cwd  any directory inside the repo
 * @returns {string | null} file text, or null when `rev:path` is not in the local object store
 */
export function readLocalBlob(rev, path, cwd) {
	const spec = `${rev}:${path}`;
	try {
		runGit(['cat-file', '-e', spec], cwd);
	} catch (err) {
		if (err?.code === 'ETIMEDOUT') throw err;
		if (typeof err?.status === 'number') return null;
		throw err;
	}
	return runGit(['show', spec], cwd);
}
