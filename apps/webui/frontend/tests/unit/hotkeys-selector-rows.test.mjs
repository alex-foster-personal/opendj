// #14663: the hotkeys overlay lists Shift+Enter (selector.shift-activate, #14522) beside Enter
// and names what the selector arrows move (#14370), and `opendj hotkeys` reads the same rows
// from the generated contract.
//
// Regression lines:
//   if the selector group has no Shift+Enter row that says what it does then broken
//   if an arrow row does not name the crossfader and the jog then broken
//   if the contract exporter --check reports the committed JSON stale then broken

import assert from 'node:assert/strict';
import { spawnSync } from 'node:child_process';
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { before, test } from 'node:test';

import { EXPORT_PATH } from '../../scripts/export-hotkeys-contract.mjs';
import { loadTypeScriptModule } from './load-typescript.mjs';

const EXPORTER = fileURLToPath(
	new URL('../../scripts/export-hotkeys-contract.mjs', import.meta.url)
);
const FRONTEND_ROOT = fileURLToPath(new URL('../..', import.meta.url));

let selectorRows;

before(async () => {
	const registry = await loadTypeScriptModule('src/lib/components/rb/hotkeys/hotkeys-registry.ts');
	const commands = await loadTypeScriptModule('src/lib/keyboard/command-registry.ts');
	selectorRows = registry
		.overlayHotkeyEntries(commands.listPerformanceCommands())
		.filter((entry) => entry.group === registry.SELECTOR_CONTROLS_GROUP);
});

test('[if] the overlay rows are listed [then] the selector group has a selector.shift-activate row on Shift+Enter right after Enter, [else stop].', () => {
	const ids = selectorRows.map((entry) => entry.id);
	const row = selectorRows.find((entry) => entry.id === 'selector.shift-activate');
	assert.ok(row, `no selector.shift-activate row in ${ids}`);
	assert.equal(row.chord, 'Shift+Enter');
	assert.equal(row.description, 'Shift-click selected control (for example solo a stem)');
	assert.equal(ids.indexOf('selector.shift-activate'), ids.indexOf('selector.activate') + 1);
});

test('[if] the arrow rows are listed [then] their descriptions name the crossfader and the jog, [else stop].', () => {
	const arrows = selectorRows.filter((entry) => entry.id.startsWith('selector.adjust.'));
	assert.equal(arrows.length, 2);
	for (const row of arrows) {
		assert.match(row.description, /crossfader/i, row.id);
		assert.match(row.description, /jog/i, row.id);
	}
});

test('[if] the contract exporter runs with --check [then] the committed JSON is in sync and carries the new rows, [else stop].', () => {
	const run = spawnSync(process.execPath, [EXPORTER, '--check'], {
		cwd: FRONTEND_ROOT,
		encoding: 'utf8'
	});
	assert.equal(run.status, 0, `${run.stdout}${run.stderr}`);
	const rows = JSON.parse(readFileSync(EXPORT_PATH, 'utf8')).rows;
	const shift = rows.find((entry) => entry.id === 'selector.shift-activate');
	assert.ok(shift, 'contract has no selector.shift-activate row');
	assert.equal(shift.mac.chord, 'Shift+Enter');
	assert.match(shift.mac.description, /solo a stem/);
	const up = rows.find((entry) => entry.id === 'selector.adjust.up');
	assert.match(up.mac.description, /crossfader/);
});
