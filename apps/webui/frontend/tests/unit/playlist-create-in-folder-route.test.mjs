// LIBORG-16519: New folder and New sub-list against the PRODUCTION route.
// The sidebar's create sent POST /api/v1/playlists with a kind and parent but no
// X-Undo-Session, so the server refused it (422) and the owner saw
// "new sub-list failed". Spawns the real uvicorn fixture server (create_app on a
// scratch state.db) and calls the real client; every claim is read back.
import assert from 'node:assert/strict';
import { spawn } from 'node:child_process';
import { createInterface } from 'node:readline';
import { fileURLToPath } from 'node:url';
import { after, before, test } from 'node:test';

import { loadTypeScriptModule } from './load-typescript.mjs';
import { fixtureServerLaunch } from '../../scripts/fixture-server.mjs';
import { stopFixtureServer } from './fixtures/stop-fixture-server.mjs';

const REPOSITORY_ROOT = fileURLToPath(new URL('../../../../..', import.meta.url));
const SERVER_SCRIPT = fileURLToPath(
	new URL('./fixtures/playlist_tree_order_server.py', import.meta.url)
);

let writeApi;
let serverProcess;
let apiBase;

before(async () => {
	const launch = fixtureServerLaunch({ repoRoot: REPOSITORY_ROOT, pythonTarget: SERVER_SCRIPT });
	serverProcess = spawn(launch.command, launch.args, {
		cwd: launch.cwd,
		env: launch.env,
		stdio: ['ignore', 'pipe', 'inherit']
	});
	const port = await new Promise((resolve, reject) => {
		serverProcess.once('exit', (code) =>
			reject(new Error(`fixture server exited early (${code})`))
		);
		createInterface({ input: serverProcess.stdout }).on('line', (line) => {
			const ready = /^READY (\d+)$/.exec(line);
			if (ready) resolve(Number(ready[1]));
		});
	});
	apiBase = `http://127.0.0.1:${port}`;
	writeApi = await loadTypeScriptModule('src/lib/rb/playlist-write.ts', { viteApiBase: apiBase });
});

after(async () => {
	if (serverProcess) await stopFixtureServer(serverProcess, apiBase);
});

async function organization() {
	const res = await fetch(`${apiBase}/api/v1/playlist-tree/organization`);
	assert.ok(res.ok, `organization answered ${res.status}`);
	return new Map((await res.json()).rows.map((row) => [row.playlist_id, row]));
}

test('if New folder or New sub-list is refused or lands outside its folder then broken', async () => {
	const folder = await writeApi.createPlaylistInFolder('undo-test', 'New Folder', 'folder', null);
	const sub = await writeApi.createPlaylistInFolder(
		'undo-test',
		'Sub',
		'playlist',
		folder.playlist_id
	);
	const rows = await organization();
	assert.equal(rows.get(folder.playlist_id)?.kind, 'folder');
	assert.equal(rows.get(sub.playlist_id)?.parent_id, folder.playlist_id);
});
