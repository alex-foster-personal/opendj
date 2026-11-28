/**
 * OJ3: take me there. One parser for the place (bus order, OJ tool result, reply button) and one
 * runner that moves the screen from any mode.
 *
 * [if] a place is parsed loosely, a jump starts from the wrong mode, or a gone target moves the
 * screen [then] OJ takes the DJ somewhere wrong, [else stop].
 */
import assert from 'node:assert/strict';
import { before, test } from 'node:test';

import { loadTypeScriptModule } from './load-typescript.mjs';

let jump;

before(async () => {
	jump = await loadTypeScriptModule('src/lib/assistant/oj-jump.ts');
});

/** Fake deps that record every move; `exists` answers from a set of known ids. */
function recorder(pathname, known = new Set(['pl-1', 'pl-1#3', 'oj-001'])) {
	const calls = [];
	let path = pathname;
	return {
		calls,
		deps: {
			pathname: () => path,
			openMode: async (mode) => {
				calls.push(['mode', mode]);
				path = {
					performance: '/performance',
					library: '/',
					'library-management': '/performance?context=practice',
					'music-player': '/music-player'
				}[mode];
			},
			navigate: async (href) => {
				calls.push(['navigate', href]);
				path = href;
			},
			selectPlaylist: async (id) => calls.push(['playlist', id]),
			selectSet: (playlistId, setId) => calls.push(['set', playlistId, setId]),
			openTrackInfo: (id) => calls.push(['track_info', id]),
			openDeckInfo: (deck) => calls.push(['deck_info', deck]),
			openSkills: (skill) => calls.push(['skills', skill]),
			exists: async (target) => {
				if (target.place === 'playlist') return known.has(target.playlist_id);
				if (target.place === 'set') return known.has(`${target.playlist_id}#${target.set_id}`);
				if (target.place === 'track') return known.has(target.stable_id);
				return true;
			}
		}
	};
}

test('parse accepts each place with exactly its keys', () => {
	assert.deepEqual(jump.parseOjJumpTarget({ place: 'playlist', playlist_id: 'pl-1' }), {
		place: 'playlist',
		playlist_id: 'pl-1'
	});
	assert.deepEqual(jump.parseOjJumpTarget({ place: 'set', playlist_id: 'pl-1', set_id: 3 }), {
		place: 'set',
		playlist_id: 'pl-1',
		set_id: 3
	});
	assert.deepEqual(jump.parseOjJumpTarget({ place: 'deck', deck: 2 }), { place: 'deck', deck: 2 });
	assert.deepEqual(jump.parseOjJumpTarget({ place: 'mode', mode: 'library' }), {
		place: 'mode',
		mode: 'library'
	});
	// The tool result carries a name for the label; parsing keeps only the place keys.
	assert.deepEqual(
		jump.parseOjJumpTarget(
			{ place: 'track', stable_id: 'oj-001', name: 'Night Drive' },
			{ ignore: ['name'] }
		),
		{
			place: 'track',
			stable_id: 'oj-001'
		}
	);
});

test('parse refuses an unknown place, a missing key, an extra key and a bad value', () => {
	for (const bad of [
		{},
		{ place: 'screen' },
		{ place: 'playlist' },
		{ place: 'set', playlist_id: 'pl-1' },
		{ place: 'deck', deck: 5 },
		{ place: 'mode', mode: 'gig' },
		{ place: 'mode', mode: 'library', deck: 1 },
		{ place: 'track', stable_id: '' }
	]) {
		assert.throws(() => jump.parseOjJumpTarget(bad), TypeError, JSON.stringify(bad));
	}
});

test('a playlist opens in the browser where one is on screen, else in Library mode first', async () => {
	const gig = recorder('/performance');
	assert.deepEqual(await jump.runOjJump({ place: 'playlist', playlist_id: 'pl-1' }, gig.deps), {
		ok: true
	});
	assert.deepEqual(gig.calls, [['playlist', 'pl-1']]);

	const prep = recorder('/prep');
	await jump.runOjJump({ place: 'playlist', playlist_id: 'pl-1' }, prep.deps);
	assert.deepEqual(prep.calls, [
		['mode', 'library'],
		['playlist', 'pl-1']
	]);

	// PERFMODE-16456: Practice is the Gig surface, browser included, so it stays put.
	const practice = recorder('/performance?context=practice');
	await jump.runOjJump({ place: 'playlist', playlist_id: 'pl-1' }, practice.deps);
	assert.deepEqual(practice.calls, [['playlist', 'pl-1']]);
	await jump.runOjJump({ place: 'deck', deck: 2 }, practice.deps);
	assert.deepEqual(
		practice.calls.at(-1),
		['deck_info', 2],
		'a deck jump from Practice must not bounce to Gig'
	);
	assert.equal(practice.calls.filter((c) => c[0] === 'mode').length, 0);
});

test('a set opens its playlist and then asks for its tab', async () => {
	const lib = recorder('/');
	await jump.runOjJump({ place: 'set', playlist_id: 'pl-1', set_id: 3 }, lib.deps);
	assert.deepEqual(lib.calls, [
		['playlist', 'pl-1'],
		['set', 'pl-1', 3]
	]);
});

test('a track opens track info on Gig and the track page elsewhere', async () => {
	const gig = recorder('/performance');
	await jump.runOjJump({ place: 'track', stable_id: 'oj-001' }, gig.deps);
	assert.deepEqual(gig.calls, [['track_info', 'oj-001']]);
	const lib = recorder('/');
	await jump.runOjJump({ place: 'track', stable_id: 'oj-001' }, lib.deps);
	assert.deepEqual(lib.calls, [['navigate', '/track/oj-001']]);
});

test('a deck goes to Gig first, then that deck', async () => {
	const lib = recorder('/');
	await jump.runOjJump({ place: 'deck', deck: 2 }, lib.deps);
	assert.deepEqual(lib.calls, [
		['mode', 'performance'],
		['deck_info', 2]
	]);
	const gig = recorder('/performance');
	await jump.runOjJump({ place: 'deck', deck: 2 }, gig.deps);
	assert.deepEqual(gig.calls, [['deck_info', 2]]);
});

test('a mode jump opens that mode, and is a no-op when already there', async () => {
	const gig = recorder('/performance');
	await jump.runOjJump({ place: 'mode', mode: 'library' }, gig.deps);
	assert.deepEqual(gig.calls, [['mode', 'library']]);
	const lib = recorder('/');
	assert.deepEqual(await jump.runOjJump({ place: 'mode', mode: 'library' }, lib.deps), {
		ok: true
	});
	assert.deepEqual(lib.calls, []);
});

test('the skill editor opens on one skill or on its list, from any mode', async () => {
	assert.deepEqual(jump.parseOjJumpTarget({ place: 'skills' }), { place: 'skills' });
	assert.deepEqual(jump.parseOjJumpTarget({ place: 'skills', skill: 'build-a-set' }), {
		place: 'skills',
		skill: 'build-a-set'
	});
	assert.throws(() => jump.parseOjJumpTarget({ place: 'skills', skill: '' }), TypeError);
	assert.throws(() => jump.parseOjJumpTarget({ place: 'skills', mode: 'library' }), TypeError);
	const { calls, deps } = recorder('/performance');
	assert.deepEqual(await jump.runOjJump({ place: 'skills', skill: 'build-a-set' }, deps), {
		ok: true
	});
	assert.deepEqual(await jump.runOjJump({ place: 'skills' }, deps), { ok: true });
	assert.deepEqual(calls, [
		['skills', 'build-a-set'],
		['skills', null]
	]);
});

test('a target that is gone says so plainly and moves nothing', async () => {
	for (const [target, words] of [
		[{ place: 'playlist', playlist_id: 'gone' }, 'That playlist is gone.'],
		[{ place: 'set', playlist_id: 'pl-1', set_id: 9 }, 'That set is gone.'],
		[{ place: 'track', stable_id: 'gone' }, 'That track is gone.']
	]) {
		const gig = recorder('/performance');
		assert.deepEqual(await jump.runOjJump(target, gig.deps), {
			ok: false,
			reason: 'gone',
			message: words
		});
		assert.deepEqual(gig.calls, []);
	}
});

test('a move that throws comes back failed with its message, never thrown', async () => {
	const gig = recorder('/performance');
	gig.deps.selectPlaylist = async () => {
		throw new Error('no browser on screen');
	};
	assert.deepEqual(await jump.runOjJump({ place: 'playlist', playlist_id: 'pl-1' }, gig.deps), {
		ok: false,
		reason: 'failed',
		message: 'no browser on screen'
	});
});

test('view_open tool results: a jumped place moves, an offered one does not', () => {
	const call = { id: 'c1', name: 'view_open', arguments: {} };
	const ok = { place: { place: 'mode', mode: 'library' }, jumped: true };
	assert.deepEqual(jump.jumpFromToolResult(call, ok), { place: 'mode', mode: 'library' });
	assert.equal(jump.jumpFromToolResult(call, { ...ok, jumped: false, reason: 'x' }), null);
	assert.equal(jump.jumpFromToolResult({ ...call, name: 'view_skin' }, ok), null);
});

test('the view_open card reads as plain words, mode names as the mode picker says them', async () => {
	const labels = await loadTypeScriptModule('src/lib/assistant/agent-labels.ts');
	const names = { 'pl-1': 'Warm Up' };
	assert.equal(
		labels.toolLabel('view_open', { place: 'mode', mode: 'library-management' }, {}),
		'Go to Practice'
	);
	assert.equal(labels.toolLabel('view_open', { place: 'deck', deck: 2 }, {}), 'Go to deck 2');
	assert.match(
		labels.toolLabel('view_open', { place: 'playlist', playlist_id: 'pl-1' }, names),
		/^Open .*Warm Up/
	);
});
