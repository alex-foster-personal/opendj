/**
 * B2B Link (LINK-12..LINK-16), pure half: clocks, the session timeline, phase
 * error, the nudge decision, the quantized start and timeline-jump detection.
 * `link-session.svelte.ts` is the live half that polls the daemon and drives
 * the engine with what these return. No `$lib` state is read here.
 *
 * Clocks, all converted to Link host time (microseconds, macOS
 * mach_absolute_time, the clock Carabiner stamps):
 * - page `performance.now()` ms -> Link us by a ping-pong offset (min RTT of
 *   the last 16 pings: the sample with the least queueing is the least wrong);
 * - AudioContext seconds -> page ms by `getOutputTimestamp()`, which pairs the
 *   context time of the sample at the speaker with the page time it is heard,
 *   so a beat mapped this way is when it is HEARD (Link's own convention).
 *
 * The session timeline is a line: Carabiner's `:start` is the Link time of beat
 * 0, so beat(t) = (t - start) * bpm / 60e6. Phase is beat mod quantum (4).
 */
import type { AnlzBeat } from '$lib/rb/anlz-types';
import {
	foldTempoRatioIntoRange,
	gridBeatPosition,
	PHASE_LOCK_MAX_TRIM,
	type TempoNormalization
} from '$lib/rb/beat-sync-math';

export const LINK_QUANTUM = 4;
/** Pings kept for the offset estimate: 60 s at the 4 Hz poll. A low-RTT ping stays valid
 * only while the page clock and Link's clock keep one rate, which is NOT guaranteed: on Linux
 * performance.now() runs on CLOCK_MONOTONIC, which chrony slews (up to 8.3%), and Link on
 * CLOCK_MONOTONIC_RAW, which it never does (LINK-119). A 16-ping (4 s) window let the offset
 * wander by up to ~200 ms when every read queued under load (rehearsal round 2), so the
 * window stays long and a rate change is detected instead (`estimateClockOffset`). */
export const LINK_PING_WINDOW = 240;
/** Each ping's offset bounds are widened by this before they are compared (timer coarsening:
 * performance.now() is clamped to 0.1 ms, the engine truncates to whole microseconds). */
export const LINK_PING_SLACK_US = 1_000;
/** Pings the jitter readout spreads over: the last 4 s at the 4 Hz poll, so it shows how
 * the mapping wobbles now, not the worst queued read of the last minute. */
export const LINK_JITTER_WINDOW = 16;
/** Inside this the deck is on the session's beat: play the base tempo. */
export const LINK_PHASE_DEADBAND_MS = 2;
/** Up to this error the trim is the Beat Sync phase-lock cap (inaudible). */
export const LINK_FINE_NUDGE_MS = 15;
/** Past it, a jog-style nudge up to this fraction of the base tempo. */
export const LINK_COARSE_TRIM = 0.02;
/** The trim removes the error over this many session beats. */
export const LINK_CORRECTION_BEATS = 4;
/** A phase jump larger than this between two polls is someone forcing the timeline. */
export const LINK_JUMP_THRESHOLD_BEATS = 0.1;
/** Past this poll gap a tempo change could look like a jump, so no verdict. */
export const LINK_JUMP_MAX_GAP_US = 1_000_000;

export interface LinkTimeline {
	startUs: number;
	bpm: number;
}

export interface PingSample {
	sentMs: number;
	recvMs: number;
	linkUs: number;
}

export interface ClockOffset {
	/** linkUs = perfMs * 1000 + offsetUs. */
	offsetUs: number;
	rttMs: number;
	/** Max minus min of the last LINK_JITTER_WINDOW per-ping offsets (ms): how much the mapping wobbles. */
	jitterMs: number;
}

// ------------------------------------------------------------------ clocks

/**
 * The offset from the least-delayed ping that still agrees with every newer one, clamped into
 * what they all allow, plus the spread of the last LINK_JITTER_WINDOW.
 *
 * A ping proves bounds, not a value: the engine read Link time somewhere between send and
 * receive, so the offset lies in [linkUs - recv, linkUs - sent]. Walking from the newest ping
 * back, the bounds are intersected; the first older ping whose bounds cannot hold the same
 * offset marks a clock-rate change or step (LINK-119), and it and everything older is dropped.
 * Slow pings that can still hold the old offset (a read queued in the browser) agree with it,
 * so a good ping keeps winning for the whole window (rehearsal round 2).
 */
export function estimateClockOffset(samples: readonly PingSample[]): ClockOffset | null {
	const kept = samples.slice(-LINK_PING_WINDOW);
	for (const s of kept) {
		if (!(s.recvMs - s.sentMs >= 0) || !Number.isFinite(s.linkUs)) {
			throw new RangeError(`bad ping sample: sent ${s.sentMs}, recv ${s.recvMs}, link ${s.linkUs}`);
		}
	}
	let best: ClockOffset | null = null;
	let floorUs = -Infinity;
	let ceilUs = Infinity;
	for (let i = kept.length - 1; i >= 0; i -= 1) {
		const s = kept[i];
		const lo = s.linkUs - s.recvMs * 1000 - LINK_PING_SLACK_US;
		const hi = s.linkUs - s.sentMs * 1000 + LINK_PING_SLACK_US;
		if (hi < floorUs || lo > ceilUs) break; // the clocks changed rate or stepped since this ping
		floorUs = Math.max(floorUs, lo);
		ceilUs = Math.min(ceilUs, hi);
		const rttMs = s.recvMs - s.sentMs;
		if (best === null || rttMs < best.rttMs)
			best = { offsetUs: s.linkUs - ((s.sentMs + s.recvMs) / 2) * 1000, rttMs, jitterMs: 0 };
	}
	if (best === null) return null;
	best.offsetUs = Math.min(ceilUs, Math.max(floorUs, best.offsetUs));
	let lowUs = Infinity;
	let highUs = -Infinity;
	for (const s of kept.slice(-LINK_JITTER_WINDOW)) {
		const offsetUs = s.linkUs - ((s.sentMs + s.recvMs) / 2) * 1000;
		lowUs = Math.min(lowUs, offsetUs);
		highUs = Math.max(highUs, offsetUs);
	}
	best.jitterMs = (highUs - lowUs) / 1000;
	return best;
}

export function perfMsToLinkUs(perfMs: number, offset: ClockOffset): number {
	return perfMs * 1000 + offset.offsetUs;
}

export function linkUsToPerfMs(linkUs: number, offset: ClockOffset): number {
	return (linkUs - offset.offsetUs) / 1000;
}

export interface OutputStamp {
	contextTime: number;
	performanceTime: number;
}

/** Page time (ms) at which audio scheduled at context time `t` is heard. */
export function audioTimeToPerfMs(t: number, stamp: OutputStamp): number {
	return stamp.performanceTime + (t - stamp.contextTime) * 1000;
}

export function perfMsToAudioTime(perfMs: number, stamp: OutputStamp): number {
	return stamp.contextTime + (perfMs - stamp.performanceTime) / 1000;
}

// ---------------------------------------------------------------- timeline

function _assertTimeline(tl: LinkTimeline): void {
	if (!(tl.bpm > 0) || !Number.isFinite(tl.startUs)) {
		throw new RangeError(
			`Link timeline needs bpm > 0 and a finite start, got ${tl.bpm} / ${tl.startUs}`
		);
	}
}

export function beatAtLinkUs(tl: LinkTimeline, us: number): number {
	_assertTimeline(tl);
	return ((us - tl.startUs) * tl.bpm) / 60e6;
}

export function linkUsAtBeat(tl: LinkTimeline, beat: number): number {
	_assertTimeline(tl);
	return tl.startUs + (beat * 60e6) / tl.bpm;
}

/** `x` wrapped into [-period/2, period/2). */
export function wrapSigned(x: number, period: number): number {
	return x - period * Math.floor(x / period + 0.5);
}

export function phaseOf(beat: number, quantum = LINK_QUANTUM): number {
	return beat - quantum * Math.floor(beat / quantum);
}

// ---------------------------------------------------------------- deck side

/**
 * Where the deck is inside ITS bar, in beats [0, 4): downbeat (n == 1) is 0.
 * Null off the grid (intro before the first beat, outro after the last).
 */
export function deckBarPhase(beats: readonly AnlzBeat[], positionSec: number): number | null {
	const index = gridBeatPosition(beats, positionSec);
	if (index === null) return null;
	const whole = Math.floor(index);
	const n = beats[whole].n;
	if (!(n >= 1 && n <= 4)) return null;
	return n - 1 + (index - whole);
}

/**
 * Signed phase error of the deck against the session, in beats within
 * [-2, 2): positive = the deck is AHEAD (early). Bar alignment: deck bar 1
 * belongs on session phase 0.
 */
export function phaseErrorBeats(
	deckPhase: number,
	sessionBeat: number,
	quantum = LINK_QUANTUM
): number {
	return wrapSigned(deckPhase - phaseOf(sessionBeat, quantum), quantum);
}

/**
 * LINK-15 (WP8 P1-3): a bar error split into the beat phase the lock trims, in
 * [-0.5, 0.5), and the whole-beat bar offset it only reports. A deck a whole beat
 * off its bar already has its kicks on the session's; walking that offset with
 * 2% trims took 23 to 47 s of flam, and it undid the DJ's own beat-jump.
 */
export function splitBarError(errorBeats: number): {
	beatErrorBeats: number;
	barOffsetBeats: number;
} {
	const beatErrorBeats = wrapSigned(errorBeats, 1);
	return { beatErrorBeats, barOffsetBeats: Math.round(errorBeats - beatErrorBeats) };
}

// ------------------------------------------------------- half / double time

/**
 * PLAY-29 (re-review P1-2): the deck tempo ratio that puts a `gridBpm` track on the session
 * tempo inside its +-`pitchRangePct` fader, by Beat Sync's own rule (raw, else half time, else
 * double time; `foldTempoRatioIntoRange`), or null when none fits. `normalization` is the
 * deck's tempo over the session's: 0.5 plays half time, 2 double time.
 */
export function linkFollowRatio(
	sessionBpm: number,
	gridBpm: number,
	pitchRangePct: number
): { ratio: number; normalization: TempoNormalization } | null {
	if (!(sessionBpm > 0) || !(gridBpm > 0) || !(pitchRangePct >= 0)) {
		throw new RangeError(
			`linkFollowRatio: session ${sessionBpm}, grid ${gridBpm}, range ${pitchRangePct}`
		);
	}
	return foldTempoRatioIntoRange(
		sessionBpm / gridBpm,
		1 - pitchRangePct / 100,
		1 + pitchRangePct / 100
	);
}

/** What a deck playing `deckBpm` is to a `sessionBpm` session: half time, double time, or 1
 * (the nearest of the three on a log scale, so a deck off the session tempo reads 1). */
export function linkTempoNormalization(deckBpm: number, sessionBpm: number): TempoNormalization {
	if (!(deckBpm > 0) || !(sessionBpm > 0))
		throw new RangeError(`linkTempoNormalization: deck ${deckBpm}, session ${sessionBpm}`);
	const octaves = Math.log2(deckBpm / sessionBpm);
	return octaves <= -0.5 ? 0.5 : octaves >= 0.5 ? 2 : 1;
}

/** A deck's bar phase (deck beats) as session beats in [0, quantum): one deck beat is
 * 1 / `normalization` session beats. */
export function deckPhaseInSessionBeats(
	deckPhase: number,
	normalization: TempoNormalization,
	quantum = LINK_QUANTUM
): number {
	return phaseOf(deckPhase / normalization, quantum);
}

/**
 * The lock error of a deck playing at `normalization`, in DECK beats: the session bar is
 * `quantum * normalization` deck beats, so a half-time deck's beat is two session beats and a
 * double-time deck one deck beat off its bar still has its kicks on the session grid.
 * Normalization 1 is `phaseErrorBeats` itself.
 */
export function foldedPhaseErrorBeats(
	deckPhase: number,
	sessionBeat: number,
	normalization: TempoNormalization,
	quantum = LINK_QUANTUM
): number {
	return phaseErrorBeats(deckPhase, sessionBeat * normalization, quantum * normalization);
}

export function beatsToMs(beats: number, bpm: number): number {
	return (beats * 60_000) / bpm;
}

// ------------------------------------------------------------------ nudge

export type LinkNudge =
	{ action: 'base'; tempo: number } | { action: 'trim'; tempo: number; trim: number };

/**
 * The tempo for a playing, following deck: its base (session-matched) tempo
 * inside the deadband, else a bounded proportional trim that removes the
 * error over LINK_CORRECTION_BEATS beats. Never a seek while playing (the maintainer,
 * Sat 10 Oct: snap only before play): small errors get the inaudible Beat
 * Sync cap, large ones a jog-style nudge up to LINK_COARSE_TRIM.
 */
export function decideLinkNudge(input: {
	errorMs: number;
	baseTempo: number;
	sessionBpm: number;
	pitchRangePct: number;
}): LinkNudge {
	const { errorMs, baseTempo, sessionBpm } = input;
	if (!(baseTempo > 0) || !(sessionBpm > 0) || !Number.isFinite(errorMs)) {
		throw new RangeError(`link nudge: base ${baseTempo}, bpm ${sessionBpm}, error ${errorMs}`);
	}
	if (Math.abs(errorMs) < LINK_PHASE_DEADBAND_MS) return { action: 'base', tempo: baseTempo };
	const cap = Math.abs(errorMs) <= LINK_FINE_NUDGE_MS ? PHASE_LOCK_MAX_TRIM : LINK_COARSE_TRIM;
	const windowMs = beatsToMs(LINK_CORRECTION_BEATS, sessionBpm);
	// Ahead by E with W to fix it in: play slower by E/W.
	const trim = Math.max(-cap, Math.min(cap, -errorMs / windowMs));
	const range = input.pitchRangePct / 100;
	const tempo = Math.max(1 - range, Math.min(1 + range, baseTempo * (1 + trim)));
	return { action: 'trim', tempo, trim };
}

// ---------------------------------------------------------- quantized start

/** First downbeat (n == 1) at or after `positionSec` (1 ms grace). */
export function nextDownbeatSec(beats: readonly AnlzBeat[], positionSec: number): number | null {
	for (const beat of beats) {
		if (beat.n === 1 && beat.t >= positionSec - 0.001) return beat.t;
	}
	return null;
}

export interface QuantizedStart {
	/** Link time to start the deck at (from its current cursor). */
	startLinkUs: number;
	/** Session beat (a lane bar: a Link bar plus the bar phase) the deck's downbeat lands on. */
	atBeat: number;
}

/**
 * Start a paused deck from `cursorSec` so its next downbeat lands exactly on
 * the next LANE bar at least `leadUs` from now: a session beat `barPhaseBeats`
 * past a Link bar, the MASTER grid's downbeat the LINK lane draws red (LINK-108).
 * 0 is the Link bar itself (no MASTER grid).
 */
export function planQuantizedStart(input: {
	beats: readonly AnlzBeat[];
	cursorSec: number;
	tempoRatio: number;
	timeline: LinkTimeline;
	nowLinkUs: number;
	leadUs: number;
	barPhaseBeats: number;
	quantum?: number;
}): QuantizedStart {
	const quantum = input.quantum ?? LINK_QUANTUM;
	if (!(input.tempoRatio > 0))
		throw new RangeError(`quantized start: tempo ratio ${input.tempoRatio}`);
	const downbeat = nextDownbeatSec(input.beats, input.cursorSec);
	if (downbeat === null)
		throw new RangeError('quantized start: no downbeat after the cue on this grid');
	const travelUs = ((downbeat - input.cursorSec) / input.tempoRatio) * 1e6;
	const earliestBeat = beatAtLinkUs(input.timeline, input.nowLinkUs + input.leadUs + travelUs);
	if (!(input.barPhaseBeats >= 0 && input.barPhaseBeats < quantum))
		throw new RangeError(
			`quantized start: bar phase ${input.barPhaseBeats} outside [0, ${quantum})`
		);
	const atBeat =
		input.barPhaseBeats +
		quantum * Math.ceil((earliestBeat - input.barPhaseBeats) / quantum - 1e-9);
	return { startLinkUs: linkUsAtBeat(input.timeline, atBeat) - travelUs, atBeat };
}

// ------------------------------------------------------------ timeline jump

export type TimelineJump =
	| { kind: 'none'; jumpBeats: number }
	| { kind: 'jump'; jumpBeats: number }
	| { kind: 'unknown'; reason: string };

/**
 * Did the session PHASE move between two readings, beyond what a tempo change
 * explains? Link keeps the beat continuous across a tempo change and a polite
 * request keeps phase, so only a force (someone taking the timeline) moves it.
 */
export function detectTimelineJump(
	previous: LinkTimeline,
	next: LinkTimeline,
	previousAtUs: number,
	nextAtUs: number,
	quantum = LINK_QUANTUM
): TimelineJump {
	const tempoMoved = Math.abs(previous.bpm - next.bpm) > 1e-6;
	if (tempoMoved && nextAtUs - previousAtUs > LINK_JUMP_MAX_GAP_US) {
		return { kind: 'unknown', reason: 'tempo changed across a long poll gap' };
	}
	const jumpBeats = wrapSigned(
		beatAtLinkUs(next, nextAtUs) - beatAtLinkUs(previous, nextAtUs),
		quantum
	);
	if (tempoMoved && timelinesMeetBetween(previous, next, previousAtUs, nextAtUs, quantum))
		return { kind: 'none', jumpBeats };
	return Math.abs(jumpBeats) > LINK_JUMP_THRESHOLD_BEATS
		? { kind: 'jump', jumpBeats }
		: { kind: 'none', jumpBeats };
}

/**
 * LINK-120: a tempo change keeps the beat continuous at the moment it happened, so the old and new
 * timelines agree (to the quantum) at some time between the two reads. Their beat difference is a
 * line in time; true when it crosses a whole quantum inside [fromUs, toUs]. A read that lands late
 * after a big change otherwise shows the drift since the change as a "jump" (0.16 beat for
 * 120 -> 130.56 BPM read 0.89 s after it), and an ON AIR page dropped to FOLLOWING on its own move.
 */
export function timelinesMeetBetween(
	a: LinkTimeline,
	b: LinkTimeline,
	fromUs: number,
	toUs: number,
	quantum = LINK_QUANTUM
): boolean {
	const atFrom = beatAtLinkUs(b, fromUs) - beatAtLinkUs(a, fromUs);
	const atTo = beatAtLinkUs(b, toUs) - beatAtLinkUs(a, toUs);
	const lo = Math.min(atFrom, atTo);
	const hi = Math.max(atFrom, atTo);
	return Math.ceil(lo / quantum) * quantum <= hi;
}
