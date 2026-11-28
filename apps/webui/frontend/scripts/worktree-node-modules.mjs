// Worktree-local frontend node_modules guard (issue #15353, complements OPS-9171).
// Fails closed when node_modules is missing or a top-level symlink/junction into
// another checkout; unlinks only the link entry, never rm -rf the target tree.

import { spawnSync } from 'node:child_process';
import fs, { constants as fsConstants } from 'node:fs';
import { delimiter, dirname, join, relative, resolve } from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';

const __dirname = dirname(fileURLToPath(import.meta.url));
export const FRONTEND_ROOT = resolve(__dirname, '..');
export const NODE_MODULES_REL = 'apps/webui/frontend/node_modules';

const RESTORE_HINT =
	'restore with `just wt-frontend-deps` or `python -m scripts.sparse_worktree frontend-deps`';
const INSTALL_HINT = 'run `pnpm install --frozen-lockfile` in apps/webui/frontend';
const FILE_ATTRIBUTE_REPARSE_POINT = 0x400;

/** Resolved absolute path to git on PATH (portable launch policy). */
export function resolveGitFromPath(env = process.env) {
	const pathKey = process.platform === 'win32' ? 'Path' : 'PATH';
	const raw = env[pathKey] ?? env.PATH ?? '';
	const segments = raw.split(delimiter).filter(Boolean);
	const extensions =
		process.platform === 'win32'
			? (env.PATHEXT ?? '.EXE;.CMD;.BAT;.COM').split(';').filter(Boolean)
			: [''];

	for (const dir of segments) {
		for (const ext of extensions) {
			const candidate = join(dir, process.platform === 'win32' ? `git${ext}` : 'git');
			try {
				fs.accessSync(candidate, fsConstants.X_OK);
				return resolve(candidate);
			} catch {
				// keep scanning PATH
			}
		}
	}
	throw new Error('git is not on PATH');
}

let cachedGitBinary;
function gitBinaryPath(env = process.env) {
	if (!cachedGitBinary) {
		cachedGitBinary = resolveGitFromPath(env);
	}
	return cachedGitBinary;
}

/** Directory that owns this checkout's frontend package (scripts/..). */
export function resolveFrontendRoot(fromDir = __dirname) {
	return resolve(fromDir, '..');
}

/** Absolute path to the top-level frontend node_modules entry only. */
export function frontendNodeModulesPath(frontendRoot) {
	return join(frontendRoot, 'node_modules');
}

/** Repo toplevel via git, with cwd at the frontend root. */
export function gitToplevel(frontendRoot, run = runGit) {
	const out = run(frontendRoot, ['rev-parse', '--show-toplevel']);
	if (out.status !== 0 || !out.stdout.trim()) {
		throw new Error('git rev-parse --show-toplevel failed');
	}
	return resolve(out.stdout.trim());
}

function runGit(cwd, args, env = process.env) {
	const done = spawnSync(gitBinaryPath(env), args, { cwd, encoding: 'utf8' });
	return { status: done.status ?? 1, stdout: (done.stdout ?? '').trim() };
}

function windowsReparsePoint(stat) {
	if (typeof stat.isJunction === 'function' && stat.isJunction()) return true;
	const attrs = /** @type {{ st_file_attributes?: number }} */ (stat).st_file_attributes;
	return typeof attrs === 'number' && (attrs & FILE_ATTRIBUTE_REPARSE_POINT) !== 0;
}

/** Match Python sparse_worktree._is_windows_junction (reparse 0x400). */
export function isWindowsJunction(path, lstat = fs.lstatSync) {
	if (process.platform !== 'win32') return false;
	try {
		return windowsReparsePoint(lstat(path));
	} catch {
		return false;
	}
}

/** Top-level node_modules symlink or directory junction (not a real directory tree). */
export function isTopLevelNodeModulesLink(path, lstat = fs.lstatSync) {
	try {
		const stat = lstat(path);
		if (stat.isSymbolicLink()) return true;
	} catch {
		return false;
	}
	return isWindowsJunction(path, lstat);
}

function posixRel(repoRoot, absPath) {
	const rel = relative(resolve(repoRoot), resolve(absPath));
	if (rel.startsWith('..')) return null;
	return rel.split('\\').join('/');
}

function resolvedTarget(path, realpath = fs.realpathSync) {
	try {
		return resolve(realpath(path));
	} catch {
		return null;
	}
}

/**
 * @returns {{ status: 'ok' | 'missing' | 'stale_link', relPath: string, detail?: string }}
 */
export function classifyFrontendNodeModules({
	frontendRoot,
	repoRoot,
	lstat = fs.lstatSync,
	realpath = fs.realpathSync
}) {
	const modulesPath = frontendNodeModulesPath(frontendRoot);
	const relPath = posixRel(repoRoot, modulesPath) ?? NODE_MODULES_REL;

	let entryStat;
	try {
		entryStat = lstat(modulesPath);
	} catch (err) {
		if (err && typeof err === 'object' && 'code' in err && err.code === 'ENOENT') {
			return { status: 'missing', relPath };
		}
		throw err;
	}

	if (isTopLevelNodeModulesLink(modulesPath, () => entryStat)) {
		const target = resolvedTarget(modulesPath, realpath);
		const root = resolve(repoRoot);
		if (target === null) {
			return { status: 'stale_link', relPath, detail: 'dangling link' };
		}
		const underRoot = target === root || target.startsWith(root + '/');
		if (!underRoot) {
			return { status: 'stale_link', relPath, detail: 'target outside repo root' };
		}
		const expected = resolve(frontendNodeModulesPath(frontendRoot));
		if (target !== expected) {
			return { status: 'stale_link', relPath, detail: 'shared or foreign node_modules link' };
		}
		return { status: 'stale_link', relPath, detail: 'top-level node_modules link' };
	}

	if (entryStat.isDirectory() && !entryStat.isSymbolicLink()) {
		return { status: 'ok', relPath };
	}
	return { status: 'missing', relPath, detail: 'not a directory' };
}

/** Unlink only the top-level link entry (symlink or junction), never the target tree. */
export function unlinkNodeModulesLink(path, linkFs = fs) {
	if (linkFs.lstatSync(path).isSymbolicLink()) {
		linkFs.unlinkSync(path);
		return;
	}
	if (isWindowsJunction(path, linkFs.lstatSync)) {
		linkFs.rmdirSync(path);
		return;
	}
	throw new Error(`not a top-level node_modules link: ${path}`);
}

function logError(message, log = console.error) {
	log(message);
}

/**
 * Ensure this worktree's frontend scripts use only a local node_modules tree.
 * @returns {number} exit code
 */
export function ensureWorktreeNodeModules({
	frontendRoot = FRONTEND_ROOT,
	repoRoot,
	exists = fs.existsSync,
	lstat = fs.lstatSync,
	realpath = fs.realpathSync,
	unlink = unlinkNodeModulesLink,
	log = console.error
} = {}) {
	let root = repoRoot;
	if (!root) {
		try {
			root = gitToplevel(frontendRoot);
		} catch (exc) {
			logError(`[ERROR] worktree-node-modules: ${exc.message}`, log);
			return 1;
		}
	}

	const verdict = classifyFrontendNodeModules({
		frontendRoot,
		repoRoot: root,
		exists,
		lstat,
		realpath
	});

	if (verdict.status === 'ok') return 0;

	const modulesPath = frontendNodeModulesPath(frontendRoot);

	if (verdict.status === 'stale_link') {
		let hasLink = false;
		try {
			hasLink = isTopLevelNodeModulesLink(modulesPath, lstat);
		} catch {
			hasLink = false;
		}
		if (hasLink) {
			try {
				unlink(modulesPath, fs);
			} catch (exc) {
				logError(
					`[ERROR] worktree-node-modules: could not unlink ${verdict.relPath} (${exc.message})`,
					log
				);
				return 1;
			}
		}
		logError(
			`[ERROR] worktree-node-modules: ${verdict.relPath} is a stale shared node_modules link` +
				(verdict.detail ? ` (${verdict.detail})` : '') +
				`; ${RESTORE_HINT}`,
			log
		);
		return 1;
	}

	logError(`[ERROR] worktree-node-modules: ${verdict.relPath} is missing; ${INSTALL_HINT}`, log);
	return 1;
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
	process.exit(ensureWorktreeNodeModules());
}
