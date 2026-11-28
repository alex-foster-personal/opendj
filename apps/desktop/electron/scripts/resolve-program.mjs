// Resolve a program name on PATH to an absolute file path. Relative PATH entries
// and cwd shadows are ignored (AGENTS.md launch-by-resolved-path).

import * as fs from 'node:fs';
import * as path from 'node:path';

/**
 * @param {string} name
 * @param {NodeJS.ProcessEnv} [env]
 * @returns {string}
 */
export function resolveProgram(name, env = process.env) {
	const exts =
		process.platform === 'win32' ? (env.PATHEXT ?? '.EXE;.CMD;.BAT').split(';').filter(Boolean) : [''];
	for (const dir of (env.PATH ?? env.Path ?? '').split(path.delimiter)) {
		if (!dir || !path.isAbsolute(dir)) continue;
		for (const ext of exts) {
			const candidate = path.join(dir, name + ext);
			if (fs.statSync(candidate, { throwIfNoEntry: false })?.isFile()) return candidate;
		}
	}
	throw new Error(`${name} not found on an absolute PATH entry`);
}