/**
 * @pytest.mark.requirement DECKCTL-16072
 * Issue #9768: rekordbox's Auto Cue Level for the deck AU button.
 *
 * [if] the setting lacks MEMORY or any of -36..-78 dB in 6 dB steps [then] fail
 * [if] the default is not MEMORY, which is today's AU rule [then] fail
 * [if] MEMORY skips the first memory cue, or with none skips the first beat [then] fail
 * [if] a dB level does not park where the mix first reaches that level [then] fail
 */
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { before, describe, test } from 'node:test';
import { loadTypeScriptModule } from './load-typescript.mjs';

const LEVELS = ['memory', '-36', '-42', '-48', '-54', '-60', '-66', '-72', '-78'];
const PREFS_SRC = readFileSync(
	new URL('../../src/lib/rb/prefs.svelte.ts', import.meta.url),
	'utf8'
);

let features;
let levels;
let catalog;

before(async () => {
	features = await loadTypeScriptModule('src/lib/player/grid-features.ts');
	levels = await loadTypeScriptModule('src/lib/player/auto-cue-level.ts');
	catalog = await loadTypeScriptModule('src/lib/settings/catalog.ts');
});

const memory = (in_ms) => ({ kind: 'memory', slot: null, in_ms, out_ms: null });
const beats = (startSec) =>
	Array.from({ length: 8 }, (_, i) => ({ t: startSec + i * 0.5, n: (i % 4) + 1, bpm: 120 }));

/** 1 kHz mono-on-the-left mix in 100 ms steps: step 0 sits at -81 dBFS, each later step 6 dB louder (-75 ... -33). */
function steppedMix() {
	const rate = 1000;
	const left = new Float32Array(1000);
	for (let i = 0; i < left.length; i += 1) {
		const step = Math.floor(i / 100);
		left[i] = (i % 2 === 0 ? 1 : -1) * 10 ** ((-81 + 6 * step) / 20);
	}
	const right = new Float32Array(1000);
	return {
		numberOfChannels: 2,
		sampleRate: rate,
		getChannelData: (ch) => (ch === 0 ? left : right)
	};
}

describe('DECKCTL-9768 Auto Cue Level', () => {
	test('the setting offers MEMORY and -36 to -78 dB, MEMORY first', () => {
		assert.deepEqual([...levels.AUTO_CUE_LEVELS], LEVELS);
		const row = catalog.SETTINGS_CATALOG.find((s) => s.id === 'deck_autocue_level');
		assert.ok(row, 'catalog row deck_autocue_level');
		assert.equal(row.implemented, true);
		assert.deepEqual(
			row.control.options.map((o) => o.value),
			LEVELS
		);
		assert.equal(levels.isAutoCueLevel('-54'), true);
		assert.equal(levels.isAutoCueLevel('-30'), false);
		assert.equal(levels.isAutoCueLevel(-54), false);
	});

	test('the default is MEMORY, and MEMORY is exactly the AU rule before this setting', () => {
		assert.match(PREFS_SRC, /deck_autocue_level: 'memory',/);
		const anlz = { cues: [memory(9000), memory(4000)], beatgrid: { beats: beats(1.25) } };
		assert.equal(
			features.autoCueTargetMs(anlz, 60000),
			features.autoCueTargetMs(anlz, 60000, 'memory', steppedMix())
		);
	});

	test('MEMORY parks on the first memory cue; with none it falls back to the first beat', () => {
		const mix = steppedMix();
		assert.equal(
			features.autoCueTargetMs(
				{ cues: [memory(9000), memory(4000)], beatgrid: { beats: beats(1.25) } },
				60000,
				'memory',
				mix
			),
			4000
		);
		assert.equal(
			features.autoCueTargetMs(
				{ cues: [], beatgrid: { beats: beats(1.25) } },
				60000,
				'memory',
				mix
			),
			1250
		);
	});

	test('each dB level parks at the first step of the envelope that reaches it', () => {
		const mix = steppedMix();
		const anlz = { cues: [memory(50)], beatgrid: { beats: beats(0.01) } };
		const expected = {
			'-36': 800,
			'-42': 700,
			'-48': 600,
			'-54': 500,
			'-60': 400,
			'-66': 300,
			'-72': 200,
			'-78': 100
		};
		for (const [level, ms] of Object.entries(expected)) {
			assert.equal(features.autoCueTargetMs(anlz, 60000, level, mix), ms, `level ${level} dB`);
		}
	});

	test('control: a dB level with no decoded mix, or a mix that never reaches it, leaves the load at 0:00', () => {
		const anlz = { cues: [memory(4000)], beatgrid: { beats: beats(1.25) } };
		assert.equal(features.autoCueTargetMs(anlz, 60000, '-54', null), null);
		const silent = {
			numberOfChannels: 1,
			sampleRate: 1000,
			getChannelData: () => new Float32Array(500)
		};
		assert.equal(features.autoCueTargetMs(anlz, 60000, '-78', silent), null);
	});
});
