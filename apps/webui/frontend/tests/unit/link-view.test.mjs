// requirement: LINK-20
// requirement: LINK-21
// requirement: LINK-22
// requirement: LINK-23
// [if] the lock state changes [then] the chip names it in words with a plain-English title, and every state has one
// [if] a quantized play is armed for the next bar [then] the countdown reads 4-3-2-1 and disappears once the bar passes
// [if] the sync lane paints a 24 s window [then] beat lines sit on the WaveRow time base with bar lines every quantum
// [if] Link is not connected [then] every readout says unknown and the reason is shown, never a made-up number
// [if] the raw page-vs-Link clock offset is huge [then] the panel shows jitter / RTT; the mirror keeps it raw
// [if] B2B has not loaded yet [then] the facade's mirror and gates equal link-view's for the initial view
// requirement: LINK-103
// [if] a held deck is on the session beat but its bar is off [then] it reads "beat-locked, bar +N", never plain locked
// [if] the bar is aligned [then] the chip, badge and mirror read locked with no bar text
import assert from 'node:assert/strict';
import { before, describe, test } from 'node:test';

import { loadTypeScriptModule } from './load-typescript.mjs';

let lv;

before(async () => {
	lv = await loadTypeScriptModule('src/lib/rb/link/link-view.ts');
});

const OFF = {
	enabled: false,
	connected: false,
	peers: 0,
	bpm: null,
	quantum: 4,
	beat: null,
	phase: null,
	role: 'following',
	lockState: 'off',
	phaseErrorMs: null,
	offsetMs: null,
	offsetJitterMs: null,
	rttMs: null,
	armed: null,
	lastError: null,
	clockIssue: null,
	roleReason: null,
	lockedDeck: null,
	tempoNotice: null
};
// offsetMs as seen live on the Air: page clock minus Link host clock, two unrelated epochs.
const LOCKED = {
	...OFF,
	enabled: true,
	connected: true,
	peers: 1,
	bpm: 124,
	beat: 17.5,
	phase: 1.5,
	lockState: 'locked',
	phaseErrorMs: -2.4,
	offsetMs: 566852418.25,
	offsetJitterMs: 1.8,
	rttMs: 3.1,
	lockedDeck: 1
};
const GATES_OFF = { quantizedPlayDefault: false, tempoLockedReason: null };

describe('lock chip and role', () => {
	test('every lock state has a label, a sentence title and a tone', () => {
		const states = [
			'off',
			'no_carabiner',
			'no_peers',
			'searching',
			'locking',
			'locked',
			'drift',
			'lost',
			'out_of_range'
		];
		assert.deepEqual(Object.keys(lv.LINK_LOCK_CHIPS).sort(), [...states].sort());
		for (const s of states) {
			const chip = lv.LINK_LOCK_CHIPS[s];
			assert.ok(chip.label.length > 0, s);
			assert.ok(chip.title.length > 20 && chip.title.endsWith('.'), `${s} title is a sentence`);
		}
		assert.equal(lv.LINK_LOCK_CHIPS.locked.tone, 'ok');
		assert.equal(lv.LINK_LOCK_CHIPS.no_carabiner.tone, 'bad');
		assert.equal(lv.LINK_LOCK_CHIPS.no_peers.label, 'no peers');
		assert.match(lv.LINK_LOCK_CHIPS.no_carabiner.title, /just link-up/);
	});

	test('the role pill reads LEADS, FOLLOWING, or SOLO with no peer', () => {
		assert.equal(
			lv.linkRolePill({ ...LOCKED, role: 'on_air' }).label,
			'LEADS',
			'the tempo role is LEADS, never ON AIR (LINK-111)'
		);
		assert.equal(lv.linkRolePill(LOCKED).label, 'FOLLOWING');
		assert.equal(lv.linkRolePill({ ...LOCKED, peers: 0 }).kind, 'solo');
		assert.equal(lv.linkRolePill(OFF).label, 'SOLO');
	});

	test('a play click arms when the store says play waits for the bar, Shift or Cmd plays now, an armed deck cancels (Shift plays it now)', () => {
		assert.equal(lv.linkPlayAction(LOCKED, 1, false, false, true), 'link_arm');
		assert.equal(
			lv.linkPlayAction(LOCKED, 1, false, true, true),
			'engine',
			'Shift/Cmd keeps the instant or local path'
		);
		assert.equal(
			lv.linkPlayAction(LOCKED, 1, true, false, true),
			'engine',
			'pausing is never armed'
		);
		assert.equal(
			lv.linkPlayAction(LOCKED, 1, false, false, false),
			'engine',
			'no live B2B session: play is instant'
		);
		assert.equal(lv.linkPlayAction(OFF, 1, false, false, false), 'engine');
		// LINK-115: Shift/Cmd on an armed deck plays now, as the armed title has always said.
		assert.equal(
			lv.linkPlayAction({ ...LOCKED, armed: { deck: 1, atBeat: 20 } }, 1, false, true, true),
			'link_play_now'
		);
		assert.equal(
			lv.linkPlayAction({ ...LOCKED, armed: { deck: 1, atBeat: 20 } }, 1, false, false, false),
			'link_cancel',
			'an armed deck cancels even after the session dropped'
		);
		assert.equal(
			lv.linkPlayAction({ ...LOCKED, armed: { deck: 2, atBeat: 20 } }, 1, false, false, true),
			'link_arm'
		);
	});

	test('a peer is a connected session with at least one other peer', () => {
		assert.equal(lv.linkHasPeer(LOCKED), true);
		assert.equal(lv.linkHasPeer({ ...LOCKED, peers: 0 }), false);
		assert.equal(lv.linkHasPeer(OFF), false);
		// The tempo lock reason is the store's (linkTempoLockReason(deck)), tested in link-session.test.mjs.
		assert.equal(lv.linkTempoLockReason, undefined, 'a second, view-only lock rule is back');
	});
});

describe('readouts', () => {
	test('disconnected readouts say unknown, never a number', () => {
		const r = lv.linkReadouts(OFF);
		for (const key of ['bpm', 'phaseError', 'jitter', 'rtt']) {
			assert.equal(r[key].text, '--', key);
			assert.match(r[key].title, /unknown/, key);
		}
	});

	test('connected readouts carry the value and a title explaining it', () => {
		const r = lv.linkReadouts(LOCKED);
		assert.equal(r.bpm.text, '124.00');
		assert.equal(r.peers.text, '1');
		assert.equal(r.phaseError.text, '-2.4 ms');
		assert.match(r.phaseError.title, /behind/);
		assert.equal(r.jitter.text, '1.8 ms');
		assert.match(r.jitter.title, /1\.80 ms/);
		// LINK-33: the clock-origin gap is never shown raw; no readout carries it.
		assert.deepEqual(lv.linkReadouts({ ...LOCKED, offsetMs: 437997826 }), r);
		assert.equal('offset' in r, false);
		assert.equal(r.rtt.text, '3.1 ms');
		// The raw page-vs-Link-host offset is never painted: no readout carries it.
		assert.equal('offset' in r, false);
		for (const readout of Object.values(r))
			assert.doesNotMatch(`${readout.text} ${readout.title}`, /566/);
		assert.equal(lv.linkReadouts({ ...LOCKED, phaseErrorMs: 3 }).phaseError.text, '+3.0 ms');
		assert.match(lv.linkReadouts({ ...LOCKED, phaseErrorMs: 3 }).phaseError.title, /ahead of/);
		assert.equal(lv.linkReadouts({ ...LOCKED, role: 'on_air' }).phaseError.text, 'n/a, leading');
	});

	test('the disconnected reason prefers the store error, then the lock-state sentence', () => {
		assert.equal(lv.linkDisconnectedReason(LOCKED), null);
		assert.match(lv.linkDisconnectedReason(OFF), /Press JOIN to share tempo with the other laptop/);
		// LINK-54: LINK joined elsewhere (agent POST /api/v1/link) while B2B is not running is not "Link is off".
		assert.equal(
			lv.linkDisconnectedReason({
				...OFF,
				engineLink: { enabled: true, connected: true, peers: 4 }
			}),
			'Link is on (4 other peers). Press JOIN to lock tempo and bar phase (B2B).'
		);
		assert.match(
			lv.linkDisconnectedReason({
				...OFF,
				engineLink: { enabled: false, connected: false, peers: null }
			}),
			/^Link is off/
		);
		assert.equal(
			lv.linkDisconnectedReason({
				...OFF,
				enabled: true,
				lastError: 'Carabiner down at 127.0.0.1:17000'
			}),
			'Carabiner down at 127.0.0.1:17000'
		);
		assert.match(
			lv.linkDisconnectedReason({ ...OFF, enabled: true, lockState: 'no_carabiner' }),
			/Carabiner/
		);
	});
});

describe('connecting', () => {
	test('the post-enable 503 reads as searching, never as an error', () => {
		const v = {
			...OFF,
			enabled: true,
			lockState: 'lost',
			lastError: 'Link sidecar has not reported the session yet (503)'
		};
		assert.equal(lv.linkIsConnecting(v), true);
		assert.equal(lv.effectiveLockState(v), 'searching');
		assert.equal(lv.linkLockChip(v).label, 'searching');
		assert.equal(lv.linkDisconnectedReason(v), 'Connecting to the Link session...');
		assert.equal(lv.linkSessionMirror(v, null, GATES_OFF).lock_state, 'searching');
		// Control: a real fault still shows its own words and state.
		const down = { ...v, lastError: 'Carabiner down at 127.0.0.1:17000' };
		assert.equal(lv.linkIsConnecting(down), false);
		assert.equal(lv.effectiveLockState(down), 'lost');
		assert.equal(lv.linkDisconnectedReason(down), 'Carabiner down at 127.0.0.1:17000');
	});
});

describe('beat math', () => {
	test('interpolation projects at the session tempo and caps the projection', () => {
		assert.equal(lv.interpolateBeat(10, 1000, 120, 1500), 11);
		// Capped at 1000 ms past the sample: freezes rather than running on.
		assert.equal(lv.interpolateBeat(10, 1000, 120, 9000), 12);
		// Never runs backwards before the sample.
		assert.equal(lv.interpolateBeat(10, 1000, 120, 500), 10);
		assert.equal(lv.interpolateBeat(null, 1000, 120, 1500), null);
		assert.equal(lv.interpolateBeat(10, 1000, null, 1500), null);
	});

	test('the sampler re-anchors on a new store beat and projects between them', () => {
		const s = lv.createBeatSampler();
		assert.equal(lv.sampleBeatNow(s, 8, 120, 1000), 8);
		assert.equal(lv.sampleBeatNow(s, 8, 120, 1250), 8.5);
		// A new published beat re-anchors at this frame.
		assert.equal(lv.sampleBeatNow(s, 8.6, 120, 1300), 8.6);
		assert.equal(lv.sampleBeatNow(s, null, 120, 1400), null);
	});

	test('phase wraps into [0, quantum), negatives included', () => {
		assert.equal(lv.phaseInQuantum(17.5, 4), 1.5);
		assert.equal(lv.phaseInQuantum(-0.5, 4), 3.5);
		assert.equal(lv.phaseInQuantum(8, 4), 0);
	});

	test('countdown reads 4-3-2-1 to the armed bar, then nothing', () => {
		const at = 20;
		assert.equal(lv.quantizedCountdown(16, at, 4), 4);
		assert.equal(lv.quantizedCountdown(16.01, at, 4), 4);
		assert.equal(lv.quantizedCountdown(17.2, at, 4), 3);
		assert.equal(lv.quantizedCountdown(18.5, at, 4), 2);
		assert.equal(lv.quantizedCountdown(19.99, at, 4), 1);
		assert.equal(lv.quantizedCountdown(20, at, 4), null);
		assert.equal(lv.quantizedCountdown(null, at, 4), null);
		// Clamped to the quantum even if armed far ahead.
		assert.equal(lv.quantizedCountdown(0, at, 4), 4);
	});
});

describe('sync lane grid', () => {
	test('lines sit on the WaveRow time base with bar lines every quantum', () => {
		const xs = new Float32Array(lv.SYNC_LANE_MAX_LINES);
		const down = new Uint8Array(lv.SYNC_LANE_MAX_LINES);
		// 120 BPM = 2 beats/s; 24 s window = 48 beats; 960 px => 20 px/beat.
		const n = lv.fillSyncLaneGrid(xs, down, 16, 120, 4, 960, 24, 0);
		assert.equal(n, 49);
		const center = Array.from(xs.subarray(0, n)).indexOf(480);
		assert.ok(center >= 0, 'beat 16 sits on the center playhead');
		assert.equal(down[center], 1, 'beat 16 is a bar line at quantum 4');
		assert.equal(xs[center + 1] - xs[center], 20);
		assert.equal(down[center + 1], 0);
		assert.equal(down[center + 4], 1);
	});

	test('a fractional beat shifts every line left by the fraction', () => {
		const xs = new Float32Array(lv.SYNC_LANE_MAX_LINES);
		const down = new Uint8Array(lv.SYNC_LANE_MAX_LINES);
		const n = lv.fillSyncLaneGrid(xs, down, 16.5, 120, 4, 960, 24, 0);
		const values = Array.from(xs.subarray(0, n));
		assert.ok(values.includes(470), 'beat 16 is half a beat (10 px) left of center');
		assert.ok(values.includes(490), 'beat 17 is half a beat right of center');
	});

	test('no tempo or no width paints nothing; capacity is respected', () => {
		const xs = new Float32Array(8);
		const down = new Uint8Array(8);
		assert.equal(lv.fillSyncLaneGrid(xs, down, 0, 0, 4, 960, 24, 0), 0);
		assert.equal(lv.fillSyncLaneGrid(xs, down, 0, 120, 4, 0, 24, 0), 0);
		assert.equal(lv.fillSyncLaneGrid(xs, down, 0, 120, 4, 960, 24, 0), 8);
	});
});

describe('deck badge and mirror', () => {
	test('badges: LINK off with no peer, LEADS on air, LOCKED when following', () => {
		assert.equal(lv.deckLinkBadge(OFF, 1, null).visible, false);
		assert.equal(lv.deckLinkBadge({ ...LOCKED, peers: 0 }, 2, 17).label, 'LINK off');
		assert.equal(lv.deckLinkBadge({ ...LOCKED, role: 'on_air' }, 1, 17).label, 'LEADS');
		assert.equal(lv.deckLinkBadge(LOCKED, 1, 17).label, 'LOCKED');
		assert.equal(lv.deckLinkBadge({ ...LOCKED, lockState: 'drift' }, 1, 17).label, 'DRIFT');
		assert.equal(lv.deckLinkBadge(LOCKED, 2, 17).visible, false);
		// The badge follows the store's lockedDeck, not the master flag.
		assert.equal(lv.deckLinkBadge({ ...LOCKED, lockedDeck: 2 }, 2, 17).label, 'LOCKED');
		assert.equal(lv.deckLinkBadge({ ...LOCKED, lockedDeck: 2 }, 1, 17).visible, false);
		assert.equal(lv.deckLinkBadge({ ...LOCKED, lockedDeck: null }, 1, 17).visible, false);
	});

	test('an armed deck carries the countdown even when it shows no badge', () => {
		const armed = { ...LOCKED, armed: { deck: 2, atBeat: 20 } };
		assert.equal(lv.deckLinkBadge(armed, 2, 18.5).countdown, 2);
		assert.equal(lv.deckLinkBadge(armed, 1, 18.5).countdown, null);
		assert.match(lv.countdownTitle(2), /2 beats to go/);
		assert.match(lv.countdownTitle(1), /1 beat to go/);
	});

	test('the sync lane label greys out with no peer', () => {
		assert.deepEqual(
			[lv.syncLaneLabel(LOCKED).text, lv.syncLaneLabel(LOCKED).live],
			['LINK', true]
		);
		assert.deepEqual(
			[
				lv.syncLaneLabel({ ...LOCKED, peers: 0 }).text,
				lv.syncLaneLabel({ ...LOCKED, peers: 0 }).live
			],
			['LINK no peers', false]
		);
	});

	test('the mirror carries what the screen shows', () => {
		const gates = { quantizedPlayDefault: true, tempoLockedReason: 'FOLLOWING the Link session' };
		const m = lv.linkSessionMirror(
			{ ...LOCKED, armed: { deck: 2, atBeat: 20 }, tempoNotice: 'Peer changed tempo to 126.00' },
			18.5,
			gates
		);
		assert.equal(m.lock_chip, 'locked');
		assert.equal(m.quantized_play_default, true);
		assert.match(m.tempo_locked_reason, /FOLLOWING/);
		assert.equal(m.locked_deck, 1);
		assert.equal(m.tempo_notice, 'Peer changed tempo to 126.00');
		assert.equal(m.role_reason, null);
		assert.equal(m.role_label, 'FOLLOWING');
		assert.equal(m.phase, 2.5);
		assert.equal(m.armed.deck, 2);
		assert.equal(m.armed.atBeat, 20);
		assert.equal(m.armed.countdown, 2);
		assert.equal(m.armed.deadline_in_ms, null, 'no page clock in this view: unknown, never NaN');
		assert.match(m.armed.title, /next Link bar/);
		assert.equal(m.last_arm, null);
		assert.equal(m.sync_lane_visible, true);
		assert.equal(m.disconnected_reason, null);
		assert.equal(m.offset_raw_ms, 566852418.25);
		assert.equal(m.offset_jitter_ms, 1.8);
		assert.equal('offset_ms' in m, false);
		const off = lv.linkSessionMirror(OFF, null, GATES_OFF);
		assert.equal(off.quantized_play_default, false);
		assert.equal(off.sync_lane_visible, false);
		assert.equal(off.bpm, null);
		assert.equal(off.role_label, 'SOLO');
		assert.match(off.disconnected_reason, /Press JOIN to share tempo with the other laptop/);
		// Plain data: survives structuredClone across IPC.
		assert.deepEqual(structuredClone(m), m);
	});
});

// LINK-15 (WP8 P1-3): a bar offset the lock does not walk is named in the phase readout title.
// if a FOLLOWING deck a beat off its bar shows no beat-jump hint then broken.
describe('bar offset hint', () => {
	test('a bar offset is named with the beat-jump fix; none when the bar is aligned', async () => {
		const lv = await loadTypeScriptModule('src/lib/rb/link/link-view.ts');
		const base = {
			enabled: true,
			connected: true,
			peers: 1,
			bpm: 124,
			quantum: 4,
			beat: 3,
			phase: 3,
			role: 'following',
			lockState: 'locked',
			phaseErrorMs: 1.2,
			offsetMs: 1,
			offsetJitterMs: null,
			rttMs: 1,
			armed: null,
			lastError: null,
			clockIssue: null,
			roleReason: null,
			lockedDeck: 1,
			tempoNotice: null
		};
		assert.match(
			lv.linkReadouts({ ...base, barOffsetBeats: 1 }).phaseError.title,
			/bar is 1 beat ahead.*beat-jump/i
		);
		assert.match(
			lv.linkReadouts({ ...base, barOffsetBeats: -2 }).phaseError.title,
			/bar is 2 beats behind/i
		);
		assert.doesNotMatch(
			lv.linkReadouts({ ...base, barOffsetBeats: 0 }).phaseError.title,
			/beat-jump/
		);
		assert.doesNotMatch(
			lv.linkReadouts({ ...base, barOffsetBeats: null }).phaseError.title,
			/beat-jump/
		);
	});
});

// LINK-103: a bar offset the lock cannot correct is shown, never left as a silent "locked".
describe('beat-locked, bar +N (LINK-103)', () => {
	test('the chip names the bar offset in place of plain locked; aligned or unknown stays locked', () => {
		const chip = lv.linkLockChip({ ...LOCKED, barOffsetBeats: 2 });
		assert.equal(chip.label, 'beat-locked, bar +2');
		assert.equal(chip.tone, 'warn');
		assert.match(chip.title, /2 beats ahead of the session bar.*beat-jump/i);
		assert.equal(lv.linkLockChip({ ...LOCKED, barOffsetBeats: -1 }).label, 'beat-locked, bar -1');
		assert.equal(
			lv.linkLockChip({ ...LOCKED, lockState: 'drift', barOffsetBeats: 1 }).label,
			'beat-locked, bar +1'
		);
		assert.equal(lv.linkLockChip({ ...LOCKED, barOffsetBeats: 0 }).label, 'locked');
		assert.equal(lv.linkLockChip({ ...LOCKED, barOffsetBeats: null }).label, 'locked');
		assert.equal(lv.linkLockChip(LOCKED).label, 'locked', 'a view with no bar field reads locked');
		assert.equal(
			lv.linkLockChip({ ...LOCKED, lockState: 'locking', barOffsetBeats: 2 }).label,
			'locking',
			'still pulling in: no bar verdict yet'
		);
	});

	test('deck badges: the followed deck, a BEAT SYNC follower and an ON AIR master all show the bar', () => {
		assert.equal(
			lv.deckLinkBadge({ ...LOCKED, barOffsetBeats: 2 }, 1, 17).label,
			'BEAT-LOCKED, BAR +2'
		);
		assert.equal(
			lv.deckLinkBadge({ ...LOCKED, role: 'on_air', barOffsetBeats: -1 }, 1, 17).label,
			'LEADS, BAR -1'
		);
		const withFollower = {
			...LOCKED,
			followers: { 2: { lockState: 'locked', phaseErrorMs: 0.4, barOffsetBeats: 2 } }
		};
		const follower = lv.deckLinkBadge(withFollower, 2, 17);
		assert.equal(follower.visible, true);
		assert.equal(follower.label, 'BEAT-LOCKED, BAR +2');
		assert.equal(follower.tone, 'warn');
		const aligned = {
			...LOCKED,
			followers: { 2: { lockState: 'locked', phaseErrorMs: 0.4, barOffsetBeats: 0 } }
		};
		assert.equal(
			lv.deckLinkBadge(aligned, 2, 17).visible,
			false,
			'an aligned follower adds no badge'
		);
	});

	test('the mirror carries the bar offset and its words, per deck too', () => {
		const view = {
			...LOCKED,
			barOffsetBeats: 2,
			followers: { 3: { lockState: 'locked', phaseErrorMs: 0, barOffsetBeats: -1 } }
		};
		const mirror = lv.linkSessionMirror(view, 17, GATES_OFF);
		assert.equal(mirror.bar_offset_beats, 2);
		assert.equal(mirror.bar_lock_label, 'beat-locked, bar +2');
		assert.equal(mirror.lock_chip, 'beat-locked, bar +2');
		assert.deepEqual(mirror.followers, {
			3: {
				lock_state: 'locked',
				bar_offset_beats: -1,
				bar_lock_label: 'beat-locked, bar -1',
				range_note: null
			}
		});
		const aligned = lv.linkSessionMirror(LOCKED, 17, GATES_OFF);
		assert.equal(aligned.bar_lock_label, null);
		assert.deepEqual(aligned.followers, {});
	});
});

describe('before B2B loads (link-session-lazy.ts)', () => {
	test('the facade answers what the store and link-view would for the initial view', async () => {
		const state = await loadTypeScriptModule('src/lib/rb/link/link-session-state.svelte.ts');
		const lazy = await loadTypeScriptModule('src/lib/rb/link/link-session-lazy.ts', {
			viteApiBase: 'http://127.0.0.1:9'
		});
		assert.deepEqual(
			{ ...state.linkSession },
			{ ...OFF, barOffsetBeats: null, followers: {}, engineLink: null, lastArm: null }
		);
		assert.equal(state.linkChunk.loaded, false);
		const {
			peer,
			drop,
			take_over: takeOver,
			phrase,
			lane_grid: laneGrid,
			deck_bar_phase: deckBarPhase,
			hold,
			audio_clock: audioClock,
			...mirror
		} = lazy.linkSessionView();
		assert.deepEqual(mirror, lv.linkSessionMirror(state.linkSession, null, GATES_OFF));
		assert.ok(
			peer !== undefined && drop !== undefined,
			'the off mirror still carries peer and drop'
		);
		assert.deepEqual(
			takeOver,
			{ role: 'following', took_seq: null, peer_id: null },
			'LINKROLE-01: a read-out of the engine claim'
		);
		// LINK-113: no store, no clock, so no lane grid to publish or draw.
		assert.equal(phrase, null);
		assert.equal(laneGrid, null);
		// LINK-114: no session, no bar-phase snapshot and no hold tick to report.
		assert.equal(deckBarPhase, null);
		assert.equal(hold, null);
		// LINKCTX-01: no session has run, so there is no audio clock to explain.
		assert.equal(audioClock, null);
		assert.equal(
			lazy.linkPlayAction(1, false, false),
			lv.linkPlayAction(OFF, 1, false, false, false)
		);
		assert.equal(lazy.linkPlayTitle(1, false), null);
		assert.equal(lazy.linkQuantizedPlayDefault(), false);
		assert.equal(lazy.linkTempoLockReason(1), null);
		assert.equal(lazy.linkSessionOwnsTempo(), false);
		assert.equal(lazy.linkBarStartReady(), false);
		assert.equal(lazy.linkHoldsDeck(1), false);
		assert.equal(lazy.linkHeldOffsetMs(1), 0);
		assert.equal(lazy.nudgeLinkOffset(1, 5), false);
		assert.throws(() => lazy.nudgeLinkOffset(1, Number.NaN), /must be finite/);
		assert.equal(lazy.linkTimelineBeatAtPerfMs(1000), null);
		assert.equal(lazy.linkHeardBeatAtPerfMs(1000, 50), null);
		assert.equal(lazy.linkLaneAnchorBeat(1000), 0);
		assert.equal(lazy.linkComponents(), null);
		assert.throws(() => lazy.armLinkPlay(1, true), /needs a live Link session \(not joined\)/);
		assert.doesNotThrow(() => lazy.armLinkPlay(1, false));
		// LINK-54: before the store loads, the facade records the engine's LINK state as the store would.
		// (The loader bundles each module apart, so read the facade's own leaf through its mirror.)
		const joined = { enabled: true, connected: true, peers: 2 };
		lazy.noteEngineLink(joined);
		assert.equal(
			lazy.linkSessionView().disconnected_reason,
			lv.linkDisconnectedReason({ ...OFF, engineLink: joined })
		);
		assert.notEqual(
			lv.linkDisconnectedReason({ ...OFF, engineLink: joined }),
			lv.linkDisconnectedReason(OFF),
			'control: engineLink changes the reason'
		);
		lazy.noteEngineLink({ enabled: false, connected: false, peers: null });
		assert.equal(
			lazy.linkSessionView().disconnected_reason,
			lv.linkDisconnectedReason({
				...OFF,
				engineLink: { enabled: false, connected: false, peers: null }
			})
		);
	});
});

// LINK-115: the play title names what an in-flight arm waits on.
describe('armed play title by stage (LINK-115)', () => {
	test('waiting for the grid, placing, scheduled', () => {
		const at = { deck: 1, atBeat: null, deadlineMs: 0, reason: null };
		assert.match(
			lv.linkArmTitle({ ...at, stage: 'waiting_grid' }),
			/beat grid.*plays unsynced if it is not here within a bar/
		);
		assert.match(lv.linkArmTitle({ ...at, stage: 'scheduling' }), /Placing the start/);
		assert.match(
			lv.linkArmTitle({ ...at, atBeat: 8, stage: 'scheduled' }),
			/starts on the next Link bar; plays now/
		);
		assert.match(
			lv.linkPlayTitle(
				{ enabled: true, connected: true, peers: 1, armed: { ...at, stage: 'waiting_grid' } },
				1,
				false,
				true
			),
			/beat grid/
		);
	});

	test('a waiting arm has no countdown (no bar placed yet)', () => {
		assert.equal(lv.quantizedCountdown(10, null, 4), null);
		assert.equal(lv.quantizedCountdown(10, 12, 4), 2, 'control: a placed bar counts down');
	});
});
