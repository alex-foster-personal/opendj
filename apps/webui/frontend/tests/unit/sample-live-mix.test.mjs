// requirement: EDGESAMP-16448, EDGESAMP-16448b
/**
 * Live mix on the sample edit page (owner, Thu 19 Nov 2026: "the edits take effect straight away
 * not just after hitting save"), and the pencil kept on a sounding tab's strip (EDGESAMP-16448b).
 *
 * Regression lines:
 * - if a knob move waits for the save before the playing voice hears it then the edit is not live
 * - if every move saves then a knob turn floods the slot route with PATCHes
 * - if the page closes with a move pending and no save runs then the edit is lost
 * - if cancel leaves the voice on the edited mix then the audio and the saved slot disagree
 * - if a failed save leaves the voice on the failed mix then the audio lies about what is saved
 * - if a saved vector does not reach a sounding voice then a save from anywhere is silent until the next trigger
 * - if a level change waits for the next trigger then the fader does nothing while a sample plays
 * - if an idle slot or an unwatched voice makes a meter then idle slots cost audio nodes
 * - if the strip is narrower than a clickable tab then the pencil shows but does not open the page
 */
import assert from 'node:assert/strict';
import { before, test } from 'node:test';

import { loadSvelteSsrModule } from './load-svelte-ssr.mjs';
import { loadTypeScriptModule } from './load-typescript.mjs';

let L;
let B;
let V;
let W;
before(async () => {
	L = await loadTypeScriptModule('src/lib/player/sampler/sample-live-mix.ts');
	B = await loadTypeScriptModule('src/lib/player/sampler/sampler-voice-bank.ts');
	V = await loadTypeScriptModule('src/lib/player/sampler/sampler-voice.ts');
	W = await loadTypeScriptModule('src/lib/player/sampler/edge-wave.ts');
});

const vec = (low) => ({
	trim_db: 0,
	eq_db: { low, mid: 0, high: 0 },
	filter: 0,
	stems: null,
	key_shift_st: 0,
	master_tempo: true
});
const OPEN = { vector: vec(0), level: 80 };

/** A session on fake timers; `log` records apply and save in order. */
function session(t, { failSave = false } = {}) {
	if (!t.mockTimersOn) t.mock.timers.enable({ apis: ['setTimeout'] });
	t.mockTimersOn = true;
	const log = [];
	const live = L.createLiveMix(OPEN, {
		apply: (m) => log.push(['apply', m]),
		save: async (m) => {
			log.push(['save', m]);
			if (failSave) throw new Error('route down');
		},
		setTimeout: (fn, ms) => setTimeout(fn, ms),
		clearTimeout: (h) => clearTimeout(h)
	});
	return { live, log };
}
const kinds = (log) => log.map(([k]) => k);

test('a knob move reaches the voice at once and saves once, 500 ms after the last move', async (t) => {
	/** [if] five low-band moves land 100 ms apart [then] five applies at once, no save until 500 ms after the last, then one save with the last mix, [else stop]. */
	const { live, log } = session(t);
	for (let i = 1; i <= 5; i++) {
		live.move({ vector: vec(-i), level: 80 });
		assert.deepEqual(
			log.at(-1),
			['apply', { vector: vec(-i), level: 80 }],
			'applied before any save'
		);
		t.mock.timers.tick(100);
	}
	assert.deepEqual(
		kinds(log),
		['apply', 'apply', 'apply', 'apply', 'apply'],
		'no save while moving'
	);
	t.mock.timers.tick(L.SAVE_DEBOUNCE_MS);
	await Promise.resolve();
	assert.deepEqual(log.at(-1), ['save', { vector: vec(-5), level: 80 }]);
	assert.equal(kinds(log).filter((k) => k === 'save').length, 1);
	assert.equal(live.dirty, true);
});

test('closing the page saves a pending move at once', async (t) => {
	/** [if] the page closes 200 ms after a move [then] flush saves it then and the timer saves nothing more, [else stop]. */
	const { live, log } = session(t);
	live.move({ vector: vec(-3), level: 60 });
	t.mock.timers.tick(200);
	await live.flush();
	assert.deepEqual(log.at(-1), ['save', { vector: vec(-3), level: 60 }]);
	t.mock.timers.tick(1000);
	assert.equal(kinds(log).filter((k) => k === 'save').length, 1);
});

test('cancel puts the opening mix back in the audio and on disk', async (t) => {
	/** [if] a move was saved and cancel is pressed [then] the voice gets the opening mix and it is saved back; [if] nothing was saved [then] no save, [else stop]. */
	const { live, log } = session(t);
	live.move({ vector: vec(-9), level: 40 });
	t.mock.timers.tick(L.SAVE_DEBOUNCE_MS);
	await Promise.resolve();
	await live.cancel();
	assert.deepEqual(log.slice(-2), [
		['apply', OPEN],
		['save', OPEN]
	]);
	assert.deepEqual(live.current, OPEN);
	assert.equal(live.dirty, false);

	const fresh = session(t);
	fresh.live.move({ vector: vec(-2), level: 80 });
	await fresh.live.cancel();
	assert.deepEqual(kinds(fresh.log), ['apply', 'apply'], 'nothing saved, nothing to save back');
	t.mock.timers.tick(1000);
	assert.deepEqual(kinds(fresh.log), ['apply', 'apply'], 'the cancelled move never saves');
});

test('a failed save puts the audio back to the last saved mix', async (t) => {
	/** [if] the save rejects [then] the voice gets the opening (last saved) mix and current reads it, [else stop]. */
	const { live, log } = session(t, { failSave: true });
	live.move({ vector: vec(-6), level: 80 });
	await live.flush();
	assert.deepEqual(log.at(-1), ['apply', OPEN]);
	assert.deepEqual(live.current, OPEN);
});

test('the patch carries only what changed', () => {
	/** [if] only the level moved [then] the patch is settings with the new level; [if] only EQ moved [then] it is the vector, [else stop]. */
	const settings = { mode: 'loop', level: 80 };
	const slot = { vector: vec(0), settings };
	assert.deepEqual(L.liveMixPatch(slot, { vector: vec(0), level: 50 }), {
		settings: { mode: 'loop', level: 50 }
	});
	assert.deepEqual(L.liveMixPatch(slot, { vector: vec(-4), level: 80 }), { vector: vec(-4) });
	assert.deepEqual(L.liveMixPatch(slot, { vector: vec(0), level: 80 }), {});
});

test('the peak meter rises at once and falls with the deck meter ballistics', () => {
	/** [if] a full-scale peak then silence 0.5 s later [then] it reads 0 dB and a clip, then falls but stays above the floor, [else stop]. */
	let now = 0;
	let peak = 1;
	const read = L.createPeakMeterReader(
		() => peak,
		() => now
	);
	const loud = read();
	assert.ok(loud.heardDb > -0.2, `${loud.heardDb}`);
	assert.equal(loud.heardClipSeq, 1);
	peak = null;
	now = 10;
	assert.deepEqual(read(), loud, 'inside one 30 Hz step the reading holds');
	now = 500;
	const after = read();
	assert.ok(after.heardDb < loud.heardDb && after.heardDb > -60, `${after.heardDb}`);
	assert.equal(after.heardClipSeq, 1);
});

//----- the voice bank: live mix, retune and the meter

const slot = (id, level = 80) => ({
	slot_id: id,
	native_bpm: 120,
	key: '8A',
	in_ms: 10_000,
	out_ms: 12_000,
	beats: 4,
	vector: null,
	stems_ready: false,
	settings: {
		launch: 'bar',
		key: 'auto',
		tempo: 'match',
		mode: 'loop',
		repeat: 'loop',
		downbeat_offset: 0,
		level
	}
});

function bankRig() {
	const made = [];
	const ports = {
		now: () => 10,
		master: () => null,
		buffer: async (s, bus) => ({ slot: s.slot_id, bus }),
		voice: async (id, plan, bus) => {
			const v = {
				id,
				bus,
				vectors: [],
				meterReads: 0,
				applyVector(vector, level) {
					v.vectors.push([vector, level]);
				},
				meterPeak() {
					v.meterReads += 1;
					return 0.5;
				},
				start() {},
				setRate() {},
				rephase() {},
				stop() {}
			};
			made.push(v);
			return v;
		},
		holdsClip: () => false,
		cueOffsetSec: () => 0,
		report: (what, e) => {
			throw new Error(`${what}: ${e}`);
		}
	};
	const state = { voices: B.VOICE_IDS.map(B.idleVoiceState), preview: null };
	return { bank: new B.SamplerVoiceBank(ports, state), made };
}

test('a live mix reaches the sounding voice and its preview, and nothing for an idle slot', async (t) => {
	/** [if] slot a plays and previews and the low band moves [then] both voices get it; [if] idle slot b moves [then] no voice is touched, [else stop]. */
	t.mock.timers.enable({ apis: ['setInterval', 'setTimeout'] });
	const { bank, made } = bankRig();
	await bank.toggle(slot('a'));
	await bank.preview(slot('a'));
	bank.mix('a', vec(-7), 55);
	for (const v of made) assert.deepEqual(v.vectors.at(-1), [vec(-7), 55], `voice ${v.id}`);
	const before = made.map((v) => v.vectors.length);
	bank.mix('b', vec(-1), 10);
	assert.deepEqual(
		made.map((v) => v.vectors.length),
		before
	);
	assert.equal(bank.meter('b'), null, 'an idle slot has no meter');
	assert.equal(bank.meter('a'), 0.5);
	assert.equal(made[0].meterReads, 1, 'the master voice meters first');
});

test('a saved vector reaches the sounding voice through retune', async (t) => {
	/** [if] slot a sounds and its saved vector changes [then] retune applies the new vector and level, [else stop]. */
	t.mock.timers.enable({ apis: ['setInterval', 'setTimeout'] });
	const { bank, made } = bankRig();
	await bank.toggle(slot('a'));
	bank.retune({ ...slot('a', 30), vector: vec(-12) });
	assert.deepEqual(made[0].vectors.at(-1), [vec(-12), 30]);
});

//----- the Web Audio voice: level ramps while sounding, the meter is made on demand

function fakeCtx() {
	const param = (v = 0) => {
		const p = {
			value: v,
			events: [],
			setTargetAtTime: (x, at) => p.events.push(['target', x, at]),
			setValueAtTime: (x, at) => p.events.push(['set', x, at]),
			linearRampToValueAtTime: (x, at) => p.events.push(['ramp', x, at]),
			cancelScheduledValues: (at) => p.events.push(['cancel', at])
		};
		return p;
	};
	const node = (extra = {}) => ({
		connects: [],
		connect(n) {
			this.connects.push(n);
			return n;
		},
		disconnect() {},
		...extra
	});
	const ctx = {
		currentTime: 1,
		analysers: 0,
		gains: [],
		createGain: () => {
			const g = node({ gain: param(1) });
			ctx.gains.push(g);
			return g;
		},
		biquads: [],
		createBiquadFilter: () => {
			const b = node({ type: '', frequency: param(), Q: param(), gain: param() });
			ctx.biquads.push(b);
			return b;
		},
		createAnalyser: () => {
			ctx.analysers += 1;
			return node({
				fftSize: 2048,
				getFloatTimeDomainData: (buf) => buf.fill(0.25)
			});
		},
		createBufferSource: () => node({ playbackRate: param(1), start() {}, stop() {}, buffer: null })
	};
	return ctx;
}

test('a level change ramps a sounding voice at once, and the meter is made only when read', async () => {
	/** [if] a started voice gets level 40 after its start ramp [then] the level gain targets 0.4 now; [if] nobody reads the meter [then] no analyser exists, [else stop]. */
	const ctx = fakeCtx();
	const dest = ctx.createGain();
	const voice = new V.SamplerVoice(ctx, dest, (e) => {
		throw e;
	});
	const levelNode = ctx.gains.find((g) => g.connects.includes(dest));
	assert.equal(voice.meterPeak(), 0, 'a voice that is not sounding reads silent');
	assert.equal(ctx.analysers, 0, 'and makes no analyser');
	await voice.prepare({
		buffer: { duration: 4 },
		guardSec: 0,
		regionSec: 2,
		rate: 1,
		semitones: 0,
		masterTempo: false,
		loop: true,
		loopStartSec: 0,
		loopEndSec: 2
	});
	voice.applyVector(null, 80);
	voice.start(1.1);
	ctx.currentTime = 1.05;
	voice.applyVector(null, 60);
	const [, , rampEnd] = levelNode.gain.events.findLast(([k]) => k === 'ramp');
	assert.deepEqual(
		levelNode.gain.events.at(-1).slice(0, 3),
		['target', 0.6, rampEnd],
		'inside the start ramp the level lands as the ramp ends'
	);
	const lowNode = ctx.biquads[0];
	const lowEvents = lowNode.gain.events.length;
	voice.applyVector(null, 60);
	assert.equal(lowNode.gain.events.length, lowEvents, 'an unchanged mix adds no automation');
	ctx.currentTime = 2;
	voice.applyVector(vec(-6), 40);
	assert.deepEqual(levelNode.gain.events.at(-1).slice(0, 3), ['target', 0.4, 2]);
	assert.equal(ctx.analysers, 0, 'still no analyser before a meter read');
	assert.equal(voice.meterPeak(), 0.25);
	assert.equal(ctx.analysers, 1);
	voice.meterPeak();
	assert.equal(ctx.analysers, 1, 'one analyser per voice, reused');
	voice.stop();
	assert.equal(voice.meterPeak(), 0, 'a stopped voice reads silent');
});

//----- the pencil on a sounding strip (EDGESAMP-16448b)

test('a sounding strip keeps its pencil and is wide enough to click it', async () => {
	/** [if] a tab is just its strip [then] the strip is at least the click width and its CSS keeps the pencil shown, [else stop]. */
	assert.ok(W.HELD_STRIP_W >= W.CLICK_MIN_W, `${W.HELD_STRIP_W} < ${W.CLICK_MIN_W}`);
	const ssr = await loadSvelteSsrModule(
		[
			"export { default as EdgeTab } from '$lib/components/rb/sampler/EdgeTab.svelte';",
			"export { render } from 'svelte/server';"
		].join('\n'),
		{ css: 'injected' }
	);
	const tab = {
		...slot('a'),
		stable_id: 't',
		source: 'loop_hot_cue',
		cue_letter: 'A',
		title: 'Track',
		artist: 'Artist',
		name: null,
		description: '',
		color: '#3fa7ff',
		energy: null,
		flags: { broken: false, remix: false, vocals: false, offline: false },
		peaks: { low: [0.5], mid: [0.4], high: [0.3] },
		stem_parts: null
	};
	const { head, body } = ssr.render(ssr.EdgeTab, {
		props: { edge: 'R', slot: tab, guard: () => true }
	});
	assert.match(
		body,
		/class="pen[^"]*"[^>]*aria-label="Sample settings"/,
		'the tab renders its pencil'
	);
	const css = head + body;
	assert.match(css, /\.wslot\.strip \.in[^{]*> :not\(\.wv\):not\(\.pen\)\s*\{\s*display: ?none/);
	assert.match(css, /\.wslot\.strip \.in[^{]*> \.pen\s*\{\s*opacity: ?1/);
});
