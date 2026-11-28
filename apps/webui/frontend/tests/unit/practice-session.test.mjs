// requirement: SKIN-8871D
// requirement: SKIN-11086
// requirement: PRACTICE-15081
// The /practice route starts a performance command session, so replica mixer moves land.
//
//   if a fader command is refused on /practice for want of a command session then broken
//   if uninstall leaves the command session active after the route unmounts then broken
//   if leaving /practice while it owns the engine leaves audio playing then broken
//   if leaving /practice after /performance reclaimed the engine disposes it then broken
//   if a second practice visit never disposes then broken
//   if leaving practice while it owns a rust engine claim leaves the socket open then broken
//   if practice teardown mid rust claim leaves a dangling client then broken
//   if rust claim failed and practice teardown throws then broken
//   if performance cannot reconnect rust engine after practice then broken

import assert from 'node:assert/strict';
import { test } from 'node:test';

import { loadTypeScriptModule } from './load-typescript.mjs';

async function settleTeardown(m) {
	await m.gigRuntimeReleaseSettled();
	await new Promise((r) => setTimeout(r, 0));
	await new Promise((r) => setTimeout(r, 0));
}

function withRustPracticeWindow(m, run) {
	globalThis.window = {
		localStorage: {
			getItem: (k) => (k === m.ENGINE_PREF_KEY ? 'rust' : null),
			setItem: () => {}
		},
		location: { search: '' }
	};
	m.initRustMode();
	try {
		return run();
	} finally {
		delete globalThis.window;
		m.releaseRustEngineConnection();
		m.installRustEngineClientForTest(null);
		m.installEnsureRustEngineForTest(null);
	}
}

function makeFakeRustClient() {
	let closed = 0;
	const fake = {
		connected: true,
		notBuilt: new Set(),
		close() {
			closed += 1;
			this.connected = false;
		},
		send: async () => ({ type: 'result', id: null, ok: true }),
		onState: () => () => {},
		onLoadFailed: () => () => {},
		positionMs: () => 0
	};
	return { fake, closes: () => closed };
}

function withDisposeSpy(m, run) {
	const original = m.engine.dispose;
	const counts = { dispose: 0 };
	// Node has no AudioContext: the spy counts calls without invoking the real dispose.
	m.engine.dispose = async () => {
		counts.dispose += 1;
	};
	return run(counts).finally(() => {
		m.engine.dispose = original;
	});
}

test('practice session lets a mixer move dispatch, and uninstall ends it', async () => {
	const m = await loadTypeScriptModule('tests/unit/fixtures/practice-session-entry.ts');
	globalThis.window = {};
	m.resetLibraryModeRuntimeForTest();
	try {
		// Negative control: no session, the dispatcher refuses.
		await assert.rejects(m.dispatchPerformanceCommand({ type: 'fader', deck: 1, value: 0.3 }));
		const uninstall = m.installPracticeSession();
		try {
			assert.notEqual(m.activePerformanceCommandSession(), null);
			await m.dispatchPerformanceCommand({ type: 'fader', deck: 1, value: 0.3 });
			assert.equal(m.queryPerformanceState().mixer.channels[1].fader, 0.3);
		} finally {
			uninstall();
			await settleTeardown(m);
		}
		assert.equal(m.activePerformanceCommandSession(), null);
	} finally {
		delete globalThis.window;
	}
});

test('leaving practice while it owns the engine disposes it once', async () => {
	const m = await loadTypeScriptModule('tests/unit/fixtures/practice-session-entry.ts');
	globalThis.window = {};
	m.resetLibraryModeRuntimeForTest();
	try {
		await withDisposeSpy(m, async (counts) => {
			const uninstall = m.installPracticeSession();
			uninstall();
			await settleTeardown(m);
			assert.equal(counts.dispose, 1);
			assert.equal(m.activePerformanceCommandSession(), null);
		});
	} finally {
		delete globalThis.window;
	}
});

test('leaving practice after /performance claimed the engine leaves it running', async () => {
	const m = await loadTypeScriptModule('tests/unit/fixtures/practice-session-entry.ts');
	globalThis.window = {};
	m.resetLibraryModeRuntimeForTest();
	try {
		await withDisposeSpy(m, async (counts) => {
			const uninstall = m.installPracticeSession();
			m.claimPerformanceMount();
			uninstall();
			await settleTeardown(m);
			assert.equal(counts.dispose, 0);
		});
	} finally {
		delete globalThis.window;
	}
});

test('a second practice visit still disposes', async () => {
	const m = await loadTypeScriptModule('tests/unit/fixtures/practice-session-entry.ts');
	globalThis.window = {};
	m.resetLibraryModeRuntimeForTest();
	try {
		await withDisposeSpy(m, async (counts) => {
			const uninstall1 = m.installPracticeSession();
			uninstall1();
			await settleTeardown(m);
			const uninstall2 = m.installPracticeSession();
			uninstall2();
			await settleTeardown(m);
			assert.equal(counts.dispose, 2);
		});
	} finally {
		delete globalThis.window;
	}
});

test('practice teardown dispose failure is reported like the performance route', async () => {
	const m = await loadTypeScriptModule('tests/unit/fixtures/practice-session-entry.ts');
	globalThis.window = {};
	m.resetLibraryModeRuntimeForTest();
	const originalError = console.error;
	const reported = [];
	console.error = (...args) => {
		reported.push(args);
		originalError(...args);
	};
	try {
		const original = m.engine.dispose;
		m.engine.dispose = async () => {
			throw new Error('dispose broke');
		};
		try {
			const uninstall = m.installPracticeSession();
			uninstall();
			await settleTeardown(m);
			assert.ok(
				reported.some(
					(args) =>
						typeof args[0] === 'string' && args[0].startsWith('performance unmount dispose failed')
				)
			);
		} finally {
			m.engine.dispose = original;
		}
	} finally {
		console.error = originalError;
		delete globalThis.window;
	}
});

test('leaving practice while it owns a rust engine claim releases the socket', async () => {
	const m = await loadTypeScriptModule('tests/unit/fixtures/practice-session-entry.ts');
	await withRustPracticeWindow(m, async () => {
		m.resetLibraryModeRuntimeForTest();
		const { fake, closes } = makeFakeRustClient();
		m.installRustEngineClientForTest(fake);
		m.rustMode.status = 'connected';
		const uninstall = m.installPracticeSession();
		uninstall();
		await settleTeardown(m);
		assert.equal(closes(), 1);
		assert.equal(m.link.client, null);
	});
});

test('practice teardown during a rust claim still releases when the claim settles', async () => {
	const m = await loadTypeScriptModule('tests/unit/fixtures/practice-session-entry.ts');
	await withRustPracticeWindow(m, async () => {
		m.resetLibraryModeRuntimeForTest();
		let unblock;
		const gate = new Promise((resolve) => {
			unblock = resolve;
		});
		m.installEnsureRustEngineForTest(() => gate);
		const uninstall = m.installPracticeSession();
		uninstall();
		unblock();
		await settleTeardown(m);
		assert.equal(m.link.client, null);
	});
});

test('practice teardown after a failed rust claim does not throw', async () => {
	const m = await loadTypeScriptModule('tests/unit/fixtures/practice-session-entry.ts');
	await withRustPracticeWindow(m, async () => {
		m.resetLibraryModeRuntimeForTest();
		m.installEnsureRustEngineForTest(() => Promise.reject(new Error('rust engine unavailable')));
		const uninstall = m.installPracticeSession();
		assert.doesNotThrow(() => uninstall());
		await settleTeardown(m);
	});
});

test('rust engine can be claimed again after practice releases it', async () => {
	const m = await loadTypeScriptModule('tests/unit/fixtures/practice-session-entry.ts');
	await withRustPracticeWindow(m, async () => {
		m.resetLibraryModeRuntimeForTest();
		const first = makeFakeRustClient();
		m.installRustEngineClientForTest(first.fake);
		m.rustMode.status = 'connected';
		const uninstall = m.installPracticeSession();
		uninstall();
		await settleTeardown(m);
		assert.equal(m.link.client, null);
		const second = makeFakeRustClient();
		m.installRustEngineClientForTest(second.fake);
		await m.ensureRustEngine();
		assert.equal(m.link.client, second.fake);
	});
});
