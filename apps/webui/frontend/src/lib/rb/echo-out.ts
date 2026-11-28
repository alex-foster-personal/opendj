/**
 * Echo out (FXTRANS-01), pure half: the `echo_out` command's wire shape, its
 * validation and the schedule. One press leaves a track on its echo tail: the
 * channel's color ECHO send opens over `beats` beats, the dry and the echo
 * input close on the exit downbeat E, the deck pauses, and the loop rings out
 * on the master. The graph automation is `scheduleEchoOutGraph` in
 * `color-fx-graph.ts`; the live run (hold, pause, restore) is `echo-out.svelte.ts`.
 *
 * Mimicked, not calibrated: rekordbox 7 Release FX (manual 7.2.8 p. 179, beat
 * lengths p. 137) for the 1 / 2 / 4 / 8 beat window and the quantized exit;
 * Spotify Mix "Echo 1/2 cut end" for the 1/2 beat default division.
 *
 * Requirements:
 *  ✔︎ ✅ 🎯 parse: exact keys, every field checked, defaults not filled.
 *     [if] beats is 3 [then ⛔️]  [if] at is 0 or 1.5 [then ⛔️]  [if] an unknown key is sent [then ⛔️]
 *  ✔︎ ✅ 🎯 E is the first bar line at or after press + beats (or bar `at`).
 *     [if] press + beats lands mid-bar and E is not the next bar line [then ⛔️]
 *     [if] `at` is past or beyond the grid and the plan is not refused [then ⛔️]
 *     [if] tempo ratio 1.05 and context time is not track time / 1.05 [then ⛔️]
 *  ✔︎ ✅ 🎯 refusals name the deck: no tempo, not playing, loop, no grid.
 *     [if] bpm is null and the code is not ECHO_OUT_NO_TEMPO [then ⛔️]
 *  ✔︎ ✅ 🎯 tail below -90 dB by E + 12 s at every tempo (guard on slow ones).
 *     [if] 40 BPM division 1 and no guard [then ⛔️]
 */
import { DECK_IDS, type DeckId } from '$lib/player/constants';
import {
	COLOR_FX_ECHO_BEATS,
	COLOR_FX_MAX_BPM,
	COLOR_FX_MIN_BPM,
	echoDelaySeconds,
	type ColorFxEchoBeats
} from './color-fx';
import { ECHO_FEEDBACK, type EchoOutGraphPlan } from './color-fx-graph';

// ----- configuration ------------------------------------------------------
export const ECHO_OUT_BEATS = [1, 2, 4, 8] as const;
export type EchoOutBeats = (typeof ECHO_OUT_BEATS)[number];
export const ECHO_OUT_DEFAULT_BEATS: EchoOutBeats = 2;
export const ECHO_OUT_DEFAULT_DIVISION: ColorFxEchoBeats = 0.5;
export const ECHO_OUT_SEND_PEAK = 0.7;
export const ECHO_OUT_CLOSE_SEC = 0.003;
export const ECHO_OUT_TAIL_FLOOR_DB = -90;
export const ECHO_OUT_TAIL_DEADLINE_SEC = 12;
export const ECHO_OUT_GUARD_FADE_SEC = 1;
export const ECHO_OUT_MIN_LEAD_SEC = 0.05;
/** Bar lines this close after the target count as at it (float grids). */
const GRID_EPSILON_SEC = 1e-6;

// ----- types --------------------------------------------------------------
export interface EchoOutCommand {
	type: 'echo_out';
	deck: DeckId;
	beats?: EchoOutBeats;
	division?: ColorFxEchoBeats;
	/** 1-based bar on the deck's grid (bar N = the Nth downbeat). */
	at?: number;
}

export type EchoOutState = 'idle' | 'sending' | 'tail';
export interface EchoOutDeckView {
	state: EchoOutState;
	exit_bar: number | null;
	division: ColorFxEchoBeats | null;
}

export type EchoOutRefusalCode =
	| 'ECHO_OUT_NO_TEMPO'
	| 'ECHO_OUT_NO_GRID'
	| 'ECHO_OUT_NOT_PLAYING'
	| 'ECHO_OUT_LOOP'
	| 'ECHO_OUT_ACTIVE'
	| 'ECHO_OUT_AT_PAST'
	| 'ECHO_OUT_AT_RANGE'
	| 'ECHO_OUT_NO_CHANNEL';

export class EchoOutRefused extends Error {
	readonly code: EchoOutRefusalCode;
	constructor(code: EchoOutRefusalCode, deck: DeckId, detail: string) {
		super(`${code}: deck ${deck} ${detail}`);
		this.name = 'EchoOutRefused';
		this.code = code;
	}
}

/** Beatgrid rows echo-out planning reads (structural; callers pass ANLZ beats). */
export interface EchoOutGridBeat {
	n: number;
	/** Beat time in seconds from track start (matches ANLZ PQTZ `t`). */
	t: number;
	bar_phase_untrusted?: boolean;
}

export interface EchoOutInput {
	deck: DeckId;
	playing: boolean;
	loopEngaged: boolean;
	beats: readonly EchoOutGridBeat[] | null;
	/** Track seconds at `nowCtxSec`. */
	positionSec: number;
	tempoRatio: number;
	/** Effective (played) BPM. */
	bpm: number | null;
	nowCtxSec: number;
}

export interface EchoOutPlan extends EchoOutGraphPlan {
	deck: DeckId;
	division: ColorFxEchoBeats;
	echoSeconds: number;
	exitBar: number;
	exitPositionSec: number;
	closeEndCtxSec: number;
	restoreCtxSec: number;
}

// ----- parse --------------------------------------------------------------
const COMMAND_KEYS = new Set(['type', 'deck', 'beats', 'division', 'at']);

export function parseEchoOutCommand(record: Record<string, unknown>): EchoOutCommand {
	for (const key of Object.keys(record)) {
		if (!COMMAND_KEYS.has(key)) throw new TypeError(`echo_out has unexpected field ${key}`);
	}
	if (record.type !== 'echo_out') throw new TypeError('echo_out command type must be echo_out');
	if (!(DECK_IDS as readonly unknown[]).includes(record.deck)) {
		throw new TypeError(
			`echo_out deck must be one of ${DECK_IDS.join('|')}; got ${String(record.deck)}`
		);
	}
	const out: EchoOutCommand = { type: 'echo_out', deck: record.deck as DeckId };
	if (record.beats !== undefined) {
		if (!(ECHO_OUT_BEATS as readonly unknown[]).includes(record.beats)) {
			throw new TypeError(
				`echo_out beats must be one of ${ECHO_OUT_BEATS.join('|')}; got ${String(record.beats)}`
			);
		}
		out.beats = record.beats as EchoOutBeats;
	}
	if (record.division !== undefined) {
		if (!(COLOR_FX_ECHO_BEATS as readonly unknown[]).includes(record.division)) {
			throw new TypeError(
				`echo_out division must be one of ${COLOR_FX_ECHO_BEATS.join('|')}; got ${String(record.division)}`
			);
		}
		out.division = record.division as ColorFxEchoBeats;
	}
	if (record.at !== undefined) {
		if (typeof record.at !== 'number' || !Number.isInteger(record.at) || record.at < 1) {
			throw new TypeError(
				`echo_out at must be a bar number (integer >= 1); got ${String(record.at)}`
			);
		}
		out.at = record.at;
	}
	return out;
}

// ----- plan ---------------------------------------------------------------
/** Repeats for the loop to fall below the floor at the shipped feedback (ignores the loop filters' loss: conservative). */
export function echoOutTailRepeats(feedback = ECHO_FEEDBACK): number {
	return Math.ceil(Math.log(10 ** (ECHO_OUT_TAIL_FLOOR_DB / 20)) / Math.log(feedback));
}

function _downbeats(command: EchoOutCommand, input: EchoOutInput): EchoOutGridBeat[] {
	const beats = input.beats;
	if (beats === null || beats.length === 0)
		throw new EchoOutRefused('ECHO_OUT_NO_GRID', command.deck, 'has no beatgrid');
	if (beats.some((beat) => beat.bar_phase_untrusted === true)) {
		throw new EchoOutRefused(
			'ECHO_OUT_NO_GRID',
			command.deck,
			'has an untrusted bar phase, so its bar lines are unknown'
		);
	}
	const downbeats = beats.filter((beat) => beat.n === 1);
	if (downbeats.length === 0)
		throw new EchoOutRefused('ECHO_OUT_NO_GRID', command.deck, 'has no downbeat on its grid');
	return downbeats;
}

export function planEchoOut(command: EchoOutCommand, input: EchoOutInput): EchoOutPlan {
	const { deck } = command;
	const bpm = input.bpm;
	if (bpm === null || !Number.isFinite(bpm) || bpm < COLOR_FX_MIN_BPM || bpm > COLOR_FX_MAX_BPM) {
		throw new EchoOutRefused(
			'ECHO_OUT_NO_TEMPO',
			deck,
			'has no tempo: load a track with a BPM or beatgrid'
		);
	}
	if (!input.playing) throw new EchoOutRefused('ECHO_OUT_NOT_PLAYING', deck, 'is not playing');
	if (input.loopEngaged)
		throw new EchoOutRefused('ECHO_OUT_LOOP', deck, 'is in a loop: exit the loop first');
	const downbeats = _downbeats(command, input);
	const beatsN = command.beats ?? ECHO_OUT_DEFAULT_BEATS;
	const division = command.division ?? ECHO_OUT_DEFAULT_DIVISION;
	const ratio = input.tempoRatio;
	const trackBeatSec = (60 / bpm) * ratio;
	let exitIndex: number;
	if (command.at !== undefined) {
		if (command.at > downbeats.length) {
			throw new EchoOutRefused(
				'ECHO_OUT_AT_RANGE',
				deck,
				`has ${downbeats.length} bars; bar ${command.at} is beyond the grid`
			);
		}
		exitIndex = command.at - 1;
	} else {
		const target = input.positionSec + beatsN * trackBeatSec;
		exitIndex = downbeats.findIndex((beat) => beat.t >= target - GRID_EPSILON_SEC);
		if (exitIndex < 0)
			throw new EchoOutRefused(
				'ECHO_OUT_NO_GRID',
				deck,
				'has no bar line left before the track ends'
			);
	}
	const exitPositionSec = downbeats[exitIndex].t;
	const exitCtxSec = input.nowCtxSec + (exitPositionSec - input.positionSec) / ratio;
	if (exitCtxSec < input.nowCtxSec + ECHO_OUT_MIN_LEAD_SEC) {
		throw new EchoOutRefused('ECHO_OUT_AT_PAST', deck, `bar ${exitIndex + 1} has already played`);
	}
	const sendStartCtxSec = Math.max(input.nowCtxSec, exitCtxSec - beatsN * (60 / bpm));
	const echoSeconds = echoDelaySeconds(division, bpm) as number;
	const closeEndCtxSec = exitCtxSec + ECHO_OUT_CLOSE_SEC;
	const naturalQuietCtx = closeEndCtxSec + echoOutTailRepeats() * echoSeconds;
	const deadline = exitCtxSec + ECHO_OUT_TAIL_DEADLINE_SEC;
	const natural = naturalQuietCtx <= deadline - ECHO_OUT_GUARD_FADE_SEC;
	return {
		deck,
		division,
		echoSeconds,
		sendStartCtxSec,
		exitCtxSec,
		sendPeak: ECHO_OUT_SEND_PEAK,
		closeSec: ECHO_OUT_CLOSE_SEC,
		exitBar: exitIndex + 1,
		exitPositionSec,
		closeEndCtxSec,
		guard: natural
			? null
			: { fadeStartCtxSec: deadline - ECHO_OUT_GUARD_FADE_SEC, fadeEndCtxSec: deadline },
		restoreCtxSec: natural ? naturalQuietCtx : deadline + echoSeconds + 0.05
	};
}

export const IDLE_ECHO_OUT_VIEW: Readonly<EchoOutDeckView> = Object.freeze({
	state: 'idle',
	exit_bar: null,
	division: null
});

export function echoOutDeckView(state: EchoOutState, plan: EchoOutPlan | null): EchoOutDeckView {
	switch (state) {
		case 'idle':
			return { ...IDLE_ECHO_OUT_VIEW };
		case 'sending':
		case 'tail':
			if (plan === null) throw new Error(`echo_out state ${state} needs a plan`);
			return { state, exit_bar: plan.exitBar, division: plan.division };
		default: {
			const _exhaustive: never = state;
			throw new Error(`Unhandled echo_out state: ${String(_exhaustive)}`);
		}
	}
}
