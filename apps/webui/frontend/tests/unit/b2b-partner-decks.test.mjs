// requirement: B2BBOOTH-16134b
// [if] the partner's committed load is the last load on a deck [then] that deck is the partner's, named
// [if] this laptop loads over a partner deck [then] that deck is no longer the partner's
// [if] the booth ends [then] no deck is the partner's
// [if] a play, cue or grab by the partner follows MY load [then] the deck stays mine (only a load moves it)
// [if] no side is known (booth off) [then] no deck is the partner's
import assert from 'node:assert/strict';
import { before, test } from 'node:test';

import { loadTypeScriptModule } from './load-typescript.mjs';

let partner;
before(async () => {
	partner = await loadTypeScriptModule('src/lib/rb/link/partner-decks.ts');
});

const track = (title) => ({
	sha256: 'a'.repeat(64),
	bytes: 1,
	title,
	artist: 'x',
	bpm: 124,
	key: '8A',
	duration_s: 200,
	owner_track_id: 't'
});
const load = (seq, by, deck, title) => ({
	seq,
	by,
	pid: null,
	op: { op: 'load', deck, track: track(title) }
});

test('the partner load is the partner deck, mine are not', () => {
	const ops = [load(1, 'inviter', 1, 'Mine'), load(2, 'joiner', 3, 'Theirs')];
	assert.deepEqual(partner.partnerDecksFromLog(ops, 'inviter', 'Steve'), {
		1: null,
		2: null,
		3: { name: 'Steve' },
		4: null
	});
	assert.deepEqual(partner.partnerDecksFromLog(ops, 'joiner', 'the maintainer'), {
		1: { name: 'the maintainer' },
		2: null,
		3: null,
		4: null
	});
});

test('my load over a partner deck takes it back', () => {
	const ops = [load(1, 'joiner', 2, 'Theirs'), load(2, 'inviter', 2, 'Mine')];
	assert.equal(partner.partnerDecksFromLog(ops, 'inviter', 'Steve')[2], null);
});

test('only a load moves ownership', () => {
	const ops = [
		load(1, 'inviter', 1, 'Mine'),
		{ seq: 2, by: 'joiner', pid: null, op: { op: 'play', deck: 1, at_link_us: 1, pos_frames: 0 } }
	];
	assert.equal(partner.partnerDecksFromLog(ops, 'inviter', 'Steve')[1], null);
});

test('the end op clears every deck', () => {
	const ops = [
		load(1, 'joiner', 4, 'Theirs'),
		{ seq: 2, by: 'inviter', pid: null, op: { op: 'end' } }
	];
	assert.deepEqual(partner.partnerDecksFromLog(ops, 'inviter', 'Steve'), {
		1: null,
		2: null,
		3: null,
		4: null
	});
});

test('no side, no partner deck', () => {
	assert.deepEqual(partner.partnerDecksFromLog([load(1, 'joiner', 1, 'T')], null, 'Steve'), {
		1: null,
		2: null,
		3: null,
		4: null
	});
});

test('a partner name is required, never invented', () => {
	assert.throws(() => partner.partnerDecksFromLog([], 'inviter', ''), /partner name/);
});
