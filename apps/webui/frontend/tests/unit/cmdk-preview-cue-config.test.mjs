/** CMDK-16692: shell paths in the Cmd K cue-preview Playwright config. */
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { test } from 'node:test';

import { shellArgument } from '../e2e/support/guarded-web-server.ts';

const CONFIG = readFileSync(
	new URL('../e2e/playwright.cmdk-preview-cue.config.ts', import.meta.url),
	'utf8'
);

function webServerCommandSource(source) {
	const expressions = [];
	let start = 0;
	while ((start = source.indexOf('command: guardedWebServerCommand(', start)) !== -1) {
		const end = source.indexOf('\n\t\t\t\t\t\tcwd:', start);
		assert.notEqual(end, -1, 'webServer command does not have a cwd boundary');
		expressions.push(source.slice(start, end));
		start = end;
	}
	assert.equal(expressions.length, 2, 'both webServer commands are present');
	return expressions.join('\n');
}

function assertQuoted(source) {
	for (const name of ['UV', 'PNPM', 'FIXTURE_DATA_DIR', 'SANDBOX_HOME']) {
		assert.doesNotMatch(
			source,
			new RegExp(`\\$\\{(?!shellArgument\\()${name}\\}`),
			`${name} is quoted`
		);
	}
	// The port is a command argument, not a filesystem path, so its ordinary
	// interpolation is explicitly allowed by this path-only assertion.
	assert.match(source, /\$\{CMDK_PREVIEW_CUE_API_PORT\}/);
}

test('paths with whitespace and quotes are shell-quoted in both engine commands', () => {
	const command = webServerCommandSource(CONFIG);
	assertQuoted(command);
	const quotedPaths = [
		...command.matchAll(/\$\{shellArgument\((UV|PNPM|FIXTURE_DATA_DIR|SANDBOX_HOME)\)\}/g)
	];
	assert.ok(quotedPaths.length >= 5, 'every command path has a quoted interpolation');
	for (const match of quotedPaths) {
		const index = match.index;
		assert.notEqual(index, undefined);
		const broken =
			command.slice(0, index) + '${' + match[1] + '}' + command.slice(index + match[0].length);
		assert.throws(() => assertQuoted(broken), new RegExp(match[1]));
	}
	const pathWithQuotes = "/tmp/cmdk preview/'fixture'";
	const escaped = shellArgument(pathWithQuotes);
	assert.match(escaped, /^'.*'$/);
	assert.match(escaped, /'"'"'/, 'embedded quote is escaped for /bin/sh');
});
