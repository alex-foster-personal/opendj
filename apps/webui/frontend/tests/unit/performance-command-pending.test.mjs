/**
 * Issue #15346 - pending-state contract from private-path-redacted:
 * a typed performance-command refusal must clear its pending marker while preserving
 * the refusal for the caller (distinct from #811's settled-snapshot timing on success).
 */
import assert from 'node:assert/strict';
import { before, test } from 'node:test';

import { loadTypeScriptModule } from './load-typescript.mjs';

globalThis.location ??= { search: '' };

let ipc;

before(async () => {
	ipc = await loadTypeScriptModule('src/lib/rb/performance-ipc.svelte.ts');
});

test('if a scoped command is refused then pending clears and the typed caller reads the reason', async () => {
	/** [if] a performance command enters pending and the typed dispatcher returns a refusal [then] pending clears and the caller reads the reason, [else stop]. */
	globalThis.window = {};
	const uninstall = ipc.installPerformanceBrowserIpc();
	try {
		const command = { type: 'play', deck: 3, playing: true };
		const dispatch = ipc.dispatchPerformanceCommand(command);
		const during = ipc.queryPerformanceState();
		assert.equal(
			during.decks[3].command_pending || during.command_pending,
			true,
			'command must enter pending while scoped transport runs'
		);

		await assert.rejects(dispatch, /Deck 3 is empty/);
		const afterDispatch = ipc.queryPerformanceState();
		assert.equal(afterDispatch.command_pending, false);
		assert.equal(afterDispatch.command_queued, 0);
		assert.equal(afterDispatch.decks[3].command_pending, false);
		assert.equal(ipc.performanceCommandStatus.deck_pending[3], 0);
		assert.match(afterDispatch.decks[3].command_error ?? '', /Deck 3 is empty/);

		const typed = await ipc.runPerformanceCommandFromUi(command);
		assert.equal(typed.ok, false);
		assert.equal(typed.reason, 'failed');
		assert.match(String(typed.error), /Deck 3 is empty/);
		const afterTyped = ipc.queryPerformanceState();
		assert.equal(afterTyped.command_pending, false);
		assert.equal(afterTyped.decks[3].command_pending, false);
		assert.match(afterTyped.last_error ?? '', /Deck 3 is empty/);
	} finally {
		uninstall();
		delete globalThis.window;
	}
});
