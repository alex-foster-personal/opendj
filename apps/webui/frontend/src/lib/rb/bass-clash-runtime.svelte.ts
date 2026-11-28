/**
 * BASSCLASH-17102 runtime: measures each deck's pre-EQ low band from the web
 * audio graph, runs the pure detector (bass-clash.ts) and, when the auto-duck
 * switch is on, ramps the non-master deck's LOW EQ through engine.setEq.
 *
 * The switch is OFF by default and is session-only: every launch starts off.
 * Agents read `bass_clash` in the performance mirror and flip the switch with
 * `ui-pref bass_clash_auto_duck true|false` (Settings catalog entry).
 */
import { DECK_IDS, eqDbFromKnob } from '$lib/player/constants';
import type { DeckId } from '$lib/rb/deck-slots';
import {
	deckEffectiveBpm,
	deckMasterBusGain,
	deckStates,
	engine,
	mixerState,
	peekDeckTrimTap
} from '$lib/rb/audio-engine.svelte';
import {
	BASS_CLASH_CONFIG,
	initialClashState,
	stepClashDetector,
	stepDuck,
	userLowKnob,
	type ClashDeckFrame,
	type ClashState,
	type DuckDeckState
} from '$lib/rb/bass-clash';

const TICK_MS = 50;

export interface BassClashView {
	clashing: boolean;
	decks: DeckId[];
	auto_duck: boolean;
	/** Decks whose LOW the duck is holding (ducking or restoring). */
	ducked: DeckId[];
	/** Decks where the user moved LOW mid-duck, so the duck let go. */
	overridden: DeckId[];
}

export const bassClash: BassClashView = $state({
	clashing: false,
	decks: [],
	auto_duck: false,
	ducked: [],
	overridden: []
});

interface _Tap {
	source: GainNode;
	lowpass: BiquadFilterNode;
	analyser: AnalyserNode;
	buf: Float32Array<ArrayBuffer>;
}

const _taps: Partial<Record<DeckId, _Tap>> = {};
const _duck: Partial<Record<DeckId, DuckDeckState>> = {};
let _detector: ClashState = initialClashState();
let _timer: ReturnType<typeof setInterval> | null = null;
let _lastMs = 0;

export function setBassClashAutoDuck(enabled: boolean): void {
	if (typeof enabled !== 'boolean')
		throw new TypeError(`bass_clash_auto_duck must be a boolean, got ${String(enabled)}`);
	bassClash.auto_duck = enabled;
}

export const bassClashView = (): BassClashView => ({
	...bassClash,
	decks: [...bassClash.decks],
	ducked: [...bassClash.ducked],
	overridden: [...bassClash.overridden]
});

function _tapFor(deck: DeckId): _Tap | null {
	const live = peekDeckTrimTap(deck);
	const held = _taps[deck];
	if (live === null) {
		delete _taps[deck];
		return null;
	}
	if (held !== undefined && held.source === live.node) return held;
	const lowpass = live.context.createBiquadFilter();
	lowpass.type = 'lowpass';
	lowpass.frequency.value = BASS_CLASH_CONFIG.LOWPASS_HZ;
	const analyser = live.context.createAnalyser();
	analyser.fftSize = 2048;
	live.node.connect(lowpass);
	lowpass.connect(analyser); // analyser has nothing downstream: a pure measurement tap
	const tap = { source: live.node, lowpass, analyser, buf: new Float32Array(analyser.fftSize) };
	_taps[deck] = tap;
	return tap;
}

function _lowDb(tap: _Tap): number {
	tap.analyser.getFloatTimeDomainData(tap.buf);
	let sum = 0;
	for (const v of tap.buf) sum += v * v;
	const rms = Math.sqrt(sum / tap.buf.length);
	return rms > 0 ? 20 * Math.log10(rms) : -Infinity;
}

function _masterDeck(): DeckId | null {
	return DECK_IDS.find((d) => deckStates[d].is_master) ?? null;
}

function _tick(): void {
	const now = performance.now(),
		dtMs = _lastMs === 0 ? TICK_MS : now - _lastMs;
	_lastMs = now;
	const frames: ClashDeckFrame[] = [];
	for (const deck of DECK_IDS) {
		const tap = _tapFor(deck);
		if (tap === null) continue;
		const knob = userLowKnob(_duck[deck] ?? null, mixerState.channels[deck].eq_low);
		frames.push({
			deck,
			playing: deckStates[deck].playing,
			lowDb: _lowDb(tap),
			userLowEqDb: eqDbFromKnob(knob),
			busGain: deckMasterBusGain(deck)
		});
	}
	const master = _masterDeck();
	_detector = stepClashDetector(
		_detector,
		frames,
		dtMs,
		master === null ? null : deckEffectiveBpm(master)
	);
	for (const deck of DECK_IDS) {
		const shouldDuck =
			_detector.clashing && master !== null && deck !== master && _detector.decks.includes(deck);
		const prev = _duck[deck] ?? null;
		const step = stepDuck(prev, {
			enabled: bassClash.auto_duck,
			shouldDuck,
			knobNow: mixerState.channels[deck].eq_low,
			dtMs
		});
		if (step.state === null) delete _duck[deck];
		else _duck[deck] = step.state;
		if (step.write !== null) engine.setEq(deck, 'low', step.write);
	}
	bassClash.clashing = _detector.clashing;
	bassClash.decks = [..._detector.decks];
	bassClash.ducked = DECK_IDS.filter(
		(d) => _duck[d]?.phase === 'ducking' || _duck[d]?.phase === 'restoring'
	);
	bassClash.overridden = DECK_IDS.filter((d) => _duck[d]?.phase === 'overridden');
}

/** Start the detector loop (idempotent); returns a stop function. */
export function startBassClashMonitor(): () => void {
	if (_timer === null) {
		_lastMs = 0;
		_timer = setInterval(_tick, TICK_MS);
	}
	return () => {
		if (_timer !== null) clearInterval(_timer);
		_timer = null;
	};
}
