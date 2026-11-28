import assert from 'node:assert/strict';
import { after, before, describe, it } from 'node:test';

import { loadTypeScriptModule } from './load-typescript.mjs';

/**
 * PARITY: browser_deselect_playlist returns the browser to "no playlist selected", the state the
 * app starts in (DEFECT-QUEUE Mon 16 Nov: browser_select_playlist could not get back there).
 *
 * [if] browser_deselect_playlist leaves browser.playlist set [then] agents cannot reset the browser - broken.
 * [if] browser_deselect_playlist accepts extra fields [then] a typo passes silently - broken.
 * The panel's own wiring is held by the adapter type: svelte-check fails a panel with no deselectPlaylist.
 */

let ipc;
before(async () => {
	ipc = await loadTypeScriptModule('src/lib/rb/performance-ipc.svelte.ts');
});

const SNAPSHOT = () => ({
	search: null,
	sort: null,
	selected_row: null,
	load: null,
	related_active: false
});

describe('browser_deselect_playlist performance command', () => {
	let uninstall;
	before(() => {
		globalThis.window = {};
		uninstall = ipc.installPerformanceBrowserIpc();
	});
	after(() => {
		uninstall();
		delete globalThis.window;
	});

	it('clears the selected playlist through the panel, and refuses fields or no panel', async () => {
		/** [if] an agent selects a playlist then deselects [then] browser.playlist reads null, [else stop]. */
		let cleared = 0;
		const unregister = ipc.registerPerformanceBrowserAdapter({
			selectPlaylist: async () => {},
			deselectPlaylist: () => (cleared += 1),
			setRelatedActive: () => {},
			stepSelection: () => {},
			readSnapshot: SNAPSHOT
		});
		try {
			const picked = await ipc.dispatchPerformanceCommand({
				type: 'browser_select_playlist',
				playlist_id: 'all'
			});
			assert.equal(picked.browser.active_playlist, 'all');
			const got = await ipc.dispatchPerformanceCommand({ type: 'browser_deselect_playlist' });
			assert.equal(cleared, 1);
			assert.equal(got.browser.active_playlist, null);
			await assert.rejects(
				ipc.dispatchPerformanceCommand({ type: 'browser_deselect_playlist', playlist_id: 'x' })
			);
			assert.equal(cleared, 1, 'a refused order clears nothing');
		} finally {
			unregister();
		}
		await assert.rejects(
			ipc.dispatchPerformanceCommand({ type: 'browser_deselect_playlist' }),
			/requires a mounted browser panel/
		);
	});
});
