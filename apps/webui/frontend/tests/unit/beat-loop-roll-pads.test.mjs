/**
 * requirement: FXROLL-16911
 *
 * [if] the shared bank receives nested pad holds [then] it emits the roll
 * stack's exact engage/release sequence, [else stop].
 */
import assert from 'node:assert/strict';
import { test } from 'node:test';

test('Mixtour bounce lengths produce the nested 6/3 roll command sequence', async () => {
	const { createServer } = await import('vite');
	const { svelte } = await import('@sveltejs/vite-plugin-svelte');
	const { fileURLToPath } = await import('node:url');
	const { resolve } = await import('node:path');
	const frontendRoot = fileURLToPath(new URL('../..', import.meta.url));
	const vite = await createServer({
		root: frontendRoot,
		configFile: false,
		appType: 'custom',
		logLevel: 'silent',
		server: { middlewareMode: true, watch: null },
		plugins: [svelte()],
		resolve: { alias: { $lib: resolve(frontendRoot, 'src/lib') }, conditions: ['browser'] }
	});
	try {
		const pads = await vite.ssrLoadModule('/src/lib/rb/beat-loop-roll-pads.ts');
		const ipc = await vite.ssrLoadModule('/src/lib/rb/performance-ipc.svelte.ts');
		const controller = new pads.BeatLoopRollPadController();
		const six = { source: 'mixtour', pad: 6, identity: 'midi' };
		const three = { source: 'mixtour', pad: 3, identity: 'midi' };
		const commands = [
			controller.press(1, six, 1, 7).transition.command,
			controller.press(1, three, 0.125, 7).transition.command,
			...controller.release(1, three).map((item) => item.command),
			...controller.release(1, six).map((item) => item.command)
		];
		assert.deepEqual(commands, [
			{ type: 'roll', deck: 1, beats: 1 },
			{ type: 'roll', deck: 1, beats: 0.125 },
			{ type: 'roll', deck: 1, beats: null },
			{ type: 'roll', deck: 1, beats: null }
		]);
		for (const command of commands) {
			assert.deepEqual(ipc.parsePerformanceCommandForTest(command), command);
		}
	} finally {
		await vite.close();
	}
});

test('a generation reset forgets old screen/MIDI ownership without a stale release', async () => {
	const { createServer } = await import('vite');
	const { svelte } = await import('@sveltejs/vite-plugin-svelte');
	const { fileURLToPath } = await import('node:url');
	const { resolve } = await import('node:path');
	const frontendRoot = fileURLToPath(new URL('../..', import.meta.url));
	const vite = await createServer({
		root: frontendRoot,
		configFile: false,
		appType: 'custom',
		logLevel: 'silent',
		server: { middlewareMode: true, watch: null },
		plugins: [svelte()],
		resolve: { alias: { $lib: resolve(frontendRoot, 'src/lib') }, conditions: ['browser'] }
	});
	try {
		const pads = await vite.ssrLoadModule('/src/lib/rb/beat-loop-roll-pads.ts');
		const controller = new pads.BeatLoopRollPadController();
		const hold = { source: 'screen', pad: 6, identity: 'pointer:3' };
		controller.press(1, hold, 1, 11);
		controller.clear();
		assert.deepEqual(controller.release(1, hold), []);
	} finally {
		await vite.close();
	}
});
