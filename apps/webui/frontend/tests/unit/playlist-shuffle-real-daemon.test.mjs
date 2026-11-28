/**
 * Issue #11325 (LIBM-12643): one shuffle of a real playlist membership persists
 * through the existing POST items:move write path, against the real daemon.
 *
 * playlist-shuffle.test.mjs injects fake move functions; here the header menu's
 * `runPlaylistShuffle` gets the same deps BrowserPanel passes it
 * (`reorderItemIdsViaMove` over the production `movePlaylistItems`, and
 * `fetchOpenDjPlayCounts`), and the order is read back from the daemon's
 * state DB (this fixture serves reads from an in-memory backend, so the
 * playlist GET routes cannot see the write store).
 *
 * - if the shuffle toasts success but the daemon keeps the old order, the
 *   DJ's playlist silently does not change -- broken.
 * - if any move answers 409 on a stale ETag, a multi-move shuffle stops
 *   half way -- broken.
 */
import assert from 'node:assert/strict';
import { spawnSync } from 'node:child_process';
import { join } from 'node:path';
import { after, before, test } from 'node:test';
import { fileURLToPath } from 'node:url';

import { fixtureServerLaunch } from '../../scripts/fixture-server.mjs';

import { loadTypeScriptModule } from './load-typescript.mjs';
import { startRealDaemon } from './fixtures/real-daemon.mjs';

const REPOSITORY_ROOT = fileURLToPath(new URL('../../../../..', import.meta.url));
const READ_ORDER = [
	'import json, sqlite3, sys',
	'db = sqlite3.connect(sys.argv[1])',
	'rows = db.execute("SELECT item_id FROM playlist_memberships WHERE playlist_id = ? AND deleted_at IS NULL ' +
		"ORDER BY COALESCE(order_key, printf('%08d', position)), position\", (sys.argv[2],)).fetchall()",
	'print(json.dumps([r[0] for r in rows]))'
].join('\n');

let daemon;
let menu;
let shuffle;
let playCounter;

before(async () => {
	daemon = await startRealDaemon();
	const options = { viteApiBase: daemon.apiBase };
	menu = await loadTypeScriptModule('src/lib/components/rb/browser/track-context-menu.ts', options);
	shuffle = await loadTypeScriptModule('src/lib/rb/playlist-shuffle.ts', options);
	playCounter = await loadTypeScriptModule('src/lib/plays/play-counter.ts', options);
});

after(async () => {
	if (daemon) await daemon.stop();
});

async function daemonJson(path, init = {}) {
	const response = await fetch(`${daemon.apiBase}${path}`, {
		...init,
		headers: { 'content-type': 'application/json', ...(init.headers ?? {}) }
	});
	assert.ok(
		response.ok,
		`${init.method ?? 'GET'} ${path}: ${response.status} ${await response.clone().text()}`
	);
	return { body: await response.json(), etag: response.headers.get('etag') };
}

/** Live membership item ids in playlist order, as the write store keeps them
 * (playlist_add.MEMBERSHIP_ORDER_BY). */
function persistedItemIds(playlistId) {
	// The daemon's own interpreter, launched the way the fixture launches it.
	const launch = fixtureServerLaunch({
		repoRoot: REPOSITORY_ROOT,
		pythonTarget: '-c',
		extraArgs: [READ_ORDER, join(daemon.scratchDir, 'state', 'state.db'), playlistId]
	});
	const read = spawnSync(launch.command, launch.args, {
		cwd: launch.cwd,
		env: launch.env,
		encoding: 'utf8'
	});
	assert.equal(read.status, 0, read.stderr);
	return JSON.parse(read.stdout);
}

test('a header shuffle of a real playlist persists its new order via items:move', async () => {
	const created = await daemonJson('/api/v1/playlists', {
		method: 'POST',
		body: JSON.stringify({ name: 'Shuffle persists' })
	});
	const playlistId = created.body.playlist_id;
	// The daemon's library holds one track; duplicates are allowed, so five rows
	// of it give five memberships with their own item ids.
	const filled = await daemonJson(`/api/v1/playlists/${playlistId}/tracks`, {
		method: 'PUT',
		headers: { 'If-Match': created.etag },
		body: JSON.stringify({ stable_ids: Array(5).fill(daemon.reanalyzeSid) })
	});
	const itemIds = persistedItemIds(playlistId);
	assert.equal(itemIds.length, 5);
	const rows = itemIds.map((item_id) => ({ item_id, stable_id: daemon.reanalyzeSid }));
	const seed = 7;
	const expected = shuffle.weightedShuffleItemIds(rows, () => 0, seed);
	assert.notDeepEqual(expected, itemIds, 'the seed must change the order');

	const toasts = [];
	await menu.runPlaylistShuffle({
		rows,
		playlistId,
		etag: filled.etag,
		allowed: true,
		blockedReason: null,
		move: shuffle.reorderItemIdsViaMove,
		fetchCounts: playCounter.fetchOpenDjPlayCounts,
		seed: () => seed,
		reload: async () => {},
		pushToast: (message, kind) => toasts.push({ message, kind })
	});

	assert.deepEqual(toasts, [{ message: 'Shuffled 5 tracks', kind: 'info' }]);
	assert.deepEqual(persistedItemIds(playlistId), expected);
});
