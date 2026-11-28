// requirement: PERFMODE-16116
// [if] Gig is left for a backstage page (settings, pairings, admin...) [then] its engine teardown
//   is parked, not run: no mute, no stop, no dispose, so the room keeps playing [else stop]
// [if] the parked Gig is returned to [then] the park is dropped and the teardown never runs [else stop]
// [if] Gig is left for Practice or the window closes [then] it hands over or tears down as before [else stop]
// requirement: PERFMODE-16122
// [if] Gig is left for Library [then] the master track is carried, decks pause, the engine is held
//   for the grace and nothing is disposed inside it [else stop]
// [if] Gig is reclaimed inside the grace [then] it finds the live engine and the carry [else stop]
// [if] the grace runs out [then] the teardown runs once and a later Gig reclaim restores from the
//   kept configuration [else stop]
// [if] the grace is 0 or set by the URL [then] it is honoured; a malformed value throws [else stop]
// requirement: PERFMODE-16543
// [if] Gig is left for Player with a track playing [then] the light player handover runs first and the
//   Gig teardown only after it settles, so the handover can still read the deck audio [else stop]
// [if] Gig is left for Player with nothing playing, or with no handover wired [then] the teardown
//   runs at once [else stop]
// [if] Gig is left for Player and later returned to [then] the reclaim restores from the kept config
//   and carries no Player track onto a deck (#16213) [else stop]
// requirement: PRACTICE-16545
// [if] Practice is left for Library or Player with a track playing [then] the light player handover
//   runs and Practice's teardown only after it settles; Library starts the carry once, Player takes it
// [if] Practice is left for any other route [then] nothing is handed over and the caller tears down
import assert from 'node:assert/strict';
import test from 'node:test';

import { loadTypeScriptModule } from './load-typescript.mjs';

const park = await loadTypeScriptModule('src/lib/rb/gig-engine-park.ts');

function _fakeTimers() {
	let now = 0;
	let nextId = 1;
	const pending = new Map();
	return {
		setTimeout(fn, ms) {
			const id = nextId++;
			pending.set(id, { fn, at: now + ms });
			return id;
		},
		clearTimeout(id) {
			pending.delete(id);
		},
		now: () => now,
		advance(ms) {
			now += ms;
			for (const [id, entry] of [...pending]) {
				if (entry.at <= now) {
					pending.delete(id);
					entry.fn();
				}
			}
		},
		pendingCount: () => pending.size
	};
}

const CARRY = {
	deck: 2,
	stable_id: 'sid-master',
	position_ms: 61_000,
	duration_ms: 300_000,
	playing: true
};

function _plan(graceMs = park.LIBRARY_HOLD_GRACE_MS, carry = CARRY) {
	const calls = [];
	return {
		calls,
		plan: {
			teardown: () => calls.push('teardown'),
			readCarry: () => {
				calls.push('read-carry');
				return carry;
			},
			pauseDecks: () => calls.push('pause'),
			graceMs
		}
	};
}

test.beforeEach(() => park.resetGigEngineParkForTest());

test('backstage routes keep the engine; engine-owning routes and window close do not', () => {
	for (const path of [
		'/settings',
		'/pairings',
		'/admin',
		'/smartlists',
		'/dedup',
		'/sets',
		'/playlists',
		'/cloudsync'
	]) {
		assert.equal(park.gigExitKeepsEngine(path), true, path);
	}
	for (const path of [
		null,
		'/',
		'/music-player',
		'/practice/ddj',
		'/performance',
		'/second-screen'
	]) {
		assert.equal(park.gigExitKeepsEngine(path), false, String(path));
	}
});

test('leaving Gig for a backstage page parks the teardown and never runs it', () => {
	const { calls, plan } = _plan();
	assert.equal(park.leaveGig('/settings', plan), 'parked');
	assert.deepEqual(calls, []);
	assert.equal(park.gigEngineParked(), true);
});

test('returning to Gig from backstage reclaims the live engine without tearing down', () => {
	const { calls, plan } = _plan();
	park.leaveGig('/pairings', plan);
	park.settleParkedGigEngine('/performance');
	assert.deepEqual(park.reclaimGig(), { kind: 'live', carry: null });
	assert.deepEqual(calls, []);
	assert.equal(park.gigEngineParked(), false);
});

test('moving between backstage pages keeps the park', () => {
	const { calls, plan } = _plan();
	park.leaveGig('/pairings', plan);
	park.settleParkedGigEngine('/settings');
	park.settleParkedGigEngine('/admin');
	assert.deepEqual(calls, []);
	assert.equal(park.gigEngineParked(), true);
});

test('a parked Gig left for Library carries the master and holds instead of tearing down', () => {
	const timers = _fakeTimers();
	const { calls, plan } = _plan();
	park.leaveGig('/settings', plan, timers);
	park.settleParkedGigEngine('/');
	assert.deepEqual(calls, ['read-carry', 'pause']);
	assert.deepEqual(park.takeCarryToStart(), CARRY);
	assert.equal(park.takeCarryToStart(), null, 'a second Library mount must not restart the carry');
	assert.equal(park.readGigHold().state, 'held');
});

test('a parked Gig left for Practice is handed over, not torn down', () => {
	const { calls, plan } = _plan();
	park.leaveGig('/settings', plan);
	park.settleParkedGigEngine('/practice/ddj');
	assert.deepEqual(calls, []);
	assert.equal(park.gigEngineParked(), false);
});

test('closing the window tears down at once', () => {
	const { calls, plan } = _plan();
	assert.equal(park.leaveGig(null, plan), 'torn-down');
	assert.deepEqual(calls, ['teardown']);
});

test('Library holds the engine for the grace: carry read, decks paused, nothing disposed', () => {
	const timers = _fakeTimers();
	const { calls, plan } = _plan(30_000);
	assert.equal(park.leaveGig('/', plan, timers), 'held');
	assert.deepEqual(calls, ['read-carry', 'pause']);
	timers.advance(29_999);
	assert.deepEqual(calls, ['read-carry', 'pause'], 'if teardown ran then the grace was cut short');
	assert.deepEqual(park.readGigHold(), { state: 'held', remaining_ms: 1 });
});

test('a return inside the grace reclaims the live engine and the carry; the timer is cancelled', () => {
	const timers = _fakeTimers();
	const { calls, plan } = _plan(30_000);
	park.leaveGig('/', plan, timers);
	timers.advance(10_000);
	assert.deepEqual(park.reclaimGig(), { kind: 'live', carry: CARRY });
	assert.equal(timers.pendingCount(), 0);
	timers.advance(60_000);
	assert.deepEqual(
		calls,
		['read-carry', 'pause'],
		'if teardown ran then a reclaimed Gig was disposed'
	);
});

test('after the grace the teardown runs once and the next Gig restores from the kept config', () => {
	const timers = _fakeTimers();
	const { calls, plan } = _plan(30_000);
	park.leaveGig('/', plan, timers);
	timers.advance(30_000);
	assert.deepEqual(calls, ['read-carry', 'pause', 'teardown']);
	assert.equal(park.readGigHold().state, 'released');
	timers.advance(60_000);
	assert.deepEqual(calls, ['read-carry', 'pause', 'teardown']);
	assert.deepEqual(park.reclaimGig(), { kind: 'restore', carry: CARRY });
	assert.deepEqual(park.reclaimGig(), { kind: 'none' }, 'the restore is claimed once');
});

test('a grace of 0 releases at once and still keeps the config for restore', () => {
	const timers = _fakeTimers();
	const { calls, plan } = _plan(0);
	park.leaveGig('/', plan, timers);
	// No pause: the teardown disposes the engine at once, and a pause racing it fails loudly.
	assert.deepEqual(calls, ['read-carry', 'teardown']);
	assert.equal(park.reclaimGig().kind, 'restore');
});

test('the grace comes from the Gig URL, else the constant; a malformed value throws', () => {
	assert.equal(park.libraryGraceMsFromSearch(''), park.LIBRARY_HOLD_GRACE_MS);
	assert.equal(park.LIBRARY_HOLD_GRACE_MS, 30_000);
	assert.equal(park.libraryGraceMsFromSearch('?muted=1&library_grace_ms=0'), 0);
	assert.equal(park.libraryGraceMsFromSearch('?library_grace_ms=1500'), 1500);
	for (const bad of [
		'?library_grace_ms=',
		'?library_grace_ms=-1',
		'?library_grace_ms=1.5',
		'?library_grace_ms=soon'
	]) {
		assert.throws(() => park.libraryGraceMsFromSearch(bad), /library_grace_ms/, bad);
	}
});

test('Player gets the carry once and the Gig teardown runs (Player adopts the engine)', () => {
	const { calls, plan } = _plan();
	assert.equal(park.leaveGig('/music-player', plan), 'handed-over');
	assert.deepEqual(calls, ['read-carry', 'teardown']);
	assert.deepEqual(park.takeGigCarry(), CARRY);
	assert.equal(park.takeGigCarry(), null);
});

test('Player: the handover runs before the teardown, which waits for it to settle', async () => {
	const { calls, plan } = _plan();
	let settle;
	plan.handOver = (carry) => {
		calls.push(`hand-over:${carry.stable_id}`);
		return new Promise((resolve) => {
			settle = resolve;
		});
	};
	assert.equal(park.leaveGig('/music-player', plan), 'handed-over');
	assert.deepEqual(calls, ['read-carry', 'hand-over:sid-master'], 'no teardown while handing over');
	settle();
	await new Promise((resolve) => setImmediate(resolve));
	assert.deepEqual(calls, ['read-carry', 'hand-over:sid-master', 'teardown']);
	assert.deepEqual(park.takeGigCarry(), CARRY);
});

test('Player with nothing playing tears down at once, even with a handover wired', () => {
	const { calls, plan } = _plan(park.LIBRARY_HOLD_GRACE_MS, null);
	plan.handOver = async () => {
		calls.push('hand-over');
	};
	assert.equal(park.leaveGig('/music-player', plan), 'handed-over');
	assert.deepEqual(calls, ['read-carry', 'teardown']);
	assert.equal(park.takeGigCarry(), null);
});

test('#16213: a return to Gig after Player restores the kept config, with no Player track', () => {
	const { plan } = _plan();
	assert.equal(park.leaveGig('/music-player', plan), 'handed-over');
	assert.deepEqual(park.takeGigCarry(), CARRY);
	assert.deepEqual(park.reclaimGig(), { kind: 'restore', carry: null });
	assert.deepEqual(park.reclaimGig(), { kind: 'none' }, 'the restore is claimed once');
});

test('#16213: Gig left for Player with nothing playing still restores its kept config', () => {
	const { plan } = _plan(park.LIBRARY_HOLD_GRACE_MS, null);
	assert.equal(park.leaveGig('/music-player', plan), 'handed-over');
	assert.equal(park.takeGigCarry(), null);
	assert.deepEqual(park.reclaimGig(), { kind: 'restore', carry: null });
});

test('Practice to Library or Player hands the track over, then tears down', async () => {
	for (const destination of ['/', '/music-player']) {
		park.resetGigEngineParkForTest();
		const { calls, plan } = _plan(0);
		let settle;
		plan.handOver = (carry) => {
			calls.push(`hand-over:${carry.stable_id}`);
			return new Promise((resolve) => {
				settle = resolve;
			});
		};
		assert.equal(park.leavePracticeForLightPlayer(destination, plan), true, destination);
		assert.deepEqual(calls, ['read-carry', 'hand-over:sid-master'], destination);
		settle();
		await new Promise((resolve) => setImmediate(resolve));
		assert.deepEqual(calls, ['read-carry', 'hand-over:sid-master', 'teardown'], destination);
		if (destination === '/') {
			assert.deepEqual(park.takeCarryToStart(), CARRY);
			assert.equal(park.takeCarryToStart(), null, 'Library starts it once');
		} else assert.deepEqual(park.takeGigCarry(), CARRY);
	}
});

test('Practice to anywhere else hands nothing over and leaves the teardown to the caller', () => {
	for (const destination of ['/performance', '/settings', null]) {
		const { calls, plan } = _plan(0);
		plan.handOver = async () => calls.push('hand-over');
		assert.equal(park.leavePracticeForLightPlayer(destination, plan), false, String(destination));
		assert.deepEqual(calls, [], String(destination));
	}
	assert.equal(park.takeGigCarry(), null);
});

test('Practice to Player with nothing playing tears down at once', () => {
	const { calls, plan } = _plan(0, null);
	plan.handOver = async () => calls.push('hand-over');
	assert.equal(park.leavePracticeForLightPlayer('/music-player', plan), true);
	assert.deepEqual(calls, ['read-carry', 'teardown']);
});

test('the carry playback handle answers only for the carried track', () => {
	const handle = {
		stable_id: 'sid-master',
		read: () => ({ position_ms: 70_000, playing: true }),
		stop() {}
	};
	park.registerCarryPlayback(handle);
	assert.equal(park.carryPlaybackFor('sid-master'), handle);
	assert.equal(park.carryPlaybackFor('sid-other'), null);
});

// requirement: GIGLEAVE-16473 (the park half; the modal policy is gig-leave-guard.test.mjs)
test('keep playing parks the engine for Library and plays on across pages until Gig returns', () => {
	const { calls, plan } = _plan();
	assert.equal(park.leaveGig('/', plan, undefined, true), 'parked');
	assert.equal(park.gigSetKeptPlaying(), true);
	for (const path of ['/', '/settings', '/library', '/second-screen'])
		park.settleParkedGigEngine(path);
	assert.deepEqual(calls, [], 'a kept set is never paused, carried or torn down while it plays on');
	assert.equal(park.gigSetKeptPlaying(), true);
	park.settleParkedGigEngine('/performance');
	assert.deepEqual(park.reclaimGig(), { kind: 'live', carry: null });
	assert.equal(park.gigSetKeptPlaying(), false);
});

test('a kept set is handed over when a route that takes the engine mounts', () => {
	const { calls, plan } = _plan();
	park.leaveGig('/', plan, undefined, true);
	park.settleParkedGigEngine('/practice/ddj');
	assert.deepEqual(calls, []);
	assert.equal(park.gigSetKeptPlaying(), false);
	assert.equal(park.gigEngineParked(), false);
});

test('keep playing is ignored for an unload or a route that takes the engine', () => {
	const unload = _plan();
	assert.equal(park.leaveGig(null, unload.plan, undefined, true), 'torn-down');
	assert.deepEqual(unload.calls, ['teardown']);
	const player = _plan();
	assert.equal(park.leaveGig('/music-player', player.plan, undefined, true), 'handed-over');
	assert.equal(park.gigSetKeptPlaying(), false);
});

test('a plain backstage park is not a kept set (control)', () => {
	const { plan } = _plan();
	park.leaveGig('/settings', plan);
	assert.equal(park.gigEngineParked(), true);
	assert.equal(park.gigSetKeptPlaying(), false);
});
