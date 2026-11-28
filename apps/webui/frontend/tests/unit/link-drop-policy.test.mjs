// requirement: LINK-60
// requirement: LINK-61
// requirement: LINK-99
// [if] a linked B2B session loses its Link peers [then] the phase is held, the session deck's tempo is locked and YOUR TURN waits
// [if] Play solo is pressed while held [then] Link is left and nothing stays locked
// [if] the connection returns with nobody pressing Play solo [then] the hold ends by itself (restored, then normal)
// [if] Rejoin is pressed while solo [then] Link is joined and the role is FOLLOWING
// [if] a session never saw a peer, or the DJ pressed LEAVE [then] nothing is ever held (control)
// [if] THIS laptop's Link failed and the DJ plays solo [then] the banner names this laptop's Link, not the other laptop answering
import assert from 'node:assert/strict';
import { before, describe, test } from 'node:test';

import { loadTypeScriptModule } from './load-typescript.mjs';

let dp;

before(async () => {
	dp = await loadTypeScriptModule('src/lib/rb/link/link-drop-policy.ts');
});

const T0 = new Date(2026, 9, 10, 21, 43, 5).getTime();
const linked = (nowMs, extra = {}) => ({
	nowMs,
	linkEnabled: true,
	connected: true,
	peers: 1,
	sessionBpm: 124,
	peerChannelUp: true,
	clockIssue: null,
	...extra
});
const dropped = (nowMs, extra = {}) => linked(nowMs, { peers: 0, peerChannelUp: false, ...extra });
const run = (inputs, state = dp.LINK_DROP_INITIAL) =>
	inputs.reduce((s, input) => dp.stepLinkDrop(s, input), state);

describe('link drop policy (LINK-60)', () => {
	test('drop -> held: a linked session that loses its peers holds the tempo it had', () => {
		const s = run([linked(T0 - 2000), linked(T0 - 1000), dropped(T0)]);
		assert.equal(s.phase, 'held');
		assert.deepEqual(s.drop, { kind: 'link_peers', atMs: T0, bpm: 124 });
		assert.match(dp.dropTempoLockReason(s, 1, 1), /Tempo held at 124\.00 BPM/);
		assert.equal(
			dp.dropTempoLockReason(s, 2, 1),
			null,
			'only the deck the session drives is locked, the next track stays free'
		);
		assert.match(dp.dropTakeOverBlockedReason(s), /YOUR TURN and tempo ramps wait/);
		const banner = dp.linkDropBanner(s, 'Peter', 'ConnectError: [Errno 61] Connection refused');
		assert.equal(
			banner.message,
			'Connection to Peter lost at 21:43. Tempo held at 124.00 BPM until it is back.'
		);
		assert.equal(banner.action, 'solo');
		assert.doesNotMatch(
			banner.message + banner.detail,
			/Errno|http|127\./,
			'no exception text or URL in visible copy'
		);
		assert.match(banner.title, /Errno 61/, 'the cause lives in the title');
	});

	test('Carabiner gone is named as a different failure from peers gone', () => {
		const s = run([linked(T0 - 1000), dropped(T0, { connected: false })]);
		assert.equal(s.phase, 'held');
		assert.equal(s.drop.kind, 'link_engine');
		assert.match(
			dp.linkDropBanner(s, 'Peter', null).message,
			/^Link stopped answering on this laptop at 21:43/
		);
		const back = dp.stepLinkDrop(s, dropped(T0 + 1000));
		assert.equal(
			back.drop.kind,
			'link_peers',
			'Carabiner back but no peer yet: the kind follows what is down now'
		);
		assert.equal(back.drop.atMs, T0, 'the drop time is when it first dropped');
	});

	test('a slow or silent Link clock (LINKCLOCK-01 clockIssue field) holds, and clears by itself', () => {
		assert.equal(
			dp.linkClockIssue,
			undefined,
			'LINKCLOCK-01: no wording-based classifier is left to drift'
		);
		const silent = run([linked(T0 - 1000), linked(T0, { clockIssue: 'silent' })]);
		assert.equal(silent.phase, 'held');
		assert.equal(silent.drop.kind, 'link_clock_silent');
		const banner = dp.linkDropBanner(
			silent,
			'Peter',
			'Link clock has not answered for 3 s: holding on the last session timeline'
		);
		assert.match(banner.message, /^The Link clock on this laptop stopped at 21:43/);
		assert.match(banner.title, /has not answered for 3 s/, 'the raw string is in the title');
		// #6363: a silent clock never pauses the holds, so the banner must not say it does.
		assert.match(
			banner.title,
			/the lock holds on the last session timeline; a peer's tempo change is not seen until it answers/
		);
		assert.doesNotMatch(banner.title, /paused/);
		assert.equal(
			dp.stepLinkDrop(silent, linked(T0 + 1000, { clockIssue: 'slow' })).drop.kind,
			'link_clock_slow'
		);
		assert.equal(dp.stepLinkDrop(silent, linked(T0 + 2000)).phase, 'restored');
	});

	test('solo -> free: Play solo leaves Link and releases every lock', () => {
		const held = run([linked(T0 - 1000), dropped(T0)]);
		const { state, effects } = dp.playSoloTransition(held, T0 + 5000);
		assert.equal(state.phase, 'solo');
		assert.deepEqual(effects, [{ type: 'link_session', enabled: false }]);
		assert.equal(dp.dropTempoLockReason(state, 1, 1), null);
		assert.equal(dp.dropTakeOverBlockedReason(state), null);
		const left = dp.stepLinkDrop(
			state,
			dropped(T0 + 6000, { linkEnabled: false, connected: false })
		);
		assert.equal(left.phase, 'solo', 'leaving Link after solo does not reset to normal');
		assert.equal(dp.linkDropBanner(left, 'Peter', null).action, 'rejoin');
		assert.throws(() => dp.playSoloTransition(left, T0), /only while the tempo is held/);
	});

	test('solo, then the peer answers again: the banner says so and still waits for Rejoin', () => {
		const held = run([linked(T0 - 1000), dropped(T0)]);
		const solo = dp.playSoloTransition(held, T0 + 1000).state;
		const away = dp.stepLinkDrop(solo, dropped(T0 + 2000, { linkEnabled: false }));
		assert.equal(dp.linkDropBanner(away, 'Peter', null).tone, 'solo');
		const back = dp.stepLinkDrop(
			away,
			dropped(T0 + 3000, { linkEnabled: false, peerChannelUp: true })
		);
		const banner = dp.linkDropBanner(back, 'Peter', null);
		assert.equal(back.phase, 'solo');
		assert.equal(banner.tone, 'back');
		assert.match(banner.message, /^Peter answers again/);
	});

	// LINK-99: the acceptance run (Sun 11 Oct 2026) showed "The other laptop answers again"
	// while THIS laptop's Carabiner was the thing that was down.
	test("solo after THIS laptop's Link failed: the banner names this laptop's Link, never the peer answering", () => {
		const cases = [
			[
				{ connected: false },
				'link_engine',
				/^Playing solo\. Link stopped answering on this laptop at 21:43, so the tempo here is its own\./
			],
			[
				{ peers: 1, clockIssue: 'silent' },
				'link_clock_silent',
				/^Playing solo\. The Link clock on this laptop stopped at 21:43, so the tempo here is its own\./
			],
			[
				{ peers: 1, clockIssue: 'slow' },
				'link_clock_slow',
				/^Playing solo\. The Link clock on this laptop went slow at 21:43, so the tempo here is its own\./
			]
		];
		for (const [fault, kind, message] of cases) {
			const held = run([linked(T0 - 1000), dropped(T0, fault)]);
			assert.equal(held.drop.kind, kind);
			const solo = dp.playSoloTransition(held, T0 + 1000).state;
			// The peer channel answers the whole time: the other laptop was never the problem.
			const left = dp.stepLinkDrop(
				solo,
				dropped(T0 + 2000, { ...fault, linkEnabled: false, peerChannelUp: true })
			);
			const banner = dp.linkDropBanner(left, 'the other laptop', null);
			assert.equal(banner.tone, 'solo', kind);
			assert.match(banner.message, message);
			assert.doesNotMatch(
				banner.message + banner.detail,
				/other laptop answers again|still unreachable/i,
				kind
			);
			assert.match(banner.detail, /Rejoin when Link on this laptop answers again/);
			assert.equal(banner.action, 'rejoin');
		}
	});

	test('control: solo after the PEERS dropped still talks about the other laptop', () => {
		const held = run([linked(T0 - 1000), dropped(T0)]);
		const solo = dp.playSoloTransition(held, T0 + 1000).state;
		const away = dp.stepLinkDrop(solo, dropped(T0 + 2000, { linkEnabled: false }));
		assert.match(
			dp.linkDropBanner(away, 'the other laptop', null).detail,
			/^The other laptop is still unreachable/
		);
		const back = dp.stepLinkDrop(
			away,
			dropped(T0 + 3000, { linkEnabled: false, peerChannelUp: true })
		);
		assert.match(
			dp.linkDropBanner(back, 'the other laptop', null).message,
			/^The other laptop answers again/
		);
	});

	test('return without solo -> auto-restore, then normal after the notice', () => {
		const held = run([linked(T0 - 1000), dropped(T0)]);
		const restored = dp.stepLinkDrop(held, linked(T0 + 9000));
		assert.equal(restored.phase, 'restored');
		assert.equal(restored.drop, null);
		assert.equal(dp.dropTempoLockReason(restored, 1, 1), null);
		assert.match(dp.linkDropBanner(restored, 'Peter', null).detail, /nothing snaps/);
		const still = dp.stepLinkDrop(restored, linked(T0 + 9000 + dp.LINK_DROP_RESTORED_SHOW_MS - 1));
		assert.equal(still.phase, 'restored');
		const done = dp.stepLinkDrop(still, linked(T0 + 9000 + dp.LINK_DROP_RESTORED_SHOW_MS));
		assert.equal(done.phase, 'normal');
		assert.equal(dp.linkDropBanner(done, 'Peter', null), null);
	});

	test('rejoin -> following: Rejoin joins Link and asks for FOLLOWING, never ON AIR', () => {
		const held = run([linked(T0 - 1000), dropped(T0)]);
		const solo = dp.playSoloTransition(held, T0 + 1000).state;
		const { state, effects } = dp.rejoinTransition(solo);
		assert.deepEqual(effects, [
			{ type: 'link_session', enabled: true },
			{ type: 'link_role', role: 'following' }
		]);
		assert.equal(state.phase, 'normal');
		assert.equal(
			state.armed,
			true,
			'still a B2B session: if the peer is still away, it holds again'
		);
		const waiting = dp.stepLinkDrop(state, dropped(T0 + 3000));
		assert.equal(waiting.phase, 'held');
		assert.equal(waiting.drop.atMs, T0 + 3000);
		assert.throws(() => dp.rejoinTransition(held), /only while playing solo/);
	});

	test('a failed Rejoin says so on the line, with the raw error only in the title', () => {
		const held = run([linked(T0 - 1000), dropped(T0)]);
		const solo = {
			...dp.playSoloTransition(held, T0 + 1000).state,
			actionError: 'Carabiner is not answering on 127.0.0.1:17999 (Connection refused)'
		};
		const banner = dp.linkDropBanner(solo, 'Peter', null);
		assert.match(banner.detail, /did not go through/);
		assert.doesNotMatch(banner.message + banner.detail, /127\.|Connection refused/);
		assert.match(banner.title, /127\.0\.0\.1:17999/);
	});

	test('JOIN from the panel while solo counts as a rejoin', () => {
		const held = run([linked(T0 - 1000), dropped(T0)]);
		const solo = dp.playSoloTransition(held, T0 + 1000).state;
		assert.equal(dp.stepLinkDrop(solo, linked(T0 + 2000)).phase, 'normal');
	});

	test('LEAVE while held is the same choice as Play solo', () => {
		const held = run([linked(T0 - 1000), dropped(T0)]);
		assert.equal(dp.stepLinkDrop(held, dropped(T0 + 1000, { linkEnabled: false })).phase, 'solo');
	});

	test('control: a session that never saw a peer, or a deliberate LEAVE, never holds', () => {
		const practice = run([dropped(T0 - 2000), dropped(T0 - 1000), dropped(T0)]);
		assert.equal(practice.phase, 'normal');
		assert.equal(dp.dropTempoLockReason(practice, 1, 1), null);
		assert.equal(dp.dropTakeOverBlockedReason(practice), null);
		const left = run([
			linked(T0 - 1000),
			linked(T0, { linkEnabled: false, connected: false, peers: 0 })
		]);
		assert.equal(left.phase, 'normal');
		assert.equal(left.armed, false);
		const steady = run([linked(T0 - 2000), linked(T0 - 1000), linked(T0)]);
		assert.equal(steady.phase, 'normal');
		assert.equal(dp.linkDropBanner(steady, 'Peter', null), null);
	});

	test('control: the peer channel going down alone does not hold (Link still carries tempo)', () => {
		const s = run([linked(T0 - 1000), linked(T0, { peerChannelUp: false })]);
		assert.equal(s.phase, 'normal');
		assert.equal(s.peerChannelDownSinceMs, T0);
		const again = dp.stepLinkDrop(s, linked(T0 + 1000, { peerChannelUp: false }));
		assert.equal(again.peerChannelDownSinceMs, T0, 'the since-time is the first failure');
		assert.equal(dp.stepLinkDrop(again, linked(T0 + 2000)).peerChannelDownSinceMs, null);
	});

	test('an unknown held tempo prints --, never a made-up number', () => {
		const s = run([linked(T0 - 1000, { sessionBpm: null }), dropped(T0)]);
		assert.match(dp.linkDropBanner(s, 'Peter', null).message, /Tempo held at -- BPM/);
	});

	test('mirror carries the phase, the banner and the gate for agents', () => {
		const s = run([linked(T0 - 1000), dropped(T0)]);
		const m = dp.linkDropMirror(s, 'Peter', null);
		assert.equal(m.phase, 'held');
		assert.equal(m.held_bpm, 124);
		assert.equal(m.banner.action, 'solo');
		assert.match(m.take_over_blocked_reason, /wait/);
	});
});

describe('LINKCLOCK-01: the live drop watch reads the clock field', () => {
	test('source: the reading takes linkSession.clockIssue and never parses lastError', async () => {
		const { readFileSync } = await import('node:fs');
		const live = readFileSync(
			new URL('../../src/lib/rb/link/link-drop.svelte.ts', import.meta.url),
			'utf8'
		);
		assert.match(live, /clockIssue: linkSession\.clockIssue/);
		assert.doesNotMatch(live, /linkClockIssue/);
	});
});
