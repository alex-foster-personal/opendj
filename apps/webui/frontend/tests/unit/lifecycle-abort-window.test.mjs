import assert from 'node:assert/strict';
import { afterEach, test } from 'node:test';

import { loadTypeScriptModule } from './load-typescript.mjs';

const API_BASE = 'https://lifecycle-abort-window.example.test';
const SIGNAL_AT_MS = 100_000;
const realNow = Date.now;

let mod;

async function loadMod() {
	mod = await loadTypeScriptModule('src/lib/api/lifecycle-abort.ts', { viteApiBase: API_BASE });
	mod._resetPageGoingAwayForTests();
}

function setClock(ms) {
	Date.now = () => ms;
}

function signalAt(ms) {
	setClock(ms);
	mod.markPageGoingAwayForTests();
}

afterEach(() => {
	Date.now = realNow;
	mod?._resetPageGoingAwayForTests();
});

test('PAGE_GOING_AWAY_WINDOW_MS is exported as 10 s', async () => {
	await loadMod();
	assert.equal(mod.PAGE_GOING_AWAY_WINDOW_MS, 10_000);
});

test('an unload signal fired 3 s ago keeps isPageGoingAway true', async () => {
	await loadMod();
	signalAt(SIGNAL_AT_MS);
	setClock(SIGNAL_AT_MS + 3_000);
	assert.equal(mod.isPageGoingAway(), true);
});

test('a signal fired 11 s ago with no soft navigation has expired', async () => {
	await loadMod();
	signalAt(SIGNAL_AT_MS);
	setClock(SIGNAL_AT_MS + 11_000);
	assert.equal(mod.isPageGoingAway(), false);
});

test('window boundary is strict: 9.999 s is inside, exactly 10 s is out', async () => {
	await loadMod();
	signalAt(SIGNAL_AT_MS);
	setClock(SIGNAL_AT_MS + 9_999);
	assert.equal(mod.isPageGoingAway(), true);
	setClock(SIGNAL_AT_MS + 10_000);
	assert.equal(mod.isPageGoingAway(), false);
});

test('an open soft navigation handoff is true whatever the clock says', async () => {
	await loadMod();
	setClock(SIGNAL_AT_MS + 11_000);
	const endNoSignal = mod.beginSoftNavigationHandoff();
	assert.equal(mod.isPageGoingAway(), true);
	endNoSignal();

	signalAt(SIGNAL_AT_MS);
	setClock(SIGNAL_AT_MS + 11_000);
	const end = mod.beginSoftNavigationHandoff();
	assert.equal(mod.isPageGoingAway(), true);
	end();
	assert.equal(mod.isPageGoingAway(), false);
});

test('a fresh pagehide after expiry restarts the window', async () => {
	await loadMod();
	const fakeWindow = new EventTarget();
	mod.installPageGoingAwayListener(fakeWindow);
	setClock(SIGNAL_AT_MS);
	fakeWindow.dispatchEvent(new Event('beforeunload'));
	setClock(SIGNAL_AT_MS + 20_000);
	assert.equal(mod.isPageGoingAway(), false);
	fakeWindow.dispatchEvent(new Event('pagehide'));
	setClock(SIGNAL_AT_MS + 21_000);
	assert.equal(mod.isPageGoingAway(), true);
});
