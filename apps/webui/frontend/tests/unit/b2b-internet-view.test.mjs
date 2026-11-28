// requirement: B2BNET-11
// requirement: B2BNET-12
// requirement: B2BNET-10
// Fixtures are GET /api/v1/b2b/internet bodies in the shape apps/webui/server/routes/b2b_internet.py
// answers (state and state_reason come from internet_service.derive_state).
// [if] the relay URL is unset [then] the control is inert and its tooltip names MDT_B2B_RELAY_URL [⛔️ if it renders as a working button]
// [if] an invite is open [then] the code shows with a countdown whose hover says when it stops working, in UTC
// [if] the relay time-boxed the invite [then] the card says expired and offers a new code, never a live code
// [if] paired and the sealed session is up [then] it says connected via relay, naming the partner and since when
// [if] the relay cannot be reached [then] it says relay unreachable and shows the engine's own reason
// [if] the engine names a state the card does not know [then] it throws, never renders as fine
// [if] a refusal code is known [then] the sentence is shown with the code itself kept visible
import assert from 'node:assert/strict';
import { before, describe, test } from 'node:test';

import { loadTypeScriptModule } from './load-typescript.mjs';

let v;

before(async () => {
	v = await loadTypeScriptModule('src/lib/components/rb/link/b2b-internet-view.ts');
});

const NOW = Date.parse('2026-10-14T08:00:00+00:00');

function status(over = {}) {
	return {
		relay_url: 'http://10.78.1.1:8787',
		relay_error: null,
		device_id: 'a'.repeat(32),
		paired: false,
		role: null,
		peer_label: null,
		paired_at: null,
		invite: null,
		channel: null,
		restore_error: null,
		state: 'idle',
		state_reason: null,
		...over
	};
}

function invite(over = {}) {
	return {
		code: '12-K7Q-4MX',
		open: true,
		attempts_left: 5,
		state: 'open',
		error: null,
		expires_at: '2026-10-14T19:59:30+00:00',
		expires_in_s: 43170,
		...over
	};
}

function channel(over = {}) {
	return {
		connected: false,
		peer_present: false,
		relay_connected: false,
		connected_since: null,
		sessions_established: 0,
		frames_rejected: 0,
		last_error: null,
		...over
	};
}

describe('unconfigured relay', () => {
	test('inert, tooltip names the setting', () => {
		const card = v.internetCard(
			status({
				relay_url: null,
				relay_error: 'Internet B2B needs a relay: set MDT_B2B_RELAY_URL to its URL',
				state: 'unconfigured',
				state_reason: 'Internet B2B needs a relay: set MDT_B2B_RELAY_URL to its URL'
			}),
			NOW
		);
		assert.equal(card.inert, true);
		assert.match(card.title, /MDT_B2B_RELAY_URL/);
		assert.equal(card.actions.invite, false);
		assert.equal(card.actions.join, false);
	});
	test('positive control: a configured idle relay is live', () => {
		const card = v.internetCard(status(), NOW);
		assert.equal(card.inert, false);
		assert.equal(card.actions.invite, true);
		assert.equal(card.actions.join, true);
	});
});

describe('inviting', () => {
	test('code, countdown, and a UTC deadline in the hover', () => {
		const card = v.internetCard(status({ invite: invite(), state: 'inviting' }), NOW);
		assert.equal(card.code, '12-K7Q-4MX');
		assert.equal(card.tone, 'wait');
		assert.equal(card.countdown.text, '11 h 59 m');
		assert.match(card.countdown.title, /2026-10-14T19:59:30\+00:00/);
		assert.match(card.countdown.title, /12 h/);
		assert.equal(card.actions.cancel, true);
		assert.equal(card.actions.invite, false);
	});
	test('countdown runs from expires_at against now, not a fixed 12 h', () => {
		const card = v.internetCard(
			status({ invite: invite(), state: 'inviting' }),
			Date.parse('2026-10-14T19:58:00+00:00')
		);
		assert.equal(card.countdown.text, '1 m 30 s');
	});
	test('formatCountdown edges', () => {
		assert.equal(v.formatCountdown(0), '0 s');
		assert.equal(v.formatCountdown(59), '59 s');
		assert.equal(v.formatCountdown(61), '1 m 01 s');
		assert.equal(v.formatCountdown(3600), '1 h 00 m');
		assert.equal(v.formatCountdown(-5), '0 s', 'never negative');
	});
});

describe('expired and burned', () => {
	test('expired: no live code, offers a new one', () => {
		const card = v.internetCard(
			status({
				invite: invite({ open: false, state: 'expired', error: 'invite expired', expires_in_s: 0 }),
				state: 'expired',
				state_reason: 'the relay closed the invite: invite expired'
			}),
			NOW
		);
		assert.equal(card.code, null, 'an expired code must not be shown as usable');
		assert.equal(card.countdown, null);
		assert.match(card.headline, /expired/i);
		assert.equal(card.tone, 'bad');
		assert.equal(card.actions.invite, true);
	});
	test('burned names the wrong tries', () => {
		const card = v.internetCard(
			status({
				invite: invite({ open: false, state: 'burned', attempts_left: 0 }),
				state: 'burned',
				state_reason: '5 wrong tries'
			}),
			NOW
		);
		assert.equal(card.code, null);
		assert.match(card.detail, /5 wrong tries/);
	});
});

describe('paired', () => {
	test('connected via relay, partner named, since when', () => {
		const card = v.internetCard(
			status({
				paired: true,
				role: 'joiner',
				peer_label: 'Laptop A',
				channel: channel({
					connected: true,
					peer_present: true,
					relay_connected: true,
					connected_since: '2026-10-14T07:41:00+00:00'
				}),
				state: 'connected'
			}),
			NOW
		);
		assert.equal(card.tone, 'ok');
		assert.match(card.headline, /Connected via relay/);
		assert.match(card.headline, /Laptop A/);
		assert.equal(card.since.text, '19 min');
		assert.match(card.since.title, /2026-10-14T07:41:00\+00:00/);
		assert.equal(card.actions.forget, true);
		assert.equal(card.actions.join, false);
	});
	test('waiting for the partner', () => {
		const card = v.internetCard(
			status({
				paired: true,
				peer_label: 'Laptop A',
				channel: channel({ relay_connected: true }),
				state: 'waiting_for_partner',
				state_reason: 'Laptop A is not on the relay yet'
			}),
			NOW
		);
		assert.equal(card.tone, 'wait');
		assert.match(card.headline, /Waiting/);
		assert.match(card.detail, /Laptop A is not on the relay yet/);
	});
	test('relay unreachable shows the engine reason', () => {
		const reason =
			'relay_unreachable: cannot reach the B2B relay: ConnectionRefusedError: [Errno 111]';
		const card = v.internetCard(
			status({
				paired: true,
				channel: channel({ last_error: reason }),
				state: 'relay_unreachable',
				state_reason: reason
			}),
			NOW
		);
		assert.equal(card.tone, 'bad');
		assert.match(card.headline, /Relay unreachable/);
		assert.equal(card.detail, reason);
		assert.equal(card.since, null);
	});
});

describe('fail loud', () => {
	test('an unknown state throws', () => {
		assert.throws(() => v.internetCard(status({ state: 'teleporting' }), NOW), /teleporting/);
	});
	test('refusal copy keeps the code', () => {
		const shown = v.internetErrorText(
			'relay_unreachable',
			'cannot reach the B2B relay: ConnectError'
		);
		assert.match(shown, /relay/i);
		assert.match(shown, /\(relay_unreachable\)/);
		assert.match(v.internetErrorText('invite_closed', 'x'), /\(invite_closed\)/);
		assert.equal(
			v.internetErrorText('something_new', 'server words'),
			'server words (something_new)'
		);
	});
	test('internet code formatting keeps the nameplate', () => {
		assert.equal(v.formatInternetCode('12 k7q 4mx'), '12-K7Q-4MX');
		assert.equal(v.formatInternetCode('7-k7q4mx'), '7-K7Q-4MX');
		assert.equal(v.internetCodeComplete('12-K7Q-4MX'), true);
		assert.equal(v.internetCodeComplete('K7Q-4MX'), false, 'a LAN code has no nameplate');
	});
});
