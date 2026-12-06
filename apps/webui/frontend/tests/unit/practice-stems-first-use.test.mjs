// requirement: PERFMODE-17229
// Practice builds a deck's stems on first use, not on load (the maintainer, Sat 5 Dec 2026: "Practice
// should have reasonable memory profile"). A ready bundle with neutral controls is held BUILT in
// Gig (AUDFID-02): four stem worklets holding the decoded parts, about 500 MB per 6-minute deck
// with a four-part bundle, while the deck plays the original file.
//
// [if] Practice loads a deck whose bundle is ready and whose controls are neutral [then ⛔️ if]
//   a stem part is fetched, or the deck does not read stems ready (buttons live) on the original
// [if] Gig loads the same deck [then ⛔️ if] the stem parts are not fetched at load (control)
// [if] a Practice deck starts with a non-neutral stem mix [then ⛔️ if] its stems wait
// [if] the first stem touch lands on a waiting deck [then ⛔️ if] it throws, the touch is lost, or
//   the stems are not fetched
// [if] a plan's stem step or stem command lands on a waiting deck (AutoPlay, OJ set play) [then ⛔️ if]
//   it throws or builds the stems: the transition plays the full mix (a no-stem transition)
// [if] Gig is chosen while stems wait [then ⛔️ if] they are not built
// [if] Practice is chosen while Gig holds neutral stems built [then ⛔️ if] they are kept
import assert from 'node:assert/strict';
import { afterEach, before, beforeEach, describe, it } from 'node:test';

import { importBundledSource } from './import-bundled-source.mjs';
import { bundleTypeScriptModule, loadTypeScriptModule } from './load-typescript.mjs';

const SID = '01d4715cc1e948c32efb05c9573e22664c42bab8';
const READY_MANIFEST = {
	schema: 1,
	stable_id: SID,
	source: 'demucs',
	model: 'hdemucs_mmi',
	layout: 'demucs4',
	sample_rate_hz: 44100,
	frame_count: 11579904,
	channel_count: 2,
	parts: {
		vocals: { media_type: 'audio/mpeg' },
		drums: { media_type: 'audio/mpeg' },
		bass: { media_type: 'audio/mpeg' },
		other: { media_type: 'audio/mpeg' }
	}
};
const MIX_BUFFER = { sampleRate: 44100, length: 11579904, duration: 11579904 / 44100 };
const FAKE_CTX = { sampleRate: 44100, currentTime: 0, state: 'running' };

let bundleText;
let entry;
let fetched = [];

const json = (body) =>
	new Response(JSON.stringify(body), {
		status: 200,
		headers: { 'content-type': 'application/json' }
	});
const partRequests = () => fetched.filter((url) => url.includes(`/tracks/${SID}/stems/`));
const probeRequests = () => fetched.filter((url) => /\/tracks\/[^/]+\/stems(\?|$)/.test(url));

async function settle(predicate, what) {
	for (let i = 0; i < 400 && !predicate(); i += 1) await new Promise((r) => setImmediate(r));
	assert.ok(predicate(), `timed out waiting for ${what}`);
}

function setContext(search) {
	globalThis.location = { search };
}

describe(
	'Practice builds stems on first use; Gig still builds them at load',
	{ concurrency: false },
	() => {
		before(async () => {
			bundleText = await bundleTypeScriptModule(
				'tests/unit/fixtures/practice-stems-first-use-entry.ts',
				{
					dev: true
				}
			);
			globalThis.__musicDjToolsTestState = (value) => value;
			globalThis.__musicDjToolsTestState.snapshot = (value) =>
				value === undefined ? undefined : JSON.parse(JSON.stringify(value));
		});

		beforeEach(async () => {
			entry = await importBundledSource(bundleText, 'practice-stems-first-use-entry');
			fetched = [];
			globalThis.window = {};
			globalThis.fetch = async (input) => {
				const url = typeof input === 'string' ? input : input.url;
				fetched.push(url);
				// A part answers 500, so a build that starts fails fast and visibly (no AudioContext here).
				if (url.includes(`/tracks/${SID}/stems/`))
					return new Response('stem part', { status: 500 });
				if (url.includes(`/tracks/${SID}/stems`)) return json(READY_MANIFEST);
				return json({ items: [], next_cursor: null });
			};
			entry.deckStates[1].stable_id = SID;
		});

		afterEach(() => {
			delete globalThis.window;
			delete globalThis.location;
			entry.setStemRoutingEngineContext(null);
		});

		it('Practice probes the bundle but fetches no part; the deck reads stems ready on the original file', async () => {
			setContext('?context=practice');
			assert.equal(entry.stemsWaitForFirstUse(), true);
			await entry.upgradeDeckStemsForTest(1, SID, MIX_BUFFER);
			assert.equal(
				probeRequests().length,
				1,
				'the bundle must still be probed, so the buttons know'
			);
			assert.deepEqual(partRequests(), [], 'a Practice load must not fetch stem parts');
			const stems = entry.deckStates[1].stems;
			assert.equal(stems.status, 'ready');
			assert.equal(stems.playback, 'original');
			assert.deepEqual(stems.available_controls.sort(), [
				'bass',
				'drums',
				'instrumental',
				'other',
				'vocal'
			]);
			assert.equal(stems.alignment.frame_count, MIX_BUFFER.length);
			assert.equal(entry._deferredStemsWaiting(1), true);
		});

		it('control: Gig fetches the stem parts at load, as before', async () => {
			setContext('');
			assert.equal(entry.stemsWaitForFirstUse(), false);
			await entry.upgradeDeckStemsForTest(1, SID, MIX_BUFFER);
			assert.ok(partRequests().length > 0, 'Gig must fetch stem parts at load');
			assert.equal(entry._deferredStemsWaiting(1), false);
		});

		it('a plan stem command on a waiting deck is dropped (no-stem transition); other commands and Gig pass', async () => {
			setContext('?context=practice');
			await entry.upgradeDeckStemsForTest(1, SID, MIX_BUFFER);
			const stemGain = { type: 'stem_gain', deck: 1, stem: 'bass', value: 0 };
			assert.equal(entry.planStemCommandWaitsForFirstUse(stemGain), true);
			assert.equal(
				entry.planStemCommandWaitsForFirstUse({
					type: 'stem_mute',
					deck: 1,
					stem: 'vocal',
					muted: true
				}),
				true
			);
			assert.equal(
				entry.planStemCommandWaitsForFirstUse({ type: 'fader', deck: 1, value: 0 }),
				false
			);
			assert.equal(
				entry.planStemCommandWaitsForFirstUse({ ...stemGain, deck: 2 }),
				false,
				'deck 2 has no waiting stems'
			);
			assert.deepEqual(partRequests(), [], 'asking must not build');
			setContext('');
			entry.deckStates[1].stems = {
				...entry.deckStates[1].stems,
				controls: entry.createDefaultStemControls()
			};
			fetched = [];
			await entry.upgradeDeckStemsForTest(1, SID, MIX_BUFFER);
			assert.equal(
				entry.planStemCommandWaitsForFirstUse(stemGain),
				false,
				'Gig plays its plan stem commands'
			);
		});

		it('a Practice deck already off neutral builds its stems now', async () => {
			setContext('?context=practice');
			const controls = entry.createDefaultStemControls();
			controls.drums.muted = true;
			entry.deckStates[1].stems = { ...entry.deckStates[1].stems, controls };
			await entry.upgradeDeckStemsForTest(1, SID, MIX_BUFFER);
			assert.ok(partRequests().length > 0, 'a non-neutral mix must not wait for a touch');
			assert.equal(entry._deferredStemsWaiting(1), false);
		});

		it('first use builds the waiting stems; Gig chosen builds them too', async () => {
			setContext('?context=practice');
			await entry.upgradeDeckStemsForTest(1, SID, MIX_BUFFER);
			assert.deepEqual(partRequests(), []);
			entry.setStemRoutingEngineContext(FAKE_CTX);
			entry._useDeferredStems(1, true);
			await settle(() => partRequests().length > 0, 'the first-use part fetch');
			await settle(() => !entry._deferredStemsWaiting(1), 'the failed first-use build to settle');
			assert.equal(entry.deckStates[1].stems.status, 'error', 'a failed build says so on the deck');

			fetched = [];
			await entry.upgradeDeckStemsForTest(1, SID, MIX_BUFFER);
			assert.deepEqual(partRequests(), []);
			entry.hydrateFirstUseStems();
			await settle(() => partRequests().length > 0, 'the Gig hydration part fetch');
		});
	}
);

describe('stem controls on stems that wait for first use', () => {
	let controlsModule;
	let graph;
	before(async () => {
		controlsModule = await loadTypeScriptModule('src/lib/rb/stem-engine-controls.ts');
		graph = await loadTypeScriptModule('src/lib/rb/stem-graph.ts');
	});

	function waitingDeck() {
		const st = {
			stable_id: SID,
			stems: {
				status: 'ready',
				controls: graph.createDefaultStemControls(),
				available_controls: ['vocal', 'drums', 'bass', 'other'],
				layout: 'demucs4',
				error: null
			}
		};
		const used = [];
		const deps = {
			requireLoaded: () => ({ st, rt: { processor: { mix: true } } }),
			getChannel: () => ({}),
			heldStems: () => {
				throw new Error('a waiting deck has no held stems to ask for');
			},
			engageHeldStems: () => {
				throw new Error('a waiting deck has nothing to engage');
			},
			deferredStems: () => true,
			useDeferredStems: (deck) => used.push(deck)
		};
		return { st, deps, used };
	}

	it('a touch keeps its value on the deck and builds the stems', () => {
		const { st, deps, used } = waitingDeck();
		controlsModule.applyStemControl(1, 'drums', 'muted', true, deps);
		assert.equal(st.stems.controls.drums.muted, true, 'the touch must not be lost');
		controlsModule.applyStemControl(1, 'bass', 'gain', 0.2, deps);
		assert.equal(st.stems.controls.bass.gain, 0.2);
		controlsModule.applyStemControl(1, 'vocal', 'fx_send', 0.4, deps);
		assert.equal(st.stems.controls.vocal.fx_send, 0.4);
		assert.deepEqual(used, [1, 1, 1]);
		assert.throws(() => controlsModule.applyStemControl(1, 'drums', 'muted', 1, deps), TypeError);
	});

	it('a plan step is a no-op that builds nothing: the transition plays the full mix', () => {
		const { st, deps, used } = waitingDeck();
		const land = controlsModule.scheduleStemGain(1, 'bass', 0, 12.5, deps);
		assert.equal(land, null);
		assert.deepEqual(used, [], 'a plan step must not start a 500 MB build mid-transition');
		assert.equal(st.stems.controls.bass.gain, graph.createDefaultStemControls().bass.gain);
	});
});

describe('choosing a mode moves waiting stems', () => {
	it('choosing Gig builds waiting stems; choosing Practice releases held ones; Library does neither', async () => {
		const m = await loadTypeScriptModule('tests/unit/fixtures/practice-stems-mode-select-entry.ts');
		const calls = [];
		m.registerFirstUseStemHooks({
			hydrate: () => calls.push('hydrate'),
			release: () => calls.push('release')
		});
		m.applyAppModeSelection('library');
		assert.deepEqual(calls, []);
		m.applyAppModeSelection('performance');
		assert.deepEqual(calls, ['hydrate']);
		m.applyAppModeSelection('library-management');
		assert.deepEqual(calls, ['hydrate', 'release']);
	});
});
