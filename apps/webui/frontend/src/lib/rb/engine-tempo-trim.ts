/**
 * LINK-15/16, B2BBOOTH-29/32: the engine half the B2B Link session and the shared booth mirror drive.
 *
 * A temporary rate TRIM per deck and source (Link phase hold, booth position lock, jog bend
 * forwarded to the partner): the deck plays at its base tempo x every trim in force, through the
 * same tempo-only schedule the phase lock uses. The base is the deck's own tempo when the first
 * trim starts; a tempo change from anywhere else (fader, command, Beat Sync) becomes the new base.
 * A paused or reloaded deck carries no trim.
 *
 * The audio engine binds its private clock and scheduler here once, at module load
 * (`bindEngineTempoTrim` in audio-engine.svelte.ts), so this module never imports the engine and
 * the engine grows no public names for it. Any call before that bind throws.
 */
import type { DeckId } from '$lib/rb/deck-slots';

export type TempoTrimSource = 'link' | 'boothLock' | 'jog';

/** What the audio engine lends this module: its clock, deck state and tempo-only scheduler. */
export interface EngineTempoTrimPorts {
	context: () => AudioContext | null;
	playing: (deck: DeckId) => boolean;
	/** The tempo the deck is heading to: its last pending schedule, else its control tempo. */
	desiredTempoRatio: (deck: DeckId) => number;
	/** Reschedule `deck` at `ratio` from its next schedulable moment, keeping its position. */
	scheduleTempo: (deck: DeckId, ratio: number) => Promise<number>;
	positionAt: (deck: DeckId, contextTime: number) => number;
	tempoAt: (deck: DeckId, contextTime: number) => number;
	transportLeadSec: (deck: DeckId) => number;
	futureScheduleTime: (deck: DeckId) => number;
	channelNodes: (deck: DeckId) => object | null;
}

/** Largest trim any source may ask for (8%, the jog bend's clamp). */
const MAX_TEMPO_TRIM = 0.08;

interface TempoTrim {
	base: number;
	offsets: Record<TempoTrimSource, number>;
	sent: number;
}

type BoothBendTap = (deck: DeckId, offset: number) => void;

const tempoTrims: Record<DeckId, TempoTrim | null> = { 1: null, 2: null, 3: null, 4: null };
let boothBendTap: BoothBendTap | null = null;
let bound: EngineTempoTrimPorts | null = null;

// ---------------------------------------------------------------- binding

/** Called once by the audio engine at module load. */
export function bindEngineTempoTrim(ports: EngineTempoTrimPorts): void {
	if (bound !== null) throw new Error('engine tempo trim is already bound to an audio engine');
	bound = ports;
}

function engine(): EngineTempoTrimPorts {
	if (bound === null) throw new Error('engine tempo trim used before the audio engine bound it');
	return bound;
}

// ---------------------------------------------------------------- trims

/** The shared booth sees every `jog` trim before it applies; a tap that throws refuses it (the
 * unit is held by the other DJ). */
export function installBoothBendTap(tap: BoothBendTap): () => void {
	if (boothBendTap !== null) throw new Error('booth bend tap is already installed');
	boothBendTap = tap;
	return () => {
		if (boothBendTap === tap) boothBendTap = null;
	};
}

/** Set `source`'s trim on `deck` (1 = none). Resolves once the new rate is scheduled. */
export async function setDeckTempoOffset(
	deck: DeckId,
	source: TempoTrimSource,
	offset: number
): Promise<void> {
	if (!Number.isFinite(offset) || offset <= 0 || Math.abs(offset - 1) > MAX_TEMPO_TRIM) {
		throw new RangeError(
			`tempo trim ${source} on deck ${deck} must be within 1 +- ${MAX_TEMPO_TRIM}, got ${offset}`
		);
	}
	const ports = engine();
	if (source === 'jog' && boothBendTap !== null) boothBendTap(deck, offset);
	if (!ports.playing(deck) || ports.context() === null) {
		tempoTrims[deck] = null;
		return;
	}
	const desired = ports.desiredTempoRatio(deck);
	let trim = tempoTrims[deck];
	if (trim === null) {
		if (offset === 1) return;
		trim = { base: desired, offsets: { link: 1, boothLock: 1, jog: 1 }, sent: desired };
		tempoTrims[deck] = trim;
	} else if (Math.abs(desired - trim.sent) > 1e-9) {
		trim.base = desired;
	}
	trim.offsets[source] = offset;
	const product = trim.offsets.link * trim.offsets.boothLock * trim.offsets.jog;
	const ratio = trim.base * product;
	if (product === 1) tempoTrims[deck] = null;
	else trim.sent = ratio;
	if (Math.abs(ratio - desired) < 1e-9) return;
	await ports.scheduleTempo(deck, ratio);
}

/** The deck's base tempo, the trims taken out (what its tempo readout means). */
function trimBase(deck: DeckId): number {
	return tempoTrims[deck]?.base ?? engine().desiredTempoRatio(deck);
}

// ---------------------------------------------------------------- the Link and booth port

/** B2B Link (LINK-15/16) and shared booth engine port: the deck's projected position and tempo
 * at an audio-context time, and the output clock that maps it to the moment it is heard. */
export const linkEnginePort = {
	positionSec: (deck: DeckId, contextTime: number): number =>
		engine().positionAt(deck, contextTime),
	tempoAt: (deck: DeckId, contextTime: number): number => engine().tempoAt(deck, contextTime),
	/** The Link phase hold's trim: the deck PLAYS at `ratio` (an absolute rate) via its `link` trim. */
	trimTempo: (deck: DeckId, ratio: number): Promise<void> =>
		setDeckTempoOffset(deck, 'link', ratio / trimBase(deck)),
	/** The Link BASE for a deck the tempo command cannot reach (a BEAT SYNC follower). Never seeks. */
	setBaseTempo: (deck: DeckId, ratio: number): Promise<number> => {
		const ports = engine();
		if (!ports.playing(deck)) throw new Error(`link base: deck ${deck} is not playing`);
		tempoTrims[deck] = null;
		return ports.scheduleTempo(deck, ratio);
	},
	/** The Link hold let go of `deck`: its trim goes back to none. */
	releaseTrim: (deck: DeckId): Promise<void> => setDeckTempoOffset(deck, 'link', 1),
	/** The audio clock, or null before the graph exists (Link may join first). */
	contextNow: (): number | null => engine().context()?.currentTime ?? null,
	outputTimestamp: (): { contextTime: number; performanceTime: number } | null => {
		const ctx = engine().context();
		if (ctx === null) return null;
		const stamp = ctx.getOutputTimestamp();
		return stamp.contextTime === undefined ||
			stamp.performanceTime === undefined ||
			stamp.performanceTime === 0
			? null
			: { contextTime: stamp.contextTime, performanceTime: stamp.performanceTime };
	},
	transportLeadSec: (deck: DeckId): number => engine().transportLeadSec(deck),
	/** B2BBOOTH-105: the context time a transport change issued now takes effect on `deck`. */
	seekLandingContextSec: (deck: DeckId): number | null =>
		engine().context() === null ? null : engine().futureScheduleTime(deck)
};

/** Test seam (B2BBOOTH-32): one deck's channel nodes, null when the graph is absent. Read-only use:
 * a test traces the deck's cue and master paths through the recorded graph. */
export function peekDeckChannelNodesForTest(deck: DeckId): object | null {
	return engine().channelNodes(deck);
}
