import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { test } from 'node:test';

import { loadTypeScriptModule } from './load-typescript.mjs';

// MIXUX-15653: the Levels modal opens and closes through drawer_open /
// drawer_close {drawer: 'levels'}, the same path the speaker arrow takes.

const read = (rel) => readFileSync(fileURLToPath(new URL(`../../${rel}`, import.meta.url)), 'utf8');

test('if the levels drawer value is refused or another drawer is accepted then the agent route is broken', async () => {
	const guards = await loadTypeScriptModule('src/lib/rb/performance-ipc-guards.ts');
	const parse = guards._parseCommand;
	assert.ok(typeof parse === 'function', 'guards export a command parser');
	assert.deepEqual(parse({ type: 'drawer_open', drawer: 'levels' }), {
		type: 'drawer_open',
		drawer: 'levels'
	});
	assert.deepEqual(parse({ type: 'drawer_close', drawer: 'levels' }), {
		type: 'drawer_close',
		drawer: 'levels'
	});
	assert.throws(() => parse({ type: 'drawer_open', drawer: 'mixer' }), /jobs\|levels/);
});

test('if the top bar arrow, the speaker right-click, the CLI catalog or the state read skip the levels drawer then parity is broken', () => {
	const topbar = read('src/lib/components/rb/TopBar.svelte');
	assert.match(topbar, /data-testid="levels-open"/);
	assert.match(
		topbar,
		/oncontextmenu=\{\(event\) => \{\s*event\.preventDefault\(\);\s*void runPerformanceCommandFromUi\(\{ type: 'drawer_open', drawer: 'levels' \}\)/
	);
	// The speaker's own click is still master mute.
	assert.match(topbar, /type: 'master_mute', muted: !isMasterMuted\(\)/);
	assert.match(
		read('../../opendj_cli/catalog.py'),
		/DRAWER_VALUES: tuple\[str, \.\.\.\] = \("jobs", "levels"\)/
	);
	const ipc = read('src/lib/rb/performance-ipc.svelte.ts');
	assert.match(ipc, /levels: \{ open: levelsModal\.open \}/);
	assert.match(ipc, /else if \(command\.drawer === 'levels'\) setLevelsModalOpen\(open\);/);
});
