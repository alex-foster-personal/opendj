/**
 * An error toast raised while the page is unloading is dropped at source
 * (#15810): the dying page cannot show it, so raising it only runs the toast
 * pipeline and files a ui-error row nobody sees.
 *
 * Regression lines:
 * - if an error toast raised 1 s after an unload signal is queued then a dying
 *   page still runs the toast pipeline and files a ui-error row
 * - if an info toast during teardown is dropped then the skip is wider than
 *   error toasts
 * - if an error toast 11 s after the signal is dropped then a beforeunload that
 *   never left (a download) silences real errors for the rest of the session
 */
import assert from 'node:assert/strict';
import { afterEach, beforeEach, test } from 'node:test';

import { loadTypeScriptModule } from './load-typescript.mjs';

const API_BASE = 'https://toast-teardown.example.test';
const PERF_KEY = 'mdt.perfEventLog';

const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

function defineGlobal(name, value) {
	Object.defineProperty(globalThis, name, {
		value,
		configurable: true,
		writable: true,
		enumerable: true
	});
}

function makeLocalStorage() {
	const map = new Map();
	return {
		getItem: (key) => (map.has(key) ? map.get(key) : null),
		setItem: (key, value) => map.set(key, String(value)),
		removeItem: (key) => map.delete(key)
	};
}

let store;
let reportedBodies;
let originalFetch;
let originalConsole;
let originalDateNow;
let nowMs;
let mod;

function install() {
	store = makeLocalStorage();
	reportedBodies = [];
	defineGlobal('window', {
		location: { href: 'http://127.0.0.1:8585/performance', pathname: '/performance' },
		isSecureContext: true,
		localStorage: store,
		addEventListener: () => {}
	});
	defineGlobal('localStorage', store);
	defineGlobal('navigator', { userAgent: 'node-test' });
	defineGlobal('crypto', {
		randomUUID: () => `uuid-${Math.random()}`,
		getRandomValues: (array) => {
			for (let i = 0; i < array.length; i += 1) array[i] = Math.floor(Math.random() * 0xffffffff);
			return array;
		}
	});
	defineGlobal('AudioWorkletNode', function AudioWorkletNode() {});

	originalConsole = { info: console.info, warn: console.warn, error: console.error };
	for (const level of ['info', 'warn', 'error']) console[level] = () => {};

	originalFetch = globalThis.fetch;
	globalThis.fetch = async (input) => {
		const url = typeof input === 'string' ? input : input.url;
		if (url.includes('/api/v1/client-errors')) {
			reportedBodies.push(await input.clone().json());
			return new Response(JSON.stringify({ event_id: 'e1', stored: true }), {
				status: 200,
				headers: { 'content-type': 'application/json' }
			});
		}
		return new Response('{}', { status: 200, headers: { 'content-type': 'application/json' } });
	};

	originalDateNow = Date.now;
	nowMs = originalDateNow();
	Date.now = () => nowMs;
}

beforeEach(async () => {
	install();
	mod = await loadTypeScriptModule('tests/unit/fixtures/toast-teardown-entry.ts', {
		viteApiBase: API_BASE
	});
	mod.__resetClientErrorReportingForTests();
	mod._resetPageGoingAwayForTests();
	mod.toasts.splice(0, mod.toasts.length);
});

afterEach(() => {
	Date.now = originalDateNow;
	globalThis.fetch = originalFetch;
	Object.assign(console, originalConsole);
	delete globalThis.window;
});

function signalUnloadMsAgo(ms) {
	mod.markPageGoingAwayForTests();
	nowMs += ms;
}

async function settleReports() {
	for (let attempt = 0; attempt < 20; attempt += 1) await sleep(5);
}

function perfRows() {
	return JSON.parse(store.getItem(PERF_KEY) ?? '[]');
}

test('an error toast 1 s after an unload signal is not queued, logged or reported', async () => {
	signalUnloadMsAgo(1000);
	mod.pushToast('x', 'error');
	await settleReports();
	assert.equal(mod.toasts.length, 0, 'no toast may be added during teardown');
	assert.equal(reportedBodies.length, 0, 'no client-error row may be filed during teardown');
	assert.equal(perfRows().length, 0, 'no perf-event ring row may be written during teardown');
});

test('an info toast during teardown is added as today', () => {
	signalUnloadMsAgo(1000);
	mod.pushToast('x', 'info');
	assert.equal(mod.toasts.length, 1);
	assert.equal(mod.toasts[0].message, 'x');
	assert.equal(mod.toasts[0].kind, 'info');
});

test('an error toast 11 s after the signal is added and reported as today', async () => {
	signalUnloadMsAgo(11_000);
	mod.pushToast('x', 'error');
	assert.equal(mod.toasts.length, 1);
	assert.equal(mod.toasts[0].kind, 'error');
	for (let attempt = 0; attempt < 100 && reportedBodies.length === 0; attempt += 1) {
		await sleep(5);
	}
	assert.equal(reportedBodies.length, 1, 'the report path must still fire once the window closes');
	assert.equal(reportedBodies[0].context.source, 'toast');
});

test('a bad dismissMs still throws during teardown', () => {
	signalUnloadMsAgo(1000);
	assert.throws(() => mod.pushToast('x', 'error', 0), RangeError);
});
