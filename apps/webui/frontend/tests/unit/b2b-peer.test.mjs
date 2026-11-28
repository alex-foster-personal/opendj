// requirement: LINK-24
// requirement: LINK-26
// requirement: LINK-62
// requirement: LINK-63
// requirement: LINK-107
// [if] the other DJ's deck is ON AIR [then] the tag says it is their laptop's output [⛔️ if it reads as audible here]
// [if] the peer is the demo partner [then] the tag says it is not heard
// [if] the other DJ's deck has its fader up and their crossfader open to its side [then] it is ON AIR; fader down or crossfader closed [then] not; an unreported value [then] unknown, never guessed
// [if] the peer channel fails [then] the PEER row prints one plain line with no URL or exception text, the raw reason only in its title
// requirement: LINKROLE-02
// [if] the engine's liveness verdict, carried forward, passes the engine's own limit [then] the PEER row is not live and the mirror says stale [else two limits disagree]
// [if] the engine called the peer not live, or sent no verdict [then] it is never live here
// [if] the peer deck is playing [then] the playhead advances by elapsed time at its tempo ratio, capped at 2 s
// [if] the peer deck is paused [then] the playhead does not move
// [if] the server names an overview hash the page does not hold [then] that deck is refetched with the overview, once
// [if] a proxy call fails [then] the reason is named from the status and code, never shown as live
// requirement: B2BREADDR-05
// [if] the partner is being searched for [then] the PEER row says so in one plain line, the addresses only in its title [⛔️ if it only says no answer]
// [if] the partner was found at a new address [then] the mirror names the old and the new one
// [if] an answer carries no address state (older engine) [then] the row reads as before, never as searching
import assert from 'node:assert/strict';
import { before, describe, test } from 'node:test';

import { readFileSync } from 'node:fs';

import { loadTypeScriptModule } from './load-typescript.mjs';

let bp;

before(async () => {
	bp = await loadTypeScriptModule('src/lib/rb/link/b2b-peer.ts');
});

const DECK = {
	deck: 2,
	playing: true,
	stable_id: 'sid-a',
	content_hash: 'abc',
	title: 'Song',
	artist: 'Artist',
	key_camelot: '8A',
	key_musical: 'Am',
	bpm: 120,
	current_bpm: 126,
	duration_s: 200,
	position_s: 50,
	beat: 100,
	is_master: true,
	overview: null,
	overview_hash: null,
	overview_error: null
};
const ANSWER = {
	machine: 'friend-mac',
	mirror_age_ms: 120,
	stale: false,
	master_deck: 2,
	decks: [DECK]
};

const LIVE = { live: true, age_ms: 120, max_age_ms: 3000 };

describe('staleness (LINKROLE-02: the engine verdict, carried forward)', () => {
	test('live while the engine age plus the time since stays within the engine limit; never live without a verdict', () => {
		assert.deepEqual(bp.peerFreshness({ liveness: null, livenessAtMs: null }, 5000), {
			ageMs: null,
			live: false
		});
		const view = { liveness: LIVE, livenessAtMs: 1000 };
		assert.deepEqual(bp.peerFreshness(view, 1000), { ageMs: 120, live: true });
		assert.equal(
			bp.peerFreshness(view, 1000 + 2880).live,
			true,
			'exactly the engine limit is still live'
		);
		assert.equal(bp.peerFreshness(view, 1000 + 2881).live, false);
		assert.equal(
			bp.peerFreshness(view, 1000 + 2500).live,
			true,
			'the limit is the engine one (3 s), not the old page 2 s'
		);
	});

	test('an engine verdict of not live, or one that never answered, is never live', () => {
		assert.equal(
			bp.peerFreshness({ liveness: { ...LIVE, live: false }, livenessAtMs: 1000 }, 1000).live,
			false
		);
		assert.deepEqual(
			bp.peerFreshness(
				{ liveness: { live: false, age_ms: null, max_age_ms: 3000 }, livenessAtMs: 1000 },
				1000
			),
			{ ageMs: null, live: false }
		);
	});

	test('a refusal detail carries the verdict; a malformed one reads as none', () => {
		assert.deepEqual(
			bp.livenessOf({
				code: 'peer_no_page',
				liveness: { live: false, age_ms: 3400, max_age_ms: 3000 }
			}),
			{ live: false, age_ms: 3400, max_age_ms: 3000 }
		);
		for (const bad of [
			null,
			'x',
			{},
			{ liveness: { live: 'yes', age_ms: 1, max_age_ms: 3000 } },
			{ liveness: { live: true, age_ms: '1', max_age_ms: 3000 } }
		]) {
			assert.equal(bp.livenessOf(bad), null, JSON.stringify(bad));
		}
	});

	test('mirror: a lapsed verdict reports reason stale, a fresh one reports live', () => {
		const view = {
			reason: null,
			message: null,
			peerUrl: 'http://x',
			answer: ANSWER,
			receivedAtMs: 0,
			rttMs: 4,
			liveness: LIVE,
			livenessAtMs: 0
		};
		const fresh = bp.peerMirror(view, new Map(), 500);
		assert.equal(fresh.live, true);
		assert.equal(fresh.reason, null);
		const old = bp.peerMirror(view, new Map(), 3500);
		assert.equal(old.live, false);
		assert.equal(old.reason, 'stale');
		assert.match(old.reason_text, /liveness limit/);
	});

	test('mirror: a failed poll is never live even with a recent answer', () => {
		const view = {
			reason: 'unreachable',
			message: 'boom',
			peerUrl: 'http://x',
			answer: ANSWER,
			receivedAtMs: 0,
			rttMs: 4,
			liveness: LIVE,
			livenessAtMs: 0
		};
		const m = bp.peerMirror(view, new Map(), 100);
		assert.equal(m.live, false);
		assert.equal(m.reason, 'unreachable');
	});
});

describe('playhead advance', () => {
	test('playing: position advances at the tempo ratio', () => {
		assert.equal(bp.projectPeerPosition(DECK, 1000, 1000), 50);
		assert.ok(Math.abs(bp.projectPeerPosition(DECK, 1000, 2000) - 51.05) < 1e-9);
		assert.ok(Math.abs(bp.projectPeerBeat(DECK, 1000, 2000) - 102.1) < 1e-9);
	});

	test('projection is capped at 2 s past the sample (both directions guarded)', () => {
		assert.ok(Math.abs(bp.projectPeerPosition(DECK, 0, 60_000) - (50 + 2 * 1.05)) < 1e-9);
		assert.equal(
			bp.projectPeerPosition(DECK, 1000, 0),
			50,
			'time before the sample does not rewind'
		);
	});

	test('paused: no movement; clamped to the duration; null without a position', () => {
		assert.equal(bp.projectPeerPosition({ ...DECK, playing: false }, 0, 1500), 50);
		assert.equal(bp.projectPeerBeat({ ...DECK, playing: false }, 0, 1500), 100);
		assert.equal(bp.projectPeerPosition({ ...DECK, position_s: 199.5 }, 0, 2000), 200);
		assert.equal(bp.projectPeerPosition({ ...DECK, position_s: null }, 0, 2000), null);
	});

	test('playhead fraction and time remaining', () => {
		assert.equal(bp.peerPlayheadFraction(50, 200), 0.25);
		assert.equal(bp.peerPlayheadFraction(50, null), null);
		const r = bp.peerReadouts(DECK, 50, 'friend-mac');
		assert.equal(r.remaining.text, '-2:30');
		assert.equal(r.key.text, '8A');
		assert.equal(r.bpm.text, '126.0');
		for (const readout of Object.values(r))
			assert.ok(readout.title.length > 10, 'every number has a hover title');
		assert.equal(
			bp.peerReadouts({ ...DECK, current_bpm: null, key_camelot: null }, null, 'x').bpm.text,
			'--'
		);
	});
});

describe('payload shaping', () => {
	test('overview is requested once per track: unseen, or a changed hash', () => {
		const held = new Map([['sid-a', 'h1']]);
		assert.deepEqual(bp.decksNeedingOverview([DECK], new Map()), ['sid-a']);
		assert.deepEqual(bp.decksNeedingOverview([{ ...DECK, overview_hash: 'h1' }], held), []);
		assert.deepEqual(
			bp.decksNeedingOverview([{ ...DECK, overview_hash: null }], held),
			[],
			'held and server has none cached: no refetch'
		);
		assert.deepEqual(bp.decksNeedingOverview([{ ...DECK, overview_hash: 'h2' }], held), ['sid-a']);
	});

	test('primary deck: master, else first playing, else first loaded', () => {
		const a = { ...DECK, deck: 1, is_master: false, playing: false };
		const b = { ...DECK, deck: 3, is_master: false, playing: true };
		assert.equal(bp.primaryPeerDeck({ ...ANSWER, decks: [a, b] }).deck, 3);
		assert.equal(bp.primaryPeerDeck({ ...ANSWER, decks: [a] }).deck, 1);
		assert.equal(bp.primaryPeerDeck({ ...ANSWER, decks: [a, b, { ...DECK, deck: 4 }] }).deck, 4);
		assert.equal(bp.primaryPeerDeck({ ...ANSWER, decks: [] }), null);
		assert.equal(bp.primaryPeerDeck(null), null);
	});

	test('failure reasons are named from status and code', () => {
		assert.equal(bp.peerReasonFor(403, null), 'flag_off');
		assert.equal(bp.peerReasonFor(409, 'no_peer_url'), 'no_peer_url');
		assert.equal(bp.peerReasonFor(502, 'peer_unreachable'), 'unreachable');
		assert.equal(bp.peerReasonFor(502, 'peer_refused'), 'peer_refused');
		assert.equal(bp.peerReasonFor(502, 'peer_no_page'), 'no_page');
		assert.equal(bp.peerReasonFor(500, null), 'peer_error');
		for (const key of Object.keys(bp.PEER_REASON_TEXT))
			assert.ok(bp.PEER_REASON_TEXT[key].length > 10);
	});

	test('LINKAIR-01: the peer deck is ON AIR when THEIR engine says so; unknown when it sent no verdict', () => {
		const air = (on_air, on_air_reason) =>
			bp.peerDeckOnAir({ deck: 1, on_air, on_air_reason }, 'Peter');
		assert.equal(
			air(true, 'the room hears it from this laptop: LINK joined, Speakers on, mixer open').onAir,
			true
		);
		const off = air(false, 'Speakers are off on this laptop');
		assert.equal(
			off.onAir,
			false,
			'their Speakers off: not on air, which the old mixer-only rule got wrong'
		);
		assert.match(off.title, /Speakers are off/);
		assert.equal(air(null, "the page did not publish this deck's mixer gain").onAir, null);
		const older = bp.peerDeckOnAir({ deck: 1 }, 'Peter');
		assert.equal(older.onAir, null, 'an older build sends no verdict: unknown, never guessed');
		assert.match(older.title, /did not send its verdict/);
	});

	test('LINK-62: a failure reads as one plain line; URL and exception only in the title', () => {
		const raw = {
			message:
				'Peer http://127.0.0.1:8749 is unreachable: ConnectError: [Errno 61] Connection refused',
			peerUrl: 'http://127.0.0.1:8749'
		};
		for (const reason of Object.keys(bp.PEER_REASON_TEXT)) {
			const line = bp.peerReasonLine(reason, 'Peter', '21:43', true, raw);
			assert.doesNotMatch(
				line.text,
				/http|127\.|Errno|ConnectError|MDT_/,
				`${reason}: ${line.text}`
			);
			assert.match(line.title, /Errno 61/, `${reason}: the cause is in the title`);
			assert.match(line.title, /Peer URL: http:\/\/127\.0\.0\.1:8749/);
		}
		assert.equal(
			bp.peerReasonLine('unreachable', 'Peter', '21:43', true, raw).text,
			'No answer from Peter since 21:43. Link still shares tempo and beat.'
		);
		assert.equal(
			bp.peerReasonLine('unreachable', 'the other laptop', null, false, raw).text,
			'No answer from the other laptop.'
		);
		assert.equal(
			bp.peerReasonLine('peer_refused', 'the other laptop', null, false, raw).text,
			'The other laptop refused the connection.'
		);
		for (const text of Object.values(bp.PEER_REASON_TEXT))
			assert.doesNotMatch(text, /MDT_/, 'no env var names in copy');
	});

	test('B2BREADDR-05: a partner being searched for reads as searching, not only as no answer', () => {
		const raw = {
			message: 'Peer http://192.168.0.86:17710 is unreachable: ConnectError',
			peerUrl: 'http://192.168.0.86:17710'
		};
		const searching = bp.readdressOf({
			code: 'peer_unreachable',
			peer_state: 'searching',
			peer_address: '192.168.0.86:17710',
			peer_previous_address: null,
			peer_search_s: 7.2,
			peer_recovery_s: null
		});
		assert.deepEqual(searching, {
			state: 'searching',
			address: '192.168.0.86:17710',
			previousAddress: null,
			searchS: 7.2,
			recoveryS: null
		});
		const line = bp.peerReasonLine('unreachable', 'Peter', '21:43', true, {
			...raw,
			readdress: searching
		});
		assert.equal(
			line.text,
			'Looking for Peter on this network since 21:43. Link still shares tempo and beat.'
		);
		assert.doesNotMatch(
			line.text,
			/192\.|http|\d+ s\b/,
			'no address in the visible line (LINK-34)'
		);
		assert.match(line.title, /Searching for 7\.2 s/);
		assert.match(line.title, /stopped answering at 192\.168\.0\.86:17710/);
		assert.equal(
			bp.peerReasonLine('stale', 'Peter', null, false, { ...raw, readdress: searching }).text,
			'Looking for Peter on this network.'
		);
		// Controls: only a failed answer is rewritten, and only while searching.
		assert.equal(
			bp.peerReasonLine('peer_refused', 'Peter', null, false, { ...raw, readdress: searching })
				.text,
			'Peter refused the connection.'
		);
		const connected = bp.readdressOf({
			peer_state: 'connected',
			peer_address: '192.168.0.86:17710'
		});
		assert.equal(
			bp.peerReasonLine('unreachable', 'Peter', null, false, { ...raw, readdress: connected }).text,
			'No answer from Peter.'
		);
		assert.equal(
			bp.peerReasonLine('unreachable', 'Peter', null, false, raw).text,
			'No answer from Peter.'
		);
	});

	test('B2BREADDR-05: no address state reads as none, and a readdress is named with both addresses', () => {
		assert.equal(bp.readdressOf(null), null);
		assert.equal(
			bp.readdressOf({ peer_url: 'http://x', rtt_ms: 3 }),
			null,
			'an older engine sends no peer_state'
		);
		assert.equal(bp.readdressOf({ peer_state: null, peer_address: null }), null, 'no LAN pairing');
		assert.equal(
			bp.readdressOf({ peer_state: 'teleported' }),
			null,
			'an unknown state is not guessed at'
		);
		const moved = bp.readdressOf({
			peer_state: 'readdressed',
			peer_address: '192.168.0.191:17710',
			peer_previous_address: '192.168.0.86:17710',
			peer_search_s: null,
			peer_recovery_s: 3.4
		});
		const note = bp.readdressNote(moved, 'Peter');
		assert.match(
			note,
			/Peter was found again at a new address: 192\.168\.0\.191:17710 \(it was at 192\.168\.0\.86:17710\)/
		);
		assert.match(note, /3\.4 s/);
		assert.equal(
			bp.readdressNote(bp.readdressOf({ peer_state: 'connected', peer_address: 'a:1' }), 'Peter'),
			null
		);
		assert.equal(bp.readdressNote(null, 'Peter'), null);
		const view = {
			reason: null,
			message: null,
			peerUrl: 'http://192.168.0.191:17710',
			answer: ANSWER,
			receivedAtMs: 0,
			rttMs: 4,
			readdress: moved,
			liveness: LIVE,
			livenessAtMs: 0
		};
		const m = bp.peerMirror(view, new Map(), 100);
		assert.deepEqual(
			[m.peer_state, m.peer_address, m.peer_previous_address, m.peer_search_s, m.peer_recovery_s],
			['readdressed', '192.168.0.191:17710', '192.168.0.86:17710', null, 3.4]
		);
		const none = bp.peerMirror({ ...view, readdress: null }, new Map(), 100);
		assert.deepEqual(
			[none.peer_state, none.peer_address, none.peer_previous_address],
			[null, null, null]
		);
	});
});

// requirement: LINK-27
// requirement: LINK-28
// [if] the peer sends EQ, filter, fader, level and FX [then] the mix view turns each into a bar, dot or chip with a hover title naming the value
// [if] an older peer omits the mix fields [then] every part is unknown and titled "not reported by peer", never flat or zero
describe('LINK-27/28 peer mix view', () => {
	const MIXED = {
		...DECK,
		eq: { low: 0, mid: 0.5, high: 0.75 },
		filter: 0.3,
		fader: 0.8,
		crossfader_assign: 'B',
		stem_eq_mode: false,
		level: 0.5
	};
	const FX_ANSWER = {
		crossfader: 0.25,
		master_fx: [{ name: 'echo', on: true, beats: 0.5, level: 0.6 }]
	};

	test('reported values map to bars, a filter side and a dB-scaled meter, each titled', () => {
		const v = bp.peerMixView(MIXED, FX_ANSWER, 'friend-mac');
		assert.deepEqual(
			v.eq.map((b) => [b.band, b.known, b.offset]),
			[
				['high', true, 0.5],
				['mid', true, 0],
				['low', true, -1]
			]
		);
		assert.match(v.eq[2].title, /LOW EQ of friend-mac's deck 2: 0\.00/);
		assert.equal(v.filter.side, 'lp');
		assert.ok(Math.abs(v.filter.depth - 0.4) < 1e-9);
		assert.match(v.filter.title, /low-pass/);
		assert.equal(v.fader.frac, 0.8);
		// 0.5 linear = -6.02 dBFS: 6 of the channel meter's 10 segments (-6 dB is segment 7), amber band.
		assert.equal(v.level.frac, 0.6);
		assert.equal(v.level.band, 'amber');
		const hot = bp.peerMixView({ ...MIXED, level: 0.95 }, FX_ANSWER, 'p').level;
		assert.equal(hot.band, 'red', '-0.45 dBFS is in the red segments');
		assert.match(v.level.title, /-6\.0 dBFS/);
		assert.deepEqual(
			v.fx.chips.map((c) => [c.name, c.on]),
			[['echo', true]]
		);
		assert.match(v.fx.title, /echo ON/);
		assert.match(v.crossfader.title, /0\.25.*deck 2 is on B/);
	});

	test('an older peer (no mix fields) is unknown everywhere, never a flat default', () => {
		const v = bp.peerMixView(DECK, ANSWER, 'friend-mac');
		const parts = [...v.eq, v.filter, v.fader, v.level, v.fx, v.crossfader];
		assert.deepEqual(
			parts.map((p) => p.known),
			Array(parts.length).fill(false)
		);
		for (const p of parts) assert.match(p.title, new RegExp(bp.PEER_NOT_REPORTED));
	});

	test('filter dead zone reads bypass; rack off is known and empty; silence is 0 not unknown', () => {
		const v = bp.peerMixView(
			{ ...MIXED, filter: 0.51, level: 0 },
			{ crossfader: 0.5, master_fx: [] },
			'p'
		);
		assert.equal(v.filter.side, 'off');
		assert.equal(v.fx.known, true);
		assert.deepEqual(v.fx.chips, []);
		assert.equal(v.level.known, true);
		assert.equal(v.level.frac, 0);
		assert.match(v.level.title, /silent/);
		assert.equal(bp.peerMixView({ ...MIXED, filter: 0.9 }, FX_ANSWER, 'p').filter.side, 'hp');
	});

	test('the agent mirror carries the mix fields, null for an older peer', () => {
		const view = {
			reason: null,
			message: null,
			peerUrl: 'http://x',
			answer: { ...ANSWER, ...FX_ANSWER, decks: [MIXED] },
			receivedAtMs: 1000,
			rttMs: 5,
			liveness: LIVE,
			livenessAtMs: 1000
		};
		const m = bp.peerMirror(view, new Map(), 1100);
		assert.equal(m.crossfader, 0.25);
		assert.equal(m.decks[0].level, 0.5);
		assert.deepEqual(m.decks[0].eq, MIXED.eq);
		// Sentry 4237873462: the row reads stem_eq_mode, so the agent view must carry it too.
		assert.equal(m.decks[0].stem_eq_mode, false);
		const stems = bp.peerMirror(
			{ ...view, answer: { ...view.answer, decks: [{ ...MIXED, stem_eq_mode: true }] } },
			new Map(),
			1100
		);
		assert.equal(stems.decks[0].stem_eq_mode, true);
		// Parity: every mix field the row reads is a key on the mirrored deck.
		for (const key of ['eq', 'filter', 'fader', 'crossfader_assign', 'stem_eq_mode', 'level'])
			assert.ok(key in m.decks[0], `mirror deck lacks ${key}`);
		const old = bp.peerMirror({ ...view, answer: ANSWER }, new Map(), 1100);
		assert.equal(old.crossfader, null);
		assert.equal(old.master_fx, null);
		assert.equal(old.decks[0].eq, null);
		assert.equal(old.decks[0].level, null);
		assert.equal(old.decks[0].stem_eq_mode, null);
	});
});

describe('LINK-107 ON AIR says whose output it is', () => {
	test('a real peer reads THEIR LAPTOP, the demo reads NOT HEARD, off and unknown carry no ON AIR text', () => {
		const deck = { deck: 2, on_air: true, on_air_reason: 'the room hears it' };
		const real = bp.peerDeckOnAir(deck, 'Peter');
		assert.equal(real.label, 'ON AIR (THEIR LAPTOP)');
		assert.match(real.title, /their laptop's output; this laptop plays only its own decks/);
		const demo = bp.peerDeckOnAir(deck, 'Demo DJ (DEMO)', true);
		assert.equal(demo.label, 'ON AIR (DEMO, NOT HEARD)');
		assert.match(demo.title, /no audio for it plays on this laptop/);
		const off = bp.peerDeckOnAir(
			{ ...deck, on_air: false, on_air_reason: 'the mixer has it closed' },
			'Peter'
		);
		assert.equal(off.onAir, false);
		assert.equal(off.label, '');
		assert.equal(bp.peerDeckOnAir({ deck: 2 }, 'Peter').label, '--');
	});
	test('PeerRow prints the label, never a bare ON AIR', () => {
		const row = readFileSync('src/lib/components/rb/link/PeerRow.svelte', 'utf8');
		assert.doesNotMatch(row, />ON AIR</);
		assert.match(row, /peerDeckOnAir\(deck, machine, demo\)/);
	});
});
