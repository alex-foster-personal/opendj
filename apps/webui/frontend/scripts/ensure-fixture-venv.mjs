/**
 * Provision the repository venv the Python fixture servers import, ONCE, before
 * node --test starts its parallel files (fresh public clone, Sat 5 Dec 2026).
 *
 * With no `.venv`, every fixture server launches `uv run --locked --extra dev`
 * (scripts/fixture-server.mjs). Under --test-concurrency=4 several of those
 * create the same venv at once; a sibling that finds the half-built `.venv`
 * switches to `uv run --no-sync` and dies on `import uvicorn`, failing about 43
 * analysis-source tests that pass when run alone. Syncing here, serially, means
 * the parallel launches always find a complete venv.
 *
 * A venv that already imports uvicorn is left alone. Otherwise this runs
 * `uv sync --locked --extra dev --inexact` (inexact: never removes the extras
 * another command installed) and checks again; a sync that still leaves uvicorn
 * missing exits nonzero naming the fix.
 */
import { spawnSync } from 'node:child_process';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';

import { resolveUv } from '../tests/unit/fixtures/resolve-uv.mjs';
import { repoVenvPython } from './fixture-server.mjs';

const REPOSITORY_ROOT = resolve(dirname(fileURLToPath(import.meta.url)), '../../../..');

export const SYNC_ARGS = ['sync', '--locked', '--extra', 'dev', '--inexact'];

/** True when the repo venv exists and imports uvicorn. */
function venvImportsUvicorn(repoRoot) {
	const python = repoVenvPython(repoRoot);
	if (!python) return false;
	return spawnSync(python, ['-c', 'import uvicorn'], { stdio: 'ignore' }).status === 0;
}

/** Sync the venv when it cannot serve the fixture servers; return the exit code. */
export function ensureFixtureVenv({
	repoRoot = REPOSITORY_ROOT,
	ready = () => venvImportsUvicorn(repoRoot),
	run = (cmd, args) => spawnSync(cmd, args, { cwd: repoRoot, stdio: 'inherit' }).status ?? 1,
	uv = () => resolveUv(),
	log = (line) => console.log(line)
} = {}) {
	if (ready()) return 0;
	log(
		`[ensure-fixture-venv] ${join(repoRoot, '.venv')} cannot import uvicorn; running uv ${SYNC_ARGS.join(' ')}`
	);
	const status = run(uv(), SYNC_ARGS);
	if (status !== 0) return status;
	if (ready()) return 0;
	log(
		'[ensure-fixture-venv] uvicorn is still not importable; run uv sync --locked --extra dev at the repository root'
	);
	return 1;
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
	process.exit(ensureFixtureVenv());
}
