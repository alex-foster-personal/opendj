// requirement: LIBWS-16583
/**
 * LIBWS-16583 (Fri 20 Nov 2026): on "/" the Library desk's playlist clicks
 * were refused with "no command session", because only the Gig and Practice
 * routes started one. The desk now starts its own.
 *
 * [if] the desk's session is installed [then ⛔ if absent] a command session is active
 * [if] Gig mounts while the desk session is live [then ⛔ if it throws] Gig takes it over
 * [if] the desk mounts while Gig is still tearing down [then ⛔ if the desk stays without one]
 *   the desk gets a session the moment Gig's ends, and none once the desk unmounts
 */
import assert from 'node:assert/strict';
import { afterEach, test } from 'node:test';

import { loadTypeScriptModule } from './load-typescript.mjs';

globalThis.location ??= { search: '' };

const ipc = await loadTypeScriptModule('src/lib/rb/performance-ipc.svelte.ts');

afterEach(() => {
	delete globalThis.window;
});

test('if the desk session is installed then a command session is active, and none after', () => {
	assert.equal(ipc.activePerformanceCommandSession(), null);
	const uninstall = ipc.installLibraryCommandSession();
	assert.notEqual(ipc.activePerformanceCommandSession(), null);
	uninstall();
	assert.equal(ipc.activePerformanceCommandSession(), null);
});

test('if Gig mounts while the desk session is live then Gig takes it over', () => {
	globalThis.window = { setTimeout: (fn, ms) => setTimeout(fn, ms) };
	const uninstallDesk = ipc.installLibraryCommandSession();
	const deskSession = ipc.activePerformanceCommandSession();
	const uninstallGig = ipc.installPerformanceBrowserIpc();
	const gigSession = ipc.activePerformanceCommandSession();
	assert.notEqual(gigSession, deskSession);
	uninstallDesk();
	assert.equal(ipc.activePerformanceCommandSession(), gigSession, 'the desk ended Gig session');
	uninstallGig();
	assert.equal(ipc.activePerformanceCommandSession(), null);
});

test('if the desk mounts while Gig tears down then it gets a session when Gig ends', async () => {
	globalThis.window = { setTimeout: (fn, ms) => setTimeout(fn, ms) };
	const uninstallGig = ipc.installPerformanceBrowserIpc();
	const gigSession = ipc.activePerformanceCommandSession();
	const uninstallDesk = ipc.installLibraryCommandSession();
	assert.equal(ipc.activePerformanceCommandSession(), gigSession);
	uninstallGig();
	await Promise.resolve();
	const deskSession = ipc.activePerformanceCommandSession();
	assert.notEqual(deskSession, null, 'the desk was left without a command session');
	assert.notEqual(deskSession, gigSession);
	uninstallDesk();
	await Promise.resolve();
	assert.equal(ipc.activePerformanceCommandSession(), null);
});
