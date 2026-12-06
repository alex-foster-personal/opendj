// requirement: RESCUE-17257
// [if] a deck loads or plays behind the start menu, before a mode is chosen [then] broken
// [if] a deck playing at a normal (confirmed) quit plays again on reopen [then] broken
// [if] a crash mid-gig within 10 minutes no longer plays the decks on when Gig is chosen [then] broken
// [if] choosing Practice brings back a saved session or rescue snapshot [then] broken
import assert from 'node:assert/strict';
import { before, beforeEach, mock, test } from 'node:test';

import { loadTypeScriptModule } from './load-typescript.mjs';

const NOW = 1_800_000_000_000;
const MIN = 60_000;
const HOUR = 60 * MIN;

let policy;
let rescue;
let launchState;
let launchEnable;
let session;
let snap;

before(async () => {
	policy = await loadTypeScriptModule('src/lib/rb/launch-restore-policy.ts');
	rescue = await loadTypeScriptModule('src/lib/rb/rescue-restore.svelte.ts');
	launchState = await loadTypeScriptModule('src/lib/launch/launch-state.svelte.ts');
	launchEnable = await loadTypeScriptModule('src/lib/launch/launch-enable.ts');
	session = await loadTypeScriptModule('src/lib/rb/performance-session.svelte.ts');
	snap = await loadTypeScriptModule('src/lib/rb/performance-session-snapshot.ts');
});

beforeEach(() => launchState.resetLaunchForTests());

//----------------------------------------------------------------- the decision table

const TABLE = [
	// context, last exit, rescue age -> rescue, session
	['practice', 'crash', 1 * MIN, 'skip', false],
	['practice', 'clean', 1 * MIN, 'skip', false],
	['practice', 'crash', null, 'skip', false],
	['gig', 'crash', 1 * MIN, 'play', false],
	['gig', 'crash', 10 * MIN, 'play', false],
	['gig', 'crash', 11 * MIN, 'layout', false],
	['gig', 'crash', 23 * HOUR, 'layout', false],
	['gig', 'clean', 1 * MIN, 'layout', false],
	['gig', 'clean', 23 * HOUR, 'layout', false],
	['gig', 'crash', 25 * HOUR, 'skip', true],
	['gig', 'clean', 25 * HOUR, 'skip', true],
	['gig', 'crash', null, 'skip', true],
	['gig', 'clean', null, 'skip', true]
];

for (const [context, last_exit, age, wantRescue, wantSession] of TABLE) {
	test(`${context}, ${last_exit} exit, rescue ${age === null ? 'none' : `${age / MIN} min`} -> rescue ${wantRescue}, session ${wantSession}`, () => {
		const decision = policy.decideLaunchRestore({ context, last_exit, rescue_age_ms: age });
		assert.equal(decision.rescue, wantRescue);
		assert.equal(decision.session, wantSession);
		assert.ok(decision.reason.length > 0);
	});
}

test('only a crash mid-gig within 10 min plays: no clean-exit row ever plays', () => {
	for (const age of [0, 1 * MIN, 10 * MIN, 11 * MIN, 23 * HOUR, 25 * HOUR, null]) {
		for (const context of ['gig', 'practice']) {
			const decision = policy.decideLaunchRestore({
				context,
				last_exit: 'clean',
				rescue_age_ms: age
			});
			assert.notEqual(decision.rescue, 'play', `${context} clean ${age}`);
		}
	}
});

test('last exit: a stamp no older than the newest snapshot (less slack) is clean, else a crash', () => {
	assert.equal(
		policy.lastExitFrom(null, NOW),
		'crash',
		'no stamp: crash, force quit or power loss'
	);
	assert.equal(policy.lastExitFrom(NOW, null), 'clean', 'a stamp and an empty ring');
	assert.equal(
		policy.lastExitFrom(NOW, NOW - 2_000),
		'clean',
		'the last ring write came before the quit'
	);
	assert.equal(policy.lastExitFrom(NOW, NOW + 3_000), 'clean', 'a ring POST in flight at the quit');
	assert.equal(
		policy.lastExitFrom(NOW, NOW + 60_000),
		'crash',
		'the ring kept writing after an old stamp'
	);
});

test('a malformed stamp is no stamp', () => {
	const warn = mock.method(console, 'warn', () => {});
	try {
		for (const raw of ['', 'abc', '-5', '1.5', 'NaN']) {
			assert.equal(policy.readCleanExitStamp({ getItem: () => raw }), null, raw);
		}
	} finally {
		warn.mock.restore();
	}
	assert.equal(policy.readCleanExitStamp({ getItem: () => String(NOW) }), NOW);
	assert.equal(policy.readCleanExitStamp({ getItem: () => null }), null);
});

//----------------------------------------------------------------- the rescue restore obeys it

function memoryStorage(entries = {}) {
	const map = new Map(Object.entries(entries));
	return {
		map,
		getItem: (key) => (map.has(key) ? map.get(key) : null),
		setItem: (key, value) => map.set(key, String(value)),
		removeItem: (key) => map.delete(key)
	};
}

/** A ring with one snapshot of `age_ms`; records the restore POST's `play` flag, then refuses it. */
function ringFetch(age_ms) {
	const calls = [];
	const fetchFn = async (url, init) => {
		calls.push({ url: String(url), body: init?.body ? JSON.parse(init.body) : null });
		if (String(url).endsWith('/api/v1/rescue/snapshots')) {
			return Response.json({ snapshots: [{ id: 'slot-3', captured_at_ms: NOW - age_ms, age_ms }] });
		}
		return new Response('stop here', { status: 500 });
	};
	return { calls, fetchFn };
}

async function rescueRun({ search = '', age_ms, stamp = null }) {
	const storage = memoryStorage(
		stamp === null ? {} : { [policy.CLEAN_EXIT_STORAGE_KEY]: String(stamp) }
	);
	const { calls, fetchFn } = ringFetch(age_ms);
	const info = mock.method(console, 'info', () => {});
	try {
		await rescue.runPerformanceRescueAutoRestore({
			location: { pathname: '/performance', search },
			fetch: fetchFn,
			storage,
			now: () => NOW
		});
	} finally {
		info.mock.restore();
	}
	const restore = calls.find((c) => c.url.endsWith('/api/v1/rescue/restore'));
	return { storage, calls, play: restore ? restore.body.play : undefined };
}

test('if Gig after a normal quit asks the rescue to PLAY, then broken', async () => {
	const { play } = await rescueRun({ age_ms: 1 * MIN, stamp: NOW - 30_000 });
	assert.equal(play, false, 'a clean quit within 10 min restores the layout, paused');
});

test('if Gig after a crash within 10 min stops playing the decks on, then broken', async () => {
	const { play } = await rescueRun({ age_ms: 1 * MIN, stamp: null });
	assert.equal(play, true);
});

test('if an old stamp makes a later crash read as a clean quit, then broken', async () => {
	const { play } = await rescueRun({ age_ms: 1 * MIN, stamp: NOW - 2 * HOUR });
	assert.equal(play, true);
});

test('the stamp is spent once the restore is decided, in Gig and in Practice', async () => {
	const gig = await rescueRun({ age_ms: 1 * MIN, stamp: NOW - 30_000 });
	assert.equal(gig.storage.map.has(policy.CLEAN_EXIT_STORAGE_KEY), false);
	const practice = await rescueRun({
		search: '?context=practice',
		age_ms: 1 * MIN,
		stamp: NOW - 30_000
	});
	assert.equal(practice.storage.map.has(policy.CLEAN_EXIT_STORAGE_KEY), false);
	assert.deepEqual(practice.calls, [], 'Practice reads no rescue ring');
});

//----------------------------------------------------------------- the mode gate

const startOpts = (enabled) => ({
	enabled,
	enabledBy: enabled ? 'shell' : 'browser',
	variant: 'medium',
	reducedMotion: false
});

test('if restore may start while the start menu is up, then broken', async () => {
	launchState.startLaunch(startOpts(true));
	let opened = false;
	void launchState.whenLaunchModeChosen().then(() => (opened = true));
	await new Promise((resolve) => setTimeout(resolve, 20));
	assert.equal(opened, false, 'the gate waits for a mode');
	assert.equal(launchState.launchModeChosen(), false);
	assert.equal(launchState.launchMirrorSnapshot().mode_chosen, false);
	launchState.openLaunchModeGate();
	await new Promise((resolve) => setTimeout(resolve, 0));
	assert.equal(opened, true);
	assert.equal(launchState.launchMirrorSnapshot().mode_chosen, true);
});

test('a page load with no launch screen (browser tab, e2e) restores at once', async () => {
	launchState.startLaunch(startOpts(false));
	assert.equal(launchState.launchModeChosen(), true);
	await launchState.whenLaunchModeChosen();
});

test('an engine-restart reload skips the launch screen and menu, so its decks play on (RESCUE-16276)', () => {
	const r = launchEnable.resolveLaunchEnable({
		shellKind: 'electron',
		search: '?resume=engine-restart',
		pathname: '/performance',
		mainWindow: true
	});
	assert.equal(r.enabled, false);
	assert.equal(r.enabledBy, 'engine_restart');
	const plain = launchEnable.resolveLaunchEnable({
		shellKind: 'electron',
		search: '',
		pathname: '/performance',
		mainWindow: true
	});
	assert.equal(plain.enabled, true, 'a normal launch still shows the menu');
});

//----------------------------------------------------------------- Practice and the saved session

function _deck(overrides = {}) {
	return {
		stable_id: null,
		position_ms: 0,
		pitch: 1,
		pitch_range: 10,
		quantize_enabled: true,
		beat_sync_enabled: false,
		master_tempo_enabled: true,
		key_sync_enabled: false,
		playing: false,
		...overrides
	};
}
const _channel = () => ({
	trim: 0.5,
	eq_high: 0.5,
	eq_mid: 0.5,
	eq_low: 0.5,
	filter: 0.5,
	fader: 1,
	assign: 'THRU'
});
const _stems = () => ({
	vocal: { muted: false, solo: false, gain: 0.5 },
	instrumental: { muted: false, solo: false, gain: 0.5 },
	drums: { muted: false, solo: false, gain: 0.5 }
});

async function sessionRun(search) {
	const raw = snap.serializePerformanceSession({
		captured_at_ms: NOW - 5_000,
		playlist_id: null,
		master_deck: 1,
		decks: {
			1: _deck({ stable_id: 'sid-a', position_ms: 60_000, playing: true }),
			2: _deck(),
			3: _deck(),
			4: _deck()
		},
		mixer: {
			crossfader: 0.5,
			master: 0.8,
			channels: { 1: _channel(), 2: _channel(), 3: _channel(), 4: _channel() }
		},
		stems: { 1: _stems(), 2: _stems(), 3: _stems(), 4: _stems() }
	});
	const store = new Map([['mdt.rb.performance-session.v1', raw]]);
	const loaded = { 1: null, 2: null, 3: null, 4: null };
	const commands = [];
	let settled = false;
	const query = () => {
		const decks = {};
		for (const deckId of [1, 2, 3, 4]) {
			decks[deckId] = {
				..._deck({ stable_id: loaded[deckId] }),
				stems: { available_controls: ['vocal', 'instrumental', 'drums'], controls: _stems() }
			};
		}
		return {
			browser: { active_playlist: null },
			master_deck: null,
			mixer: {
				crossfader: 0.5,
				master: 0.8,
				channels: { 1: _channel(), 2: _channel(), 3: _channel(), 4: _channel() }
			},
			decks
		};
	};
	const quiet = ['warn', 'info'].map((name) => mock.method(console, name, () => {}));
	let dispose = () => {};
	try {
		dispose = session.installPerformanceSessionRestore({
			location: { pathname: '/performance', search, href: `http://x/performance${search}` },
			storage: {
				getItem: (key) => store.get(key) ?? null,
				setItem: (key, value) => store.set(key, value)
			},
			replaceState: () => {},
			commandSession: () => 1,
			operatorMaster: () => null,
			now: () => NOW,
			autoPlayEnabled: () => false,
			document: { hidden: false, addEventListener: () => {}, removeEventListener: () => {} },
			window: { addEventListener: () => {}, removeEventListener: () => {} },
			setInterval: () => 0,
			clearInterval: () => {},
			onDeckRestoreSettled: () => (settled = true),
			dispatch: async (command) => {
				commands.push(command);
				if (command.type === 'load') loaded[command.deck] = command.stable_id;
			},
			query
		});
		for (let i = 0; i < 100 && !settled; i += 1)
			await new Promise((resolve) => setTimeout(resolve, 10));
	} finally {
		dispose();
		for (const m of quiet) m.mock.restore();
	}
	return { commands, settled };
}

test('if Practice loads the saved session, then broken', async () => {
	const { commands, settled } = await sessionRun('?context=practice');
	assert.equal(settled, true);
	assert.deepEqual(
		commands.filter((c) => c.type === 'load'),
		[],
		JSON.stringify(commands)
	);
});

test('if Practice drops a deck the URL asks for (Library Load to deck), then broken', async () => {
	const { commands } = await sessionRun('?context=practice&d2=sid-url');
	assert.deepEqual(
		commands.filter((c) => c.type === 'load').map((c) => [c.deck, c.stable_id]),
		[[2, 'sid-url']]
	);
});

test('if Gig restores the saved session playing, then broken: loaded at its position, paused', async () => {
	const { commands } = await sessionRun('');
	assert.deepEqual(
		commands.find((c) => c.type === 'load'),
		{ type: 'load', deck: 1, stable_id: 'sid-a' }
	);
	assert.deepEqual(
		commands.find((c) => c.type === 'seek'),
		{ type: 'seek', deck: 1, position_ms: 60_000 }
	);
	assert.equal(
		commands.some((c) => c.type === 'play' && c.playing !== false),
		false,
		JSON.stringify(commands)
	);
});
