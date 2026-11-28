import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import { existsSync, readFileSync, readdirSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';
import test from 'node:test';

import { loadTypeScriptModule } from './load-typescript.mjs';

const FRONTEND = join(dirname(fileURLToPath(import.meta.url)), '../..');
const read = (rel) => readFileSync(join(FRONTEND, rel), 'utf8');
const VITE_MANIFEST = '.svelte-kit/output/client/.vite/manifest.json';
const NODES_DIR = '.svelte-kit/generated/client-optimized/nodes';

function _routeNodeKey(componentSuffix) {
	const keys = readdirSync(join(FRONTEND, NODES_DIR)).filter((file) =>
		readFileSync(join(FRONTEND, NODES_DIR, file), 'utf8').includes(componentSuffix)
	);
	assert.equal(
		keys.length,
		1,
		`exactly one route node for ${componentSuffix}, found ${keys.join(', ') || 'none'}`
	);
	return `${NODES_DIR}/${keys[0]}`;
}

function _staticClosure(manifest, roots) {
	const seen = new Set();
	const queue = [...roots];
	while (queue.length) {
		const key = queue.pop();
		if (seen.has(key)) continue;
		assert.ok(manifest[key], `${key} is not in the Vite manifest`);
		seen.add(key);
		queue.push(...(manifest[key].imports ?? []));
	}
	return seen;
}

function _moduleKeysIncluding(manifest, needle) {
	return Object.keys(manifest).filter((key) => key.includes(needle));
}

test('[if] VITE_ODJ_MODE unset [then] odjBuildMode reads live and live boot sources keep replay guards only, [else stop].', async () => {
	const odj = await loadTypeScriptModule('src/lib/odj/odj-mode.ts', {
		define: { 'import.meta.env.VITE_ODJ_MODE': '""' }
	});
	assert.equal(odj.odjBuildMode(), 'live');
	assert.equal(odj.isReplayBuild(), false);
	const layoutTs = read('src/routes/+layout.ts');
	assert.match(layoutTs, /!isReplayBuild\(\)/);
	assert.doesNotMatch(layoutTs, /if \(true\) skip/);
	const vite = read('vite.config.ts');
	assert.match(vite, /'import\.meta\.env\.VITE_ODJ_MODE': JSON\.stringify\(odjMode\)/);
});

test('[if] VITE_ODJ_MODE=replay [then] odjBuildMode reads replay and resolveEngineSocket refuses, [else stop].', async () => {
	const odj = await loadTypeScriptModule('src/lib/odj/odj-mode.ts', {
		define: { 'import.meta.env.VITE_ODJ_MODE': '"replay"' }
	});
	assert.equal(odj.odjBuildMode(), 'replay');
	const client = await loadTypeScriptModule('src/lib/audio-engine/client.ts', {
		define: { 'import.meta.env.VITE_ODJ_MODE': '"replay"' }
	});
	await assert.rejects(
		() =>
			client.resolveEngineSocket(async () => ({ ok: true, status: 200, json: async () => ({}) })),
		/replay build/
	);
});

test('[if] adapter-static config [then] fallback index.html remains configured for replay builds, [else stop].', () => {
	const config = read('svelte.config.js');
	assert.match(config, /adapter-static/);
	assert.match(config, /fallback:\s*'index\.html'/);
	assert.match(config, /VITE_ODJ_MODE === 'replay'/);
});

function runReplayBuild() {
	execFileSync('pnpm', ['run', 'build:replay'], {
		cwd: FRONTEND,
		env: { ...process.env, VITE_ODJ_MODE: 'replay' },
		stdio: 'pipe'
	});
}

// The replay build writes build/ and .svelte-kit/output, the same trees the frontend job's live
// build and bundle-budget step measure, so it runs only when asked (REPLAY_MODE_BUILD=1).
const REPLAY_BUILD_OPT_IN = process.env.REPLAY_MODE_BUILD === '1';

test('[if] pnpm build:replay [then] build/ serves /sets/watch without SSR or a node adapter, [else stop].', (t) => {
	if (!REPLAY_BUILD_OPT_IN) {
		t.skip('set REPLAY_MODE_BUILD=1 to run the replay build');
		return;
	}
	runReplayBuild();
	assert.ok(
		existsSync(join(FRONTEND, 'build/index.html')),
		'adapter-static fallback index.html exists'
	);
	const watchHtml = join(FRONTEND, 'build/sets/watch.html');
	const watchDir = join(FRONTEND, 'build/sets/watch/index.html');
	assert.ok(
		existsSync(watchHtml) || existsSync(watchDir),
		'prerendered or SPA fallback exposes /sets/watch'
	);
});

test('[if] replay production manifest [then] watch boot closure excludes rust-engine, audio client, and sets recorder API, [else stop].', (t) => {
	if (!REPLAY_BUILD_OPT_IN || !existsSync(join(FRONTEND, VITE_MANIFEST))) {
		t.skip('needs VITE_ODJ_MODE=replay build output on disk (REPLAY_MODE_BUILD=1)');
		return;
	}
	const manifest = JSON.parse(read(VITE_MANIFEST));
	const watchNode = _routeNodeKey('sets/watch/+page');
	const layoutNode = _routeNodeKey('routes/+layout');
	const closure = _staticClosure(manifest, [watchNode, layoutNode]);
	const forbidden = [
		..._moduleKeysIncluding(manifest, 'rust-engine'),
		..._moduleKeysIncluding(manifest, 'audio-engine/client'),
		..._moduleKeysIncluding(manifest, 'routes/sets/sets-api'),
		..._moduleKeysIncluding(manifest, 'audio-engine/engine-bridge')
	];
	for (const mod of forbidden) {
		assert.ok(!closure.has(mod), `${mod} must not be in the /sets/watch static closure`);
	}
});
