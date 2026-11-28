// requirement: B2BDECKS-01
// requirement: B2BDECKS-03
// requirement: LINK-107
// [if] a partner deck is ON AIR [then] the card says it is their laptop, and for the demo partner that it is not heard
// [if] the partner answers with two loaded decks [then] THEIR DECKS shows one card per deck with title, artist, BPM, key, position, PLAYING/PAUSED, MASTER and ON AIR, plus EQ, filter, fader, side, crossfader and FX
// requirement: LINKROLE-02
// [if] the engine verdict, carried forward, passes the engine limit (3 s) [then] the tab says stale, never live, and the playhead is frozen at the sample
// [if] the partner stops answering [then] the tab says offline and keeps the last decks dimmed; with no answer ever [then] no cards
// [if] no peer is set [then] the tab says not paired and shows no cards
// [if] an older partner sends no mix [then] every mix value is a dash titled not reported, never a flat default
// [if] the component renders [then] every numeric readout carries a hover title
//
// The fixture is what the real Python shaper emits (tests/webui/test_b2b_their_decks.py
// regenerates it and fails on drift), so no field here is invented.
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { before, describe, test } from 'node:test';

import { loadTypeScriptModule } from './load-typescript.mjs';
import { loadSvelteSsrModule } from './load-svelte-ssr.mjs';
import { loadRuneModule } from './load-rune-module.mjs';

const FIXTURE = JSON.parse(
	readFileSync(new URL('./fixtures/their-decks-peer-answer.json', import.meta.url), 'utf8')
);
const SAMPLE_MS = 10_000;

let td;
let ssr;

before(async () => {
	td = await loadTypeScriptModule('src/lib/rb/link/their-decks.ts');
	ssr = await loadSvelteSsrModule(
		[
			"export { default as TheirDecks } from '$lib/components/rb/link/TheirDecks.svelte';",
			"export { peerDecks } from '$lib/rb/link/b2b-peer.svelte';",
			"export { render } from 'svelte/server';"
		].join('\n')
	);
});

function store(overrides = {}) {
	return {
		reason: null,
		message: null,
		peerUrl: FIXTURE.peer_url,
		answer: structuredClone(FIXTURE.peer),
		receivedAtMs: SAMPLE_MS,
		rttMs: FIXTURE.rtt_ms,
		liveness: structuredClone(FIXTURE.liveness),
		livenessAtMs: SAMPLE_MS,
		...overrides
	};
}

describe('theirDecksView from the real stream format', () => {
	test('live: one card per loaded deck with track, transport, flags and mix', () => {
		const view = td.theirDecksView(store(), SAMPLE_MS + 250, 'Peter');
		assert.equal(view.state, 'live');
		assert.equal(view.live, true);
		assert.deepEqual(
			view.cards.map((c) => [c.deck, c.title, c.artist, c.playing, c.isMaster]),
			[
				[1, 'Night Drive', 'Peter K', true, true],
				[2, 'Second Wind', 'Mara', false, false]
			]
		);
		const [one, two] = view.cards;
		// Deck 1: fader 0.9 on side A with the crossfader at 0.3 -> audible; deck 2: fader down -> not.
		assert.equal(one.onAir.onAir, true);
		assert.equal(two.onAir.onAir, false);
		// LINK-107: whose output it is, never a bare ON AIR.
		assert.equal(one.onAir.label, 'ON AIR (THEIR LAPTOP)');
		const demoAnswer = { ...structuredClone(FIXTURE.peer), demo: true };
		assert.equal(
			td.theirDecksView(store({ answer: demoAnswer }), SAMPLE_MS + 250, 'Demo DJ').cards[0].onAir
				.label,
			'ON AIR (DEMO, NOT HEARD)'
		);
		assert.equal(one.bpm.text, '125.0');
		assert.equal(one.key.text, '8A');
		// 95.252 s sampled, playing at 125/124, 250 ms later -> 1:35.
		assert.equal(one.elapsed.text, '1:35');
		assert.equal(two.elapsed.text, '0:32');
		assert.equal(one.remaining.text, '-4:36');
		assert.ok(one.progress > 0.25 && one.progress < 0.26, `progress ${one.progress}`);
		assert.deepEqual(
			one.mix.eq.map((b) => [b.band, b.known, Number(b.offset.toFixed(2))]),
			[
				['high', true, 0.24],
				['mid', true, 0],
				['low', true, -0.8]
			]
		);
		assert.equal(one.mix.filter.side, 'off');
		assert.equal(two.mix.filter.side, 'hp');
		assert.equal(one.mix.fader.frac, 0.9);
		assert.equal(two.mix.fader.frac, 0);
		assert.equal(one.assign.text, 'A');
		assert.equal(two.assign.text, 'B');
		assert.equal(view.crossfader.known, true);
		assert.equal(view.crossfader.frac, 0.3);
		assert.deepEqual(
			view.fx.chips.map((c) => [c.name, c.on]),
			[['echo', true]]
		);
		assert.equal(view.role.text, 'LEADS');
		assert.equal(view.speakers.text, 'SPEAKERS ON');
		const off = td.theirDecksView(
			store({
				answer: {
					...structuredClone(FIXTURE.peer),
					room: { speakers_on: false, room_path: 'room_only' }
				}
			}),
			SAMPLE_MS,
			'Peter'
		);
		assert.equal(off.speakers.text, 'SPEAKERS OFF');
		assert.equal(one.artworkPath, '/api/v1/b2b/peer/artwork/1?track=sid-their-1');
	});

	test('age is the partner mirror age plus the time since the answer arrived', () => {
		const view = td.theirDecksView(store(), SAMPLE_MS + 250, 'Peter');
		assert.equal(td.peerStateAgeMs(store(), SAMPLE_MS + 250), 500);
		assert.equal(view.age.text, '0.5 s');
		assert.match(view.age.title, /250 ms before their engine answered/);
		assert.equal(td.peerStateAgeMs(store({ answer: null, receivedAtMs: null }), SAMPLE_MS), null);
	});

	test('stale: past the engine limit is never live and the playhead freezes at the sample', () => {
		const at = td.theirDecksView(store(), SAMPLE_MS, 'Peter');
		const late = td.theirDecksView(store(), SAMPLE_MS + 2800, 'Peter'); // 250 ms + 2.8 s > 3 s
		assert.equal(late.state, 'stale');
		assert.equal(late.live, false);
		assert.equal(late.cards.length, 2, 'the last decks stay, dimmed');
		assert.equal(late.cards[0].elapsed.text, at.cards[0].elapsed.text);
		// Control: while live the same deck does advance.
		const live = td.theirDecksView(store(), SAMPLE_MS + 1900, 'Peter');
		assert.notEqual(live.cards[0].elapsed.text, at.cards[0].elapsed.text);
	});

	test('the engine verdict alone makes it stale', () => {
		const liveness = { ...structuredClone(FIXTURE.liveness), live: false };
		assert.equal(td.theirDecksView(store({ liveness }), SAMPLE_MS, 'Peter').state, 'stale');
	});

	test('offline keeps the last decks dimmed; offline with no answer has no cards', () => {
		const down = td.theirDecksView(
			store({ reason: 'unreachable', message: 'ConnectError' }),
			SAMPLE_MS + 100,
			'Peter'
		);
		assert.equal(down.state, 'offline');
		assert.equal(down.live, false);
		assert.equal(down.cards.length, 2);
		assert.match(down.headline, /^Peter is offline/);
		assert.match(down.headlineTitle, /ConnectError/);
		assert.match(down.headlineTitle, /Peer URL: http:\/\/127\.0\.0\.1:17711/);
		assert.doesNotMatch(down.headline, /http|ConnectError/, 'raw error and URL only in the title');
		for (const reason of ['peer_refused', 'peer_error', 'no_page']) {
			assert.equal(
				td.theirDecksView(store({ reason }), SAMPLE_MS, 'Peter').state,
				'offline',
				reason
			);
		}
		const never = td.theirDecksView(
			store({ reason: 'unreachable', answer: null, receivedAtMs: null }),
			SAMPLE_MS,
			'Peter'
		);
		assert.equal(never.cards.length, 0);
		assert.equal(never.age.text, '--');
	});

	test('not paired and flag off show no cards, waiting has none either', () => {
		const unpaired = td.theirDecksView(
			store({ reason: 'no_peer_url', answer: null, receivedAtMs: null }),
			SAMPLE_MS,
			'the other laptop'
		);
		assert.equal(unpaired.state, 'not_paired');
		assert.equal(unpaired.cards.length, 0);
		assert.match(unpaired.headline, /Not paired/);
		assert.equal(unpaired.crossfader, null);
		assert.equal(td.theirDecksView(store({ reason: 'flag_off' }), SAMPLE_MS, 'x').cards.length, 0);
		const waiting = td.theirDecksView(
			store({ reason: 'not_started', answer: null, receivedAtMs: null }),
			SAMPLE_MS,
			'Peter'
		);
		assert.equal(waiting.state, 'waiting');
		assert.equal(waiting.cards.length, 0);
	});

	test('no deck loaded is empty, not live cards', () => {
		const answer = { ...structuredClone(FIXTURE.peer), decks: [] };
		const view = td.theirDecksView(store({ answer }), SAMPLE_MS, 'Peter');
		assert.equal(view.state, 'empty');
		assert.equal(view.cards.length, 0);
		assert.match(view.headline, /no track loaded/);
	});

	test('an older peer without the mix gets dashes titled not reported, never defaults', () => {
		const answer = structuredClone(FIXTURE.peer);
		delete answer.crossfader;
		delete answer.master_fx;
		delete answer.link;
		delete answer.room;
		for (const d of answer.decks)
			for (const k of [
				'eq',
				'filter',
				'fader',
				'crossfader_assign',
				'stem_eq_mode',
				'level',
				'on_air',
				'on_air_reason'
			])
				delete d[k];
		const view = td.theirDecksView(store({ answer }), SAMPLE_MS, 'Peter');
		const card = view.cards[0];
		assert.ok(card.mix.eq.every((b) => !b.known && /not reported by peer/.test(b.title)));
		assert.equal(card.mix.fader.known, false);
		assert.equal(card.assign.text, '--');
		assert.equal(card.onAir.onAir, null, 'ON AIR is unknown, never guessed');
		assert.equal(view.crossfader.known, false);
		assert.equal(view.fx.known, false);
		assert.equal(view.role, null);
		assert.equal(view.speakers.text, 'SPEAKERS --');
		assert.match(view.speakers.title, /not reported by peer/);
	});
});

describe('TheirDecks.svelte rendered', () => {
	function seed(overrides) {
		Object.assign(
			ssr.peerDecks,
			store({ receivedAtMs: performance.now(), livenessAtMs: performance.now(), ...overrides })
		);
	}

	test('live render shows both decks, their flags and mix, with a title on every number', () => {
		seed({});
		const html = ssr.render(ssr.TheirDecks).body;
		assert.match(html, /data-state="live"/);
		assert.equal((html.match(/data-testid="their-deck"/g) ?? []).length, 2);
		assert.match(html, /Night Drive/);
		assert.match(html, /Second Wind/);
		assert.match(html, />MASTER</);
		assert.match(html, />ON AIR \(THEIR LAPTOP\)</, 'LINK-107: whose output it is');
		assert.match(html, />OFF AIR</);
		assert.match(html, />PLAYING</);
		assert.match(html, />PAUSED</);
		assert.match(html, />LEADS</);
		assert.doesNotMatch(html, /ON AIR LAPTOP/);
		assert.match(html, />SPEAKERS ON</);
		assert.match(html, />echo</);
		assert.match(html, /src="[^"]*\/api\/v1\/b2b\/peer\/artwork\/1\?track=sid-their-1"/);
		// Repo rule: numeric readouts carry a hover title. Every span with class "num" has one.
		const nums = html.match(/<span[^>]*class="[^"]*\bnum\b[^"]*"[^>]*>/g) ?? [];
		assert.ok(nums.length >= 9, `expected the age plus 4 numbers per deck, got ${nums.length}`);
		for (const tag of nums) assert.match(tag, /title="[^"]+"/, tag);
	});

	test('offline render names it and dims the last decks; not paired renders no deck', () => {
		seed({ reason: 'unreachable', message: 'ConnectError' });
		const down = ssr.render(ssr.TheirDecks).body;
		assert.match(down, /data-state="offline"/);
		assert.match(down, />OFFLINE</);
		assert.doesNotMatch(down, /class="their-decks[^"]*\blive\b/);
		assert.equal((down.match(/data-testid="their-deck"/g) ?? []).length, 2);
		seed({ reason: 'no_peer_url', answer: null, receivedAtMs: null });
		const unpaired = ssr.render(ssr.TheirDecks).body;
		assert.match(unpaired, /data-state="not_paired"/);
		assert.match(unpaired, />NOT PAIRED</);
		assert.match(unpaired, /Not paired/);
		assert.equal((unpaired.match(/data-testid="their-deck"/g) ?? []).length, 0);
	});
});

describe('the THEIR DECKS tab and the shared PEER poll', () => {
	test('the decks tab parses and is remembered like the other two, never a default', async () => {
		const tabs = await loadTypeScriptModule('src/lib/components/rb/link/link-tabs.ts');
		assert.equal(tabs.parseTab('decks'), 'decks');
		assert.equal(tabs.defaultTab({ paired: true, inSession: true }, 'decks'), 'b2b');
		assert.equal(tabs.defaultTab({ paired: false, inSession: false }, 'decks'), 'decks');
	});

	test('closing the tab does not stop the PEER row poll: polling ends with the last reader', async () => {
		const mod = await loadRuneModule(
			"export { startPeerPolling, peerDecks } from '$lib/rb/link/b2b-peer.svelte';\nexport { readPeerMirror } from '$lib/rb/link/b2b-peer-registry';"
		);
		const realFetch = globalThis.fetch;
		let calls = 0;
		// The only network seam in this module; the body is the real stream-format fixture.
		globalThis.fetch = async () => {
			calls += 1;
			return new Response(
				JSON.stringify({
					...FIXTURE,
					peer: {
						...FIXTURE.peer,
						decks: FIXTURE.peer.decks.map((d) => ({ ...d, overview_hash: 'h' }))
					}
				}),
				{ status: 200 }
			);
		};
		const wait = (ms) => new Promise((r) => setTimeout(r, ms));
		try {
			const stopRow = mod.startPeerPolling();
			const stopTab = mod.startPeerPolling();
			await wait(50);
			stopTab();
			stopTab(); // a double stop must not count twice
			const before = calls;
			await wait(800);
			assert.ok(
				calls > before,
				`the row's poll stopped with the tab (calls ${before} -> ${calls})`
			);
			assert.notEqual(
				mod.readPeerMirror().reason_text,
				'The PEER row is not mounted (Link is off on this laptop).'
			);
			stopRow();
			await wait(50);
			const after = calls;
			await wait(800);
			assert.equal(calls, after, 'polling must end with the last reader');
			assert.match(String(mod.readPeerMirror().reason_text), /not mounted/);
		} finally {
			globalThis.fetch = realFetch;
		}
	});
});

// requirement: LINKCLOCK-02
// [if] the partner's audio clock is off speed, being rebuilt or failed [then] THEIR DECKS names it with the reason on hover [else drift with no reason]
// [if] it is healthy, unmeasured or not reported [then] no notice
describe('LINKCLOCK-02: the partner audio clock notice', () => {
	test('off speed, rebuilding and failed are named; healthy, unmeasured and absent are not', () => {
		const clock = (state, recovery_step = null) => ({
			state,
			recovery_step,
			reason: 'clock at 49.8%'
		});
		assert.equal(
			td.peerClockNotice(clock('recovering', 'rebuild'), 'Peter').text,
			'THEIR CLOCK REBUILDING'
		);
		assert.match(
			td.peerClockNotice(clock('recovering', 'rebuild'), 'Peter').title,
			/being rebuilt \(rebuild\): clock at 49\.8%/
		);
		assert.equal(td.peerClockNotice(clock('mispaced'), 'Peter').text, 'THEIR CLOCK OFF');
		assert.equal(td.peerClockNotice(clock('failed'), 'Peter').text, 'THEIR CLOCK FAILED');
		for (const quiet of [clock('healthy'), clock('unmeasured'), null, undefined])
			assert.equal(td.peerClockNotice(quiet, 'Peter'), null);
	});

	test('the view carries it from the answer', () => {
		const answer = {
			...structuredClone(FIXTURE.peer),
			audio_clock: { state: 'recovering', recovery_step: null, reason: 'rebuilding' }
		};
		assert.equal(
			td.theirDecksView(store({ answer }), SAMPLE_MS, 'Peter').clock.text,
			'THEIR CLOCK REBUILDING'
		);
		assert.equal(
			td.theirDecksView(store(), SAMPLE_MS, 'Peter').clock,
			null,
			'control: the fixture partner is not reporting trouble'
		);
	});
});

// requirement: LINKBUILD-01
// [if] this engine says the partner runs different Link rules, or does not state them [then] THEIR DECKS warns with the engine's message [else two rule sets in silence]
// [if] the rules match (a commit difference alone included) or no verdict was sent [then] no notice
describe('LINKBUILD-01: the partner build notice', () => {
	const stamp = (link_rules, git_sha = 'abc1234') => ({
		link_rules,
		git_sha,
		app_version: '1.0.0'
	});
	const verdict = (v, theirs = stamp(1)) => ({
		verdict: v,
		message: `engine says ${v}`,
		ours: stamp(1),
		theirs
	});

	test('different rules and an unstated build warn; same, a commit difference and no verdict do not', () => {
		const rules = td.peerBuildNotice(verdict('different_rules', stamp(2)), 'Peter');
		assert.equal(rules.text, 'RULES DIFFER');
		assert.match(
			rules.title,
			/engine says different_rules/,
			'the engine message, never a page-made one'
		);
		assert.equal(td.peerBuildNotice(verdict('unknown', null), 'Peter').text, 'THEIR BUILD OLDER');
		for (const quiet of [
			verdict('same'),
			verdict('different_build', stamp(1, 'def5678')),
			null,
			undefined
		]) {
			assert.equal(td.peerBuildNotice(quiet, 'Peter'), null);
		}
	});

	test('the view carries the store verdict', () => {
		assert.equal(
			td.theirDecksView(
				store({ peerBuild: verdict('different_rules', stamp(2)) }),
				SAMPLE_MS,
				'Peter'
			).build.text,
			'RULES DIFFER'
		);
		assert.equal(
			td.theirDecksView(store(), SAMPLE_MS, 'Peter').build,
			null,
			'control: the fixture store has no verdict'
		);
	});

	test('the PEER poll stores the engine verdict from the answer, and an older engine leaves none', async () => {
		const mod = await loadRuneModule(
			"export { startPeerPolling, peerDecks } from '$lib/rb/link/b2b-peer.svelte';"
		);
		const realFetch = globalThis.fetch;
		let body = { ...FIXTURE, peer_build: verdict('different_rules', stamp(2)) };
		// The only network seam in this module; the body is the real stream-format fixture.
		globalThis.fetch = async () => new Response(JSON.stringify(body), { status: 200 });
		const wait = (ms) => new Promise((r) => setTimeout(r, ms));
		const stop = mod.startPeerPolling();
		try {
			await wait(50);
			assert.equal(mod.peerDecks.peerBuild?.verdict, 'different_rules');
			const { peer_build: _verdict, ...olderEngine } = FIXTURE;
			body = olderEngine;
			const deadline = Date.now() + 3000;
			while (mod.peerDecks.peerBuild !== null && Date.now() < deadline) await wait(50);
			assert.equal(
				mod.peerDecks.peerBuild,
				null,
				'an answer with no verdict clears it, never keeps a stale one'
			);
		} finally {
			stop(); // a failed assert must not leave the poll timer holding the process open
			globalThis.fetch = realFetch;
		}
	});
});
