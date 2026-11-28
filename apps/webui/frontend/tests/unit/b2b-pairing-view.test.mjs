// requirement: B2BPAIR-01
// requirement: B2BPAIR-03
// [if] the joiner types lower case, spaces, dashes or I/L/O [then] the field shows the canonical K7Q-4MX form
// [if] the code is not 6 alphabet characters [then] Accept stays disabled
// requirement: B2BPAIR-08
// [if] the card still exports a countdown or an invite_expired sentence [then] an invite timer is back
// [if] the server refuses with a known code [then] the card shows its sentence, never a hostname
// requirement: B2BPAIR-07
// [if] JOIN gets the code this laptop shows under INVITE [then] it says so (own code) instead of searching the network
// requirement: B2BREADDR-05
// [if] the partner stopped answering and is being searched for [then] the paired card says so plainly, with the seconds and a hover title [⛔️ if it still only says Paired]
// [if] the partner was found at a new address [then] the card says it carried on, the addresses only in the title
import assert from 'node:assert/strict';
import { before, describe, test } from 'node:test';

import { loadTypeScriptModule } from './load-typescript.mjs';

let v;

before(async () => {
	v = await loadTypeScriptModule('src/lib/components/rb/link/b2b-pairing-view.ts');
});

describe('typed code', () => {
	test('normalizes case, separators and look-alikes, caps at 6', () => {
		assert.equal(v.formatTypedCode('k7q 4mx'), 'K7Q-4MX');
		assert.equal(v.formatTypedCode('o1l-iab'), '011-1AB');
		assert.equal(v.formatTypedCode('K7Q4MXZZZ'), 'K7Q-4MX');
		assert.equal(v.formatTypedCode('k7'), 'K7');
		assert.equal(v.formatTypedCode('uuu'), '', 'U is not in the alphabet');
	});
	test('complete only at 6 characters', () => {
		assert.equal(v.codeComplete(v.formatTypedCode('K7Q4M')), false);
		assert.equal(v.codeComplete(v.formatTypedCode('K7Q4MX')), true);
	});
});

describe('B2BPAIR-08: no invite timer', () => {
	test('no countdown and no expiry sentence on the card', () => {
		assert.equal(v.countdownLabel, undefined);
		assert.equal(v.secondsLeft, undefined);
		assert.equal(v.errorCopy('invite_expired', 'server says'), 'server says');
		// Control: a code that still exists keeps its sentence.
		assert.match(v.errorCopy('invite_closed', 'x'), /closed/);
	});
});

describe('copy', () => {
	test('known refusals map to sentences; unknown keep the server message', () => {
		assert.match(v.errorCopy('wrong_code', 'x'), /Wrong code/);
		assert.equal(v.errorCopy('something_new', 'server says'), 'server says');
		assert.equal(v.pathLabel('bridge'), 'cable (Thunderbolt Bridge)');
		assert.equal(v.pathLabel(null), '--');
	});
});

describe('B2BREADDR-05: the partner changed address', () => {
	const BASE = {
		paired: true,
		peer_label: 'Air',
		peer_state: 'connected',
		peer_address: '192.168.0.86:17710',
		peer_previous_address: null,
		peer_search_s: null,
		peer_recovery_s: null,
		peer_refused: 0
	};
	test('searching: one plain line, the seconds as their own readout with a title', () => {
		const line = v.peerStateLine({
			...BASE,
			peer_state: 'searching',
			peer_search_s: 12.3,
			peer_refused: 1
		});
		assert.equal(line.tone, 'searching');
		assert.equal(line.text, 'Looking for Air on this network...');
		assert.equal(line.seconds, '12 s');
		assert.match(line.secondsTitle, /Seconds since Air stopped answering/);
		assert.doesNotMatch(line.text, /192\./, 'no address in the copy (LINK-34)');
		assert.match(line.title, /192\.168\.0\.86:17710/);
		assert.match(line.title, /1 other device answered to its name and could not prove the pairing/);
	});
	test('readdressed: says it carried on, with how long the gap was', () => {
		const line = v.peerStateLine({
			...BASE,
			peer_state: 'readdressed',
			peer_address: '192.168.0.191:17710',
			peer_previous_address: '192.168.0.86:17710',
			peer_recovery_s: 3.4
		});
		assert.equal(line.tone, 'readdressed');
		assert.equal(line.text, 'Air changed address and was found again.');
		assert.equal(line.seconds, '3.4 s');
		assert.match(
			line.secondsTitle,
			/Seconds between Air's last answer at the old address and its proof at the new one/
		);
		assert.match(line.title, /192\.168\.0\.86:17710.*192\.168\.0\.191:17710/);
	});
	test('control: connected, unpaired, or an engine that sends no state shows no line', () => {
		assert.equal(v.peerStateLine(BASE), null);
		assert.equal(v.peerStateLine({ ...BASE, paired: false, peer_state: 'searching' }), null);
		assert.equal(v.peerStateLine({ paired: true, peer_label: 'Air' }), null);
		assert.equal(v.peerStateLine(null), null);
	});
	test('a partner with no name is the other laptop', () => {
		assert.equal(
			v.peerStateLine({ ...BASE, peer_label: '', peer_state: 'searching', peer_search_s: 0.4 })
				.text,
			'Looking for the other laptop on this network...'
		);
	});
});

describe('B2BPAIR-07: your own invite code', () => {
	const OWN = "That's your own code. Send it to the other DJ, or paste the code they give you.";
	test('the code shown under INVITE, typed any way, is recognized as your own', () => {
		assert.equal(v.isOwnInviteCode('EJ2-3ZC', 'EJ2-3ZC'), true);
		assert.equal(v.isOwnInviteCode('ej2 3zc', 'EJ2-3ZC'), true);
		assert.equal(v.isOwnInviteCode('EJ23ZC', 'EJ2-3ZC'), true);
	});
	test('control: a different or incomplete code, or no invite shown, is not your own (it goes to the network)', () => {
		assert.equal(v.isOwnInviteCode('EJ2-3ZD', 'EJ2-3ZC'), false);
		assert.equal(v.isOwnInviteCode('EJ2-3Z', 'EJ2-3ZC'), false);
		assert.equal(v.isOwnInviteCode('EJ2-3ZC', null), false);
	});
	test('the engine refusal own_invite_code maps to the same sentence', () => {
		assert.equal(v.errorCopy('own_invite_code', 'fallback'), OWN);
		// Control: the network-miss copy is a different sentence.
		assert.notEqual(v.errorCopy('no_inviter_found', 'fallback'), OWN);
	});
});
