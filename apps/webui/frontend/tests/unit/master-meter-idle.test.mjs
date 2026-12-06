/**
 * The master meter keeps measuring while nothing plays.
 *
 * ORIGIN (1.0.0-alpha.3 acceptance on the 8 GB test Mac, Sat 5 Dec 2026). The
 * installed-app acceptance plays a deck, pauses it, and reads the agent
 * mirror's meter as its negative control. The meter is fed by the frame loop,
 * and the frame loop stops when nothing transports, so after pause every
 * reading was STALE (8 of 8 samples) and `audio_plays` stayed UNKNOWN, as it
 * had since alpha.2: a stale level is not a measurement of silence.
 *
 * Regression lines:
 * - if the idle reading is not stamped fresh then the paused control is
 *   unmeasurable again
 * - if the idle reading publishes a value nobody measured (no analyser) then
 *   the mirror reports a level through a teardown
 * - if the frame loop's idle exit does not arm the idle meter, or the timer
 *   outlives the idle page, then the meter goes stale or the timer leaks
 *
 * [if] the meter goes stale while the page is idle with an analyser [then] fail, [else stop].
 */
import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import { before, describe, it } from 'node:test';
import { fileURLToPath } from 'node:url';

import { loadTypeScriptModule } from './load-typescript.mjs';

const ENGINE_PATH = fileURLToPath(
	new URL('../../src/lib/rb/audio-engine.svelte.ts', import.meta.url)
);

function analyserAt(level) {
	return {
		fftSize: 256,
		getFloatTimeDomainData(buf) {
			buf.fill(level);
		}
	};
}

describe('the master meter measures while nothing plays', () => {
	let report;
	let engineSource;
	before(async () => {
		report = await loadTypeScriptModule('src/lib/rb/master-silence-report.ts');
		engineSource = await readFile(ENGINE_PATH, 'utf8');
	});

	it('stamps an idle reading of a silent bus as a fresh zero', () => {
		report.resetMasterSilenceWatch();
		report.noteIdleMasterRms(analyserAt(0), 5_000);
		const state = report.masterSilenceState();
		assert.equal(state.rms, 0);
		assert.equal(state.at_ms, 5_000, 'an idle reading carries its own measurement stamp');
	});

	it('reads the real level, not a default', () => {
		report.resetMasterSilenceWatch();
		report.noteIdleMasterRms(analyserAt(0.25), 6_000);
		assert.ok(Math.abs(report.masterSilenceState().rms - 0.25) < 1e-6);
	});

	it('publishes nothing without an analyser', () => {
		report.resetMasterSilenceWatch();
		report.noteIdleMasterRms(analyserAt(0.25), 6_000);
		report.noteIdleMasterRms(null, 7_000);
		const state = report.masterSilenceState();
		assert.equal(state.rms, null);
		assert.equal(state.at_ms, null);
	});

	it('re-reads once a second while idle and stops when the frame loop measures again', async (t) => {
		t.mock.timers.enable({ apis: ['setTimeout'] });
		report.resetMasterSilenceWatch();
		let idle = analyserAt(0);
		let reads = 0;
		report.armIdleMasterMeter(() => {
			reads += 1;
			return idle;
		});
		report.armIdleMasterMeter(() => assert.fail('a second arm must not start a second timer'));
		t.mock.timers.tick(report.IDLE_METER_MS);
		t.mock.timers.tick(report.IDLE_METER_MS);
		assert.equal(reads, 2);
		assert.equal(report.masterSilenceState().rms, 0);
		idle = undefined; // the frame loop runs again, or the context closed
		t.mock.timers.tick(report.IDLE_METER_MS);
		t.mock.timers.tick(report.IDLE_METER_MS * 3);
		assert.equal(reads, 3, 'the timer ends once the page is no longer idle');
	});

	it('arms the idle meter where the frame loop stops', () => {
		const tick = engineSource.slice(engineSource.indexOf('function _tick(): void {'));
		const body = tick.slice(0, tick.indexOf('\nfunction _ensureRaf'));
		assert.match(
			body,
			/if \(anyTransport\) _rafId = requestAnimationFrame\(_tick\); else armIdleMasterMeter\(\(\) => \(_ctx !== null && _rafId === null \? _masterAnalyser : undefined\)\);/
		);
	});
});
