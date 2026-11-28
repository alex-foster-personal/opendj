// requirement: LINK-80
// requirement: LINK-81
// requirement: LINK-82
// requirement: LINK-84
// requirement: LINK-85
// [if] Link is off [then] there are no faces, no dot and no people rows
// [if] one Open DJ peer is linked [then] faces read your initial (me) then theirs (them), and the chip says "linked · 2 people"
// [if] this laptop follows with a single peer [then] only the peer's row carries THEIR TURN; leading, only yours carries YOUR TURN
// [if] Link counts more peers than the paired one [then] a counted "other Link apps" row with -- fields appears
// [if] the lock state is locked / locking / no peer [then] the dot is green / amber / red and the word is in the hover
// [if] the PEER answer is stale [then] their master track reads -- and their meter row drops
import assert from 'node:assert/strict';
import { before, describe, test } from 'node:test';

import { loadTypeScriptModule } from './load-typescript.mjs';

let lp;

before(async () => {
	lp = await loadTypeScriptModule('src/lib/rb/link/link-people.ts');
});

const BASE = {
	enabled: true,
	connected: true,
	peers: 1,
	bpm: 124,
	quantum: 4,
	beat: 1,
	phase: 1,
	role: 'following',
	lockState: 'locked',
	phaseErrorMs: 1,
	offsetMs: 1,
	rttMs: 1,
	armed: null,
	lastError: null,
	roleReason: null,
	lockedDeck: 1,
	tempoNotice: null
};
const PETER = { name: 'Peter', live: true, master: { deck: 1, title: 'Talk To Me', key: '8A' } };
const input = (view, extra = {}) => ({
	view,
	localName: 'the maintainer',
	localMaster: { deck: 2, title: "Can't", key: '5A' },
	peer: PETER,
	...extra
});

describe('people rows', () => {
	test('off: nothing', () => {
		assert.deepEqual(lp.linkPeopleRows(input({ ...BASE, enabled: false })), []);
		assert.equal(lp.linkLockDot({ ...BASE, enabled: false }), null);
	});
	test('faces, chip and roles with one Open DJ peer', () => {
		const rows = lp.linkPeopleRows(input(BASE));
		assert.deepEqual(
			lp.linkFaces(rows).map((f) => [f.initial, f.kind]),
			[
				['A', 'me'],
				['P', 'them']
			]
		);
		assert.equal(lp.linkPanelChip(BASE, rows).label, 'linked · 2 people');
		assert.equal(rows[0].turn, null);
		assert.equal(rows[1].turn.label, 'THEIR TURN');
		assert.equal(rows[1].master.text, 'master D1: Talk To Me · 8A');
		const leading = lp.linkPeopleRows(input({ ...BASE, role: 'on_air' }));
		assert.equal(leading[0].turn.label, 'YOUR TURN');
		assert.equal(leading[1].turn, null);
	});
	test('other Link apps are counted, never named', () => {
		const rows = lp.linkPeopleRows(input({ ...BASE, peers: 3 }));
		assert.deepEqual(
			rows.map((r) => r.id),
			['local', 'peer', 'others']
		);
		assert.equal(rows[2].name, '2 other Link apps');
		assert.equal(rows[2].master.text, '--');
		assert.equal(rows[1].turn, null, 'with several peers the leader is unknown');
		assert.equal(lp.linkPanelChip({ ...BASE, peers: 3 }, rows).label, 'linked · 4 people');
	});
	test('no name yet shows ? and a stale peer drops its meter', () => {
		const rows = lp.linkPeopleRows(
			input(BASE, { localName: null, peer: { ...PETER, live: false } })
		);
		assert.equal(rows[0].face.initial, '?');
		assert.equal(rows[1].master.text, '--');
		assert.equal(rows[1].meter, null);
		assert.equal(lp.faceInitial('the other laptop'), '?');
	});
});

describe('lock dot', () => {
	test('green locked, amber settling, red alone, word in hover', () => {
		assert.equal(lp.linkLockDot(BASE).tone, 'ok');
		const settling = lp.linkLockDot({ ...BASE, lockState: 'locking' });
		assert.deepEqual([settling.tone, settling.word], ['warn', 'settling']);
		const alone = lp.linkLockDot({ ...BASE, peers: 0 });
		assert.deepEqual([alone.tone, alone.word], ['bad', 'alone']);
		assert.equal(lp.linkPanelChip({ ...BASE, peers: 0 }, []).label, 'not linked');
		assert.equal(lp.linkPanelChip({ ...BASE, enabled: false }, []).label, 'off');
	});
});

describe('beat meters', () => {
	const grid = [
		{ t: 1, n: 1 },
		{ t: 1.5, n: 2 },
		{ t: 2, n: 3 },
		{ t: 2.5, n: 4 },
		{ t: 3, n: 1 }
	];
	test('local beat in bar from the ANLZ grid', () => {
		assert.equal(lp.beatInBarAt(grid, 500), null);
		assert.equal(lp.beatInBarAt(grid, 1000), 0);
		assert.equal(lp.beatInBarAt(grid, 2200), 2);
		assert.equal(lp.beatInBarAt(grid, 9000), 0);
	});
	test('peer beat in bar from its fractional grid beat', () => {
		assert.equal(lp.peerBeatInBar(null, 4), null);
		assert.equal(lp.peerBeatInBar(5.7, 4), 1);
		assert.equal(lp.peerBeatInBar(-0.5, 4), 3);
	});
});
