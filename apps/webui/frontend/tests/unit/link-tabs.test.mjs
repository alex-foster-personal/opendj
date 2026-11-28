// requirement: B2BNEAR-01
// [if] the panel opens with no pairing and no session [then] the Link tab shows (or the tab last used here)
// [if] paired or in a session [then] the B2B partner tab shows first
// [if] the Link readouts mix the engine and the page session [then] the header and DETAILS disagree (the maintainer's screenshot)
// [if] one control both leaves Link and forgets the partner [then] the leave is ambiguous
// requirement: B2BNEAR-02
// requirement: B2BNEAR-03
// requirement: B2BNEAR-04
// [if] a remembered partner nearby offers Ask instead of Reconnect [then] reconnect is lost
// requirement: B2BDEMO-06
// [if] the demo clash names nothing while Link is joined or a partner is paired [then] the modal cannot say what it leaves
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { foldWraps } from './fold-wraps.mjs';
import { before, describe, test } from 'node:test';

import { loadTypeScriptModule } from './load-typescript.mjs';

let t;

before(async () => {
	t = await loadTypeScriptModule('src/lib/components/rb/link/link-tabs.ts');
});

function memoryStorage() {
	const map = new Map();
	return {
		getItem: (k) => (map.has(k) ? map.get(k) : null),
		setItem: (k, v) => map.set(k, String(v))
	};
}

describe('default tab and the remembered tab', () => {
	test('state wins: paired or in a session opens B2B partner', () => {
		assert.equal(t.defaultTab({ paired: true, inSession: false }, 'link'), 'b2b');
		assert.equal(t.defaultTab({ paired: false, inSession: true }, null), 'b2b');
	});
	test('otherwise the tab last used on this machine, else Link', () => {
		assert.equal(t.defaultTab({ paired: false, inSession: false }, null), 'link');
		assert.equal(t.defaultTab({ paired: false, inSession: false }, 'b2b'), 'b2b');
	});
	test('remember round-trips; blocked storage is not fatal and remembers nothing', () => {
		const store = memoryStorage();
		assert.equal(t.readRememberedTab(store), null);
		assert.equal(t.rememberTab(store, 'b2b'), true);
		assert.equal(t.readRememberedTab(store), 'b2b');
		store.setItem(t.TAB_STORAGE_KEY, 'nonsense');
		assert.equal(t.readRememberedTab(store), null);
		const blocked = {
			getItem: () => {
				throw new Error('SecurityError');
			},
			setItem: () => {
				throw new Error('QuotaExceeded');
			}
		};
		assert.equal(t.readRememberedTab(blocked), null);
		assert.equal(t.rememberTab(blocked, 'link'), false);
		assert.equal(t.readRememberedTab(null), null);
	});
});

describe('Link facts: one source per fact', () => {
	test('page not joined: the engine watch answers (header and DETAILS agree)', () => {
		const view = {
			enabled: false,
			connected: false,
			peers: 0,
			engineLink: { enabled: true, connected: true, peers: 1 }
		};
		const facts = t.linkFacts(view);
		assert.deepEqual(
			[facts.on, facts.connected, facts.peers, facts.source],
			[true, true, 1, 'engine watch']
		);
		assert.equal(t.linkAppsText(facts), '1 other Link app');
	});
	test('page joined: the page session read of the engine answers', () => {
		const facts = t.linkFacts({ enabled: true, connected: true, peers: 2, engineLink: null });
		assert.equal(facts.source, 'page session');
		assert.equal(t.linkAppsText(facts), '2 other Link apps');
	});
	test('off and not-connected read as such, never as 0 peers', () => {
		assert.equal(
			t.linkAppsText(t.linkFacts({ enabled: false, connected: false, peers: 0, engineLink: null })),
			'Link is off'
		);
		const joinedNotUp = t.linkFacts({
			enabled: true,
			connected: false,
			peers: 0,
			engineLink: null
		});
		assert.equal(joinedNotUp.peers, null);
		assert.equal(t.linkAppsText(joinedNotUp), 'Link on, not connected yet');
	});
	test('the panel DETAILS read linkFacts, not the page session, for Carabiner and Link apps', () => {
		const panel = foldWraps(
			readFileSync(
				new URL('../../src/lib/components/rb/link/LinkB2bPanel.svelte', import.meta.url),
				'utf8'
			)
		);
		const details = panel.slice(
			panel.indexOf('data-testid="link-details"'),
			panel.indexOf('</details>', panel.indexOf('data-testid="link-details"'))
		);
		assert.match(
			details,
			/data-testid="link-detail-carabiner"/,
			'positive control: the DETAILS block was found'
		);
		assert.doesNotMatch(
			details,
			/linkSession\.connected|readouts\.peers/,
			'DETAILS read the page session for an engine fact'
		);
		assert.match(details, />Link \(engine\)</);
		assert.match(details, />Session \(this page\)</);
	});
});

describe('per-thing leave', () => {
	test('Link only: Leave Link, nothing about a partner', () => {
		assert.deepEqual(t.leaveControls({ linkOn: true, paired: false, partner: null }), {
			leaveLink: true,
			endSession: false,
			forgetLabel: null,
			startSession: false
		});
	});
	test('paired and in session: End B2B session and Forget are separate controls', () => {
		const c = t.leaveControls({ linkOn: true, paired: true, partner: 'Peter' });
		assert.equal(c.endSession, true);
		assert.equal(c.forgetLabel, 'Forget Peter');
		assert.equal(c.startSession, false);
	});
	test('paired, Link off: Start B2B and Forget, no End', () => {
		const c = t.leaveControls({ linkOn: false, paired: true, partner: 'Peter' });
		assert.deepEqual(
			[c.leaveLink, c.endSession, c.startSession, c.forgetLabel],
			[false, false, true, 'Forget Peter']
		);
	});
	test('nothing active shows no leave at all', () => {
		assert.deepEqual(t.leaveControls({ linkOn: false, paired: false, partner: null }), {
			leaveLink: false,
			endSession: false,
			forgetLabel: null,
			startSession: false
		});
	});
});

describe('nearby rows, outgoing and the Accept prompt', () => {
	test('a remembered partner offers Reconnect; others Ask; not accepting offers nothing', () => {
		const base = {
			id: 'a',
			label: "Peter's MacBook",
			accepting: true,
			remembered: false,
			path: 'wifi'
		};
		assert.equal(t.nearbyRow({ ...base, remembered: true }).text, "Peter's MacBook is nearby");
		assert.equal(t.nearbyRow({ ...base, remembered: true }).action, 'reconnect');
		assert.equal(t.nearbyRow(base).actionLabel, 'Ask to B2B');
		assert.equal(t.nearbyRow({ ...base, accepting: false }).action, null);
	});
	test('every outgoing state has copy; declined says only declined', () => {
		const o = { to_label: 'Peter', detail: null, expires_in_s: 41.2 };
		assert.match(t.outgoingText({ ...o, state: 'pending' }), /Asking Peter.*42 s/);
		assert.equal(t.outgoingText({ ...o, state: 'declined' }), 'Peter declined.');
		for (const state of ['accepted', 'expired', 'cancelled', 'failed'])
			assert.ok(t.outgoingText({ ...o, state }).length > 0);
		assert.throws(() => t.outgoingText({ ...o, state: 'bogus' }), /Unhandled outgoing state/);
	});
	test('the prompt names the asker and the pairing it replaces', () => {
		assert.deepEqual(t.requestPromptText({ from_label: 'Peter', replaces_peer_label: null }), {
			text: 'Peter wants to B2B with you',
			note: null
		});
		assert.match(
			t.requestPromptText({ from_label: 'Peter', replaces_peer_label: 'Sam' }).note,
			/replaces your pairing with Sam/
		);
	});
});

describe('demo clash (B2BDEMO-06)', () => {
	test('names each active thing in leave order: session, then Link, then the kept pairing', () => {
		const lines = t.demoConflictLines({
			link_joined: true,
			link_peers: 1,
			paired_with: 'Peter',
			session_with: 'Peter'
		});
		assert.deepEqual(lines, [
			'In a B2B session with Peter',
			'Link joined with 1 other app',
			'Paired with Peter (stays paired; only disconnected for the demo)'
		]);
	});
	test('nothing active: no modal', () => {
		assert.deepEqual(
			t.demoConflictLines(t.activeFromPage({ linkOn: false, linkPeers: null, pairedWith: null })),
			[]
		);
	});
	test('page view: Link on with a partner is a session', () => {
		assert.equal(
			t.activeFromPage({ linkOn: true, linkPeers: 2, pairedWith: 'Peter' }).session_with,
			'Peter'
		);
		assert.equal(
			t.activeFromPage({ linkOn: false, linkPeers: null, pairedWith: 'Peter' }).session_with,
			null
		);
	});
});
