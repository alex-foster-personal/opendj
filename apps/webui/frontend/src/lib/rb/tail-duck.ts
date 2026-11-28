/**
 * Tail duck (FXTRANS, #10285): incoming deck low band ducks an FX return.
 */
import { DECK_IDS, type DeckId } from '$lib/player/constants';
import { deckStates } from '$lib/player/state.svelte';

export const TAIL_DUCK_KEY_LP_HZ = 150;
export const TAIL_DUCK_ATTACK_SEC = 0.005;
export const TAIL_DUCK_RELEASE_SEC = 0.12;
export const TAIL_DUCK_MAX_DB = 12;
export const TAIL_DUCK_DEFAULT_DB = 0;

export const DEFAULT_TAIL_DUCK_PREFS = { 'fx.tail_duck_db': TAIL_DUCK_DEFAULT_DB } as const;

export function tailDuckGainFromDb(db: number): number {
	if (db <= 0) return 1;
	if (db > TAIL_DUCK_MAX_DB) {
		throw new RangeError(`fx.tail_duck_db must be 0..${TAIL_DUCK_MAX_DB}, got ${db}`);
	}
	return 10 ** (-db / 20);
}

export class TailDuckFollower {
	readonly floor: number;
	readonly attackCoeff: number;
	readonly releaseCoeff: number;
	envelope = 0;
	gain = 1;

	constructor(floor: number, sampleRate: number) {
		this.floor = floor;
		this.attackCoeff = Math.exp(-1 / (TAIL_DUCK_ATTACK_SEC * sampleRate));
		this.releaseCoeff = Math.exp(-1 / (TAIL_DUCK_RELEASE_SEC * sampleRate));
	}

	processSample(keySample: number): number {
		const rect = Math.abs(keySample);
		if (rect > this.envelope) {
			this.envelope = this.attackCoeff * this.envelope + (1 - this.attackCoeff) * rect;
		} else {
			this.envelope *= this.releaseCoeff;
		}
		const depth = Math.min(1, this.envelope / 0.05);
		this.gain = 1 - (1 - this.floor) * depth;
		return this.gain;
	}
}

export { attachTailDuckSidechain, type TailDuckSidechain } from './tail-duck-sidechain';

/** First other deck that is playing; null when none (tail duck stays off the graph). */
export function pickIncomingDeckForTailDuck(outgoing: DeckId): DeckId | null {
	for (const deck of DECK_IDS) {
		if (deck === outgoing) continue;
		if (deckStates[deck].playing) return deck;
	}
	return null;
}

export function processTailDuckOffline(
	returnSamples: Float32Array,
	keySamples: Float32Array,
	depthDb: number,
	sampleRate: number
): { out: Float32Array; clickRatio: number } {
	if (depthDb <= 0) {
		return { out: returnSamples, clickRatio: 0 };
	}
	const follower = new TailDuckFollower(tailDuckGainFromDb(depthDb), sampleRate);
	const out = new Float32Array(returnSamples.length);
	let maxJump = 0;
	let prev = 1;
	for (let i = 0; i < returnSamples.length; i++) {
		const g = follower.processSample(keySamples[i] ?? 0);
		out[i] = returnSamples[i] * g;
		maxJump = Math.max(maxJump, Math.abs(g - prev));
		prev = g;
	}
	const rms = Math.sqrt(out.reduce((s, x) => s + x * x, 0) / Math.max(1, out.length)) || 1e-9;
	return { out, clickRatio: maxJump / rms };
}

export function parseTailDuckDb(raw: unknown, where: string): number {
	if (raw === undefined || raw === null) return TAIL_DUCK_DEFAULT_DB;
	if (typeof raw !== 'number' || !Number.isFinite(raw)) {
		throw new TypeError(`${where}: fx.tail_duck_db must be a number`);
	}
	if (raw < 0 || raw > TAIL_DUCK_MAX_DB) {
		throw new RangeError(`${where}: fx.tail_duck_db must be 0..${TAIL_DUCK_MAX_DB}`);
	}
	return raw;
}
