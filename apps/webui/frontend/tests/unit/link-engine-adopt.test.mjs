// requirement: LINK-98
// requirement: LINK-54
// LINK-98 (acceptance run Sun 11 Oct 2026): after a page reload the engine is still joined
// (enabled, 1 peer) but the B2B session store is not running yet. The page must show who is
// linked and the PEER row from the engine's state, read only, and leave JOIN explicit.
// [if] the engine reports Link joined with a peer after a reload [then] the people rows show you and the peer, and the lanes (PEER row) show [else "no one yet" and no PEER row]
// [if] the page adopts the engine's state [then] it sends nothing to the engine and the session stays not joined (JOIN explicit, LINK-54)
// [if] the engine is not joined [then] no people rows and no lanes (control)
// [if] the B2B session runs [then] its own view wins (control: the engine read is dropped)
import assert from 'node:assert/strict';
import { after, before, beforeEach, describe, test } from 'node:test';

import { loadTypeScriptModule } from './load-typescript.mjs';

let m;
let fetched;
const originalFetch = globalThis.fetch;

before(async () => {
	m = await loadTypeScriptModule('tests/unit/fixtures/link-engine-adopt-entry.ts', {
		viteApiBase: 'http://127.0.0.1:9'
	});
	globalThis.fetch = async (request) => {
		fetched.push(`${request.method} ${new URL(request.url).pathname}`);
		return new Response(JSON.stringify({ detail: 'the adopt path must not call the engine' }), {
			status: 418
		});
	};
});
after(() => {
	m.session.stopLinkSession();
	globalThis.fetch = originalFetch;
});

beforeEach(() => {
	fetched = [];
	m.session.stopLinkSession(); // a freshly loaded page: the B2B session is not running
	m.session.linkSession.engineLink = null;
	m.peer.peerDecks.answer = null;
	m.peer.peerDecks.receivedAtMs = null;
});

function peterAnswers() {
	m.peer.peerDecks.answer = {
		machine: 'Peter',
		mirror_age_ms: 0,
		stale: false,
		master_deck: 1,
		decks: [],
		link: null
	};
	m.peer.peerDecks.receivedAtMs = performance.now();
}

describe("a reloaded page adopts the engine's joined Link (LINK-98)", () => {
	test('engine joined with one peer: you and the peer are listed and the PEER row shows', () => {
		m.session.noteEngineLink({ enabled: true, connected: true, peers: 1 });
		peterAnswers();
		const rows = m.people.currentPeopleRows(performance.now());
		assert.deepEqual(
			rows.map((r) => r.id),
			['local', 'peer']
		);
		assert.equal(rows[1].name, 'Peter');
		assert.deepEqual(
			rows.map((r) => r.turn),
			[null, null],
			'no turn is claimed until the session runs (the role is not known yet)'
		);
		assert.equal(
			m.view.linkLanesVisible(m.session.linkSession),
			true,
			'the lanes, and so the PEER row, show'
		);
		assert.equal(
			m.peoplePure.linkPanelChip(m.session.linkSession, rows).label,
			'Link on · press JOIN'
		);
		assert.equal(
			m.session.linkSession.enabled,
			false,
			'JOIN stays explicit: the B2B session is not started'
		);
		assert.deepEqual(fetched, [], 'read only: nothing was sent to the engine');
	});

	test('engine joined but its Carabiner is down: only you, lanes still show the PEER row', () => {
		m.session.noteEngineLink({ enabled: true, connected: false, peers: null });
		peterAnswers();
		assert.deepEqual(
			m.people.currentPeopleRows(performance.now()).map((r) => r.id),
			['local']
		);
		assert.equal(m.view.linkLanesVisible(m.session.linkSession), true);
	});

	test('control: the engine is not joined, so nobody is listed and no lanes show', () => {
		m.session.noteEngineLink({ enabled: false, connected: false, peers: null });
		peterAnswers();
		assert.deepEqual(m.people.currentPeopleRows(performance.now()), []);
		assert.equal(m.view.linkLanesVisible(m.session.linkSession), false);
		assert.equal(m.peoplePure.linkPanelChip(m.session.linkSession, []).label, 'off');
	});

	test('control: a running B2B session reads its own state, never the engine read', () => {
		const running = {
			...m.session.linkSession,
			enabled: true,
			connected: true,
			peers: 1,
			role: 'on_air',
			engineLink: { enabled: false, connected: false, peers: null }
		};
		const rows = m.peoplePure.linkPeopleRows({
			view: running,
			localName: 'the maintainer',
			localMaster: null,
			peer: { name: 'Peter', live: true, master: null }
		});
		assert.deepEqual(
			rows.map((r) => [r.id, r.turn?.label ?? null]),
			[
				['local', 'YOUR TURN'],
				['peer', null]
			]
		);
		assert.equal(m.view.linkLanesVisible(running), true);
	});
});
