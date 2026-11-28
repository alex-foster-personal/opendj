// requirement: B2BRELAY-08
// Fixtures are GET /api/v1/link/relay bodies in the shape apps/webui/server/routes/link_relay.py
// answers; the reason strings are apps/b2b_sync/link_relay.py next_engaged's own.
// [if] the relay is engaged [then] the panel says so, says why (the network blocks Link multicast), its round trip and since when
// [if] a number is shown [then] it carries a hover title explaining it
// [if] the relay is not engaged [then] there is no visible line, [else stop]
// [if] engaged but no clock estimate yet [then] the round trip says it is still measuring, never 0 ms
import assert from 'node:assert/strict';
import { before, describe, test } from 'node:test';

import { loadTypeScriptModule } from './load-typescript.mjs';

let v;

before(async () => {
	v = await loadTypeScriptModule('src/lib/rb/link/link-relay-view.ts');
});

const NOW = Date.parse('2026-10-14T08:00:00+00:00');
const ENGAGED_REASON = 'the network blocks Link multicast: the relay carries tempo and timeline';

function relay(over = {}) {
	return {
		running: true,
		engaged: true,
		relay_peers: 1,
		reason: ENGAGED_REASON,
		engaged_for_s: 754.2,
		mode: 'follow',
		sync: 'locked',
		verdict: {
			state: 'multicast_blocked',
			reason: 'no Link peers for 42.6 s while the partner answers',
			age_s: 1.2
		},
		local: { role: 'following', joined: true, connected: true, peers: 0, bpm: 124 },
		peer: {
			url: 'http://10.77.0.1:8123',
			role: 'on_air',
			engaged: true,
			peers: 0,
			bpm: 124,
			age_s: 0.4
		},
		clock: {
			offset_ms: 3.2,
			applied_offset_ms: 3.1,
			skew_ppm: 1.1,
			skew_ready: true,
			skew_clamped: false,
			rtt_ms: 34.56,
			rtt_min_ms: 30.1,
			samples: 120,
			steps: 0
		},
		phase_error_ms: 0.8,
		target_bpm: 124,
		last_sync_age_s: 0.5,
		counts: {},
		last_error: null,
		injected_clock: null,
		...over
	};
}

describe('engaged', () => {
	test('says engaged, why, round trip and since when', () => {
		const line = v.linkRelayLine(relay(), NOW);
		assert.equal(line.headline, 'Link relay engaged');
		assert.match(line.why, /blocks Link multicast/);
		assert.equal(line.rtt.text, '35 ms');
		assert.match(line.rtt.title, /round trip/i);
		assert.match(line.rtt.title, /30\.1 ms/);
		assert.match(line.rtt.title, /120/);
		assert.equal(line.since.text, '12 min');
		assert.match(line.since.title, /2026-10-14T07:47:25/);
		assert.match(line.title, /no Link peers for 42\.6 s/);
		const dotted = v.linkRelayLine(
			relay({
				verdict: { state: 'multicast_blocked', reason: 'no other host was heard here.', age_s: 1 }
			}),
			NOW
		);
		assert.doesNotMatch(dotted.title, /\.\./, 'the engine reason ends with a period already');
	});
	test('no clock estimate yet: measuring, never a made-up 0 ms', () => {
		const line = v.linkRelayLine(relay({ clock: null }), NOW);
		assert.equal(line.rtt.text, 'measuring');
		assert.doesNotMatch(line.rtt.text, /0 ms/);
	});
});

describe('not engaged', () => {
	test('no visible line', () => {
		assert.equal(
			v.linkRelayLine(relay({ engaged: false, engaged_for_s: null, reason: 'not paired' }), NOW),
			null
		);
	});
	test('positive control: engaged without engaged_for_s still shows, since unknown', () => {
		const line = v.linkRelayLine(relay({ engaged_for_s: null }), NOW);
		assert.equal(line.since.text, '--');
		assert.match(line.since.title, /not known/);
	});
});
