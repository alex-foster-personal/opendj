// [if] a rig loads a 4 s default track and a 64 s track side by side [then] each deck reports duration_ms 4000 and 64000, [else stop].
// [if] a spec has grid {bpm: 124, bar1_ms: 250} [then] /anlz beats start at 250 ms with 60000/124 ms spacing and beatTimeMs(spec, 4) equals barTimeMs(spec, 2), [else stop].
// [if] a spec gives neither seconds nor grid [then] the rig serves today's 8 beats at 120 BPM from t = 0 and 4 s of stem frames, [else stop].
/**
 * The real-engine rig's track spec (#15728): a track can give its own length
 * (`seconds`) and its own grid, and `beatTimeMs` / `barTimeMs` read the same
 * beats /anlz serves, so engine position tests can check against known times.
 */
import assert from 'node:assert/strict';
import { afterEach, before, describe, it } from 'node:test';

import {
	SAMPLE_RATE_HZ,
	barTimeMs,
	beatTimeMs,
	bundleRealEngine,
	startRealEngine
} from './real-engine-rig.mjs';

globalThis.location ??= { search: '' };

const SID_A = 'a'.repeat(40);
const SID_B = 'b'.repeat(40);
const RIG_HOST = 'https://rig.example.test';

/** @type {string} */
let bundleText;
/** @type {Awaited<ReturnType<typeof startRealEngine>> | null} */
let rig = null;

const fetchJson = async (path) => (await fetch(`${RIG_HOST}${path}`)).json();

describe(
	'real-engine rig track spec: per-track length and known grid',
	{ concurrency: false },
	() => {
		before(async () => {
			bundleText = await bundleRealEngine();
		});

		afterEach(async () => {
			if (rig === null) return;
			await rig.stop();
			assert.deepEqual(
				rig.tickFailures().map((row) => row.message),
				[],
				'the real presentation frame threw under this harness, so nothing above measured the engine'
			);
			rig = null;
		});

		// [if] a 4 s default track and a 64 s track load side by side [then] the decks report 4000 and 64000 ms, [else stop].
		it('a 4 s default track and a 64 s track report their own duration_ms', async () => {
			rig = await startRealEngine(bundleText, {
				tracks: { [SID_A]: { title: 'A' }, [SID_B]: { title: 'B', seconds: 64 } }
			});
			await rig.engine.load(1, SID_A, { stems: false });
			await rig.engine.load(2, SID_B, { stems: false });
			await rig.waitFor(
				() => rig.deck(1).stable_id === SID_A && rig.deck(2).stable_id === SID_B,
				'both decks loaded'
			);
			assert.equal(rig.deck(1).duration_ms, 4000, 'the default track no longer decodes to 4 s');
			assert.equal(rig.deck(2).duration_ms, 64000, 'a 64 s spec did not decode to 64 s');
		});

		// [if] grid {bpm: 124, bar1_ms: 250} [then] beats from 250 ms at 60000/124 ms and beat 4 is bar 2, [else stop].
		it('a {bpm, bar1_ms} grid is served from bar1_ms at 60000/bpm spacing and the helpers agree', async () => {
			const spec = { title: 'A', seconds: 16, grid: { bpm: 124, bar1_ms: 250 } };
			rig = await startRealEngine(bundleText, { tracks: { [SID_A]: spec } });
			const { beatgrid } = await fetchJson(`/tracks/${SID_A}/anlz`);
			const { beats } = beatgrid;
			assert.equal(beats[0].t * 1000, 250, 'the first beat is not at bar1_ms');
			assert.equal(beatgrid.beat_count, beats.length, 'beat_count does not match the beats served');
			for (let i = 1; i < beats.length; i += 1) {
				const gapMs = (beats[i].t - beats[i - 1].t) * 1000;
				assert.ok(
					Math.abs(gapMs - 60000 / 124) < 1e-6,
					`beat ${i} is ${gapMs} ms after the last, not 60000/124`
				);
			}
			assert.ok(beats.at(-1).t < 16, 'a beat was served past the end of the track');
			assert.deepEqual(
				beats.slice(0, 5).map((beat) => beat.n),
				[1, 2, 3, 4, 1],
				'beats are not counted in bars of 4'
			);
			assert.equal(
				beatTimeMs(spec, 4),
				barTimeMs(spec, 2),
				'beat index 4 (0-based) is not bar 2 (1-based)'
			);
			assert.equal(barTimeMs(spec, 1), 250, 'bar 1 does not start at bar1_ms');
			assert.equal(
				beatTimeMs(spec, 1),
				beats[1].t * 1000,
				'beatTimeMs does not read the beats /anlz serves'
			);
		});

		// [if] neither seconds nor grid [then] exactly today's shape, [else stop].
		it("a spec with neither seconds nor grid serves today's 8 beats at 120 BPM and 4 s of stem frames", async () => {
			rig = await startRealEngine(bundleText, { tracks: { [SID_A]: { title: 'A' } } });
			const { beatgrid } = await fetchJson(`/tracks/${SID_A}/anlz`);
			assert.deepEqual(
				beatgrid.beats,
				Array.from({ length: 8 }, (_unused, i) => ({ n: (i % 4) + 1, bpm: 120, t: i * 0.5 })),
				'the default grid changed shape'
			);
			const manifest = await fetchJson(`/tracks/${SID_A}/stems`);
			assert.equal(
				manifest.frame_count,
				4 * SAMPLE_RATE_HZ,
				'the default stem manifest is no longer 4 s of frames'
			);
			const audio = await (await fetch(`${RIG_HOST}/tracks/${SID_A}/audio`)).arrayBuffer();
			assert.equal(
				audio.byteLength,
				4 * SAMPLE_RATE_HZ * 4,
				'the default audio body is no longer 4 s of frames'
			);
		});

		// [if] explicit beats [then] served verbatim and read by beatTimeMs / barTimeMs, [else stop].
		it('explicit beats are served verbatim and read by the helpers', async () => {
			const beats = [
				{ n: 1, bpm: 100, t: 0.1 },
				{ n: 2, bpm: 100, t: 0.7 },
				{ n: 1, bpm: 110, t: 1.3 }
			];
			const spec = { title: 'A', grid: { beats } };
			rig = await startRealEngine(bundleText, { tracks: { [SID_A]: spec } });
			const { beatgrid } = await fetchJson(`/tracks/${SID_A}/anlz`);
			assert.deepEqual(beatgrid.beats, beats, 'explicit beats were not served verbatim');
			assert.equal(beatTimeMs(spec, 1), 700);
			assert.equal(barTimeMs(spec, 2), 1300, 'bar 2 is not the second downbeat');
		});

		// [if] a bad spec or an out-of-range index [then] the rig throws naming itself, [else stop].
		it('a bad spec fails at rig start and an out-of-range index throws', async () => {
			for (const bad of [
				{ grid: 'sometimes' },
				{ grid: { bpm: 0 } },
				{ grid: { beats: [] } },
				{ seconds: 0 },
				{ seconds: -1 }
			]) {
				await assert.rejects(
					startRealEngine(bundleText, { tracks: { [SID_A]: { title: 'A', ...bad } } }),
					/real-engine-rig/,
					`a bad spec ${JSON.stringify(bad)} did not fail at rig start`
				);
			}
			const spec = { title: 'A' };
			assert.throws(
				() => beatTimeMs(spec, 8),
				/real-engine-rig/,
				'a beat past the last did not throw'
			);
			assert.throws(
				() => barTimeMs(spec, 0),
				/real-engine-rig/,
				'bar 0 (bars are 1-based) did not throw'
			);
			assert.throws(
				() => beatTimeMs({ title: 'A', grid: 'none' }, 0),
				/real-engine-rig/,
				'a gridless track has no beat 0'
			);
		});
	}
);
